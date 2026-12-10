"""Stage 16F-pre Phase E recovery changeset and safe apply tests."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_stage13_rule_alignment import build_project  # noqa: E402

import translation_audit.services.recovery_changeset_service as changeset_module  # noqa: E402
from translation_audit.alignment.integrity_scanner import (  # noqa: E402
    build_project_snapshot,
)
from translation_audit.api.app import create_app  # noqa: E402
from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.services.alignment_editor_service import (  # noqa: E402
    AlignmentEditorService,
)
from translation_audit.services.recovery_changeset_service import (  # noqa: E402
    ApplyNotAuthorizedError,
    ChangesetConflictError,
    ChangesetProjectNotAuthorizedError,
    InvalidChangesetTransitionError,
    ProtectedProjectError,
    RecoveryChangesetService,
    StaleChangesetError,
)
from translation_audit.services.rule_alignment_service import (  # noqa: E402
    RuleAlignmentService,
)
from translation_audit.utils.paths import atomic_write_json, read_json  # noqa: E402


def _prepare(tmp_path: Path) -> dict:
    runtime, projects, extraction, project_id = build_project(tmp_path)
    RuleAlignmentService(runtime, projects, extraction, AppConfig.load()).run(project_id)
    alignment = runtime.project_alignment_dir(project_id)
    chapters = read_json(alignment / "chapters.json")
    for index, group in enumerate(chapters["groups"], start=1):
        group.setdefault("chapter_mapping_id", f"CM_{index:03d}")
        group.setdefault("extraction_set_id", "EXS_TEST")
        group.setdefault("source_extraction_version_id", "EXV_SOURCE_TEST")
        group.setdefault("target_extraction_version_id", "EXV_TARGET_TEST")
    atomic_write_json(alignment / "chapters.json", chapters)
    atomic_write_json(
        alignment / "alignment_manifest.json",
        {
            "extraction_set_id": "EXS_TEST",
            "source_extraction_version_id": "EXV_SOURCE_TEST",
            "target_extraction_version_id": "EXV_TARGET_TEST",
        },
    )
    snapshot = build_project_snapshot(runtime, project_id)
    editor = AlignmentEditorService(runtime, projects, extraction, AppConfig.load())
    service = RecoveryChangesetService(
        runtime, projects, extraction, editor, allowed_project_ids={project_id}
    )
    return {
        "runtime": runtime,
        "projects": projects,
        "extraction": extraction,
        "editor": editor,
        "project_id": project_id,
        "alignment": alignment,
        "snapshot": snapshot,
        "service": service,
    }


def _relation(state: dict, chapter: str = "CH001", index: int = 0) -> dict:
    relations = [
        item for item in state["snapshot"]["relations"] if item["chapter_id"] == chapter
    ]
    return relations[index]


def _relation_dict(relation: dict, *, status: str | None = None) -> dict:
    return {
        "alignment_id": relation["alignment_id"],
        "source_paragraph_ids": list(relation["source_paragraph_ids"]),
        "target_paragraph_ids": list(relation["target_paragraph_ids"]),
        "status": status or relation["status"],
    }


def _payload(
    state: dict,
    *,
    change_type: str = "MARK_UNRESOLVED",
    before: list[dict] | None = None,
    after: list[dict] | None = None,
    affected_source: list[str] | None = None,
    affected_target: list[str] | None = None,
    preserved: list[dict] | None = None,
    suggestion_id: str = "SUG_TEST",
    reason: str = "phase e test",
) -> dict:
    relation = _relation(state)
    before = before if before is not None else [_relation_dict(relation)]
    after = (
        after
        if after is not None
        else [_relation_dict(relation, status="UNRESOLVED")]
    )
    affected_source = (
        affected_source
        if affected_source is not None
        else list(relation["source_paragraph_ids"])
    )
    affected_target = (
        affected_target
        if affected_target is not None
        else list(relation["target_paragraph_ids"])
    )
    return {
        "change_type": change_type,
        "reason": reason,
        "suggestion_id": suggestion_id,
        "scan_id": "SCAN_TEST",
        "window_id": "AWIN_TEST",
        "recovery_search_task_id": "RST_TEST",
        "changes": [
            {
                "change_type": change_type,
                "before_relations": before,
                "after_relations": after,
                "affected_source_paragraph_ids": affected_source,
                "affected_target_paragraph_ids": affected_target,
                "preserved_relations": preserved or [],
                "reason": reason,
            }
        ],
    }


def _create_valid(state: dict, *, suggestion_id: str = "SUG_TEST") -> dict:
    created = state["service"].create_changeset(
        state["project_id"], _payload(state, suggestion_id=suggestion_id)
    )
    return state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )


def _approve(state: dict, changeset_id: str) -> dict:
    return state["service"].approve_changeset(
        state["project_id"], changeset_id, reason="approved in test"
    )


def _alignment_hashes(alignment: Path) -> dict[str, str]:
    result = {}
    for path in sorted(alignment.rglob("*")):
        if path.is_file():
            result[str(path.relative_to(alignment)).replace("\\", "/")] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return result


def test_draft_changeset_creation(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    created = state["service"].create_changeset(
        state["project_id"], _payload(state)
    )
    assert created["created"] is True
    assert created["status"] == "DRAFT"
    assert created["snapshot_id"] == state["snapshot"]["snapshot_id"]
    assert created["chapter_id"] == "CH001"
    assert created["suggestion_id"] == "SUG_TEST"
    assert created["changes"]


def test_normal_validation(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    validated = _create_valid(state)
    assert validated["status"] == "VALIDATED"
    assert validated["validation_result"]["valid"] is True
    assert validated["validation_result"]["pre_scan"]["hard_error_count"] == 0
    assert validated["validation_result"]["composed_relations"]


def test_invalid_paragraph_id(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    relation = _relation(state)
    payload = _payload(
        state,
        after=[
            {
                "alignment_id": relation["alignment_id"],
                "source_paragraph_ids": relation["source_paragraph_ids"],
                "target_paragraph_ids": ["T_CH999_P9999"],
                "status": "HIGH",
            }
        ],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "CONFLICTED"
    assert any(
        "UNKNOWN_PARAGRAPH" in error
        for error in validated["validation_result"]["errors"]
    )


def test_cross_chapter_relation(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    relation = _relation(state)
    foreign_target = _relation(state, "CH002", 0)["target_paragraph_ids"][0]
    payload = _payload(
        state,
        after=[
            {
                "alignment_id": relation["alignment_id"],
                "source_paragraph_ids": relation["source_paragraph_ids"],
                "target_paragraph_ids": [foreign_target],
                "status": "HIGH",
            }
        ],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "CONFLICTED"
    assert any(
        "CROSS_CHAPTER" in error for error in validated["validation_result"]["errors"]
    )


def test_duplicate_ownership(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    first = _relation(state, "CH001", 0)
    second = _relation(state, "CH001", 1)
    payload = _payload(
        state,
        before=[_relation_dict(first)],
        after=[
            {
                "alignment_id": first["alignment_id"],
                "source_paragraph_ids": first["source_paragraph_ids"],
                "target_paragraph_ids": second["target_paragraph_ids"],
                "status": "HIGH",
            }
        ],
        affected_source=first["source_paragraph_ids"],
        affected_target=second["target_paragraph_ids"],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "CONFLICTED"
    assert any(
        "DUPLICATE_TARGET_OWNER" in error
        for error in validated["validation_result"]["errors"]
    )


def test_empty_relation(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    relation = _relation(state)
    payload = _payload(
        state,
        after=[
            {
                "alignment_id": relation["alignment_id"],
                "source_paragraph_ids": [],
                "target_paragraph_ids": [],
                "status": "HIGH",
            }
        ],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "CONFLICTED"
    assert any(
        "EMPTY_RELATION" in error for error in validated["validation_result"]["errors"]
    )


def test_relation_order_reversal(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    first = _relation(state, "CH001", 0)
    second = _relation(state, "CH001", 1)
    payload = _payload(
        state,
        before=[_relation_dict(first), _relation_dict(second)],
        after=[
            {
                "alignment_id": first["alignment_id"],
                "source_paragraph_ids": first["source_paragraph_ids"],
                "target_paragraph_ids": second["target_paragraph_ids"],
                "status": "HIGH",
            },
            {
                "alignment_id": second["alignment_id"],
                "source_paragraph_ids": second["source_paragraph_ids"],
                "target_paragraph_ids": first["target_paragraph_ids"],
                "status": "HIGH",
            },
        ],
        affected_source=first["source_paragraph_ids"] + second["source_paragraph_ids"],
        affected_target=first["target_paragraph_ids"] + second["target_paragraph_ids"],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "CONFLICTED"
    assert any(
        "ORDER_REVERSAL" in error for error in validated["validation_result"]["errors"]
    )


def _make_manual_relation(state: dict) -> dict:
    relation = _relation(state)
    state["editor"].change(
        state["project_id"],
        {
            "action": "update",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
            "source_paragraph_ids": relation["source_paragraph_ids"],
            "target_paragraph_ids": relation["target_paragraph_ids"],
            "status": "HIGH",
            "note": "manual lock for Phase E test",
        },
    )
    state["snapshot"] = build_project_snapshot(state["runtime"], state["project_id"])
    return next(
        item
        for item in state["snapshot"]["relations"]
        if item["alignment_id"] == relation["alignment_id"]
    )


def test_manual_protection_conflict(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    manual = _make_manual_relation(state)
    payload = _payload(
        state,
        before=[
            {
                "alignment_id": manual["alignment_id"],
                "source_paragraph_ids": manual["source_paragraph_ids"],
                "target_paragraph_ids": manual["target_paragraph_ids"],
                "status": manual["status"],
            }
        ],
        after=[
            {
                "alignment_id": manual["alignment_id"],
                "source_paragraph_ids": manual["source_paragraph_ids"],
                "target_paragraph_ids": manual["target_paragraph_ids"],
                "status": "UNRESOLVED",
            }
        ],
        affected_source=manual["source_paragraph_ids"],
        affected_target=manual["target_paragraph_ids"],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "CONFLICTED"
    assert any(
        "MANUAL_PROTECTED" in error for error in validated["validation_result"]["errors"]
    )


def test_snapshot_stale(tmp_path: Path, monkeypatch) -> None:
    state = _prepare(tmp_path)
    created = state["service"].create_changeset(
        state["project_id"], _payload(state)
    )
    changed = json.loads(json.dumps(state["snapshot"]))
    changed["snapshot_id"] = "ALSNAP_CHANGED"
    monkeypatch.setattr(
        changeset_module, "build_project_snapshot", lambda runtime, pid: changed
    )
    with pytest.raises(StaleChangesetError):
        state["service"].validate_changeset(
            state["project_id"], created["changeset_id"]
        )
    assert (
        state["service"].get_changeset(state["project_id"], created["changeset_id"])[
            "status"
        ]
        == "STALE"
    )


def test_overlay_version_conflict(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    created = state["service"].create_changeset(
        state["project_id"], _payload(state)
    )
    relation = _relation(state)
    state["editor"].change(
        state["project_id"],
        {
            "action": "update",
            "chapter_id": "CH001",
            "alignment_id": relation["alignment_id"],
            "source_paragraph_ids": relation["source_paragraph_ids"],
            "target_paragraph_ids": relation["target_paragraph_ids"],
            "status": "HIGH",
            "note": "bump overlay",
        },
    )
    with pytest.raises(StaleChangesetError):
        state["service"].validate_changeset(
            state["project_id"], created["changeset_id"]
        )


def test_before_relations_mismatch(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    first = _relation(state, "CH001", 0)
    second = _relation(state, "CH001", 1)
    payload = _payload(
        state,
        before=[
            {
                "alignment_id": first["alignment_id"],
                "source_paragraph_ids": first["source_paragraph_ids"],
                "target_paragraph_ids": second["target_paragraph_ids"],
                "status": first["status"],
            }
        ],
        after=[
            {
                "alignment_id": first["alignment_id"],
                "source_paragraph_ids": first["source_paragraph_ids"],
                "target_paragraph_ids": second["target_paragraph_ids"],
                "status": "UNRESOLVED",
            }
        ],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "CONFLICTED"
    assert any(
        "BEFORE_RELATION_MISMATCH" in error
        for error in validated["validation_result"]["errors"]
    )


def test_competing_changesets_conflict(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    first = _create_valid(state)
    second_created = state["service"].create_changeset(
        state["project_id"], _payload(state, suggestion_id="SUG_SECOND")
    )
    second = state["service"].validate_changeset(
        state["project_id"], second_created["changeset_id"]
    )
    assert second["status"] == "CONFLICTED"
    assert any(
        "CHANGESET_CONFLICT" in error
        for error in second["validation_result"]["errors"]
    )


def test_non_conflicting_changesets_validate_together(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    first = _create_valid(state)
    second_created = state["service"].create_changeset(
        state["project_id"],
        _payload(
            state,
            suggestion_id="SUG_SECOND_CHAPTER",
            before=[_relation_dict(_relation(state, "CH002", 0))],
            after=[_relation_dict(_relation(state, "CH002", 0), status="UNRESOLVED")],
            affected_source=_relation(state, "CH002", 0)["source_paragraph_ids"],
            affected_target=_relation(state, "CH002", 0)["target_paragraph_ids"],
        ),
    )
    second = state["service"].validate_changeset(
        state["project_id"], second_created["changeset_id"]
    )
    assert first["status"] == "VALIDATED"
    assert second["status"] == "VALIDATED"


def test_apply_transaction_success(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    validated = _create_valid(state)
    _approve(state, validated["changeset_id"])
    applied = state["service"].apply_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="apply test",
    )
    assert applied["status"] == "APPLIED"
    assert applied["apply_record"]["overlay_version_after"] == 1
    assert applied["apply_record"]["post_scan"]["hard_error_count"] == 0
    assert (state["alignment"] / "overlay" / "manual.json").is_file()
    overlay = read_json(state["alignment"] / "overlay" / "manual.json")
    assert overlay["version"] == 1
    assert overlay["history"][-1]["changeset_id"] == validated["changeset_id"]


def test_apply_rollback_on_midway_failure(tmp_path: Path, monkeypatch) -> None:
    state = _prepare(tmp_path)
    validated = _create_valid(state)
    _approve(state, validated["changeset_id"])
    overlay_path = state["alignment"] / "overlay" / "manual.json"

    def fail(*args, **kwargs):
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr(state["service"], "_record_event", fail)
    with pytest.raises(RuntimeError):
        state["service"].apply_changeset(
            state["project_id"],
            validated["changeset_id"],
            authorized=True,
            reason="rollback test",
        )
    assert not overlay_path.exists()
    stored = state["service"].get_changeset(
        state["project_id"], validated["changeset_id"]
    )
    assert stored["status"] == "APPROVED"


def test_post_apply_integrity_scan(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    validated = _create_valid(state)
    _approve(state, validated["changeset_id"])
    applied = state["service"].apply_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="scan test",
    )
    assert applied["apply_record"]["post_scan"]["hard_error_count"] == 0
    assert applied["apply_record"]["post_scan"]["relation_count"] == 5
    assert "anomaly_lifecycle" in applied["apply_record"]
    assert applied["apply_record"]["post_integrity"]["input_stable"] is True


def test_undo_restores_complete_before_state(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    before = _alignment_hashes(state["alignment"])
    validated = _create_valid(state)
    _approve(state, validated["changeset_id"])
    state["service"].apply_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="apply before undo",
    )
    after_apply = _alignment_hashes(state["alignment"])
    assert after_apply != before
    undone = state["service"].undo_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="undo test",
    )
    assert undone["status"] == "UNDONE"
    assert undone["undo_record"]["restored_before_state"] is True
    assert _alignment_hashes(state["alignment"]) == before
    assert (
        build_project_snapshot(state["runtime"], state["project_id"])[
            "relation_semantic_hash"
        ]
        == state["snapshot"]["relation_semantic_hash"]
    )


def test_restart_recovers_apply_and_undo(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    validated = _create_valid(state)
    _approve(state, validated["changeset_id"])
    state["service"].apply_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="restart apply",
    )
    restarted = RecoveryChangesetService(
        state["runtime"],
        state["projects"],
        state["extraction"],
        state["editor"],
        allowed_project_ids={state["project_id"]},
    )
    recovered = restarted.get_changeset(state["project_id"], validated["changeset_id"])
    assert recovered["status"] == "APPLIED"
    assert recovered["apply_record"]["overlay_version_after"] == 1
    undone = restarted.undo_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="restart undo",
    )
    assert undone["status"] == "UNDONE"


def test_apply_is_idempotent(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    validated = _create_valid(state)
    _approve(state, validated["changeset_id"])
    first = state["service"].apply_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="first apply",
    )
    overlay_path = state["alignment"] / "overlay" / "manual.json"
    first_sha = hashlib.sha256(overlay_path.read_bytes()).hexdigest()
    second = state["service"].apply_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="second apply",
    )
    assert second["changed"] is False
    assert hashlib.sha256(overlay_path.read_bytes()).hexdigest() == first_sha
    assert first["status"] == second["status"] == "APPLIED"


def test_undo_is_idempotent(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    validated = _create_valid(state)
    _approve(state, validated["changeset_id"])
    state["service"].apply_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="apply",
    )
    first = state["service"].undo_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="undo",
    )
    second = state["service"].undo_changeset(
        state["project_id"],
        validated["changeset_id"],
        authorized=True,
        reason="undo again",
    )
    assert first["changed"] is True
    assert second["changed"] is False
    assert second["status"] == "UNDONE"


def test_illegal_status_transitions(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    created = state["service"].create_changeset(
        state["project_id"], _payload(state)
    )
    with pytest.raises(InvalidChangesetTransitionError):
        state["service"].approve_changeset(
            state["project_id"], created["changeset_id"], reason="too early"
        )
    with pytest.raises(InvalidChangesetTransitionError):
        state["service"].apply_changeset(
            state["project_id"],
            created["changeset_id"],
            authorized=True,
            reason="draft apply",
        )
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    with pytest.raises(InvalidChangesetTransitionError):
        state["service"].undo_changeset(
            state["project_id"],
            validated["changeset_id"],
            authorized=True,
            reason="not applied",
        )


def test_apply_requires_explicit_authorization(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    validated = _create_valid(state)
    _approve(state, validated["changeset_id"])
    with pytest.raises(ApplyNotAuthorizedError):
        state["service"].apply_changeset(
            state["project_id"],
            validated["changeset_id"],
            authorized=False,
            reason="not authorized",
        )
    assert (
        state["service"].get_changeset(
            state["project_id"], validated["changeset_id"]
        )["status"]
        == "APPROVED"
    )


def test_original_and_authorized_projects_are_protected(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    service = state["service"]
    with pytest.raises(ProtectedProjectError):
        service.list_changesets("PRJ_55771b9c800c")
    with pytest.raises(ProtectedProjectError):
        service.create_changeset("PRJ_7c2bfa6963a0", _payload(state))
    read_only_project = state["projects"].create_project("read only Phase E")
    service.read_only_project_ids.add(read_only_project["project_id"])
    read_only = service.list_changesets(read_only_project["project_id"])
    assert read_only["total"] == 0


def test_extraction_version_change_is_stale(tmp_path: Path, monkeypatch) -> None:
    state = _prepare(tmp_path)
    created = state["service"].create_changeset(
        state["project_id"], _payload(state)
    )
    changed = json.loads(json.dumps(state["snapshot"]))
    changed["source_extraction_version_id"] = "EXV_SOURCE_CHANGED"
    monkeypatch.setattr(
        changeset_module, "build_project_snapshot", lambda runtime, pid: changed
    )
    with pytest.raises(StaleChangesetError):
        state["service"].validate_changeset(
            state["project_id"], created["changeset_id"]
        )


def test_manual_calibration_preserved_after_apply(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    manual = _make_manual_relation(state)
    manual_ids = {item["alignment_id"] for item in state["snapshot"]["manual_relations"]}
    second = _relation(state, "CH002", 0)
    payload = _payload(
        state,
        suggestion_id="SUG_CH002",
        before=[_relation_dict(second)],
        after=[_relation_dict(second, status="UNRESOLVED")],
        affected_source=second["source_paragraph_ids"],
        affected_target=second["target_paragraph_ids"],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "VALIDATED"
    _approve(state, created["changeset_id"])
    state["service"].apply_changeset(
        state["project_id"],
        created["changeset_id"],
        authorized=True,
        reason="apply while manual relation exists",
    )
    snapshot = build_project_snapshot(state["runtime"], state["project_id"])
    current_manual = {
        item["alignment_id"]: item for item in snapshot["manual_relations"]
    }
    assert manual_ids <= set(current_manual)
    assert (
        current_manual[manual["alignment_id"]]["source_paragraph_ids"]
        == manual["source_paragraph_ids"]
    )


def test_conflicted_changeset_cannot_be_approved(tmp_path: Path) -> None:
    state = _prepare(tmp_path)
    relation = _relation(state)
    payload = _payload(
        state,
        after=[
            {
                "alignment_id": relation["alignment_id"],
                "source_paragraph_ids": relation["source_paragraph_ids"],
                "target_paragraph_ids": ["T_CH999_P9999"],
                "status": "HIGH",
            }
        ],
    )
    created = state["service"].create_changeset(state["project_id"], payload)
    validated = state["service"].validate_changeset(
        state["project_id"], created["changeset_id"]
    )
    assert validated["status"] == "CONFLICTED"
    with pytest.raises(InvalidChangesetTransitionError):
        _approve(state, created["changeset_id"])


def test_recovery_capability_is_backend_derived(tmp_path: Path, monkeypatch) -> None:
    state = _prepare(tmp_path)
    service = state["service"]
    capability = service.capability(state["project_id"])
    assert capability["write_enabled"] is True
    assert capability["apply_enabled"] is True
    assert capability["test_project"] is True
    read_only_project = state["projects"].create_project("capability read only")
    service.read_only_project_ids.add(read_only_project["project_id"])
    read_only = service.capability(read_only_project["project_id"])
    assert read_only["read_only"] is True
    assert read_only["write_enabled"] is False
    with pytest.raises(ProtectedProjectError):
        service.capability("PRJ_55771b9c800c")


def test_api_lifecycle_and_read_only_projects(tmp_path: Path, monkeypatch) -> None:
    state = _prepare(tmp_path)
    monkeypatch.setenv("TRANSLATION_AUDIT_PHASE_E_PROJECT_ID", state["project_id"])
    monkeypatch.setenv("TRANSLATION_AUDIT_PHASE_C_PROJECT_ID", "PRJ_7c2bfa6963a0")
    headers = {"X-Translation-Audit-Token": state["runtime"].api_token}
    app = create_app(runtime_config=state["runtime"])
    with TestClient(app) as client:
        capability_response = client.get(
            f"/api/projects/{state['project_id']}/recovery-capability",
            headers=headers,
        )
        assert capability_response.status_code == 200
        assert capability_response.json()["write_enabled"] is True
        payload = _payload(state)
        created = client.post(
            f"/api/projects/{state['project_id']}/recovery-changesets",
            json=payload,
            headers=headers,
        )
        assert created.status_code == 200, created.text
        changeset_id = created.json()["changeset_id"]
        validated = client.post(
            f"/api/projects/{state['project_id']}/recovery-changesets/{changeset_id}/validate",
            headers=headers,
        )
        assert validated.status_code == 200
        assert validated.json()["status"] == "VALIDATED"
        approved = client.post(
            f"/api/projects/{state['project_id']}/recovery-changesets/{changeset_id}/approve",
            json={"reason": "api approval"},
            headers=headers,
        )
        assert approved.status_code == 200
        denied = client.post(
            f"/api/projects/{state['project_id']}/recovery-changesets/{changeset_id}/apply",
            json={"reason": "api apply", "authorized": False},
            headers=headers,
        )
        assert denied.status_code == 403
        applied = client.post(
            f"/api/projects/{state['project_id']}/recovery-changesets/{changeset_id}/apply",
            json={"reason": "api apply", "authorized": True},
            headers=headers,
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["status"] == "APPLIED"
        exported = client.get(
            f"/api/projects/{state['project_id']}/recovery-changesets/{changeset_id}/export",
            headers=headers,
        )
        assert exported.status_code == 200
        listed = client.get(
            f"/api/projects/{state['project_id']}/recovery-changesets",
            headers=headers,
        )
        assert listed.json()["total"] == 1
        read_only_project = state["projects"].create_project("API read only")
        app.state.container.recovery_changesets.read_only_project_ids.add(
            read_only_project["project_id"]
        )
        read_only = client.get(
            f"/api/projects/{read_only_project['project_id']}/recovery-changesets",
            headers=headers,
        )
        assert read_only.status_code == 200
        assert read_only.json()["total"] == 0
        forbidden = client.get(
            "/api/projects/PRJ_55771b9c800c/recovery-changesets",
            headers=headers,
        )
        assert forbidden.status_code == 403
