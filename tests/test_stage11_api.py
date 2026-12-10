"""Stage 11 API contract tests (providers, prompts and runs)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from tests.stage11_helpers import FakeProvider, make_env, valid_response

TOKEN = "test-token"
HEADERS = {"X-Translation-Audit-Token": TOKEN}


def _wait_run(client: TestClient, project_id: str, run_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(
            f"/api/projects/{project_id}/runs/{run_id}", headers=HEADERS
        )
        assert response.status_code == 200, response.text
        run = response.json()
        if run["status"] not in {"CREATED", "RUNNING"}:
            return run
        time.sleep(0.05)
    raise AssertionError("run did not finish through API")


def test_provider_prompt_and_run_api_end_to_end(tmp_path: Path, monkeypatch) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            container = client.app.state.container
            assert client.get("/api/providers", headers=HEADERS).json() == []

            created = client.post(
                "/api/providers",
                headers=HEADERS,
                json={
                    "name": "API Provider",
                    "base_url": "http://fake.invalid/v1",
                    "model": "fake-model",
                    "api_key": "sk-api-secret",
                    "temperature": 0.2,
                    "max_output_tokens": 1024,
                },
            )
            assert created.status_code == 201, created.text
            provider = created.json()
            provider_id = provider["provider_id"]
            assert provider["has_api_key"] is True
            assert "sk-api-secret" not in created.text
            assert "api_key" not in provider

            listed = client.get("/api/providers", headers=HEADERS)
            assert listed.status_code == 200
            assert "sk-api-secret" not in listed.text
            assert listed.json()[0]["has_api_key"] is True

            prompts = client.get("/api/prompts", headers=HEADERS)
            assert prompts.status_code == 200
            prompt_ids = {item["prompt_id"] for item in prompts.json()}
            assert "translation_audit.chapter_audit" in prompt_ids
            prompt = client.get(
                "/api/prompts/translation_audit.chapter_audit", headers=HEADERS
            )
            assert prompt.status_code == 200
            assert "template_text" in prompt.json()

            monkeypatch.setattr(
                container.providers, "build_provider", lambda provider_id: fake
            )
            tested = client.post(
                f"/api/providers/{provider_id}/test", headers=HEADERS
            )
            assert tested.status_code == 200, tested.text
            assert tested.json()["ok"] is True

            run_response = client.post(
                f"/api/projects/{env.project_id}/runs",
                headers=HEADERS,
                json={
                    "chapter_id": "CH001",
                    "provider_id": provider_id,
                    "prompt_id": "translation_audit.chapter_audit",
                    "prompt_version": "1.0.0",
                },
            )
            assert run_response.status_code == 201, run_response.text
            run = run_response.json()
            run_id = run["run_id"]
            assert run["status"] == "CREATED"
            assert run["task_count"] == 1
            assert "sk-api-secret" not in run_response.text

            started = client.post(
                f"/api/projects/{env.project_id}/runs/{run_id}/start",
                headers=HEADERS,
            )
            assert started.status_code == 200, started.text
            assert started.json()["status"] == "RUNNING"
            final = _wait_run(client, env.project_id, run_id)
            assert final["status"] == "COMPLETED"
            assert final["issue_count"] == 1

            runs = client.get(
                f"/api/projects/{env.project_id}/runs", headers=HEADERS
            )
            assert runs.status_code == 200
            assert runs.json()[0]["run_id"] == run_id
            tasks = client.get(
                f"/api/projects/{env.project_id}/runs/{run_id}/tasks", headers=HEADERS
            )
            assert tasks.status_code == 200, tasks.text
            assert tasks.json()["tasks"][0]["status"] == "SUCCEEDED"
            assert "sk-api-secret" not in tasks.text

            report = client.get(
                f"/api/projects/{env.project_id}/runs/{run_id}/report-dataset",
                headers=HEADERS,
            )
            assert report.status_code == 200, report.text
            assert len(report.json()["issues"]) == 1
            assert "sk-api-secret" not in report.text

            # Unauthenticated access must fail for the new routes too.
            assert client.get("/api/providers").status_code == 401
            assert (
                client.get(f"/api/projects/{env.project_id}/runs").status_code
                == 401
            )

            deleted = client.delete(f"/api/providers/{provider_id}", headers=HEADERS)
            assert deleted.status_code == 200
            assert deleted.json()["provider_id"] == provider_id
    finally:
        env.close()


def test_run_api_requires_existing_project_and_provider(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            missing = client.post(
                "/api/projects/PRJ_000000000000/runs",
                headers=HEADERS,
                json={"chapter_id": "CH001", "provider_id": "PRV_missing"},
            )
            assert missing.status_code == 404
            assert "sk-" not in missing.text
    finally:
        env.close()
