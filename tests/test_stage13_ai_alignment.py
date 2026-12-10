"""Stage 13 AI-alignment tests using a fake provider (no real API key)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_stage13_rule_alignment import build_project  # noqa: E402

from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.prompts.registry import PromptRegistry  # noqa: E402
from translation_audit.providers.models import ProviderUsage  # noqa: E402
from translation_audit.services.ai_alignment_service import (  # noqa: E402
    AiAlignmentError,
    AiAlignmentService,
)
from translation_audit.services.rule_alignment_service import RuleAlignmentService  # noqa: E402


class FakeProvider:
    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls = 0

    def chat(self, messages, *, response_format=None):
        content = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        return SimpleNamespace(
            content=content,
            model="fake-model",
            usage=ProviderUsage(
                input_tokens=10,
                output_tokens=5,
                total_tokens=15,
                usage_available=True,
            ),
            latency_ms=1.0,
            raw_response={"fake": True},
        )

    def close(self) -> None:
        return None


class FakeProviderService:
    def __init__(self, provider: FakeProvider) -> None:
        self.provider = provider
        self.record = {
            "provider_id": "PRV_fake",
            "name": "Fake",
            "model": "fake-model",
        }

    def get(self, provider_id: str):
        if provider_id != "PRV_fake":
            raise KeyError(provider_id)
        return self.record

    def build_provider(self, provider_id: str):
        if provider_id != "PRV_fake":
            raise KeyError(provider_id)
        return self.provider


def _valid_response(service: AiAlignmentService, project_id: str, task_id: str) -> str:
    task = service._load_task(project_id, task_id)
    relations = []
    unresolved = []
    for group in task["input"]["candidate_groups"]:
        source = group["source_paragraph_ids"]
        target = group["target_paragraph_ids"]
        if source and target:
            relations.append(
                {
                    "alignment_id": group["alignment_id"],
                    "source_paragraph_ids": source,
                    "target_paragraph_ids": target,
                    "status": "HIGH",
                    "confidence": 0.9,
                    "rationale": "fake provider confirmation",
                }
            )
        else:
            unresolved.append(
                {
                    "alignment_id": group["alignment_id"],
                    "reason": "only one side exists in the synthetic fixture",
                }
            )
    return json.dumps({"relations": relations, "unresolved": unresolved, "notes": ["test"]})


def _wait(service: AiAlignmentService, project_id: str, targets: set[str], timeout: float = 20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = service.status(project_id)
        if status["status"] in targets:
            return status
        time.sleep(0.1)
    raise AssertionError(f"timeout waiting for {targets}: {service.status(project_id)}")


def _setup(tmp_path: Path, responses: list[str]):
    runtime, projects, extraction, project_id = build_project(tmp_path)
    rule = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
    rule.run(project_id)
    provider = FakeProvider(responses)
    service = AiAlignmentService(
        runtime,
        projects,
        extraction,
        FakeProviderService(provider),
        PromptRegistry(),
        AppConfig.load(),
    )
    return runtime, projects, extraction, project_id, service, provider


def test_plan_builds_selective_tasks(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, service, provider = _setup(
        tmp_path, ['{"relations": [], "unresolved": []}']
    )
    plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
    assert plan["task_count"] >= 1
    assert plan["estimated_input_tokens"] > 0
    assert plan["candidate_group_count"] >= 1
    task_file = runtime.project_alignment_dir(project_id) / "ai" / "tasks" / f"{plan['tasks'][0]['task_id']}.json"
    assert task_file.is_file()
    assert provider.calls == 0


def test_run_executes_and_persists(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, service, provider = _setup(
        tmp_path, ['{"relations": [], "unresolved": []}']
    )
    plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
    provider.responses = [
        _valid_response(service, project_id, item["task_id"])
        for item in plan["tasks"]
    ]
    service.run(project_id, "PRV_fake", max_attempts=1)
    status = _wait(service, project_id, {"SUCCEEDED", "FAILED", "PARTIAL_FAILURE"})
    assert status["status"] == "SUCCEEDED"
    assert status["usage"]["usage_available"] is True
    assert status["usage"]["total_tokens"] > 0
    for item in plan["tasks"]:
        validated = (
            runtime.project_alignment_dir(project_id)
            / "ai"
            / "validated"
            / f"{item['task_id']}.json"
        )
        assert validated.is_file()
    service.stop()


def test_invalid_response_fails(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, service, provider = _setup(
        tmp_path, ['{"relations": "not-an-array"}']
    )
    service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
    service.run(project_id, "PRV_fake", max_attempts=1)
    status = _wait(service, project_id, {"FAILED", "PARTIAL_FAILURE"})
    assert status["status"] == "FAILED"
    assert status["tasks"][0]["error"]
    service.stop()


def test_retry_after_failure(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, service, provider = _setup(
        tmp_path, ['{"relations": "bad"}']
    )
    plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
    service.run(project_id, "PRV_fake", max_attempts=1)
    _wait(service, project_id, {"FAILED", "PARTIAL_FAILURE"})
    provider.responses = [
        _valid_response(service, project_id, item["task_id"]) for item in plan["tasks"]
    ]
    provider.calls = 0
    service.retry(project_id, plan["tasks"][0]["task_id"], "PRV_fake", max_attempts=1)
    status = _wait(service, project_id, {"SUCCEEDED", "FAILED", "PARTIAL_FAILURE"})
    retried = next(
        item for item in status["tasks"] if item["task_id"] == plan["tasks"][0]["task_id"]
    )
    assert retried["status"] == "SUCCEEDED"
    service.stop()


def test_cancel_marks_pending_tasks(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, service, provider = _setup(
        tmp_path, ['{"relations": [], "unresolved": []}']
    )
    service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
    status = service.cancel(project_id)
    assert status["counts"].get("CANCELLED", 0) >= 1
    service.stop()


def test_restart_marks_running_interrupted(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, service, provider = _setup(
        tmp_path, ['{"relations": [], "unresolved": []}']
    )
    plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
    task_id = plan["tasks"][0]["task_id"]
    service._set_status(project_id, task_id, "RUNNING", attempt=1)
    stale = service._load_task(project_id, task_id)
    stale["process_id"] = -1  # simulate a task left by a previous process
    service._save_task(project_id, stale)
    # Simulate a fresh service after a restart.
    fresh = AiAlignmentService(
        runtime,
        projects,
        extraction,
        FakeProviderService(provider),
        PromptRegistry(),
        AppConfig.load(),
    )
    status = fresh.status(project_id)
    assert status["counts"].get("INTERRUPTED", 0) >= 1
    fresh.stop()


def test_final_alignment_overlay(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, service, provider = _setup(
        tmp_path, ['{"relations": [], "unresolved": []}']
    )
    plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
    provider.responses = [
        _valid_response(service, project_id, item["task_id"]) for item in plan["tasks"]
    ]
    service.run(project_id, "PRV_fake", max_attempts=1)
    _wait(service, project_id, {"SUCCEEDED", "FAILED", "PARTIAL_FAILURE"})
    final = service.final_alignment(project_id)
    assert final["ai_resolved_group_count"] >= 1
    assert final["chapters"]
    assert (runtime.project_alignment_dir(project_id) / "final_alignment.json").is_file()
    service.stop()


def test_plan_requires_rule_alignment(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id = build_project(tmp_path)
    service = AiAlignmentService(
        runtime,
        projects,
        extraction,
        FakeProviderService(FakeProvider(['{"relations": [], "unresolved": []}'])),
        PromptRegistry(),
        AppConfig.load(),
    )
    with pytest.raises(AiAlignmentError, match="run rule alignment"):
        service.plan(project_id, "PRV_fake")
    service.stop()
