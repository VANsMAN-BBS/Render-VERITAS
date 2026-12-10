"""Stage 15 audit/provider/report regression tests."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from tests.stage11_helpers import FakeProvider, make_env, valid_response  # noqa: E402
from translation_audit.alignment.chapter_matcher import match_chapters
from translation_audit.api.app import create_app
from translation_audit.config import AppConfig
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.providers.errors import (
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderTimeoutError,
    provider_error_context,
)
from translation_audit.providers.models import ProviderUsage
from translation_audit.services.alignment_service import AlignmentService
from translation_audit.services.project_service import ProjectService
from translation_audit.services.review_batch_service import ReviewBatchService
from translation_audit.services.rule_alignment_service import RuleAlignmentService

TOKEN = "test-token"
HEADERS = {"X-Translation-Audit-Token": TOKEN}


class ErrorProvider:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def chat(self, messages, *, response_format=None):
        self.calls += 1
        raise self.error

    def close(self) -> None:
        return None


def _provider_id(client: TestClient) -> str:
    created = client.post(
        "/api/providers",
        headers=HEADERS,
        json={
            "name": "Stage 15 Fake",
            "base_url": "http://fake.invalid/v1",
            "model": "fake-model",
            "api_key": "sk-stage15-test",
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["provider_id"]


def test_provider_error_context_is_saved_and_sanitized(tmp_path: Path, monkeypatch) -> None:
    env = make_env(tmp_path)
    error = ProviderResponseError(
        "provider response has empty message content",
        details={
            "raw_response": {
                "id": "raw-1",
                "model": "fake-model",
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "reasoning_content": "x" * 256,
                        },
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 16384, "total_tokens": 16484},
            },
            "content_length": 0,
            "reasoning_length": 256,
        },
    )
    fake = ErrorProvider(error)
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
            provider_id = _provider_id(client)
            run = container.runs.create_run(env.project_id, "CH001", provider_id)
            task = container.runs.list_tasks(env.project_id, run["run_id"])[0]
            with pytest.raises(ProviderResponseError):
                container.runs.executor.execute(run, task)
            error_path = (
                container.config.project_runs_dir(env.project_id)
                / run["run_id"]
                / "responses"
                / f"{task['task_id']}.error.json"
            )
            assert error_path.is_file()
            payload = json.loads(error_path.read_text(encoding="utf-8"))
            assert payload["error_type"] == "ProviderResponseError"
            assert payload["sanitized_response"]["finish_reason"] == "length"
            assert payload["sanitized_response"]["reasoning_length"] == 256
            assert payload["sanitized_response"]["usage"]["completion_tokens"] == 16384
            assert "sk-stage15-test" not in error_path.read_text(encoding="utf-8")
    finally:
        env.close()


def test_report_dataset_uses_final_run_usage(tmp_path: Path, monkeypatch) -> None:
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
            provider_id = _provider_id(client)
            created = client.post(
                f"/api/projects/{env.project_id}/runs",
                headers=HEADERS,
                json={"chapter_id": "CH001", "provider_id": provider_id},
            )
            assert created.status_code == 201, created.text
            run_id = created.json()["run_id"]
            client.post(
                f"/api/projects/{env.project_id}/runs/{run_id}/start",
                headers=HEADERS,
                json={},
            )
            deadline = time.time() + 20
            run = None
            while time.time() < deadline:
                run = client.get(
                    f"/api/projects/{env.project_id}/runs/{run_id}", headers=HEADERS
                ).json()
                if run["status"] not in {"CREATED", "RUNNING"}:
                    break
                time.sleep(0.1)
            assert run is not None
            assert run["status"] == "COMPLETED", run
            assert run["input_tokens"] > 0
            assert run["output_tokens"] > 0
            dataset = client.get(
                f"/api/projects/{env.project_id}/runs/{run_id}/report-dataset",
                headers=HEADERS,
            ).json()
            assert dataset["metadata"]["input_tokens"] == run["input_tokens"]
            assert dataset["metadata"]["output_tokens"] == run["output_tokens"]
            assert dataset["metadata"]["human_verification_performed"] is False
    finally:
        env.close()


class _FakeRuns:
    def __init__(self) -> None:
        self.created: list[str] = []
        self.runs: dict[str, dict] = {}

    def create_run(self, project_id: str, chapter_id: str, provider_id: str, **kwargs):
        run_id = f"RUN_FAKE_{len(self.created) + 1:04d}"
        self.created.append(chapter_id)
        run = {
            "run_id": run_id,
            "chapter_id": chapter_id,
            "status": "CREATED",
            "task_count": 1,
            "succeeded_tasks": 0,
            "failed_tasks": 0,
            "validation_failures": 0,
            "issue_count": 0,
            "created_at": "2026-12-07T00:00:00Z",
            "updated_at": "2026-12-07T00:00:00Z",
            "started_at": None,
            "finished_at": None,
        }
        self.runs[run_id] = run
        return run

    def get_run(self, project_id: str, run_id: str) -> dict:
        return self.runs[run_id]


def test_multi_chapter_batch_scope(tmp_path: Path) -> None:
    from test_stage13_rule_alignment import build_project

    runtime, projects, extraction, project_id = build_project(tmp_path)
    RuleAlignmentService(runtime, projects, extraction, AppConfig.load()).run(project_id)
    runs = _FakeRuns()
    service = ReviewBatchService(
        runtime, projects, runs, AlignmentService(runtime, projects)
    )
    batch = service.create(project_id, "PRV_fake")
    assert batch["chapters_total"] == 2
    assert set(runs.created) == {"CH001", "CH002"}
    assert len(runs.created) == len(set(runs.created))
    assert batch["phase"] == "CREATED"
    # One partial and one failed run is a completed-with-errors terminal phase.
    run_ids = list(runs.runs)
    runs.runs[run_ids[0]]["status"] = "COMPLETED_WITH_ERRORS"
    runs.runs[run_ids[1]]["status"] = "FAILED"
    status = service.status(project_id, batch["batch_id"])
    assert status["phase"] == "COMPLETED_WITH_ERRORS"
    runs.runs[run_ids[1]]["status"] = "FAILED"
    runs.runs[run_ids[0]]["status"] = "FAILED"
    assert service.status(project_id, batch["batch_id"])["phase"] == "FAILED"


def test_usage_missing_is_unavailable_and_errors_map() -> None:
    missing = ProviderUsage.from_openai_usage({})
    assert missing.usage_available is False
    present = ProviderUsage.from_openai_usage(
        {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    )
    assert present.usage_available is True
    assert present.input_tokens == 10
    assert present.output_tokens == 5
    timeout = ProviderTimeoutError("provider request timed out")
    limited = ProviderRateLimitError("provider rate limited")
    assert timeout.code == "PROVIDER_TIMEOUT"
    assert limited.code == "PROVIDER_RATE_LIMITED"
    assert provider_error_context(timeout)["error_code"] == "PROVIDER_TIMEOUT"
