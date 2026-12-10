"""Stage 14 structured event log, export and diagnostic package tests."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from tests.stage11_helpers import make_env
from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.services.event_log import (
    configure_event_log,
    export_csv,
    export_jsonl,
    log_event,
    query_events,
    write_diagnostic_package,
)

TOKEN = "test-token"
HEADERS = {"X-Translation-Audit-Token": TOKEN}


def test_event_log_redacts_and_truncates(tmp_path: Path) -> None:
    configure_event_log(tmp_path)
    log_event(
        "INFO",
        "test.event",
        "hello",
        project_id="PRJ_X",
        task_id="TASK_1",
        details={"api_key": "sk-secret-value", "note": "x" * 2000},
    )
    text = (tmp_path / "logs" / "events.jsonl").read_text(encoding="utf-8")
    assert "sk-secret-value" not in text
    assert "[redacted]" in text
    assert "truncated" in text
    event = json.loads(text.strip())
    assert event["event_type"] == "test.event"
    assert event["project_id"] == "PRJ_X"
    assert event["task_id"] == "TASK_1"


def test_query_filters(tmp_path: Path) -> None:
    configure_event_log(tmp_path)
    log_event("INFO", "a", "info message", project_id="PRJ_A", stage="import")
    log_event("WARNING", "b", "warning message", project_id="PRJ_A", stage="alignment")
    log_event("ERROR", "c", "error message", project_id="PRJ_B", stage="provider")
    errors = query_events(level="ERROR")
    assert errors["total"] == 1
    assert errors["events"][0]["event_type"] == "c"
    project = query_events(project_id="PRJ_A")
    assert project["total"] == 2
    stage = query_events(stage="provider")
    assert stage["total"] == 1
    search = query_events(q="warning")
    assert search["total"] == 1


def test_export_jsonl_and_csv(tmp_path: Path) -> None:
    configure_event_log(tmp_path)
    log_event("INFO", "export.event", "export me", project_id="PRJ_X")
    jsonl = export_jsonl(project_id="PRJ_X")
    assert b"export.event" in jsonl
    csv_bytes = export_csv(project_id="PRJ_X")
    assert b"timestamp,level,event_type" in csv_bytes
    assert b"export me" in csv_bytes


def test_diagnostic_package(tmp_path: Path) -> None:
    configure_event_log(tmp_path)
    log_event("INFO", "diag.event", "diagnostic event", project_id="PRJ_X", run_id="RUN_1")
    run_dir = tmp_path / "runs" / "RUN_1"
    (run_dir / "validated").mkdir(parents=True)
    (run_dir / "tasks" / "TASK_1").mkdir(parents=True)
    (run_dir / "validated" / "TASK_1.json").write_text(
        json.dumps({"issues": [], "usage": {"input_tokens": 1}}), encoding="utf-8"
    )
    (run_dir / "tasks" / "TASK_1" / "validation_failed.json").write_text(
        json.dumps({"errors": ["bad"]}), encoding="utf-8"
    )
    destination = tmp_path / "diag.zip"
    write_diagnostic_package(
        destination,
        project_id="PRJ_X",
        run_id="RUN_1",
        app_version="0.2.0",
        task_summary={"run": {"run_id": "RUN_1"}},
        provider_summary={"model": "fake"},
        run_dir=run_dir,
    )
    with zipfile.ZipFile(destination) as archive:
        names = set(archive.namelist())
        assert "manifest.json" in names
        assert "events.jsonl" in names
        assert "task_summary.json" in names
        assert "provider_summary.json" in names
        assert "artifact_manifest.json" in names
        assert "validation_results/TASK_1.json" in names
        assert "error_details/validation_failed.json" in names
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["project_id"] == "PRJ_X"
        assert manifest["run_id"] == "RUN_1"
        events = archive.read("events.jsonl").decode("utf-8")
        assert "diag.event" in events


def test_unwritable_log_dir_does_not_raise(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "logs").write_text("not a directory", encoding="utf-8")
    assert configure_event_log(data) is None
    log_event("ERROR", "should.not.raise", "no-op")
    assert query_events()["total"] == 0


def test_logs_api_and_diagnostic(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            log_event(
                "INFO",
                "api.log.event",
                "api event",
                project_id=env.project_id,
                stage="service",
            )
            events = client.get(
                f"/api/logs/events?project_id={env.project_id}", headers=HEADERS
            )
            assert events.status_code == 200, events.text
            assert any(
                item["event_type"] == "api.log.event"
                for item in events.json()["events"]
            )
            jsonl = client.get(
                f"/api/logs/export/jsonl?project_id={env.project_id}", headers=HEADERS
            )
            assert jsonl.status_code == 200
            assert b"api.log.event" in jsonl.content
            csv_response = client.get(
                f"/api/logs/export/csv?project_id={env.project_id}", headers=HEADERS
            )
            assert csv_response.status_code == 200
            assert b"event_type" in csv_response.content
            diagnostic = client.get(
                f"/api/logs/diagnostic?project_id={env.project_id}", headers=HEADERS
            )
            assert diagnostic.status_code == 200, diagnostic.text
            with zipfile.ZipFile(io.BytesIO(diagnostic.content)) as archive:
                names = set(archive.namelist())
                assert "manifest.json" in names
                assert "events.jsonl" in names
                events_text = archive.read("events.jsonl").decode("utf-8")
                assert "api.log.event" in events_text
                assert "sk-" not in events_text
    finally:
        env.close()
