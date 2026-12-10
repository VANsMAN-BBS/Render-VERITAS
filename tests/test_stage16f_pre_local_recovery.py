"""Stage 16F-pre Phase D local recovery search tests (fixture-only)."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_stage16f_pre_anomaly_windows import (  # noqa: E402
    _service as build_phase_c_service,
)

from translation_audit.api.app import create_app  # noqa: E402
from translation_audit.services.local_recovery_service import (  # noqa: E402
    FIXTURE_PROVIDER_ID,
    LEVEL_BUDGETS,
    LocalRecoveryService,
    ProviderNotAuthorizedError,
    RecoveryBudgetError,
    RecoveryProjectNotAuthorizedError,
    StaleRecoveryInputError,
)
from translation_audit.prompts.registry import PromptRegistry  # noqa: E402


def _build(tmp_path: Path, monkeypatch) -> dict:
    runtime, projects, project_id, windows, directory, result, snapshot = (
        build_phase_c_service(tmp_path)
    )
    imported = windows.import_scan(project_id, verify_input=False)
    service = LocalRecoveryService(
        runtime,
        projects,
        windows,
        allowed_project_ids={project_id},
        prompt_registry=PromptRegistry(),
    )
    monkeypatch.setattr(service, "_current_snapshot", lambda pid: snapshot)

    original_get_window = windows.get_window

    def get_window(pid: str, window_id: str, *, check_validity: bool = True) -> dict:
        payload = original_get_window(pid, window_id, check_validity=False)
        payload["validity"] = {"valid": True, "differences": []}
        return payload

    monkeypatch.setattr(windows, "get_window", get_window)
    windows_list = windows.list_windows(
        project_id, limit=500, check_validity=False
    )["windows"]
    return {
        "runtime": runtime,
        "projects": projects,
        "project_id": project_id,
        "windows_service": windows,
        "service": service,
        "snapshot": snapshot,
        "scan": imported,
        "windows": windows_list,
        "directory": directory,
    }


def _structural_window(state: dict) -> dict:
    return next(
        item
        for item in state["windows"]
        if item["classification"] == "STRUCTURAL_SUSPICION"
    )


def _low_window(
    state: dict, members: int | None = 2, protected: bool = False
) -> dict:
    for item in state["windows"]:
        if item["classification"] != "LOW_CONFIDENCE":
            continue
        if members is not None and len(item["member_anomaly_ids"]) != members:
            continue
        if protected and not item["protected_manual_relations"]:
            continue
        return item
    raise AssertionError("requested synthetic window is missing")


def _archive_hashes(project_dir: Path) -> dict[str, str]:
    result = {}
    for path in sorted(project_dir.rglob("*")):
        if path.is_file():
            result[str(path.relative_to(project_dir)).replace("\\", "/")] = (
                hashlib.sha256(path.read_bytes()).hexdigest()
            )
    return result


def test_l1_task_freezes_input_and_binds_snapshot(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    task = state["service"].create_task(
        state["project_id"], window["window_id"], "L1"
    )
    assert task["created"] is True
    assert task["snapshot_id"] == state["snapshot"]["snapshot_id"]
    assert task["scan_id"] == state["scan"]["scan_id"]
    assert task["window_id"] == window["window_id"]
    assert task["prompt_sha256"]
    assert task["input_hash"]
    assert task["is_test_fixture"] is True
    context = task["input_context"]
    assert context["focus"]["source_paragraphs"]
    assert context["focus"]["target_paragraphs"]
    assert context["window_id"] == window["window_id"]


def test_l1_does_not_cross_chapter_boundary(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    preview = state["service"].preview_context(
        state["project_id"], window["window_id"], "L1"
    )
    source_chapters = set(preview["context"]["source_chapter_ids"])
    target_chapters = set(preview["context"]["target_chapter_ids"])
    for card in preview["context"]["focus"]["source_paragraphs"]:
        assert card["chapter_id"] in source_chapters
    for card in preview["context"]["focus"]["target_paragraphs"]:
        assert card["chapter_id"] in target_chapters


def test_l1_l2_l3_expand_scope_and_respect_budgets(
    tmp_path: Path, monkeypatch
) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    project_id = state["project_id"]
    service.create_task(project_id, window["window_id"], "L1")
    service.run_task(
        project_id,
        service.list_tasks(project_id, search_level="L1")["tasks"][0]["task_id"],
        fixture_scenario="insufficient_evidence",
    )
    service.create_task(
        project_id,
        window["window_id"],
        "L2",
        escalation_reason="L1 could not explain the anomaly",
    )
    l2_task = service.list_tasks(project_id, search_level="L2")["tasks"][0]
    service.run_task(
        project_id, l2_task["task_id"], fixture_scenario="insufficient_evidence"
    )
    service.create_task(
        project_id,
        window["window_id"],
        "L3",
        escalation_reason="L2 still ambiguous; chapter-wide candidate search",
    )
    contexts = {
        level: service.preview_context(project_id, window["window_id"], level)["context"]
        for level in ("L1", "L2", "L3")
    }
    counts = {
        level: len(context["focus"]["source_paragraphs"])
        + len(context["focus"]["target_paragraphs"])
        for level, context in contexts.items()
    }
    assert counts["L1"] <= counts["L2"] <= counts["L3"]
    for level, context in contexts.items():
        budget = LEVEL_BUDGETS[level]
        assert len(context["focus"]["source_paragraphs"]) <= budget["max_paragraphs_per_side"]
        assert len(context["focus"]["target_paragraphs"]) <= budget["max_paragraphs_per_side"]
        assert context["budget_usage"]["input_tokens_estimate"] <= budget["max_input_tokens"]
    # L3 covers the mapping body but never a foreign chapter
    l3_source_chapters = {
        card["chapter_id"] for card in contexts["L3"]["focus"]["source_paragraphs"]
    }
    assert l3_source_chapters <= set(contexts["L3"]["source_chapter_ids"])


def test_bidirectional_candidates_and_limits(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    task = state["service"].create_task(
        state["project_id"], window["window_id"], "L1"
    )
    candidates = state["service"].list_candidates(
        state["project_id"], task["task_id"]
    )["candidates"]
    directions = {item["direction"] for item in candidates}
    assert directions == {"SOURCE_TO_TARGET", "TARGET_TO_SOURCE"}
    assert len(candidates) <= LEVEL_BUDGETS["L1"]["max_candidates"]
    assert all(item["score"] >= 0 for item in candidates)
    assert all(item["basis"]["expected_offset"] is not None for item in candidates)
    # deterministic rebuild
    again = state["service"].list_candidates(
        state["project_id"], task["task_id"]
    )["candidates"]
    assert candidates == again


def test_candidate_budget_can_be_exceeded_explicitly(
    tmp_path: Path, monkeypatch
) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    monkeypatch.setitem(
        LEVEL_BUDGETS,
        "L1",
        {**LEVEL_BUDGETS["L1"], "max_input_tokens": 10},
    )
    with pytest.raises(RecoveryBudgetError):
        state["service"].create_task(
            state["project_id"], window["window_id"], "L1"
        )


def test_l2_and_l3_require_completed_previous_level(
    tmp_path: Path, monkeypatch
) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    with pytest.raises(Exception) as excinfo:
        service.create_task(
            state["project_id"],
            window["window_id"],
            "L2",
            escalation_reason="premature",
        )
    assert "completed L1" in str(excinfo.value)
    with pytest.raises(Exception):
        service.create_task(
            state["project_id"], window["window_id"], "L3"
        )


def test_real_provider_is_rejected(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    with pytest.raises(ProviderNotAuthorizedError):
        state["service"].create_task(
            state["project_id"],
            window["window_id"],
            "L1",
            provider_id="OPENAI",
            is_test_fixture=False,
        )


def test_stale_snapshot_is_rejected_at_creation_and_run(
    tmp_path: Path, monkeypatch
) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    changed = dict(state["snapshot"])
    changed["snapshot_id"] = "ALSNAP_CHANGED"
    monkeypatch.setattr(service, "_current_snapshot", lambda pid: changed)
    with pytest.raises(StaleRecoveryInputError):
        service.run_task(
            state["project_id"], task["task_id"], fixture_scenario="keep_current"
        )
    stored = service.get_task(state["project_id"], task["task_id"])
    assert stored["task_status"] == "STALE"


def test_extraction_version_change_is_stale(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    changed = json.loads(json.dumps(state["snapshot"]))
    changed["source_extraction_version_id"] = "EXV_SOURCE_CHANGED"
    monkeypatch.setattr(service, "_current_snapshot", lambda pid: changed)
    with pytest.raises(StaleRecoveryInputError):
        service.run_task(
            state["project_id"], task["task_id"], fixture_scenario="keep_current"
        )


def test_overlay_version_change_is_stale(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    changed = json.loads(json.dumps(state["snapshot"]))
    changed["overlay_version"] = 6
    monkeypatch.setattr(service, "_current_snapshot", lambda pid: changed)
    with pytest.raises(StaleRecoveryInputError):
        service.run_task(
            state["project_id"], task["task_id"], fixture_scenario="keep_current"
        )


def test_schema_invalid_response_is_archived_but_not_accepted(
    tmp_path: Path, monkeypatch
) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    result = service.run_task(
        state["project_id"],
        task["task_id"],
        fixture_response={"not": "the schema"},
    )
    assert result["validation_status"] == "SCHEMA_INVALID"
    assert result["suggestion_count"] == 0
    attempts = service.list_attempts(state["project_id"], task["task_id"])
    assert attempts["count"] == 1
    assert attempts["attempts"][0]["validation_status"] == "SCHEMA_INVALID"
    assert attempts["attempts"][0]["raw_response"]["fixture"] is True


def test_unknown_paragraph_is_rejected(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    result = service.run_task(
        state["project_id"],
        task["task_id"],
        fixture_scenario="invalid_unknown_paragraph",
    )
    assert result["validation_status"] == "PROGRAM_INVALID"
    suggestions = service.list_suggestions(state["project_id"], task["task_id"])
    assert suggestions["suggestions"][0]["status"] == "INVALID"
    assert any(
        "UNKNOWN_PARAGRAPH" in error
        for error in suggestions["suggestions"][0]["validation_errors"]
    )


def test_cross_chapter_and_side_are_rejected(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    result = service.run_task(
        state["project_id"],
        task["task_id"],
        fixture_scenario="invalid_cross_chapter",
    )
    assert result["validation_status"] == "PROGRAM_INVALID"
    errors = service.list_suggestions(
        state["project_id"], task["task_id"]
    )["suggestions"][0]["validation_errors"]
    assert any(
        "CROSS_CHAPTER" in error or "WRONG_SIDE" in error for error in errors
    )


def test_empty_relation_is_rejected(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    result = service.run_task(
        state["project_id"],
        task["task_id"],
        fixture_scenario="invalid_empty_relation",
    )
    assert result["validation_status"] == "PROGRAM_INVALID"
    errors = service.list_suggestions(
        state["project_id"], task["task_id"]
    )["suggestions"][0]["validation_errors"]
    assert any("EMPTY_RELATION" in error for error in errors)


def test_duplicate_ownership_is_rejected(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    result = service.run_task(
        state["project_id"],
        task["task_id"],
        fixture_scenario="invalid_duplicate_owner",
    )
    assert result["validation_status"] == "PROGRAM_INVALID"
    errors = service.list_suggestions(
        state["project_id"], task["task_id"]
    )["suggestions"][0]["validation_errors"]
    assert any("DUPLICATE_PROPOSAL" in error for error in errors)


def test_manual_relation_is_protected(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _low_window(state, members=None, protected=True)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    result = service.run_task(
        state["project_id"],
        task["task_id"],
        fixture_scenario="invalid_manual_protection",
    )
    assert result["validation_status"] == "PROGRAM_INVALID"
    errors = service.list_suggestions(
        state["project_id"], task["task_id"]
    )["suggestions"][0]["validation_errors"]
    assert any("MANUAL_PROTECTED" in error for error in errors)


def test_insufficient_evidence_is_acceptable(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    result = service.run_task(
        state["project_id"],
        task["task_id"],
        fixture_scenario="insufficient_evidence",
    )
    assert result["validation_status"] == "VALID"
    suggestions = service.list_suggestions(
        state["project_id"], task["task_id"]
    )["suggestions"]
    assert suggestions[0]["hypothesis_type"] == "INSUFFICIENT_EVIDENCE"
    assert suggestions[0]["status"] == "ACCEPTABLE"
    assert suggestions[0]["semantic_confidence"] == 0.0
    assert any("TEST_FIXTURE" in item for item in suggestions[0]["suggestion"]["limitations"])


def test_multi_hypothesis_expression_and_keep_current(
    tmp_path: Path, monkeypatch
) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    service.run_task(
        state["project_id"], task["task_id"], fixture_scenario="keep_current"
    )
    service.run_task(
        state["project_id"], task["task_id"], fixture_scenario="multi_hypothesis"
    )
    latest = [
        item
        for item in service.list_suggestions(state["project_id"], task["task_id"])[
            "suggestions"
        ]
    ]
    hypotheses = {item["hypothesis_type"] for item in latest}
    assert {"KEEP_CURRENT", "INSUFFICIENT_EVIDENCE", "MARK_UNRESOLVED"} <= hypotheses
    assert any(item["status"] == "ACCEPTABLE" for item in latest)


def test_attempt_archive_is_append_only(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    first = service.run_task(
        state["project_id"], task["task_id"], fixture_scenario="keep_current"
    )
    first_bytes = Path(first["response_path"]).read_bytes()
    second = service.run_task(
        state["project_id"], task["task_id"], fixture_scenario="insufficient_evidence"
    )
    assert Path(first["response_path"]).read_bytes() == first_bytes
    attempts = service.list_attempts(state["project_id"], task["task_id"])
    assert attempts["count"] == 2
    assert attempts["attempts"][0]["attempt_number"] == 1
    assert attempts["attempts"][1]["attempt_number"] == 2
    assert attempts["attempts"][0]["attempt_path"] != attempts["attempts"][1]["attempt_path"]
    assert all(item["is_test_fixture"] for item in attempts["attempts"])
    assert all(not item["usage_available"] for item in attempts["attempts"])


def test_failed_attempt_can_be_retried(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    failed = service.run_task(
        state["project_id"],
        task["task_id"],
        fixture_scenario="simulated_provider_error",
    )
    assert failed["task_status"] == "FAILED"
    assert failed["validation_status"] == "ERROR"
    retried = service.run_task(
        state["project_id"], task["task_id"], fixture_scenario="keep_current"
    )
    assert retried["task_status"] == "COMPLETED"
    assert retried["attempt"] == 2
    assert service.list_attempts(state["project_id"], task["task_id"])["count"] == 2


def test_restart_recovers_tasks_and_attempts(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    service.run_task(
        state["project_id"], task["task_id"], fixture_scenario="keep_current"
    )
    restarted = LocalRecoveryService(
        state["runtime"],
        state["projects"],
        state["windows_service"],
        allowed_project_ids={state["project_id"]},
    )
    monkeypatch.setattr(restarted, "_current_snapshot", lambda pid: state["snapshot"])
    recovered = restarted.get_task(state["project_id"], task["task_id"])
    assert recovered["task_status"] == "COMPLETED"
    assert recovered["attempt_count"] == 1
    assert restarted.list_attempts(state["project_id"], task["task_id"])["count"] == 1


def test_other_project_is_not_authorized(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    other = state["projects"].create_project("Other")
    with pytest.raises(RecoveryProjectNotAuthorizedError):
        state["service"].list_tasks(other["project_id"])


def test_alignment_and_overlay_are_not_modified(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    project_dir = state["runtime"].project_dir(state["project_id"])
    before = _archive_hashes(project_dir / "alignment")
    task = state["service"].create_task(
        state["project_id"], window["window_id"], "L1"
    )
    state["service"].run_task(
        state["project_id"], task["task_id"], fixture_scenario="keep_current"
    )
    after = _archive_hashes(project_dir / "alignment")
    assert before == after
    assert not (project_dir / "alignment" / "local_recovery").exists()


def test_export_contains_context_candidates_attempts_and_suggestions(
    tmp_path: Path, monkeypatch
) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    service = state["service"]
    task = service.create_task(state["project_id"], window["window_id"], "L1")
    service.run_task(
        state["project_id"], task["task_id"], fixture_scenario="keep_current"
    )
    exported = service.export_task(state["project_id"], task["task_id"])
    assert exported["task"]["task_id"] == task["task_id"]
    assert exported["task"]["input_context"]["focus"]["source_paragraphs"]
    assert exported["candidates"]
    assert exported["attempts"][0]["raw_response"]["fixture"] is True
    assert exported["suggestions"]
    assert exported["task"]["is_test_fixture"] is True


def test_api_lifecycle_pagination_and_isolation(tmp_path: Path, monkeypatch) -> None:
    state = _build(tmp_path, monkeypatch)
    window = _structural_window(state)
    monkeypatch.setenv("TRANSLATION_AUDIT_PHASE_D_PROJECT_ID", state["project_id"])
    monkeypatch.setenv("TRANSLATION_AUDIT_PHASE_C_PROJECT_ID", state["project_id"])
    headers = {"X-Translation-Audit-Token": state["runtime"].api_token}
    app = create_app(runtime_config=state["runtime"])
    with TestClient(app) as client:
        container = app.state.container
        monkeypatch.setattr(container.local_recovery, "_current_snapshot", lambda pid: state["snapshot"])
        original_get_window = container.anomaly_windows.get_window

        def api_get_window(pid: str, window_id: str, *, check_validity: bool = True) -> dict:
            payload = original_get_window(pid, window_id, check_validity=False)
            payload["validity"] = {"valid": True, "differences": []}
            return payload

        monkeypatch.setattr(container.anomaly_windows, "get_window", api_get_window)
        created = client.post(
            f"/api/projects/{state['project_id']}/recovery-tasks",
            json={"window_id": window["window_id"], "search_level": "L1"},
            headers=headers,
        )
        assert created.status_code == 200, created.text
        task_id = created.json()["task_id"]
        listed = client.get(
            f"/api/projects/{state['project_id']}/recovery-tasks",
            params={"limit": 5, "offset": 0, "search_level": "L1"},
            headers=headers,
        )
        assert listed.status_code == 200
        assert listed.json()["total"] == 1
        ran = client.post(
            f"/api/projects/{state['project_id']}/recovery-tasks/{task_id}/run",
            json={"fixture_scenario": "insufficient_evidence"},
            headers=headers,
        )
        assert ran.status_code == 200, ran.text
        assert ran.json()["task_status"] == "COMPLETED"
        suggestions = client.get(
            f"/api/projects/{state['project_id']}/recovery-tasks/{task_id}/suggestions",
            headers=headers,
        )
        assert suggestions.status_code == 200
        assert suggestions.json()["count"] == 1
        exported = client.get(
            f"/api/projects/{state['project_id']}/recovery-tasks/{task_id}/export",
            headers=headers,
        )
        assert exported.status_code == 200
        forbidden = client.get(
            "/api/projects/PRJ_55771b9c800c/recovery-tasks", headers=headers
        )
        assert forbidden.status_code == 403
