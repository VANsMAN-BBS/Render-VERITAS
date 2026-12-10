"""Stage 16C extraction versioning tests."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.stage11_helpers import make_env
from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.services.extraction_service import ExtractionService
from translation_audit.services.extraction_version_service import (
    ExtractionVersionError,
    ExtractionVersionService,
)
from translation_audit.services.project_service import ProjectService
from translation_audit.services.runtime import RuntimeConfig
from translation_audit.services.storage import ProjectDatabase


def make_version_env(tmp_path: Path):
    env = make_env(tmp_path)
    service = ExtractionVersionService(
        env.config, env.projects, ExtractionService(env.config, env.projects)
    )
    return env, service


def active_count(env, side: str) -> int:
    db = env.config.project_db_path(env.project_id)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return con.execute(
            "select count(*) from extraction_versions where project_id=? and side=? and status='ACTIVE'",
            (env.project_id, side),
        ).fetchone()[0]
    finally:
        con.close()


def test_legacy_adoption_is_idempotent(tmp_path: Path) -> None:
    env, service = make_version_env(tmp_path)
    try:
        first = service.ensure_legacy_version(env.project_id, "source")
        second = service.ensure_legacy_version(env.project_id, "source")
        assert first is not None and second is not None
        assert first["version_id"] == second["version_id"]
        assert first["status"] == "ACTIVE"
        assert active_count(env, "source") == 1
        assert service.active(env.project_id)["source"]["version_id"] == first["version_id"]
    finally:
        env.close()


def test_create_version_does_not_overwrite_active_and_rollback_works(tmp_path: Path) -> None:
    env, service = make_version_env(tmp_path)
    try:
        legacy = service.ensure_legacy_version(env.project_id, "source")
        legacy_dir = Path(legacy["artifact_dir"])
        legacy_bytes = (legacy_dir / "extraction.json").read_bytes()
        projection = env.config.project_extracted_dir(env.project_id) / "source.json"
        projection_before = projection.read_bytes()

        version = service.create_version(env.project_id, "source")
        assert version["status"] == "VALIDATED"
        assert version["version_number"] == legacy["version_number"] + 1
        assert version["version_id"] != legacy["version_id"]
        assert projection.read_bytes() == projection_before
        assert service.active(env.project_id)["source"]["version_id"] == legacy["version_id"]
        assert (Path(version["artifact_dir"]) / "extraction.json").is_file()
        assert legacy_bytes == (legacy_dir / "extraction.json").read_bytes()

        service.activate_version(env.project_id, "source", version["version_id"])
        active = service.active(env.project_id)["source"]
        assert active["version_id"] == version["version_id"]
        superseded = service.get_version(env.project_id, legacy["version_id"])
        assert superseded["status"] == "SUPERSEDED"
        assert (legacy_dir / "extraction.json").read_bytes() == legacy_bytes

        service.rollback(env.project_id, "source", legacy["version_id"])
        rolled = service.active(env.project_id)["source"]
        assert rolled["version_id"] == legacy["version_id"]
        assert service.get_version(env.project_id, version["version_id"])["status"] == "SUPERSEDED"
        assert projection.read_bytes() == legacy_bytes
        assert active_count(env, "source") == 1
    finally:
        env.close()


def test_failed_version_does_not_destroy_active(tmp_path: Path) -> None:
    env, service = make_version_env(tmp_path)
    try:
        legacy = service.ensure_legacy_version(env.project_id, "source")
        projection = env.config.project_extracted_dir(env.project_id) / "source.json"
        before = projection.read_bytes()
        version = service.create_version(env.project_id, "source")
        artifact = Path(version["artifact_dir"]) / "extraction.json"
        artifact.write_text("{not valid json", encoding="utf-8")
        failed = service.validate_version(env.project_id, version["version_id"])
        assert failed["status"] == "FAILED"
        with pytest.raises(ExtractionVersionError):
            service.activate_version(env.project_id, "source", version["version_id"])
        assert service.active(env.project_id)["source"]["version_id"] == legacy["version_id"]
        assert projection.read_bytes() == before
    finally:
        env.close()


def test_source_hash_mismatch_rejects_activation(tmp_path: Path) -> None:
    env, service = make_version_env(tmp_path)
    try:
        legacy = service.ensure_legacy_version(env.project_id, "source")
        version = service.create_version(env.project_id, "source")
        db_path = env.config.project_db_path(env.project_id)
        with ProjectDatabase(db_path) as db:
            record = db.get_file("source")
            original = record["sha256"]
            record["sha256"] = "0" * 64
            db.upsert_file("source", record)
        try:
            with pytest.raises(ExtractionVersionError):
                service.activate_version(env.project_id, "source", version["version_id"])
            assert service.active(env.project_id)["source"]["version_id"] == legacy["version_id"]
        finally:
            with ProjectDatabase(db_path) as db:
                record = db.get_file("source")
                record["sha256"] = original
                db.upsert_file("source", record)
    finally:
        env.close()


def test_restart_keeps_version_state(tmp_path: Path) -> None:
    env, service = make_version_env(tmp_path)
    try:
        service.ensure_legacy_version(env.project_id, "source")
        version = service.create_version(env.project_id, "source")
        service.activate_version(env.project_id, "source", version["version_id"])
        project_id = env.project_id
        config = env.config
    finally:
        env.close()

    projects = ProjectService(config)
    try:
        reopened = ExtractionVersionService(
            config, projects, ExtractionService(config, projects)
        )
        active = reopened.active(project_id)["source"]
        assert active["version_id"] == version["version_id"]
        assert active["status"] == "ACTIVE"
    finally:
        projects.close()


def test_atomic_bilingual_set_activation(tmp_path: Path) -> None:
    env, service = make_version_env(tmp_path)
    try:
        legacy_source = service.ensure_legacy_version(env.project_id, "source")
        legacy_target = service.ensure_legacy_version(env.project_id, "target")
        source_v2 = service.create_version(env.project_id, "source")
        target_v2 = service.create_version(env.project_id, "target")
        set_result = service.activate_set(
            env.project_id, source_v2["version_id"], target_v2["version_id"]
        )
        assert set_result["source"]["version_id"] == source_v2["version_id"]
        assert set_result["target"]["version_id"] == target_v2["version_id"]
        state = service.active(env.project_id)
        assert state["state"]["source"]["active_set_id"] == set_result["set_id"]
        assert state["state"]["target"]["active_set_id"] == set_result["set_id"]
        assert service.get_version(env.project_id, legacy_source["version_id"])["status"] == "SUPERSEDED"
        assert service.get_version(env.project_id, legacy_target["version_id"])["status"] == "SUPERSEDED"
        rollback = service.activate_set(
            env.project_id, legacy_source["version_id"], legacy_target["version_id"]
        )
        assert rollback["source"]["version_id"] == legacy_source["version_id"]
        assert rollback["target"]["version_id"] == legacy_target["version_id"]
        assert active_count(env, "source") == 1
        assert active_count(env, "target") == 1
    finally:
        env.close()


def test_version_api_flow(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    headers = {"X-Translation-Audit-Token": "test-token"}
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            active = client.get(
                f"/api/projects/{env.project_id}/extraction/active", headers=headers
            )
            assert active.status_code == 200, active.text
            assert active.json()["source"]["status"] == "ACTIVE"

            created = client.post(
                f"/api/projects/{env.project_id}/extraction/versions",
                headers=headers,
                json={"side": "source"},
            )
            assert created.status_code == 200, created.text
            version = created.json()
            assert version["status"] == "VALIDATED"

            activated = client.post(
                f"/api/projects/{env.project_id}/extraction/versions/{version['version_id']}/activate",
                headers=headers,
            )
            assert activated.status_code == 200, activated.text
            assert activated.json()["status"] == "ACTIVE"

            listed = client.get(
                f"/api/projects/{env.project_id}/extraction/versions?side=source",
                headers=headers,
            )
            assert listed.status_code == 200, listed.text
            assert any(
                item["version_id"] == version["version_id"]
                for item in listed.json()["versions"]
            )
    finally:
        env.close()
