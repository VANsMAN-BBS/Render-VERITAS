"""Stage 14 one-click review batch tests."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from tests.stage11_helpers import FakeProvider, make_env, valid_response
from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore

TOKEN = "test-token"
HEADERS = {"X-Translation-Audit-Token": TOKEN}


def _provider(client: TestClient) -> str:
    created = client.post(
        "/api/providers",
        headers=HEADERS,
        json={
            "name": "Batch Fake",
            "base_url": "http://fake.invalid/v1",
            "model": "fake-model",
            "api_key": "sk-batch-test",
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["provider_id"]


def _wait_batch(client: TestClient, project_id: str, batch_id: str, targets: set[str], timeout: float = 20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(
            f"/api/projects/{project_id}/review-batches/{batch_id}", headers=HEADERS
        )
        assert response.status_code == 200, response.text
        data = response.json()
        if data["phase"] in targets:
            return data
        time.sleep(0.1)
    raise AssertionError(f"batch did not reach {targets}: {data}")


def test_review_batch_create_start_and_complete(tmp_path: Path, monkeypatch) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(
        valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
    )
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            container = client.app.state.container
            monkeypatch.setattr(
                container.providers, "build_provider", lambda provider_id: fake
            )
            provider_id = _provider(client)
            created = client.post(
                f"/api/projects/{env.project_id}/review-batches",
                headers=HEADERS,
                json={"provider_id": provider_id},
            )
            assert created.status_code == 200, created.text
            batch = created.json()
            assert batch["chapters_total"] == 1
            assert batch["phase"] == "CREATED"
            assert batch["concurrency"] == 4
            assert batch["runs"]

            started = client.post(
                f"/api/projects/{env.project_id}/review-batches/{batch['batch_id']}/start",
                headers=HEADERS,
            )
            assert started.status_code == 200, started.text
            result = _wait_batch(
                client,
                env.project_id,
                batch["batch_id"],
                {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED"},
            )
            assert result["phase"] == "COMPLETED"
            assert result["chapters_completed"] == 1
            assert result["task_succeeded"] >= 1
            assert result["runs"][0]["issue_count"] >= 0
    finally:
        env.close()


def test_review_batch_cancel_then_retry(tmp_path: Path, monkeypatch) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(
        valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
    )
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            container = client.app.state.container
            monkeypatch.setattr(
                container.providers, "build_provider", lambda provider_id: fake
            )
            provider_id = _provider(client)
            created = client.post(
                f"/api/projects/{env.project_id}/review-batches",
                headers=HEADERS,
                json={"provider_id": provider_id},
            ).json()
            batch_id = created["batch_id"]
            cancelled = client.post(
                f"/api/projects/{env.project_id}/review-batches/{batch_id}/cancel",
                headers=HEADERS,
            )
            assert cancelled.status_code == 200
            assert cancelled.json()["phase"] == "CANCELLED"
            retried = client.post(
                f"/api/projects/{env.project_id}/review-batches/{batch_id}/retry",
                headers=HEADERS,
            )
            assert retried.status_code == 200, retried.text
            result = _wait_batch(
                client,
                env.project_id,
                batch_id,
                {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "CANCELLED"},
            )
            assert result["phase"] in {"COMPLETED", "COMPLETED_WITH_ERRORS"}
    finally:
        env.close()


def test_review_batch_requires_alignment(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            provider_id = _provider(client)
            empty = client.post(
                "/api/projects",
                headers=HEADERS,
                json={"name": "No alignment", "source_language": "en", "target_language": "zh-CN"},
            )
            assert empty.status_code == 201
            project_id = empty.json()["project_id"]
            response = client.post(
                f"/api/projects/{project_id}/review-batches",
                headers=HEADERS,
                json={"provider_id": provider_id},
            )
            assert response.status_code in {400, 404}
    finally:
        env.close()
