"""Stage 39 audit reliability tests (synthetic offline providers only).

Covers bounded validation retries, categorized failures, invalidated split
parents, child aggregation, no formal result on truncation, resume attempt
preservation and slot/cancel convergence.  No real Provider is contacted.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from tests.stage11_helpers import make_env, make_run_service, valid_response
from translation_audit.audit.models import TaskStatus
from translation_audit.audit.run_service import RunService
from translation_audit.audit.worker import LocalWorker
from translation_audit.audit.response_validator import ResponseValidator
from translation_audit.config import AppConfig
from translation_audit.prompts.registry import PromptRegistry
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.providers.errors import (
    ProviderAuthError,
    ProviderConfigError,
    ProviderConnectionError,
)
from translation_audit.providers.models import (
    ProviderCreateConfig,
    ProviderTestResult,
    ProviderUsage,
)
from translation_audit.providers.openai_compatible import ProviderResult
from translation_audit.providers.registry import ProviderRegistry
from translation_audit.providers.service import ProviderService
from translation_audit.services.storage import ProjectDatabase


class SequenceProvider:
    """Return scripted content/exceptions; safe synthetic Provider stand-in."""

    streaming_supported = False

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[list[dict[str, str]]] = []

    def chat(self, messages, *, response_format=None):
        self.calls.append(messages)
        index = min(len(self.calls) - 1, len(self.script) - 1)
        item = self.script[index]
        if isinstance(item, Exception):
            raise item
        if isinstance(item, str):
            item = {"content": item}
        return ProviderResult(
            content=item.get("content", ""),
            model=item.get("model", "fake-model"),
            usage=ProviderUsage(
                input_tokens=item.get("input_tokens", 20),
                output_tokens=item.get("output_tokens", 10),
                total_tokens=item.get("total_tokens", 30),
                usage_available=True,
            ),
            raw_response={"id": f"fake-{len(self.calls)}", "choices": []},
            latency_ms=1.0,
            finish_reason=item.get("finish_reason", "stop"),
            truncated=bool(item.get("truncated", False)),
            http_status=200,
        )

    def test_connection(self) -> ProviderTestResult:
        return ProviderTestResult(ok=True, message="fake", model="fake-model")

    def close(self) -> None:
        return None


def _wait(runs: RunService, project_id: str, run_id: str, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = runs.get_run(project_id, run_id)
        if run["status"] in {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "CANCELLED"}:
            return run
        time.sleep(0.02)
    raise AssertionError(f"run did not finish: {runs.get_run(project_id, run_id)['status']}")


def _make_runs(
    env, fake: SequenceProvider, *, concurrency: int = 1
) -> tuple[RunService, LocalWorker, dict[str, Any]]:
    registry = ProviderRegistry()
    registry.register("OPENAI_COMPATIBLE", lambda config, api_key: fake)
    registry.register("OPENAI_CHAT", lambda config, api_key: fake)
    providers = ProviderService(
        env.projects.app_db,
        env.config.data_dir,
        credentials=MemoryCredentialStore(),
        registry=registry,
    )
    providers.create(
        ProviderCreateConfig(
            name="Synthetic Provider",
            base_url="http://fake.invalid/v1",
            model="fake-model",
            api_key="sk-synthetic-secret-not-real",
            max_output_tokens=16384,
        )
    )
    provider = providers.list()[0]
    runs = RunService(
        env.config,
        env.projects,
        providers,
        PromptRegistry(),
        env.alignment,
        ResponseValidator(AppConfig.load()),
        app_config=AppConfig.load(),
    )
    worker = LocalWorker(runs)
    runs.attach_worker(worker)
    worker.start()
    return runs, worker, provider


def test_validation_failure_retries_bounded_and_succeeds_with_attempt_metadata(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    valid = valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
    # Attempt 1: invalid initial response + invalid repair response.
    # Attempt 2: valid response on the first call of the retry.
    fake = SequenceProvider(["not json", "still not json", valid])
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        runs.start(env.project_id, run["run_id"])
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "COMPLETED"
        assert final["issue_count"] == 1
        assert final["failed_tasks"] == 0
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert task["status"] == TaskStatus.SUCCEEDED.value
        assert task["attempt"] == 2
        assert task["validated_path"]
        assert len(fake.calls) == 3
        attempts = task["request"]["attempts"]
        assert len(attempts) == 2
        first, second = attempts
        assert first["attempt_id"] and second["attempt_id"]
        assert first["attempt_id"] != second["attempt_id"]
        assert first["attempt_number"] == 1
        assert first["parent_task_id"] is None
        assert first["started_at"] and first["finished_at"]
        assert first["error_category"] == "OUTPUT_PARSE_ERROR"
        assert first["validation_result"] == "FAILED"
        assert first["provider_finish_reason"] == "stop"
        assert first["retry_decision"] == "RETRY_SCHEDULED"
        assert first["retry_reason"] == "OUTPUT_PARSE_ERROR"
        assert first["output_truncated"] is False
        assert first["final_status"] == TaskStatus.RETRYING.value
        assert first["provider_id"] == provider["provider_id"]
        assert first["model"] == "fake-model"
        assert first["usage"]["input_tokens"] == 40
        assert second["attempt_number"] == 2
        assert second["validation_result"] == "PASSED"
        assert second["retry_decision"] == "SUCCEEDED"
        assert second["final_status"] == TaskStatus.SUCCEEDED.value
        assert "sk-synthetic-secret-not-real" not in json.dumps(task["request"])
        events = runs.monitor(env.project_id, run["run_id"])["events"]
        assert sum(1 for event in events if event["event_type"] == "TASK_RETRYING") == 1
        assert sum(1 for event in events if event["event_type"] == "TASK_COMPLETED") == 1
    finally:
        worker.stop()
        env.close()


def test_validation_retry_exhaustion_stops_and_marks_failed(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    # Always schema-invalid JSON: 1 initial + 1 repair per task attempt, 3 attempts.
    fake = SequenceProvider([json.dumps({"issues": []})])
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        assert runs.list_tasks(env.project_id, run["run_id"])[0]["max_attempts"] == 3
        runs.start(env.project_id, run["run_id"])
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "FAILED"
        assert final["failed_tasks"] == 1
        assert final["validation_failures"] == 1
        assert final["issue_count"] == 0
        assert len(fake.calls) == 6
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert task["status"] == TaskStatus.FAILED.value
        assert task["attempt"] == 3
        assert task["validated_path"] is None
        attempt_records = task["request"]["attempts"]
        assert [item["attempt_number"] for item in attempt_records] == [1, 2, 3]
        assert [item["retry_decision"] for item in attempt_records] == [
            "RETRY_SCHEDULED",
            "RETRY_SCHEDULED",
            "RETRY_EXHAUSTED",
        ]
        assert all(
            item["error_category"] == "OUTPUT_SCHEMA_ERROR"
            and item["validation_result"] == "FAILED"
            for item in attempt_records
        )
        assert attempt_records[-1]["final_status"] == TaskStatus.FAILED.value
        run_dir = env.config.project_runs_dir(env.project_id) / run["run_id"]
        assert not (run_dir / "validated" / f"{task['task_id']}.json").exists()
        events = runs.monitor(env.project_id, run["run_id"])["events"]
        assert sum(1 for event in events if event["event_type"] == "TASK_RETRYING") == 2
        assert sum(1 for event in events if event["event_type"] == "TASK_VALIDATION_FAILED") == 1
        assert sum(1 for event in events if event["event_type"] == "TASK_COMPLETED") == 0
    finally:
        worker.stop()
        env.close()


EMPTY_VALID = json.dumps(
    {
        "issues": [],
        "chapter_summary": {
            "overall_assessment": "合成窗口未发现可确认问题。",
            "notes": [],
        },
        "notes": [],
    },
    ensure_ascii=False,
)


def test_retry_cap_is_configurable_via_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = make_env(tmp_path)
    monkeypatch.setenv("TRANSLATION_AUDIT_VALIDATION_MAX_ATTEMPTS", "2")
    fake = SequenceProvider([json.dumps({"issues": []})])
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert task["max_attempts"] == 2
        runs.start(env.project_id, run["run_id"])
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "FAILED"
        assert len(fake.calls) == 4
        finished = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert finished["attempt"] == 2
        assert len(finished["request"]["attempts"]) == 2
        assert finished["request"]["attempts"][-1]["retry_decision"] == "RETRY_EXHAUSTED"
    finally:
        worker.stop()
        env.close()


def test_authentication_error_is_not_retried_even_with_attempt_cap(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = SequenceProvider([ProviderAuthError("synthetic auth failure")])
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        runs.start(env.project_id, run["run_id"])
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "FAILED"
        assert len(fake.calls) == 1
        finished = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert finished["attempt"] == 1
        assert finished["failure_category"] == "AUTHENTICATION_ERROR"
        attempt = finished["request"]["attempts"][0]
        assert attempt["retry_decision"] == "FAILED_FINAL"
        assert attempt["error_category"] == "AUTHENTICATION_ERROR"
        assert attempt["validation_result"] == "NOT_RUN"
        events = runs.monitor(env.project_id, run["run_id"])["events"]
        assert not any(event["event_type"] == "TASK_RETRYING" for event in events)
    finally:
        worker.stop()
        env.close()


def test_configuration_error_is_not_retried(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = SequenceProvider([ProviderConfigError("synthetic config failure")])
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        runs.start(env.project_id, run["run_id"])
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "FAILED"
        assert len(fake.calls) == 1
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert task["failure_category"] == "CONFIGURATION_ERROR"
        assert task["request"]["attempts"][0]["retry_decision"] == "FAILED_FINAL"
    finally:
        worker.stop()
        env.close()


def test_transient_provider_error_still_retries_and_records_category(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    valid = valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
    fake = SequenceProvider(
        [ProviderConnectionError("synthetic transient"), valid]
    )
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        runs.start(env.project_id, run["run_id"])
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "COMPLETED"
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert task["attempt"] == 2
        first = task["request"]["attempts"][0]
        assert first["error_category"] == "PROVIDER_TRANSIENT_ERROR"
        assert first["retry_decision"] == "RETRY_SCHEDULED"
        assert first["retry_reason"] == "PROVIDER_TRANSIENT_ERROR"
        assert task["request"]["attempts"][1]["validation_result"] == "PASSED"
    finally:
        worker.stop()
        env.close()


def test_truncated_complete_looking_output_is_rejected_and_split_parent_invalidated(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    valid_parent = valid_response(
        env.source_paragraphs[1],
        env.target_paragraphs[1],
        issue_id="ISS_PARENT_SHOULD_NOT_PERSIST",
    )
    fake = SequenceProvider(
        [
            {
                "content": valid_parent,
                "truncated": True,
                "finish_reason": "length",
                "input_tokens": 100,
                "output_tokens": 50,
            },
            EMPTY_VALID,
            EMPTY_VALID,
        ]
    )
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        runs.start(env.project_id, run["run_id"])
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "COMPLETED"
        assert final["task_count"] == 2
        assert final["invalidated_tasks"] == 1
        assert final["failed_tasks"] == 0
        assert final["validation_failures"] == 0
        tasks = runs.list_tasks(env.project_id, run["run_id"])
        assert len(tasks) == 3
        parent = next(task for task in tasks if task["status"] == "INVALIDATED")
        children = [task for task in tasks if task["parent_task_id"] == parent["task_id"]]
        assert len(children) == 2
        assert all(child["status"] == "SUCCEEDED" for child in children)
        assert all(child["attempt"] == 1 for child in children)
        assert all(
            child["request"]["recovery"]["parent_task_id"] == parent["task_id"]
            for child in children
        )
        assert all(
            child["recovery"]["reason"] == "OUTPUT_TRUNCATED"
            for child in children
            if isinstance(child.get("recovery"), dict)
        )
        attempt = parent["request"]["attempts"][0]
        assert attempt["output_truncated"] is True
        assert attempt["error_category"] == "OUTPUT_TRUNCATED"
        assert attempt["validation_result"] == "NOT_RUN"
        assert attempt["retry_decision"] == "SPLIT_FOR_RECOVERY"
        assert attempt["retry_reason"] == "OUTPUT_TRUNCATED"
        assert attempt["final_status"] == "INVALIDATED"
        assert attempt["provider_finish_reason"] == "length"
        assert parent["request"]["recovery"]["state"] == "RECOVERED"
        assert parent["validated_path"] is None
        dataset = runs.get_report_dataset(env.project_id, run["run_id"])
        issue_ids = {issue["issue_id"] for issue in dataset["issues"]}
        assert "ISS_PARENT_SHOULD_NOT_PERSIST" not in issue_ids
        assert dataset["issues"] == []
        assert final["issue_count"] == 0
        parent_dir = (
            env.config.project_runs_dir(env.project_id)
            / run["run_id"]
            / "tasks"
            / parent["task_id"]
        )
        assert not (parent_dir / "validation_partial.json").exists()
    finally:
        worker.stop()
        env.close()


def test_split_children_partial_failure_aggregates_without_failed_parent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = SequenceProvider(
        [
            {
                "content": '{"issues": [',
                "truncated": True,
                "finish_reason": "length",
            },
            # Child 1 succeeds; child 2 hits a non-retryable auth failure.
            EMPTY_VALID,
            ProviderAuthError("synthetic child auth failure"),
        ]
    )
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        runs.start(env.project_id, run["run_id"])
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "COMPLETED_WITH_ERRORS"
        assert final["task_count"] == 2
        assert final["invalidated_tasks"] == 1
        assert final["succeeded_tasks"] == 1
        assert final["failed_tasks"] == 1
        tasks = runs.list_tasks(env.project_id, run["run_id"])
        parent = next(task for task in tasks if task["status"] == "INVALIDATED")
        assert parent["status"] != "FAILED"
        children = [task for task in tasks if task["parent_task_id"] == parent["task_id"]]
        assert sorted(child["status"] for child in children) == ["FAILED", "SUCCEEDED"]
        assert parent["request"]["recovery"]["state"] == "PARTIAL"
        assert parent["request"]["recovery"]["child_succeeded"] == 1
        assert parent["request"]["recovery"]["child_failed"] == 1
        assert final["issue_count"] == 0
        assert len(fake.calls) == 3
    finally:
        worker.stop()
        env.close()


def test_resume_after_interruption_preserves_consumed_attempts(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    valid = valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
    fake = SequenceProvider([valid])
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        run_id = run["run_id"]
        task = runs.list_tasks(env.project_id, run_id)[0]
        with ProjectDatabase(env.config.project_db_path(env.project_id)) as db:
            with db.connection:
                db.connection.execute(
                    "UPDATE audit_runs SET status='RUNNING' WHERE run_id=?", (run_id,)
                )
                db.connection.execute(
                    "UPDATE run_tasks SET status='RUNNING', attempt=2 WHERE task_id=?",
                    (task["task_id"],),
                )
        assert run_id in runs.recover_incomplete()
        interrupted = runs.get_run(env.project_id, run_id)
        assert interrupted["status"] == "INTERRUPTED"
        recovered_task = runs.list_tasks(env.project_id, run_id)[0]
        assert recovered_task["status"] == "PENDING"
        assert recovered_task["attempt"] == 2
        runs.resume(env.project_id, run_id)
        final = _wait(runs, env.project_id, run_id)
        assert final["status"] == "COMPLETED"
        finished = runs.list_tasks(env.project_id, run_id)[0]
        assert finished["attempt"] == 3
        assert len(fake.calls) == 1
        assert len(finished["request"]["attempts"]) == 1
    finally:
        worker.stop()
        env.close()


def test_user_resume_after_exhausted_validation_retries_gets_fresh_attempt_budget(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    valid = valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
    fake = SequenceProvider([json.dumps({"issues": []}), json.dumps({"issues": []}), valid])
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        # Force a small cap (1 attempt = initial + repair) for a fast deterministic test.
        with ProjectDatabase(env.config.project_db_path(env.project_id)) as db:
            with db.connection:
                db.connection.execute(
                    "UPDATE run_tasks SET max_attempts=1 WHERE run_id=?",
                    (run["run_id"],),
                )
        runs.start(env.project_id, run["run_id"])
        first = _wait(runs, env.project_id, run["run_id"])
        assert first["status"] == "FAILED"
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert task["attempt"] == 1
        assert task["request"]["attempts"][0]["retry_decision"] == "RETRY_EXHAUSTED"
        resumed = runs.resume(env.project_id, run["run_id"])
        assert resumed["status"] == "RUNNING"
        second = _wait(runs, env.project_id, run["run_id"])
        assert second["status"] == "COMPLETED"
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert task["status"] == "SUCCEEDED"
        assert task["attempt"] == 1
        assert len(task["request"]["attempts"]) == 2
        assert task["request"]["attempts"][0]["attempt_id"] != task["request"]["attempts"][1]["attempt_id"]
        assert second["issue_count"] == 1
    finally:
        worker.stop()
        env.close()


def test_cancel_after_late_validation_failure_does_not_retry(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    # Blocking invalid provider response, cancelled before validation retry loop.
    import threading

    class BlockingInvalidProvider(SequenceProvider):
        def __init__(self) -> None:
            super().__init__(["not json"])
            self.started = threading.Event()
            self.release = threading.Event()

        def chat(self, messages, *, response_format=None):
            self.started.set()
            if not self.release.wait(timeout=10):
                raise AssertionError("provider not released")
            return super().chat(messages, response_format=response_format)

    fake = BlockingInvalidProvider()
    runs, worker, provider = _make_runs(env, fake)
    try:
        run = runs.create_run(
            env.project_id, "CH001", provider["provider_id"], concurrency=1
        )
        runs.start(env.project_id, run["run_id"])
        assert fake.started.wait(timeout=10)
        runs.cancel(env.project_id, run["run_id"])
        fake.release.set()
        final = _wait(runs, env.project_id, run["run_id"])
        assert final["status"] == "CANCELLED"
        deadline = time.time() + 10
        task = runs.list_tasks(env.project_id, run["run_id"])[0]
        while time.time() < deadline and task["status"] in {"RUNNING", "CANCEL_REQUESTED"}:
            time.sleep(0.02)
            task = runs.list_tasks(env.project_id, run["run_id"])[0]
        assert task["status"] == "CANCELLED"
        assert task["attempt"] == 1
        # Only the initial call was allowed; no repair, retry or extra provider call.
        assert len(fake.calls) == 1
        assert task["request"]["attempts"][0]["retry_decision"] == "CANCELLED"
        assert task["request"]["attempts"][0]["cancelled"] is True
    finally:
        worker.stop()
        env.close()
