"""Stage 14 manual alignment overlay, view and history tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_stage13_rule_alignment import build_project  # noqa: E402

from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.services.alignment_editor_service import (  # noqa: E402
    AlignmentEditError,
    AlignmentEditorService,
)
from translation_audit.services.alignment_service import AlignmentService  # noqa: E402
from translation_audit.services.rule_alignment_service import RuleAlignmentService  # noqa: E402


def _env(tmp_path: Path):
    runtime, projects, extraction, project_id = build_project(tmp_path)
    RuleAlignmentService(runtime, projects, extraction, AppConfig.load()).run(project_id)
    editor = AlignmentEditorService(runtime, projects, extraction, AppConfig.load())
    return runtime, projects, extraction, project_id, editor


def _matched(view: dict) -> dict:
    return next(
        item
        for item in view["relations"]
        if item["source_paragraph_ids"] and item["target_paragraph_ids"]
    )


def test_view_shows_rule_relations_and_text(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor = _env(tmp_path)
    view = editor.view(project_id, "CH001", limit=50)
    assert view["chapter"]["source_title"] == "Chapter 1"
    assert view["total"] >= 1
    relation = _matched(view)
    assert relation["origin"] == "RULE"
    assert relation["relation_type"] in {
        "ONE_TO_ONE",
        "ONE_TO_MANY",
        "MANY_TO_ONE",
        "MANY_TO_MANY",
    }
    assert relation["source_paragraphs"][0]["text"]
    assert relation["target_paragraphs"][0]["text"]
    assert view["stats"]["one_to_one"] >= 1


def test_unlink_creates_unmatched_groups_and_undo_restores(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor = _env(tmp_path)
    relation = _matched(editor.view(project_id, "CH001"))
    after = editor.change(
        project_id,
        {
            "action": "unlink",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
            "note": "stage14 test",
        },
    )
    types = {item["relation_type"] for item in after["relations"]}
    assert "UNMATCHED_SOURCE" in types
    assert "UNMATCHED_TARGET" in types
    undone = editor.undo(project_id)
    restored = next(
        item
        for item in undone["relations"]
        if item["alignment_id"] == relation["alignment_id"]
    )
    assert restored["source_paragraph_ids"] == relation["source_paragraph_ids"]
    assert restored["target_paragraph_ids"] == relation["target_paragraph_ids"]
    history = editor.history(project_id)["history"]
    assert any(item["action"] == "UNDO" for item in history)


def test_mark_unresolved_persists_across_service_reload(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor = _env(tmp_path)
    relation = _matched(editor.view(project_id, "CH001"))
    editor.change(
        project_id,
        {
            "action": "mark_unresolved",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
            "note": "unresolved test",
        },
    )
    fresh = AlignmentEditorService(runtime, projects, extraction, AppConfig.load())
    view = fresh.view(project_id, "CH001")
    found = next(
        item
        for item in view["relations"]
        if item["alignment_id"] == relation["alignment_id"]
    )
    assert found["status"] == "UNRESOLVED"
    assert found["locked"] is True
    overlay = runtime.project_alignment_dir(project_id) / "overlay" / "manual.json"
    assert overlay.is_file()
    assert json.loads(overlay.read_text(encoding="utf-8"))["version"] >= 1


def test_create_relation_moves_paragraphs_without_duplicates(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor = _env(tmp_path)
    view = editor.view(project_id, "CH001")
    matched = [
        item
        for item in view["relations"]
        if item["source_paragraph_ids"] and item["target_paragraph_ids"]
    ]
    if len(matched) < 2:
        pytest.skip("synthetic chapter has fewer than two matched relations")
    source_id = matched[0]["source_paragraph_ids"][0]
    target_id = matched[1]["target_paragraph_ids"][0]
    after = editor.change(
        project_id,
        {
            "action": "create",
            "chapter_id": "CH001",
            "source_paragraph_ids": [source_id],
            "target_paragraph_ids": [target_id],
            "status": "HIGH",
            "note": "manual create",
        },
    )
    new_relation = next(
        item
        for item in after["relations"]
        if source_id in item["source_paragraph_ids"]
        and target_id in item["target_paragraph_ids"]
    )
    assert new_relation["origin"] == "MANUAL"
    assert new_relation["locked"] is True
    all_source = [
        pid for item in after["relations"] for pid in item["source_paragraph_ids"]
    ]
    all_target = [
        pid for item in after["relations"] for pid in item["target_paragraph_ids"]
    ]
    assert len(all_source) == len(set(all_source))
    assert len(all_target) == len(set(all_target))


def test_cross_chapter_relation_is_rejected(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor = _env(tmp_path)
    source_view = editor.view(project_id, "CH001")
    target_view = editor.view(project_id, "CH002")
    source_id = _matched(source_view)["source_paragraph_ids"][0]
    target_id = _matched(target_view)["target_paragraph_ids"][0]
    with pytest.raises(AlignmentEditError, match="coverage"):
        editor.change(
            project_id,
            {
                "action": "create",
                "chapter_id": "CH001",
                "source_paragraph_ids": [source_id],
                "target_paragraph_ids": [target_id],
            },
        )


def test_accept_ai_suggestion_and_locked_protection(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor = _env(tmp_path)
    relation = _matched(editor.view(project_id, "CH001"))
    ai_dir = runtime.project_alignment_dir(project_id) / "ai"
    (ai_dir / "tasks").mkdir(parents=True, exist_ok=True)
    (ai_dir / "validated").mkdir(parents=True, exist_ok=True)
    task_id = "AIREALIGN_CH001_W001"
    task = {
        "task_id": task_id,
        "chapter_id": "CH001",
        "status": "SUCCEEDED",
        "input": {"candidate_alignment_ids": [relation["alignment_id"]]},
    }
    validated = {
        "task_id": task_id,
        "chapter_id": "CH001",
        "model": "fake-model",
        "prompt_id": "translation_audit.alignment",
        "prompt_version": "1.0.0",
        "relations": [
            {
                "alignment_id": relation["alignment_id"],
                "source_paragraph_ids": relation["source_paragraph_ids"],
                "target_paragraph_ids": relation["target_paragraph_ids"],
                "status": "HIGH",
                "confidence": 0.99,
                "rationale": "fake acceptance",
            }
        ],
        "unresolved": [],
    }
    (ai_dir / "tasks" / f"{task_id}.json").write_text(
        json.dumps(task, ensure_ascii=False), encoding="utf-8"
    )
    (ai_dir / "validated" / f"{task_id}.json").write_text(
        json.dumps(validated, ensure_ascii=False), encoding="utf-8"
    )
    result = editor.accept_suggestions(
        project_id, task_id, [relation["alignment_id"]]
    )
    assert result["accepted"] == 1
    accepted = next(
        item
        for item in result["view"]["relations"]
        if item["alignment_id"] == relation["alignment_id"]
    )
    assert accepted["origin"] == "AI_ACCEPTED"

    # A manually locked relation must not be overwritten by an AI suggestion.
    manual = editor.change(
        project_id,
        {
            "action": "mark_unresolved",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
            "note": "lock for protection",
        },
    )
    assert any(
        item["alignment_id"] == relation["alignment_id"] and item["locked"]
        for item in manual["relations"]
    )
    conflict = editor.accept_suggestions(
        project_id, task_id, [relation["alignment_id"]]
    )
    assert conflict["accepted"] == 0
    assert conflict["skipped"] == 1
    assert conflict["conflicts"]


def test_effective_alignment_used_by_audit_service(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor = _env(tmp_path)
    relation = _matched(editor.view(project_id, "CH001"))
    editor.change(
        project_id,
        {
            "action": "mark_unresolved",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
        },
    )
    effective = AlignmentService(runtime, projects).get_paragraph_alignment(
        project_id, "CH001"
    )
    assert any(group["status"] == "UNRESOLVED" for group in effective["groups"])
