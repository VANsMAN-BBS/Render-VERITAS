"""Stage 14 scoped AI re-alignment tests (fake provider, no real key)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_stage13_ai_alignment import (  # noqa: E402
    FakeProvider,
    FakeProviderService,
    _valid_response,
)
from test_stage13_rule_alignment import build_project  # noqa: E402

from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.prompts.registry import PromptRegistry  # noqa: E402
from translation_audit.services.ai_alignment_service import AiAlignmentService  # noqa: E402
from translation_audit.services.alignment_editor_service import AlignmentEditorService  # noqa: E402
from translation_audit.services.rule_alignment_service import RuleAlignmentService  # noqa: E402


def _env(tmp_path: Path, responses: list[str]):
    runtime, projects, extraction, project_id = build_project(tmp_path)
    RuleAlignmentService(runtime, projects, extraction, AppConfig.load()).run(project_id)
    editor = AlignmentEditorService(runtime, projects, extraction, AppConfig.load())
    provider = FakeProvider(responses)
    service = AiAlignmentService(
        runtime,
        projects,
        extraction,
        FakeProviderService(provider),
        PromptRegistry(),
        AppConfig.load(),
        alignment_editor=editor,
    )
    return runtime, projects, extraction, project_id, editor, service, provider


def _wait_scope(service: AiAlignmentService, project_id: str, targets: set[str], timeout: float = 20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = service.scope_status(project_id)
        if status["status"] in targets:
            return status
        time.sleep(0.1)
    raise AssertionError(f"timeout waiting for {targets}: {service.scope_status(project_id)}")


def test_plan_scope_splits_tasks_and_includes_locked(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider = _env(
        tmp_path, ['{"relations": [], "unresolved": []}']
    )
    view = editor.view(project_id, "CH001")
    relation = next(
        item
        for item in view["relations"]
        if item["source_paragraph_ids"] and item["target_paragraph_ids"]
    )
    editor.change(
        project_id,
        {
            "action": "mark_unresolved",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
            "note": "locked for scope",
        },
    )
    plan = service.plan_scope(
        project_id,
        "PRV_fake",
        chapter_ids=["CH001"],
        max_candidates_per_task=1,
    )
    assert plan["task_count"] >= 1
    for task in plan["tasks"]:
        assert task["candidate_group_count"] == 1
        stored = service._load_task(project_id, task["task_id"])
        assert len(stored["input"]["candidate_alignment_ids"]) == 1
        assert all(
            item["alignment_id"] != relation["alignment_id"]
            for item in stored["input"]["candidate_groups"]
        )
        assert any(
            item["alignment_id"] == relation["alignment_id"]
            for item in stored["input"]["locked_relations"]
        )
    service.stop()


def test_run_scope_accept_and_reject(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider = _env(
        tmp_path, ['{"relations": [], "unresolved": []}']
    )
    plan = service.plan_scope(
        project_id, "PRV_fake", chapter_ids=["CH001"], max_candidates_per_task=2
    )
    provider.responses = [
        _valid_response(service, project_id, item["task_id"]) for item in plan["tasks"]
    ]
    provider.calls = 0
    service.run_scope(project_id, "PRV_fake", max_attempts=1)
    status = _wait_scope(
        service,
        project_id,
        {"SUCCEEDED", "FAILED", "PARTIAL_FAILURE", "PARTIAL_SUCCESS"},
    )
    assert status["status"] in {"SUCCEEDED", "PARTIAL_SUCCESS"}
    task_id = plan["tasks"][0]["task_id"]
    suggestions = service.suggestions(project_id, task_id)
    assert suggestions["relations"]
    accepted_id = suggestions["relations"][0]["alignment_id"]
    result = service.accept_scope(project_id, task_id, [accepted_id])
    assert result["accepted"] == 1
    accepted = next(
        item
        for item in result["view"]["relations"]
        if item["alignment_id"] == accepted_id
    )
    assert accepted["origin"] == "AI_ACCEPTED"
    rejected = service.reject_scope(
        project_id,
        task_id,
        [item["alignment_id"] for item in suggestions["relations"][1:]],
    )
    assert rejected["rejected"] >= 0
    rejected_path = runtime.project_alignment_dir(project_id) / "ai" / "rejected.json"
    assert rejected_path.is_file()
    service.stop()


def test_scope_invalid_response_fails(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider = _env(
        tmp_path, ['{"relations": "bad"}']
    )
    service.plan_scope(
        project_id, "PRV_fake", chapter_ids=["CH001"], max_candidates_per_task=2
    )
    service.run_scope(project_id, "PRV_fake", max_attempts=1)
    status = _wait_scope(service, project_id, {"FAILED", "PARTIAL_FAILURE"})
    assert status["status"] == "FAILED"
    assert status["tasks"][0]["error"]
    service.stop()


def test_scope_restart_marks_running_interrupted(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider = _env(
        tmp_path, ['{"relations": [], "unresolved": []}']
    )
    plan = service.plan_scope(
        project_id, "PRV_fake", chapter_ids=["CH001"], max_candidates_per_task=2
    )
    task_id = plan["tasks"][0]["task_id"]
    service._set_status(project_id, task_id, "RUNNING", attempt=1)
    stale = service._load_task(project_id, task_id)
    stale["process_id"] = -1
    service._save_task(project_id, stale)
    fresh = AiAlignmentService(
        runtime,
        projects,
        extraction,
        FakeProviderService(provider),
        PromptRegistry(),
        AppConfig.load(),
        alignment_editor=editor,
    )
    status = fresh.scope_status(project_id)
    assert status["counts"].get("INTERRUPTED", 0) >= 1
    fresh.stop()
    service.stop()
