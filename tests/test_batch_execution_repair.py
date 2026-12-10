"""Offline regression tests for the Batch execution repair.

These tests never contact a real provider.  They cover rendered-request token
budgeting, provider output classification, schema-aware repair, failed-attempt
usage persistence, cancellation convergence and retry guards.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import httpx
import pytest

from tests.stage11_helpers import (
    FakeProvider,
    make_env,
    make_run_service,
    valid_response,
)
from translation_audit.audit.errors import (
    PlanRebuildRequiredError,
    ResponseValidationError,
    TaskBuildError,
)
from translation_audit.audit.task_builder import TaskBuilder
from translation_audit.providers.errors import (
    ProviderEmptyContentError,
    ProviderOutputTruncatedError,
)
from translation_audit.providers.models import ModelConfig, ProviderConfig, ProviderUsage
from translation_audit.providers.openai_compatible import (
    OpenAICompatibleProvider,
    ProviderResult,
)
from translation_audit.services.review_batch_service import ReviewBatchService


def _provider_config(max_output_tokens: int = 4096) -> ProviderConfig:
    return ProviderConfig(
        provider_id="PRV_TEST",
        name="Test Provider",
        base_url="https://provider.example/v1",
        model="test-model",
        model_config_data=ModelConfig(
            temperature=0.1,
            max_output_tokens=max_output_tokens,
            timeout_seconds=10,
        ),
    )


def _truncated_details(usage: dict | None = None) -> dict:
    return {
        "raw_response": {
            "id": "raw-truncated",
            "model": "fake-model",
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "reasoning_content": "x" * 200,
                    },
                }
            ],
            "usage": usage
            or {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        },
        "finish_reason": "length",
        "model": "fake-model",
        "usage": usage
        or {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        "content_length": 0,
        "reasoning_length": 200,
        "truncated": True,
        "failure_stage": "output_truncated",
    }


class SequenceProvider:
    def __init__(self, contents: list[str]) -> None:
        self.contents = contents
        self.calls: list[list[dict[str, str]]] = []

    def chat(self, messages, *, response_format=None):
        self.calls.append(messages)
        index = min(len(self.calls) - 1, len(self.contents) - 1)
        return ProviderResult(
            content=self.contents[index],
            model="fake-model",
            usage=ProviderUsage(
                input_tokens=100,
                output_tokens=50,
                total_tokens=150,
                usage_available=True,
            ),
            raw_response={"id": "raw-seq", "choices": [{"message": {"content": self.contents[index]}}]},
            latency_ms=1.0,
            finish_reason="stop",
            http_status=200,
        )

    def close(self) -> None:
        return None


class TruncatedProvider:
    def __init__(self, usage: dict | None = None) -> None:
        self.usage = usage or {
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
        }

    def chat(self, messages, *, response_format=None):
        return ProviderResult(
            content="",
            model="fake-model",
            usage=ProviderUsage.from_openai_usage(self.usage),
            raw_response=_truncated_details(self.usage)["raw_response"],
            latency_ms=1.0,
            finish_reason="length",
            reasoning_content="x" * 200,
            http_status=200,
            truncated=True,
        )

    def close(self) -> None:
        return None


class BlockingProvider:
    def __init__(self, content: str) -> None:
        self.content = content
        self.started = threading.Event()
        self.release = threading.Event()

    def chat(self, messages, *, response_format=None):
        self.started.set()
        if not self.release.wait(timeout=10):
            raise AssertionError("blocking provider was never released")
        return ProviderResult(
            content=self.content,
            model="fake-model",
            usage=ProviderUsage(
                input_tokens=120,
                output_tokens=60,
                total_tokens=180,
                usage_available=True,
            ),
            raw_response={"id": "raw-blocking", "choices": [{"message": {"content": self.content}}]},
            latency_ms=1.0,
            finish_reason="stop",
            http_status=200,
        )

    def close(self) -> None:
        return None


def test_rendered_estimator_is_larger_than_body_only_estimate() -> None:
    from translation_audit.audit.token_budget import (
        BUDGET_METADATA_ALLOWANCE_TOKENS,
        RenderedPromptEstimator,
        estimate_text_tokens,
    )

    body = "The quick brown fox " * 500
    estimator = RenderedPromptEstimator(base_system_text="System contract " * 2000)
    estimate = estimator.estimate(json.dumps({"body": body}))
    assert estimate.exact is False
    assert estimate.input_tokens > estimate_text_tokens(body)
    assert estimate.input_tokens > BUDGET_METADATA_ALLOWANCE_TOKENS
    assert estimate.to_dict()["uncertainty"] == "CONSERVATIVE_OVER_ESTIMATE"


def test_task_builder_splits_structurally_and_covers_every_paragraph(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        builder = TaskBuilder(env.config, env.projects, env.alignment)
        built = builder.build(
            env.project_id,
            "CH001",
            "RUN_BUDGET",
            prompt_id="translation_audit.chapter_audit",
            prompt_version="1.0.0",
            groups_per_window=1,
            max_task_tokens=100,
        )
        assert built["task_count"] >= 2
        assert built["planner"]["engine"] == "STRUCTURAL_GROUPS_V1"
        assert built["planner"]["admission"] == "DIAGNOSTIC_ONLY"
        assert built["budget"]["plan_status"] == "OK"
        source_owned = [
            pid
            for task in built["tasks"]
            for pid in task["review_scope"]["source_paragraph_ids"]
        ]
        target_owned = [
            pid
            for task in built["tasks"]
            for pid in task["review_scope"]["target_paragraph_ids"]
        ]
        assert sorted(source_owned) == sorted(
            p["paragraph_id"] for p in env.source_paragraphs
        )
        assert sorted(target_owned) == sorted(
            p["paragraph_id"] for p in env.target_paragraphs
        )
        assert len(source_owned) == len(set(source_owned))
        assert len(target_owned) == len(set(target_owned))
        for task in built["tasks"]:
            budget = task["token_budget"]
            assert budget["rendered_prompt_chars"] > 0
            assert budget["admission"] == "DIAGNOSTIC_ONLY"
            assert budget["split_reason"] in {
                "STRUCTURAL_GROUP_WINDOW",
                "SINGLE_WINDOW",
            }
            assert task["structural_window"]["group_count"] >= 1
    finally:
        env.close()


def test_task_builder_never_rejects_an_estimate_over_budget(tmp_path: Path) -> None:
    """A one-token estimate overflow must not block or shrink the plan."""

    env = make_env(tmp_path)
    try:
        builder = TaskBuilder(env.config, env.projects, env.alignment)
        built = builder.build(
            env.project_id,
            "CH001",
            "RUN_OVERSIZED",
            prompt_id="translation_audit.chapter_audit",
            prompt_version="1.0.0",
            max_task_tokens=500,
        )
        assert built["task_count"] >= 1
        assert built["budget"]["plan_status"] == "OK"
        assert all(
            task["token_budget"]["admission"] == "DIAGNOSTIC_ONLY"
            for task in built["tasks"]
        )
        source_owned = [
            pid
            for task in built["tasks"]
            for pid in task["review_scope"]["source_paragraph_ids"]
        ]
        assert sorted(source_owned) == sorted(
            p["paragraph_id"] for p in env.source_paragraphs
        )
    finally:
        env.close()


def test_openai_adapter_classifies_truncated_empty_and_reasoning_only() -> None:
    base_usage = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}

    def truncated_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "raw-1",
                "model": "test-model",
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": "", "reasoning_content": "r" * 20},
                    }
                ],
                "usage": base_usage,
            },
        )

    provider = OpenAICompatibleProvider(
        _provider_config(), "sk-test", transport=httpx.MockTransport(truncated_handler)
    )
    try:
        with pytest.raises(ProviderOutputTruncatedError) as excinfo:
            provider.chat([{"role": "user", "content": "x"}])
        details = excinfo.value.details
        assert details["usage"]["completion_tokens"] == 50
        assert details["finish_reason"] == "length"
        assert details["raw_response"]["id"] == "raw-1"
    finally:
        provider.close()

    def reasoning_only_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "raw-2",
                "model": "test-model",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "", "reasoning_content": "r" * 20},
                    }
                ],
                "usage": base_usage,
            },
        )

    provider = OpenAICompatibleProvider(
        _provider_config(), "sk-test", transport=httpx.MockTransport(reasoning_only_handler)
    )
    try:
        with pytest.raises(ProviderEmptyContentError):
            provider.chat([{"role": "user", "content": "x"}])
    finally:
        provider.close()

    def partial_content_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "raw-3",
                "model": "test-model",
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": '{"issues": ['},
                    }
                ],
                "usage": base_usage,
            },
        )

    provider = OpenAICompatibleProvider(
        _provider_config(), "sk-test", transport=httpx.MockTransport(partial_content_handler)
    )
    try:
        result = provider.chat([{"role": "user", "content": "x"}], response_format="json")
        assert result.truncated is True
        assert result.finish_reason == "length"
        assert result.content == '{"issues": ['
        assert result.http_status == 200
    finally:
        provider.close()


def test_executor_does_not_repair_truncated_output_and_archives_usage(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = TruncatedProvider()
    try:
        _, runs, _, provider = make_run_service(env, fake)
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        with pytest.raises(ProviderOutputTruncatedError):
            runs.executor.execute(run, task)
        run_dir = env.config.project_runs_dir(env.project_id) / run["run_id"]
        responses = run_dir / "responses"
        assert (responses / f"{task['task_id']}.attempt1.raw.json").is_file()
        assert (responses / f"{task['task_id']}.attempt1.error.json").is_file()
        assert not (responses / f"{task['task_id']}.repair1.json").exists()
        error_payload = json.loads(
            (responses / f"{task['task_id']}.attempt1.error.json").read_text(encoding="utf-8")
        )
        assert error_payload["failure_stage"] == "output_truncated"
        assert error_payload["retryable"] is False
        assert error_payload["usage"]["input_tokens"] == 100
    finally:
        env.close()


def test_executor_repair_includes_schema_and_required_fields(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    invalid = json.dumps({"issues": []})
    fake = SequenceProvider([invalid, valid_response(env.source_paragraphs[1], env.target_paragraphs[1])])
    try:
        _, runs, _, provider = make_run_service(env, fake)
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        result = runs.executor.execute(run, task)
        assert result.repair_count == 1
        assert len(fake.calls) == 2
        repair_system = fake.calls[1][0]["content"]
        repair_user = fake.calls[1][1]["content"]
        assert "Output JSON Schema" in repair_system
        assert "chapter_summary" in repair_system
        assert "notes" in repair_system
        assert "Task input context" in repair_user
        assert "Original response" in repair_user
    finally:
        env.close()


def test_executor_repair_missing_required_fields_is_a_schema_failure(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = SequenceProvider([json.dumps({"issues": []}), json.dumps({"issues": []})])
    try:
        _, runs, _, provider = make_run_service(env, fake)
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        with pytest.raises(ResponseValidationError) as excinfo:
            runs.executor.execute(run, task)
        details = excinfo.value.details
        assert details["failure_stage"] == "schema_validation"
        assert details["failure_code"] == "REPAIR_SCHEMA_FAILURE"
        assert details["first_failure"]
        assert details["last_failure"]
        run_dir = env.config.project_runs_dir(env.project_id) / run["run_id"]
        validation = json.loads(
            (
                run_dir / "responses" / f"{task['task_id']}.attempt1.validation_failed.json"
            ).read_text(encoding="utf-8")
        )
        assert validation["first_failure"]
        assert validation["last_failure"]
        assert validation["repair_count"] == 1
        assert (run_dir / "responses" / f"{task['task_id']}.repair1.json").is_file()
    finally:
        env.close()


def test_failed_attempt_usage_is_persisted_to_task_and_run(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = TruncatedProvider()
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
            runs.start(env.project_id, run["run_id"])
            final = _wait_for_status(runs, env.project_id, run["run_id"], {"FAILED"})
            assert final["failed_tasks"] == 1
            assert final["input_tokens"] == 100
            assert final["output_tokens"] == 50
            task = runs.list_tasks(env.project_id, run["run_id"])[0]
            assert task["status"] == "FAILED"
            assert task["input_tokens"] == 100
            assert task["output_tokens"] == 50
            assert task["failure_stage"] == "output_truncated"
            assert task["retryable"] is False
            request_payload = task.get("request") or {}
            assert request_payload.get("attempts")
            assert request_payload["attempts"][0]["usage"]["input_tokens"] == 100
        finally:
            worker.stop()
    finally:
        env.close()


def _wait_for_status(runs, project_id: str, run_id: str, targets: set[str], timeout: float = 20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = runs.get_run(project_id, run_id)
        if run["status"] in targets:
            return run
        time.sleep(0.02)
    raise AssertionError(f"run did not reach {targets}: {runs.get_run(project_id, run_id)}")


def test_cancel_during_inflight_request_converges_to_cancelled_and_keeps_usage(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    blocking = BlockingProvider(
        valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
    )
    try:
        _, runs, worker, provider = make_run_service(env, blocking)
        worker.start()
        try:
            run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
            runs.start(env.project_id, run["run_id"])
            assert blocking.started.wait(timeout=10)
            runs.cancel(env.project_id, run["run_id"])
            blocking.release.set()
            deadline = time.time() + 20
            task = None
            while time.time() < deadline:
                task = runs.list_tasks(env.project_id, run["run_id"])[0]
                final = runs.get_run(env.project_id, run["run_id"])
                if task["status"] == "CANCELLED" and final["input_tokens"] > 0:
                    break
                time.sleep(0.05)
            assert task is not None and task["status"] == "CANCELLED"
            assert task["input_tokens"] == 120
            assert task["output_tokens"] == 60
            assert final["status"] == "CANCELLED"
            assert final["failed_tasks"] == 0
            assert final["validation_failures"] == 0
            assert final["input_tokens"] == 120
            assert final["output_tokens"] == 60
            events = [
                event["event_type"]
                for event in runs._repo(env.project_id).list_events(run["run_id"])
            ]
            assert "RUN_CANCELLED" in events
            assert "TASK_CANCELLED_LATE_RESPONSE" in events
            with pytest.raises(PlanRebuildRequiredError):
                runs.resume(env.project_id, run["run_id"])
        finally:
            worker.stop()
    finally:
        env.close()


def test_resume_guard_rejects_legacy_plan_without_budget_metadata(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        run_id = run["run_id"]
        task = runs.list_tasks(env.project_id, run_id)[0]
        # Simulate a historical plan created before rendered-token budgeting.
        with runs._repo(env.project_id) as repo:
            with repo.db.connection:
                repo.db.connection.execute(
                    "UPDATE run_tasks SET input_json=? WHERE task_id=?",
                    (json.dumps({"task_id": task["task_id"]}), task["task_id"]),
                )
                repo.db.connection.execute(
                    "UPDATE audit_runs SET status='FAILED' WHERE run_id=?", (run_id,)
                )
        with pytest.raises(PlanRebuildRequiredError):
            runs.resume(env.project_id, run_id)
        worker.start()
        worker.stop()
    finally:
        env.close()


class _FakeRuns:
    def __init__(self) -> None:
        self.runs: dict[str, dict] = {}
        self.created: list[str] = []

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
            "created_at": "2026-12-08T00:00:00Z",
            "updated_at": "2026-12-08T00:00:00Z",
            "started_at": None,
            "finished_at": None,
            "manifest": {},
        }
        self.runs[run_id] = run
        return run

    def get_run(self, project_id: str, run_id: str) -> dict:
        return self.runs[run_id]

    def resume_block_reason(self, project_id: str, run_id: str):
        return None


def test_batch_status_does_not_count_user_cancel_as_provider_failure(tmp_path: Path) -> None:
    from translation_audit.services.alignment_service import AlignmentService

    env = make_env(tmp_path)
    try:
        fake_runs = _FakeRuns()
        service = ReviewBatchService(
            env.config, env.projects, fake_runs, AlignmentService(env.config, env.projects)
        )
        batch = service.create(env.project_id, "PRV_fake")
        run_ids = list(fake_runs.runs)
        assert len(run_ids) == 1
        fake_runs.runs[run_ids[0]]["status"] = "CANCELLED"
        status = service.status(env.project_id, batch["batch_id"])
        assert status["phase"] == "CANCELLED"
        assert status["chapters_cancelled"] == 1
        assert status["chapters_failed"] == 0
        assert status["task_failed"] == 0
    finally:
        env.close()


def test_diagnostic_archive_contains_attempts_and_redacts_secrets(tmp_path: Path) -> None:
    import zipfile

    from translation_audit.services.diagnostics_service import DiagnosticsService, _sanitize

    assert _sanitize({"authorization": "Bearer sk-secret-123456", "api_key": "x"}) == {
        "authorization": "<redacted>",
        "api_key": "<redacted>",
    }
    assert "sk-secret-123456" not in _sanitize("Authorization: Bearer sk-secret-123456")

    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
            runs.start(env.project_id, run["run_id"])
            _wait_for_status(runs, env.project_id, run["run_id"], {"COMPLETED"})
            target = tmp_path / "diagnostics.zip"
            DiagnosticsService(env.config, runs).build_run_archive(
                env.project_id, run["run_id"], target
            )
            with zipfile.ZipFile(target) as archive:
                names = set(archive.namelist())
                assert "summary.json" in names
                assert "run.json" in names
                assert "events.json" in names
                assert any(name.endswith("/input.json") for name in names)
                assert any(name.startswith("responses/") for name in names)
                blob = b"".join(archive.read(name) for name in names)
            assert b"sk-test-secret" not in blob
        finally:
            worker.stop()
    finally:
        env.close()


def test_diagnostics_endpoint_returns_a_zip(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from translation_audit.api.app import create_app
    from translation_audit.providers.credentials import MemoryCredentialStore

    headers = {"X-Translation-Audit-Token": "test-token"}
    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        app = create_app(
            runtime_config=env.config, credential_store=MemoryCredentialStore()
        )
        with TestClient(app) as client:
            container = client.app.state.container
            monkeypatch.setattr(
                container.providers, "build_provider", lambda provider_id: fake
            )
            created = client.post(
                "/api/providers",
                headers=headers,
                json={
                    "name": "Diagnostic Fake",
                    "base_url": "http://fake.invalid/v1",
                    "model": "fake-model",
                    "api_key": "sk-diagnostic-test",
                },
            )
            assert created.status_code == 201, created.text
            provider_id = created.json()["provider_id"]
            run_response = client.post(
                f"/api/projects/{env.project_id}/runs",
                headers=headers,
                json={"chapter_id": "CH001", "provider_id": provider_id},
            )
            assert run_response.status_code == 201, run_response.text
            run_id = run_response.json()["run_id"]
            client.post(
                f"/api/projects/{env.project_id}/runs/{run_id}/start",
                headers=headers,
                json={},
            )
            deadline = time.time() + 20
            while time.time() < deadline:
                current = client.get(
                    f"/api/projects/{env.project_id}/runs/{run_id}", headers=headers
                ).json()
                if current["status"] == "COMPLETED":
                    break
                time.sleep(0.05)
            response = client.get(
                f"/api/projects/{env.project_id}/runs/{run_id}/diagnostics.zip",
                headers=headers,
            )
            assert response.status_code == 200, response.text
            assert response.headers["content-type"] == "application/zip"
            assert len(response.content) > 0
    finally:
        env.close()


def test_no_new_project_migration_and_legacy_rows_are_preserved(tmp_path: Path) -> None:
    import sqlite3

    from translation_audit.services.migrations import PROJECT_MIGRATIONS, apply_migrations
    from translation_audit.services.storage import ProjectDatabase

    assert max(version for version, _sql in PROJECT_MIGRATIONS) == 3
    path = tmp_path / "legacy_project.db"
    connection = sqlite3.connect(str(path))
    apply_migrations(connection, PROJECT_MIGRATIONS, "legacy")
    connection.execute(
        "INSERT INTO audit_runs(run_id, project_id, chapter_id, source_chapter_id, "
        "target_chapter_id, status, provider_id, provider_name, provider_type, model, "
        "prompt_id, prompt_version, prompt_sha256, input_hash, task_count, "
        "cost_estimate_json, config_json, manifest_json, created_at, updated_at) "
        "VALUES ('RUN_LEGACY','PRJ_LEGACY','CH001','S_CH001','T_CH001','FAILED',"
        "'PRV','Provider','OPENAI_COMPATIBLE','model','prompt','1.0.0','sha','hash',1,"
        "'{}','{}','{}','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')"
    )
    connection.commit()
    connection.close()

    db = ProjectDatabase(path)
    try:
        row = db.connection.execute(
            "SELECT run_id, status FROM audit_runs WHERE run_id='RUN_LEGACY'"
        ).fetchone()
        assert tuple(row) == ("RUN_LEGACY", "FAILED")
        versions = [
            int(item[0])
            for item in db.connection.execute(
                "SELECT version FROM schema_migrations"
            ).fetchall()
        ]
        assert max(versions) == 3
        columns = {
            item[1]
            for item in db.connection.execute("PRAGMA table_info(run_tasks)").fetchall()
        }
        assert "input_tokens" in columns
        assert "attempt_usage_json" not in columns
    finally:
        db.close()


def test_batch_status_reconciles_stale_running_manifest(tmp_path: Path) -> None:
    from translation_audit.services.alignment_service import AlignmentService

    env = make_env(tmp_path)
    try:
        fake_runs = _FakeRuns()
        service = ReviewBatchService(
            env.config, env.projects, fake_runs, AlignmentService(env.config, env.projects)
        )
        batch = service.create(env.project_id, "PRV_fake")
        batch_path = (
            env.config.project_runs_dir(env.project_id)
            / "batches"
            / f"{batch['batch_id']}.json"
        )
        manifest = json.loads(batch_path.read_text(encoding="utf-8"))
        manifest["status"] = "RUNNING"
        batch_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        run_id = next(iter(fake_runs.runs))
        fake_runs.runs[run_id]["status"] = "COMPLETED"
        status = service.status(env.project_id, batch["batch_id"])
        assert status["phase"] == "COMPLETED"
        assert status["batch_status"] == "COMPLETED"
        reloaded = json.loads(
            (env.config.project_runs_dir(env.project_id) / "batches" / f"{batch['batch_id']}.json").read_text(
                encoding="utf-8"
            )
        )
        assert reloaded["status"] == "COMPLETED"
    finally:
        env.close()


def test_batch_status_partially_completed_and_failed_mix(tmp_path: Path) -> None:
    from translation_audit.services.alignment_service import AlignmentService
    from tests.test_stage13_rule_alignment import build_project

    runtime, projects, extraction, project_id = build_project(tmp_path)
    from translation_audit.config import AppConfig
    from translation_audit.services.rule_alignment_service import RuleAlignmentService

    RuleAlignmentService(runtime, projects, extraction, AppConfig.load()).run(project_id)
    fake_runs = _FakeRuns()
    service = ReviewBatchService(
        runtime, projects, fake_runs, AlignmentService(runtime, projects)
    )
    batch = service.create(project_id, "PRV_fake")
    run_ids = list(fake_runs.runs)
    assert len(run_ids) >= 2
    fake_runs.runs[run_ids[0]]["status"] = "COMPLETED"
    fake_runs.runs[run_ids[1]]["status"] = "CANCELLED"
    for run_id in run_ids[2:]:
        fake_runs.runs[run_id]["status"] = "CANCELLED"
    status = service.status(project_id, batch["batch_id"])
    assert status["phase"] == "PARTIALLY_COMPLETED"
    assert status["chapters_failed"] == 0
    assert status["chapters_cancelled"] >= 1

    fake_runs.runs[run_ids[0]]["status"] = "FAILED"
    fake_runs.runs[run_ids[1]]["status"] = "CANCELLED"
    status = service.status(project_id, batch["batch_id"])
    assert status["phase"] == "FAILED"
    assert status["chapters_failed"] == 1
    assert status["chapters_cancelled"] >= 1
