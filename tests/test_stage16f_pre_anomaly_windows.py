"""Stage 16F-pre Phase C anomaly-window persistence and lifecycle tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_stage13_rule_alignment import build_project  # noqa: E402

from translation_audit.api.app import create_app  # noqa: E402
from translation_audit.services.anomaly_window_service import (  # noqa: E402
    AnomalyWindowService,
    InvalidStatusTransitionError,
    ProjectNotAuthorizedError,
    StaleWindowError,
)


def _paragraph(pid: str, side: str, chapter: str, ordinal: int) -> dict:
    return {
        "paragraph_id": pid,
        "side": side,
        "chapter_id": chapter,
        "ordinal": ordinal,
        "node_type": "BODY_PARAGRAPH",
        "char_len": 40,
        "text_excerpt": "text",
        "text_sha256": "0" * 64,
    }


def _relation(
    aid: str,
    source: list[str],
    target: list[str],
    *,
    chapter: str = "CH001",
    mapping: str = "CM_001",
    origin: str = "RULE",
    locked: bool = False,
    confidence: float = 0.9,
) -> dict:
    return {
        "alignment_id": aid,
        "chapter_id": chapter,
        "chapter_mapping_id": mapping,
        "source_paragraph_ids": source,
        "target_paragraph_ids": target,
        "status": "HIGH" if origin == "MANUAL" else "MEDIUM",
        "alignment_type": "ONE_TO_ONE",
        "confidence": confidence,
        "origin": origin,
        "locked": locked,
        "method": "TEST",
        "rationale": None,
        "extraction_set_id": "EXS_TEST",
        "source_extraction_version_id": "EXV_SOURCE_TEST",
        "target_extraction_version_id": "EXV_TARGET_TEST",
    }


def _anomaly(
    aid: str,
    classification: str,
    anomaly_type: str,
    *,
    chapter: str = "CH001",
    mapping: str = "CM_001",
    source: list[str] | None = None,
    target: list[str] | None = None,
    related: list[str] | None = None,
    severity: str = "LOW",
    confidence: float = 0.5,
    manual: bool = False,
) -> dict:
    return {
        "anomaly_id": aid,
        "project_id": "",
        "snapshot_id": "",
        "chapter_mapping_id": mapping,
        "chapter_id": chapter,
        "anomaly_type": anomaly_type,
        "classification": classification,
        "severity": severity,
        "confidence": confidence,
        "source_paragraph_ids": source or [],
        "target_paragraph_ids": target or [],
        "related_alignment_ids": related or [],
        "left_context_ids": [],
        "right_context_ids": [],
        "evidence": {"test": True, "classification": classification},
        "status": "OPEN",
        "manual_protected": manual,
    }


def _scan_data(
    project_id: str,
    snapshot_id: str,
    *,
    cross_chapter: bool = False,
) -> tuple[dict, dict]:
    chapters = [
        {
            "chapter_id": "CH001",
            "chapter_mapping_id": "CM_001",
            "source_chapter_ids": ["S_CH001"],
            "target_chapter_ids": ["T_CH001"],
            "overlay_applied": False,
        },
        {
            "chapter_id": "CH002",
            "chapter_mapping_id": "CM_002",
            "source_chapter_ids": ["S_CH002"],
            "target_chapter_ids": ["T_CH002"],
            "overlay_applied": False,
        },
    ]
    paragraphs = {}
    for index in range(1, 101):
        paragraphs[f"S_CH001_P{index:03d}"] = _paragraph(
            f"S_CH001_P{index:03d}", "source", "S_CH001", index
        )
        paragraphs[f"T_CH001_P{index:03d}"] = _paragraph(
            f"T_CH001_P{index:03d}", "target", "T_CH001", index
        )
    for index in range(1, 21):
        paragraphs[f"S_CH002_P{index:03d}"] = _paragraph(
            f"S_CH002_P{index:03d}", "source", "S_CH002", index
        )
        paragraphs[f"T_CH002_P{index:03d}"] = _paragraph(
            f"T_CH002_P{index:03d}", "target", "T_CH002", index
        )
    relations = []
    for index in range(1, 89):
        relations.append(
            _relation(
                f"AL_{index:03d}",
                [f"S_CH001_P{index:03d}"],
                [f"T_CH001_P{index:03d}"],
            )
        )
    relations.append(
        _relation(
            "AL_MANUAL",
            ["S_CH001_P089"],
            ["T_CH001_P089"],
            origin="MANUAL",
            locked=True,
        )
    )
    for index in range(90, 101):
        relations.append(
            _relation(
                f"AL_{index:03d}",
                [f"S_CH001_P{index:03d}"],
                [f"T_CH001_P{index:03d}"],
            )
        )
    manual_relations = [
        {
            "alignment_id": "AL_MANUAL",
            "chapter_id": "CH001",
            "chapter_mapping_id": "CM_001",
            "source_paragraph_ids": ["S_CH001_P089"],
            "target_paragraph_ids": ["T_CH001_P089"],
            "status": "HIGH",
            "alignment_type": "ONE_TO_ONE",
            "locked": True,
            "origin": "MANUAL",
        }
    ]
    anomalies = [
        _anomaly(
            "ANOM_STRUCT",
            "STRUCTURAL_SUSPICION",
            "CASCADE_SUSPICION",
            source=[f"S_CH001_P{i:03d}" for i in range(1, 6)],
            target=[f"T_CH001_P{i:03d}" for i in range(1, 6)],
            related=[f"AL_{i:03d}" for i in range(1, 6)],
            severity="MEDIUM",
            confidence=0.55,
        )
    ]
    for index in range(10, 89):
        anomalies.append(
            _anomaly(
                f"ANOM_LOW_{index:03d}",
                "LOW_CONFIDENCE",
                "LOW_CONFIDENCE_RELATION",
                source=[f"S_CH001_P{index:03d}"],
                target=[f"T_CH001_P{index:03d}"],
                related=[f"AL_{index:03d}"],
            )
        )
    anomalies.append(
        _anomaly(
            "ANOM_LOW_MANUAL",
            "LOW_CONFIDENCE",
            "LOW_CONFIDENCE_RELATION",
            source=["S_CH001_P089"],
            target=["T_CH001_P089"],
            related=["AL_MANUAL"],
            manual=True,
        )
    )
    for index in range(1, 20):
        anomalies.append(
            _anomaly(
                f"ANOM_EXP_{index:03d}",
                "EXPECTED_UNRESOLVED",
                "EXPECTED_UNRESOLVED",
                chapter="CH002",
                mapping="CM_002",
                source=[f"S_CH002_P{index:03d}"],
                target=[],
                severity="INFO",
                confidence=1.0,
            )
        )
    if cross_chapter:
        anomalies.append(
            _anomaly(
                "ANOM_STRUCT_CH002",
                "STRUCTURAL_SUSPICION",
                "ORDER_JUMP",
                chapter="CH002",
                mapping="CM_002",
                source=["S_CH002_P020"],
                target=["T_CH002_P020"],
                severity="MEDIUM",
                confidence=0.6,
            )
        )
    snapshot = {
        "schema_version": "1.0.0",
        "project_id": project_id,
        "snapshot_id": snapshot_id,
        "source_snapshot_id": "ALSNAP_SOURCE",
        "relation_semantic_hash": "semantic-test",
        "overlay_version": 5,
        "extraction_set_id": "EXS_TEST",
        "source_extraction_version_id": "EXV_SOURCE_TEST",
        "target_extraction_version_id": "EXV_TARGET_TEST",
        "chapter_count": len(chapters),
        "chapters": chapters,
        "paragraphs": paragraphs,
        "relations": relations,
        "manual_relations": manual_relations,
        "relation_count": len(relations),
        "paragraph_count": len(paragraphs),
        "input_digest": f"digest-{snapshot_id}",
    }
    for item in anomalies:
        item["project_id"] = project_id
        item["snapshot_id"] = snapshot_id
    result = {
        "schema_version": "1.0.0",
        "project_id": project_id,
        "snapshot_id": snapshot_id,
        "source_snapshot_id": "ALSNAP_SOURCE",
        "relation_semantic_hash": "semantic-test",
        "overlay_version": 5,
        "extraction_set_id": "EXS_TEST",
        "source_extraction_version_id": "EXV_SOURCE_TEST",
        "target_extraction_version_id": "EXV_TARGET_TEST",
        "scanner_version": "1.0.0",
        "rules": [{"rule_id": "TEST"}],
        "relation_count": len(relations),
        "anomaly_count": len(anomalies),
        "input_digest_before": f"digest-{snapshot_id}",
        "completed_at": "2026-12-08T00:00:00Z",
        "anomalies": anomalies,
    }
    return result, snapshot


def _write_scan(tmp_path: Path, result: dict, snapshot: dict) -> Path:
    directory = tmp_path / f"scan-{result['snapshot_id']}"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "scan_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (directory / "scan_input_snapshot.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return directory


def _service(tmp_path: Path, *, cross_chapter: bool = False):
    runtime, projects, extraction, project_id = build_project(tmp_path)
    result, snapshot = _scan_data(project_id, "ALSNAP_TEST", cross_chapter=cross_chapter)
    directory = _write_scan(tmp_path, result, snapshot)
    service = AnomalyWindowService(
        runtime,
        projects,
        allowed_project_ids={project_id},
        scan_dir=directory,
    )
    return runtime, projects, project_id, service, directory, result, snapshot


def test_import_100_anomalies_and_windows(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    assert imported["created"] is True
    assert imported["imported_anomaly_count"] == 100
    assert imported["window_count"] > 0
    windows = service.list_windows(project_id, limit=500, check_validity=False)
    assert 0 < windows["total"] < 100


def test_repeat_import_is_idempotent(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    first = service.import_scan(project_id, verify_input=False)
    second = service.import_scan(project_id, verify_input=False)
    assert first["scan_id"] == second["scan_id"]
    assert second["created"] is False
    assert service.list_scans(project_id)["total"] == 1
    assert second["window_count"] == first["window_count"]


def test_window_grouping_is_deterministic(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    first = [item["window_id"] for item in service.list_windows(project_id, limit=500, check_validity=False)["windows"]]
    service.rebuild_windows(project_id, imported["scan_id"])
    second = [item["window_id"] for item in service.list_windows(project_id, limit=500, check_validity=False)["windows"]]
    assert first == second


def test_low_confidence_windows_are_grouped_and_capped(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    service.import_scan(project_id, verify_input=False)
    windows = service.list_windows(project_id, limit=500, check_validity=False)["windows"]
    low_windows = [item for item in windows if item["classification"] == "LOW_CONFIDENCE"]
    assert 0 < len(low_windows) < 80
    assert all(len(item["member_anomaly_ids"]) <= 8 for item in low_windows)


def test_expected_unresolved_are_not_window_members(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    expected = service.list_anomalies(
        project_id, imported["scan_id"], classification="EXPECTED_UNRESOLVED", limit=500
    )
    assert expected["total"] == 19
    windows = service.list_windows(project_id, limit=500, check_validity=False)["windows"]
    member_ids = {
        anomaly_id for item in windows for anomaly_id in item["member_anomaly_ids"]
    }
    assert not member_ids & {item["anomaly_id"] for item in expected["anomalies"]}


def test_manual_relation_is_protected_in_window(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    service.import_scan(project_id, verify_input=False)
    windows = service.list_windows(project_id, limit=500, check_validity=False)["windows"]
    protected = [item for item in windows if item["protected_manual_relations"]]
    assert protected
    assert any("AL_MANUAL" in item["protected_manual_relations"] for item in protected)


def test_windows_do_not_cross_chapters(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path, cross_chapter=True)
    service.import_scan(project_id, verify_input=False)
    windows = service.list_windows(project_id, limit=500, check_validity=False)["windows"]
    chapters = {item["chapter_id"] for item in windows}
    assert {"CH001", "CH002"} <= chapters
    for item in windows:
        assert item["chapter_id"] in {"CH001", "CH002"}
        member_chapters = {
            anomaly["chapter_id"] for anomaly in item["anomalies"]
        }
        assert member_chapters == {item["chapter_id"]}


def _changed_metadata(scan: dict, field: str, value: object) -> dict:
    return {
        "available": True,
        "snapshot_id": scan["snapshot_id"],
        "semantic_snapshot_hash": scan["semantic_snapshot_hash"],
        "input_digest": scan["input_digest"],
        "overlay_version": scan["overlay_version"],
        "extraction_set_id": scan["extraction_set_id"],
        "source_extraction_version_id": scan["source_extraction_version_id"],
        "target_extraction_version_id": scan["target_extraction_version_id"],
        field: value,
    }


def test_snapshot_change_marks_window_stale(tmp_path: Path, monkeypatch) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    window = service.list_windows(project_id, limit=1, check_validity=False)["windows"][0]
    scan = service.get_scan(project_id, imported["scan_id"])
    monkeypatch.setattr(
        service,
        "_current_snapshot_metadata",
        lambda pid: _changed_metadata(scan, "snapshot_id", "ALSNAP_OTHER"),
    )
    result = service.revalidate_window(project_id, window["window_id"])
    assert result["valid"] is False
    assert result["status"] == "STALE"
    with pytest.raises(StaleWindowError):
        service.update_window_status(project_id, window["window_id"], "OPEN", "try reopen")


def test_extraction_version_change_marks_window_stale(tmp_path: Path, monkeypatch) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    window = service.list_windows(project_id, limit=1, check_validity=False)["windows"][0]
    scan = service.get_scan(project_id, imported["scan_id"])
    monkeypatch.setattr(
        service,
        "_current_snapshot_metadata",
        lambda pid: _changed_metadata(scan, "source_extraction_version_id", "EXV_OTHER"),
    )
    assert service.revalidate_window(project_id, window["window_id"])["valid"] is False


def test_overlay_version_change_marks_window_stale(tmp_path: Path, monkeypatch) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    window = service.list_windows(project_id, limit=1, check_validity=False)["windows"][0]
    scan = service.get_scan(project_id, imported["scan_id"])
    monkeypatch.setattr(
        service,
        "_current_snapshot_metadata",
        lambda pid: _changed_metadata(scan, "overlay_version", 6),
    )
    assert service.revalidate_window(project_id, window["window_id"])["valid"] is False


def test_legal_lifecycle_transitions(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    service.import_scan(project_id, verify_input=False)
    window = service.list_windows(project_id, limit=1, check_validity=False)["windows"][0]
    for status in ("OPEN", "CONFIRMED", "RESOLVED"):
        result = service.update_window_status(
            project_id,
            window["window_id"],
            status,
            f"move to {status}",
            check_validity=False,
        )
        assert result["lifecycle_status"] == status
    history = service.window_history(project_id, window["window_id"])
    assert len(history["events"]) == 3


def test_illegal_lifecycle_transition_is_rejected(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    service.import_scan(project_id, verify_input=False)
    window = service.list_windows(project_id, limit=1, check_validity=False)["windows"][0]
    with pytest.raises(InvalidStatusTransitionError):
        service.update_window_status(
            project_id,
            window["window_id"],
            "RESOLVED",
            "illegal",
            check_validity=False,
        )


def test_duplicate_status_update_is_idempotent(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    service.import_scan(project_id, verify_input=False)
    window = service.list_windows(project_id, limit=1, check_validity=False)["windows"][0]
    service.update_window_status(project_id, window["window_id"], "OPEN", "open", check_validity=False)
    before = service.window_history(project_id, window["window_id"])["count"]
    result = service.update_window_status(project_id, window["window_id"], "OPEN", "again", check_validity=False)
    assert result["changed"] is False
    assert service.window_history(project_id, window["window_id"])["count"] == before


def test_transaction_rollback_on_event_failure(tmp_path: Path, monkeypatch) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    service.import_scan(project_id, verify_input=False)
    window = service.list_windows(project_id, limit=1, check_validity=False)["windows"][0]

    def fail(*args, **kwargs):
        raise RuntimeError("event write failed")

    monkeypatch.setattr(service, "_record_lifecycle_event", fail)
    with pytest.raises(RuntimeError):
        service.update_window_status(
            project_id, window["window_id"], "OPEN", "rollback", check_validity=False
        )
    assert service.get_window(project_id, window["window_id"], check_validity=False)["lifecycle_status"] == "NEW"


def test_restart_persistence(tmp_path: Path) -> None:
    runtime, projects, project_id, service, directory, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    window = service.list_windows(project_id, limit=1, check_validity=False)["windows"][0]
    reopened = AnomalyWindowService(
        runtime, projects, allowed_project_ids={project_id}, scan_dir=directory
    )
    restored = reopened.get_window(project_id, window["window_id"], check_validity=False)
    assert restored["member_anomaly_ids"] == window["member_anomaly_ids"]
    assert reopened.get_scan(project_id, imported["scan_id"])["imported_anomaly_count"] == 100


def test_original_or_other_project_is_not_authorized(tmp_path: Path) -> None:
    _, projects, project_id, service, _, _, _ = _service(tmp_path)
    other = projects.create_project("Other project")
    with pytest.raises(ProjectNotAuthorizedError):
        service.list_scans(other["project_id"])


def test_different_snapshots_do_not_mix(tmp_path: Path) -> None:
    runtime, projects, project_id, service, directory, result, snapshot = _service(tmp_path)
    service.import_scan(project_id, verify_input=False)
    second_result, second_snapshot = _scan_data(project_id, "ALSNAP_SECOND")
    second_dir = _write_scan(tmp_path, second_result, second_snapshot)
    service2 = AnomalyWindowService(
        runtime, projects, allowed_project_ids={project_id}, scan_dir=second_dir
    )
    second = service2.import_scan(project_id, verify_input=False)
    windows_second = service2.list_windows(
        project_id, snapshot_id="ALSNAP_SECOND", limit=500, check_validity=False
    )
    windows_first = service2.list_windows(
        project_id, snapshot_id="ALSNAP_TEST", limit=500, check_validity=False
    )
    assert second["anomaly_count"] == 100
    assert windows_second["total"] > 0
    assert windows_first["total"] > 0
    assert all(
        item["snapshot_id"] == "ALSNAP_SECOND" for item in windows_second["windows"]
    )


def test_api_pagination_filters_and_status(tmp_path: Path, monkeypatch) -> None:
    runtime, projects, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    monkeypatch.setenv("TRANSLATION_AUDIT_PHASE_C_PROJECT_ID", project_id)
    headers = {"X-Translation-Audit-Token": runtime.api_token}
    app = create_app(runtime_config=runtime)
    with TestClient(app) as client:
        scans = client.get(f"/api/projects/{project_id}/integrity-scans", headers=headers)
        assert scans.status_code == 200
        assert scans.json()["total"] == 1
        anomalies = client.get(
            f"/api/projects/{project_id}/integrity-scans/{imported['scan_id']}/anomalies",
            params={"classification": "LOW_CONFIDENCE", "limit": 5, "offset": 0},
            headers=headers,
        )
        assert anomalies.status_code == 200
        assert anomalies.json()["total"] == 80
        assert len(anomalies.json()["anomalies"]) == 5
        windows = client.get(
            f"/api/projects/{project_id}/anomaly-windows",
            params={"chapter_id": "CH001", "limit": 3},
            headers=headers,
        )
        assert windows.status_code == 200
        assert windows.json()["total"] >= 3
        assert len(windows.json()["windows"]) == 3
        first = windows.json()["windows"][0]
        scan = service.get_scan(project_id, imported["scan_id"])
        container = app.state.container
        container.anomaly_windows._current_snapshot_metadata = lambda pid: {
            "available": True,
            "snapshot_id": scan["snapshot_id"],
            "semantic_snapshot_hash": scan["semantic_snapshot_hash"],
            "input_digest": scan["input_digest"],
            "overlay_version": scan["overlay_version"],
            "extraction_set_id": scan["extraction_set_id"],
            "source_extraction_version_id": scan["source_extraction_version_id"],
            "target_extraction_version_id": scan["target_extraction_version_id"],
        }
        updated = client.patch(
            f"/api/projects/{project_id}/anomaly-windows/{first['window_id']}/status",
            json={"status": "OPEN", "reason": "api test"},
            headers=headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["lifecycle_status"] == "OPEN"


def test_scan_changes_are_recorded(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    changes = service.scan_changes(project_id, imported["scan_id"], limit=500)
    assert changes["total"] == 100
    assert {item["change_type"] for item in changes["changes"]} == {"ADDED"}


def test_scan_changes_added_removed_changed(tmp_path: Path) -> None:
    import copy

    runtime, projects, project_id, service, directory, result, snapshot = _service(tmp_path)
    first = service.import_scan(project_id, verify_input=False)
    second_result = copy.deepcopy(result)
    second_result["scanner_version"] = "1.0.1"
    second_result["anomalies"] = [
        item for item in second_result["anomalies"] if item["anomaly_id"] != "ANOM_EXP_019"
    ]
    changed = next(
        item for item in second_result["anomalies"] if item["anomaly_id"] == "ANOM_LOW_010"
    )
    changed["evidence"] = {"changed": True}
    second_result["anomalies"].append(
        _anomaly(
            "ANOM_NEW",
            "STRUCTURAL_SUSPICION",
            "ORDER_JUMP",
            source=["S_CH001_P100"],
            target=["T_CH001_P100"],
            severity="MEDIUM",
            confidence=0.6,
        )
    )
    second_result["anomaly_count"] = len(second_result["anomalies"])
    second_dir = _write_scan(tmp_path, second_result, snapshot)
    second_service = AnomalyWindowService(
        runtime, projects, allowed_project_ids={project_id}, scan_dir=second_dir
    )
    second = second_service.import_scan(project_id, verify_input=False)
    changes = second_service.scan_changes(project_id, second["scan_id"], limit=500)
    change_types = {item["change_type"] for item in changes["changes"]}
    assert {"ADDED", "REMOVED", "CHANGED"} <= change_types
    assert first["scan_id"] != second["scan_id"]


def test_export_includes_windows_and_evidence(tmp_path: Path) -> None:
    _, _, project_id, service, _, _, _ = _service(tmp_path)
    imported = service.import_scan(project_id, verify_input=False)
    exported = service.export_scan(project_id, imported["scan_id"])
    assert exported["scan"]["scan_id"] == imported["scan_id"]
    assert len(exported["anomalies"]) == 100
    assert exported["windows"]
    assert exported["windows"][0]["context_window"]
    assert exported["windows"][0]["anomalies"][0]["evidence"]
