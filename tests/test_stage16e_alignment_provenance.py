"""Stage 16E alignment provenance regression tests."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_stage13_rule_alignment import build_project  # noqa: E402

from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.services.alignment_editor_service import (  # noqa: E402
    AlignmentEditorService,
)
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


def test_normalize_keeps_provenance_and_derives_alignment_type() -> None:
    item = {
        "alignment_id": "AL_TEST_0001",
        "source_paragraph_ids": ["S_CH001_P0001"],
        "target_paragraph_ids": ["T_CH001_P0001"],
        "status": "HIGH",
        "confidence": 1.0,
        "chapter_mapping_id": "CM_001",
        "extraction_set_id": "EXS_TEST",
        "source_extraction_version_id": "EXV_SOURCE_TEST",
        "target_extraction_version_id": "EXV_TARGET_TEST",
        # Deliberately stale type: status must win.
        "alignment_type": "ONE_TO_MANY",
    }
    normalized = AlignmentEditorService._normalize(item)
    assert normalized["chapter_mapping_id"] == "CM_001"
    assert normalized["extraction_set_id"] == "EXS_TEST"
    assert normalized["source_extraction_version_id"] == "EXV_SOURCE_TEST"
    assert normalized["target_extraction_version_id"] == "EXV_TARGET_TEST"
    assert normalized["alignment_type"] == "ONE_TO_ONE"

    unresolved = AlignmentEditorService._normalize({**item, "status": "UNRESOLVED"})
    assert unresolved["alignment_type"] == "UNRESOLVED"


def test_manual_update_keeps_alignment_type_and_survives_reload(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor = _env(tmp_path)
    relation = _matched(editor.view(project_id, "CH001"))
    updated = editor.change(
        project_id,
        {
            "action": "update",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
            "source_paragraph_ids": relation["source_paragraph_ids"],
            "target_paragraph_ids": relation["target_paragraph_ids"],
            "status": "HIGH",
            "note": "stage16e provenance test",
        },
    )
    stored = next(
        item
        for item in updated["relations"]
        if item["alignment_id"] == relation["alignment_id"]
    )
    assert stored["alignment_type"] == "ONE_TO_ONE"
    assert stored["origin"] == "MANUAL"
    assert stored["locked"] is True

    editor.change(
        project_id,
        {
            "action": "mark_unresolved",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
            "note": "stage16e provenance test",
        },
    )
    fresh = AlignmentEditorService(runtime, projects, extraction, AppConfig.load())
    view = fresh.view(project_id, "CH001")
    reloaded = next(
        item
        for item in view["relations"]
        if item["alignment_id"] == relation["alignment_id"]
    )
    assert reloaded["status"] == "UNRESOLVED"
    assert reloaded["alignment_type"] == "UNRESOLVED"
    assert reloaded["source_paragraph_ids"] == relation["source_paragraph_ids"]
    assert reloaded["target_paragraph_ids"] == relation["target_paragraph_ids"]
