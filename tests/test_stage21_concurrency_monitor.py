"""Stage 21 concurrency, streaming and monitor tests."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import httpx
import pytest

from fastapi.testclient import TestClient

from tests.stage11_helpers import FakeProvider, make_env, make_run_service, valid_response
from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.providers.errors import (
    ProviderAuthError,
    ProviderConnectionError,
    ProviderEmptyContentError,
    ProviderResponseError,
)
from translation_audit.providers.models import ModelConfig, ProviderConfig, ProviderUsage
from translation_audit.providers.openai_compatible import (
    OpenAICompatibleProvider,
    OpenAIResponsesProvider,
    ProviderResult,
)
from translation_audit.services.storage import ProjectDatabase, utc_now


class ProbeProvider:
    def __init__(
        self,
        env,
        *,
        delay: float = 0.0,
        fail_on_call: int | None = None,
        failure: Exception | None = None,
        raw_extra: dict | None = None,
    ) -> None:
        self.env = env
        self.delay = delay
        self.fail_on_call = fail_on_call
        self.failure = failure or ProviderAuthError("synthetic non-retryable failure")
        self.raw_extra = raw_extra or {}
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.calls = 0

    def chat(self, messages, *, response_format=None):
        with self.lock:
            self.active += 1
            self.calls += 1
            call = self.calls
            self.peak = max(self.peak, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.fail_on_call == call:
                raise self.failure
            index = (call - 1) % len(self.env.source_paragraphs)
            content = valid_response(
                self.env.source_paragraphs[index],
                self.env.target_paragraphs[index],
                issue_id=f"ISS_CONC_{call}",
            )
            raw = {"fake": True, "call": call, "reasoning_content": "hidden-chain"}
            raw.update(self.raw_extra)
            return ProviderResult(
                content=content,
                model="fake-model",
                usage=ProviderUsage(
                    input_tokens=10,
                    output_tokens=5,
                    total_tokens=15,
                    usage_available=True,
                ),
                raw_response=raw,
                latency_ms=max(1.0, self.delay * 1000),
            )
        finally:
            with self.lock:
                self.active -= 1

    def test_connection(self):
        return None

    def close(self):
        pass


class BlockingProvider(ProbeProvider):
    def __init__(self, env) -> None:
        super().__init__(env)
        self.started = threading.Event()
        self.release = threading.Event()

    def chat(self, messages, *, response_format=None):
        self.started.set()
        self.release.wait(timeout=10)
        return super().chat(messages, response_format=response_format)


def _clone_tasks(config, project_id: str, run_id: str, count: int) -> None:
    with ProjectDatabase(config.project_db_path(project_id)) as db:
        row = db.connection.execute(
            "SELECT * FROM run_tasks WHERE run_id=? ORDER BY task_id LIMIT 1",
            (run_id,),
        ).fetchone()
        original = dict(row)
        with db.connection:
            for index in range(2, count + 1):
                clone = dict(original)
                clone["task_id"] = f"TASK_CLONE_{index:02d}"
                clone["window_id"] = f"W{index:03d}"
                clone["created_at"] = utc_now()
                clone["updated_at"] = utc_now()
                columns = ", ".join(clone.keys())
                placeholders = ", ".join("?" for _ in clone)
                db.connection.execute(
                    f"INSERT INTO run_tasks({columns}) VALUES ({placeholders})",
                    list(clone.values()),
                )
            db.connection.execute(
                "UPDATE audit_runs SET task_count=? WHERE run_id=?", (count, run_id)
            )


def _wait(runs, project_id: str, run_id: str, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = runs.get_run(project_id, run_id)
        if run["status"] not in {"CREATED", "RUNNING"}:
            return run
        time.sleep(0.03)
    raise AssertionError(f"run did not finish: {runs.get_run(project_id, run_id)}")


@pytest.mark.parametrize("concurrency", [1, 2, 3, 4])
def test_bounded_concurrency_peak_and_idempotent_results(tmp_path: Path, concurrency: int) -> None:
    env = make_env(tmp_path)
    fake = ProbeProvider(env, delay=0.12)
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id,
                "CH001",
                provider["provider_id"],
                concurrency=concurrency,
            )
            _clone_tasks(env.config, env.project_id, run["run_id"], 4)
            runs.start(env.project_id, run["run_id"])
            final = _wait(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED"
            assert final["task_count"] == 4
            assert final["succeeded_tasks"] == 4
            assert final["failed_tasks"] == 0
            assert final["issue_count"] == 4
            assert fake.calls == 4
            assert fake.peak <= concurrency
            if concurrency > 1:
                assert fake.peak == concurrency
            else:
                assert fake.peak == 1
            tasks = runs.list_tasks(env.project_id, run["run_id"])
            assert len(tasks) == 4
            assert len({task["task_id"] for task in tasks}) == 4
            assert all(task["status"] == "SUCCEEDED" for task in tasks)
            assert all(task["attempt"] == 1 for task in tasks)
            monitor = runs.monitor(env.project_id, run["run_id"])
            assert monitor["summary"]["configured_concurrency"] == concurrency
            assert monitor["summary"]["succeeded_tasks"] == 4
            assert monitor["summary"]["total_tasks"] == 4
        finally:
            worker.stop()
    finally:
        env.close()


def test_failed_task_does_not_stop_other_tasks(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = ProbeProvider(env, delay=0.05, fail_on_call=2)
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id, "CH001", provider["provider_id"], concurrency=2
            )
            _clone_tasks(env.config, env.project_id, run["run_id"], 3)
            runs.start(env.project_id, run["run_id"])
            final = _wait(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED_WITH_ERRORS"
            assert final["succeeded_tasks"] == 2
            assert final["failed_tasks"] == 1
            assert final["issue_count"] == 2
            tasks = runs.list_tasks(env.project_id, run["run_id"])
            assert sum(1 for task in tasks if task["status"] == "SUCCEEDED") == 2
            assert sum(1 for task in tasks if task["status"] == "FAILED") == 1
        finally:
            worker.stop()
    finally:
        env.close()


def test_transient_retry_stays_on_one_task_and_does_not_duplicate_issue(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = ProbeProvider(
        env,
        failure=ProviderConnectionError("synthetic transient failure"),
        fail_on_call=1,
    )
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id, "CH001", provider["provider_id"], concurrency=2
            )
            runs.start(env.project_id, run["run_id"])
            final = _wait(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED"
            assert final["issue_count"] == 1
            task = runs.list_tasks(env.project_id, run["run_id"])[0]
            assert task["attempt"] == 2
            assert fake.calls == 2
            monitor = runs.monitor(env.project_id, run["run_id"])
            event_types = [event["event_type"] for event in monitor["events"]]
            assert "TASK_RETRYING" in event_types
            assert event_types.count("TASK_COMPLETED") == 1
        finally:
            worker.stop()
    finally:
        env.close()


def test_cancel_late_response_discards_issues_and_keeps_cancelled(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = BlockingProvider(env)
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id, "CH001", provider["provider_id"], concurrency=2
            )
            runs.start(env.project_id, run["run_id"])
            assert fake.started.wait(timeout=10)
            runs.cancel(env.project_id, run["run_id"])
            fake.release.set()
            final = _wait(runs, env.project_id, run["run_id"])
            assert final["status"] == "CANCELLED"
            assert final["issue_count"] == 0
            deadline = time.time() + 10
            task = runs.list_tasks(env.project_id, run["run_id"])[0]
            while time.time() < deadline and task["status"] in {
                "RUNNING",
                "CANCEL_REQUESTED",
            }:
                time.sleep(0.03)
                task = runs.list_tasks(env.project_id, run["run_id"])[0]
            assert task["status"] == "CANCELLED"
            monitor = runs.monitor(env.project_id, run["run_id"])
            event_types = [event["event_type"] for event in monitor["events"]]
            assert "TASK_CANCELLED_LATE_RESPONSE" in event_types
        finally:
            worker.stop()
    finally:
        env.close()


def test_monitor_cursor_and_hidden_reasoning_are_sanitized(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = ProbeProvider(env)
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id, "CH001", provider["provider_id"], concurrency=2
            )
            runs.start(env.project_id, run["run_id"])
            _wait(runs, env.project_id, run["run_id"])
            first = runs.monitor(env.project_id, run["run_id"])
            assert first["events"]
            cursor = first["next_cursor"]
            second = runs.monitor(
                env.project_id, run["run_id"], after_sequence=cursor
            )
            assert second["events"] == []
            assert second["next_cursor"] == cursor
            task = runs.list_tasks(env.project_id, run["run_id"])[0]
            detail = runs.monitor_task(env.project_id, run["run_id"], task["task_id"])
            serialized = json.dumps(detail, ensure_ascii=False)
            assert "reasoning_content" not in serialized
            assert "hidden-chain" not in serialized
            assert detail["attempts"]
            assert detail["attempts"][0]["preview"]["content"]
        finally:
            worker.stop()
    finally:
        env.close()


def _stream_provider(handler):
    config = ProviderConfig(
        provider_id="PRV_STREAM",
        name="Stream",
        provider_type="OPENAI_COMPATIBLE",
        provider_kind="CUSTOM_OPENAI",
        protocol="OPENAI_CHAT",
        base_url="https://stream.example/v1",
        model="stream-model",
        model_config_data=ModelConfig(max_output_tokens=128, timeout_seconds=10),
    )
    return OpenAICompatibleProvider(
        config, "stream-key", transport=httpx.MockTransport(handler)
    )


def test_openai_chat_sse_streaming_deltas_and_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["stream"] is True
        chunks = [
            {"id": "s1", "model": "stream-model", "choices": [{"delta": {"content": "{\"issues\":"}}]},
            {
                "id": "s1",
                "model": "stream-model",
                "choices": [{"delta": {"content": "[]}", "reasoning_content": "hidden"}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
            },
        ]
        data = "".join(f"data: {json.dumps(item)}\n\n" for item in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, content=data.encode("utf-8"))

    provider = _stream_provider(handler)
    deltas: list[str] = []
    result = provider.stream_chat(
        [{"role": "user", "content": "x"}], response_format="json", on_delta=deltas.append
    )
    provider.close()
    assert deltas == ['{"issues":', "[]}"]
    assert result.content == '{"issues":[]}'
    assert result.usage.input_tokens == 7
    assert result.usage.output_tokens == 3
    assert "reasoning_content" not in json.dumps(result.raw_response)
    assert "hidden" not in json.dumps(result.raw_response)


def test_openai_responses_sse_streaming() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["stream"] is True
        events = [
            {"type": "response.output_text.delta", "delta": "{\"issues\":"},
            {"type": "response.output_text.delta", "delta": "[]}"},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp1",
                    "model": "resp-model",
                    "usage": {"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
                },
            },
        ]
        data = "".join(f"data: {json.dumps(item)}\n\n" for item in events) + "data: [DONE]\n\n"
        return httpx.Response(200, content=data.encode("utf-8"))

    provider = OpenAIResponsesProvider(
        ProviderConfig(
            provider_id="PRV_RESP",
            name="Responses",
            provider_type="OPENAI_COMPATIBLE",
            provider_kind="CUSTOM_OPENAI",
            protocol="OPENAI_RESPONSES",
            base_url="https://stream.example/v1",
            model="resp-model",
            model_config_data=ModelConfig(max_output_tokens=128, timeout_seconds=10),
        ),
        "stream-key",
        transport=httpx.MockTransport(handler),
    )
    deltas: list[str] = []
    result = provider.stream_chat(
        [{"role": "user", "content": "x"}], on_delta=deltas.append
    )
    provider.close()
    assert deltas == ['{"issues":', "[]}"]
    assert result.content == '{"issues":[]}'
    assert result.usage.total_tokens == 7


def test_streaming_invalid_sse_and_reasoning_only_fail_safely() -> None:
    provider = _stream_provider(lambda request: httpx.Response(200, content=b"data: not-json\n\n"))
    with pytest.raises(ProviderResponseError):
        provider.stream_chat([{"role": "user", "content": "x"}])
    provider.close()

    def reasoning_handler(request: httpx.Request) -> httpx.Response:
        chunk = {
            "id": "r1",
            "choices": [{"delta": {"reasoning_content": "only hidden reasoning"}}],
        }
        return httpx.Response(
            200, content=(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n").encode()
        )

    provider = _stream_provider(reasoning_handler)
    with pytest.raises(ProviderEmptyContentError):
        provider.stream_chat([{"role": "user", "content": "x"}])
    provider.close()


def test_monitor_api_and_concurrency_field(tmp_path: Path, monkeypatch) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(
        valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
    )
    headers = {"X-Translation-Audit-Token": "test-token"}
    try:
        app = create_app(
            runtime_config=env.config,
            credential_store=MemoryCredentialStore(),
        )
        with TestClient(app) as client:
            created_provider = client.post(
                "/api/providers",
                headers=headers,
                json={
                    "name": "Monitor Provider",
                    "base_url": "http://fake.invalid/v1",
                    "model": "fake-model",
                    "api_key": "sk-monitor-secret",
                    "temperature": 0.2,
                    "max_output_tokens": 1024,
                },
            )
            assert created_provider.status_code == 201, created_provider.text
            provider_id = created_provider.json()["provider_id"]
            container = client.app.state.container
            monkeypatch.setattr(
                container.providers, "build_provider", lambda provider_id: fake
            )
            created_run = client.post(
                f"/api/projects/{env.project_id}/runs",
                headers=headers,
                json={
                    "chapter_id": "CH001",
                    "provider_id": provider_id,
                    "concurrency": 2,
                },
            )
            assert created_run.status_code == 201, created_run.text
            run = created_run.json()
            assert run["config"]["concurrency"] == 2
            started = client.post(
                f"/api/projects/{env.project_id}/runs/{run['run_id']}/start",
                headers=headers,
                json={},
            )
            assert started.status_code == 200, started.text
            deadline = time.time() + 20
            current = started.json()
            while time.time() < deadline and current["status"] in {"CREATED", "RUNNING"}:
                time.sleep(0.05)
                current = client.get(
                    f"/api/projects/{env.project_id}/runs/{run['run_id']}",
                    headers=headers,
                ).json()
            assert current["status"] == "COMPLETED"
            monitor = client.get(
                f"/api/projects/{env.project_id}/runs/{run['run_id']}/monitor",
                headers=headers,
            )
            assert monitor.status_code == 200
            payload = monitor.json()
            assert payload["summary"]["total_tasks"] == 1
            assert payload["tasks"][0]["task_id"]
            assert payload["events"]
            task_id = payload["tasks"][0]["task_id"]
            detail = client.get(
                f"/api/projects/{env.project_id}/runs/{run['run_id']}/monitor/tasks/{task_id}",
                headers=headers,
            )
            assert detail.status_code == 200
            assert detail.json()["attempts"]
            assert detail.json()["attempts"][0]["preview"]["content"]
    finally:
        env.close()
