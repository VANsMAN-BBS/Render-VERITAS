"""Stage 13 alignment API smoke tests (no real provider call)."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from tests.stage11_helpers import make_env

TOKEN = "test-token"
HEADERS = {"X-Translation-Audit-Token": TOKEN}


def test_alignment_routes_and_ai_plan(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            stats = client.get(
                f"/api/projects/{env.project_id}/alignment/stats", headers=HEADERS
            )
            assert stats.status_code == 200, stats.text

            ai_status = client.get(
                f"/api/projects/{env.project_id}/alignment/ai/status", headers=HEADERS
            )
            assert ai_status.status_code == 200, ai_status.text
            assert ai_status.json()["status"] == "NOT_PLANNED"

            created = client.post(
                "/api/providers",
                headers=HEADERS,
                json={
                    "name": "Stage 13 Fake",
                    "base_url": "http://fake.invalid/v1",
                    "model": "fake-model",
                    "api_key": "sk-stage13-test",
                },
            )
            assert created.status_code == 201, created.text
            provider_id = created.json()["provider_id"]

            plan = client.post(
                f"/api/projects/{env.project_id}/alignment/ai/plan",
                headers=HEADERS,
                json={"provider_id": provider_id, "confidence_threshold": 1.0},
            )
            assert plan.status_code == 200, plan.text
            assert plan.json()["task_count"] >= 1

            status = client.get(
                f"/api/projects/{env.project_id}/alignment/ai/status", headers=HEADERS
            )
            assert status.status_code == 200
            assert status.json()["task_count"] >= 1

            cancelled = client.post(
                f"/api/projects/{env.project_id}/alignment/ai/cancel", headers=HEADERS
            )
            assert cancelled.status_code == 200
            assert cancelled.json()["counts"].get("CANCELLED", 0) >= 1

            started = client.post(
                f"/api/projects/{env.project_id}/alignment/run",
                headers=HEADERS,
                json={},
            )
            assert started.status_code == 200, started.text
            deadline = time.time() + 30
            latest = None
            while time.time() < deadline:
                latest = client.get(
                    f"/api/projects/{env.project_id}/alignment/stats", headers=HEADERS
                ).json()
                if latest.get("job", {}).get("status") in {"DONE", "FAILED"}:
                    break
                time.sleep(0.1)
            assert latest is not None
            assert latest["job"]["status"] == "DONE", latest

            chapters = client.get(
                f"/api/projects/{env.project_id}/alignment/chapters", headers=HEADERS
            )
            assert chapters.status_code == 200, chapters.text
            assert chapters.json()["groups"]
    finally:
        env.close()
