"""Stage 37: shared alignment and audit concurrency configuration/execution tests."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parent))

from test_stage13_rule_alignment import _book, _chapter  # noqa: E402

from tests.stage11_helpers import (  # noqa: E402
    FakeProvider,
    make_env,
    make_run_service,
    valid_response,
)
from translation_audit import PRODUCT_VERSION, __version__  # noqa: E402
from translation_audit.api.app import create_app  # noqa: E402
from translation_audit.api.schemas import (  # noqa: E402
    AiAlignmentRetryRequest,
    AiAlignmentRunRequest,
    AlignmentRealignRunRequest,
    ReviewBatchCreateRequest,
    RunCreateRequest,
)
from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.prompts.registry import PromptRegistry  # noqa: E402
from translation_audit.providers.credentials import MemoryCredentialStore  # noqa: E402
from translation_audit.providers.errors import ProviderAuthError  # noqa: E402
from translation_audit.providers.models import ProviderUsage  # noqa: E402
from translation_audit.providers.openai_compatible import ProviderResult  # noqa: E402
from translation_audit.services.ai_alignment_service import AiAlignmentService  # noqa: E402
from translation_audit.services.concurrency import (  # noqa: E402
    DEFAULT_CONCURRENCY,
    MAX_CONCURRENCY,
    MIN_CONCURRENCY,
    stored_concurrency,
    validate_concurrency,
)
from translation_audit.services.extraction_service import ExtractionService  # noqa: E402
from translation_audit.services.project_service import ProjectService  # noqa: E402
from translation_audit.services.review_batch_service import ReviewBatchService  # noqa: E402
from translation_audit.services.rule_alignment_service import RuleAlignmentService  # noqa: E402
from translation_audit.services.runtime import RuntimeConfig  # noqa: E402
from translation_audit.utils.paths import atomic_write_json  # noqa: E402


# --------------------------------------------------------------------------- helpers
def _clone_audit_tasks(config: RuntimeConfig, project_id: str, run_id: str, count: int) -> None:
    db_path = config.project_db_path(project_id)
    from translation_audit.services.storage import ProjectDatabase, utc_now

    with ProjectDatabase(db_path) as db:
        row = db.connection.execute(
            "SELECT * FROM run_tasks WHERE run_id=? ORDER BY task_id LIMIT 1",
            (run_id,),
        ).fetchone()
        original = dict(row)
        with db.connection:
            for index in range(2, count + 1):
                clone = dict(original)
                clone["task_id"] = f"TASK_CLONE_{run_id[-6:]}_{index:02d}"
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


def _wait_audit_run(runs, project_id: str, run_id: str, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = runs.get_run(project_id, run_id)
        if run["status"] not in {"CREATED", "RUNNING"}:
            return run
        time.sleep(0.02)
    raise AssertionError(f"audit run did not finish: {runs.get_run(project_id, run_id)}")


def _wait_alignment_status(service, project_id: str, targets: set[str], timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = service.status(project_id)
        if state["status"] in targets:
            return state
        time.sleep(0.02)
    raise AssertionError(f"alignment did not reach {targets}: {service.status(project_id)}")


def _wait_alignment_task(service, project_id: str, task_id: str, targets: set[str], timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = service._load_task(project_id, task_id)
        if task["status"] in targets:
            return task
        time.sleep(0.02)
    raise AssertionError(f"alignment task did not reach {targets}: {service._load_task(project_id, task_id)}")


class AuditBarrierProvider:
    def __init__(self, env, expected_concurrency: int) -> None:
        self.env = env
        self.barrier = threading.Barrier(expected_concurrency, timeout=15)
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
            self.barrier.wait()
            index = (call - 1) % len(self.env.source_paragraphs)
            content = valid_response(
                self.env.source_paragraphs[index],
                self.env.target_paragraphs[index],
                issue_id=f"ISS_BARRIER_{call}",
            )
            return ProviderResult(
                content=content,
                model="fake-model",
                usage=ProviderUsage(
                    input_tokens=10,
                    output_tokens=5,
                    total_tokens=15,
                    usage_available=True,
                ),
                raw_response={"fake": True, "call": call},
                latency_ms=1.0,
            )
        finally:
            with self.lock:
                self.active -= 1

    def test_connection(self):
        return None

    def close(self):
        pass


class AuditSlotReleaseProvider(AuditBarrierProvider):
    def __init__(self, env) -> None:
        super().__init__(env, 1)
        self.barrier = None
        self.second_started = threading.Event()
        self.third_started = threading.Event()
        self.release_second = threading.Event()

    def chat(self, messages, *, response_format=None):
        with self.lock:
            self.active += 1
            self.calls += 1
            call = self.calls
            self.peak = max(self.peak, self.active)
        try:
            if call == 1:
                raise ProviderAuthError("synthetic non-retryable failure")
            if call == 2:
                self.second_started.set()
                assert self.release_second.wait(timeout=10)
            if call == 3:
                self.third_started.set()
            index = (call - 1) % len(self.env.source_paragraphs)
            content = valid_response(
                self.env.source_paragraphs[index],
                self.env.target_paragraphs[index],
                issue_id=f"ISS_SLOT_{call}",
            )
            return ProviderResult(
                content=content,
                model="fake-model",
                usage=ProviderUsage(input_tokens=10, output_tokens=5, total_tokens=15, usage_available=True),
                raw_response={"fake": True, "call": call},
                latency_ms=1.0,
            )
        finally:
            with self.lock:
                self.active -= 1


class AuditBlockingProvider(AuditBarrierProvider):
    def __init__(self, env) -> None:
        super().__init__(env, 1)
        self.barrier = None
        self.two_started = threading.Event()
        self.release = threading.Event()
        self.blocking = True

    def chat(self, messages, *, response_format=None):
        with self.lock:
            self.active += 1
            self.calls += 1
            call = self.calls
            self.peak = max(self.peak, self.active)
            if self.active >= 2:
                self.two_started.set()
        try:
            if self.blocking:
                self.release.wait(timeout=10)
            index = (call - 1) % len(self.env.source_paragraphs)
            content = valid_response(
                self.env.source_paragraphs[index],
                self.env.target_paragraphs[index],
                issue_id=f"ISS_BLOCK_{call}",
            )
            return ProviderResult(
                content=content,
                model="fake-model",
                usage=ProviderUsage(input_tokens=10, output_tokens=5, total_tokens=15, usage_available=True),
                raw_response={"fake": True, "call": call},
                latency_ms=1.0,
            )
        finally:
            with self.lock:
                self.active -= 1


class ProviderServiceStub:
    def __init__(self, provider) -> None:
        self.provider = provider
        self.record = {"provider_id": "PRV_fake", "name": "Fake", "model": "fake-model"}

    def get(self, provider_id: str):
        return self.record

    def build_provider(self, provider_id: str):
        return self.provider


class AlignmentProvider:
    streaming_supported = False

    def __init__(self, *, expected_concurrency: int = 1, mode: str = "barrier") -> None:
        self.barrier = threading.Barrier(expected_concurrency, timeout=15) if expected_concurrency > 1 else None
        self.mode = mode
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.calls = 0
        self.second_started = threading.Event()
        self.third_started = threading.Event()
        self.release_second = threading.Event()
        self.two_started = threading.Event()
        self.release = threading.Event()
        self.blocking = True

    def _result(self, call: int):
        return ProviderResult(
            content=json.dumps({"relations": [], "unresolved": [], "notes": []}),
            model="fake-model",
            usage=ProviderUsage(input_tokens=10, output_tokens=5, total_tokens=15, usage_available=True),
            raw_response={"fake": True, "call": call},
            latency_ms=1.0,
        )

    def chat(self, messages, *, response_format=None):
        with self.lock:
            self.active += 1
            self.calls += 1
            call = self.calls
            self.peak = max(self.peak, self.active)
            if self.mode == "cancel" and self.active >= 2:
                self.two_started.set()
        try:
            if self.mode == "barrier":
                if self.barrier is not None:
                    self.barrier.wait()
            elif self.mode == "slot":
                if call == 1:
                    raise ProviderAuthError("synthetic non-retryable failure")
                if call == 2:
                    self.second_started.set()
                    assert self.release_second.wait(timeout=10)
                if call == 3:
                    self.third_started.set()
            elif self.mode == "cancel":
                if self.blocking:
                    self.release.wait(timeout=10)
            return self._result(call)
        finally:
            with self.lock:
                self.active -= 1

    def close(self):
        pass


def _build_alignment_env(tmp_path: Path, provider, *, count: int = 8):
    runtime = RuntimeConfig.from_env(data_dir=tmp_path / "data").ensure()
    projects = ProjectService(runtime)
    project_id = projects.create_project(
        "Stage 37 synthetic alignment", source_language="en", target_language="zh-CN"
    )["project_id"]
    extraction = ExtractionService(runtime, projects)
    source_texts = [
        f"Paragraph {index} records {index} lanterns at the harbor." for index in range(1, count + 1)
    ]
    target_texts = [f"第{index}段记录了港口里的{index}盏灯。" for index in range(1, count + 1)]
    source_chapters = [_chapter("S_CH001", "source", project_id, 1, "Chapter 1", source_texts)]
    target_chapters = [_chapter("T_CH001", "target", project_id, 1, "第 1 章", target_texts)]
    for side, chapters, language in (
        ("source", source_chapters, "en"),
        ("target", target_chapters, "zh-CN"),
    ):
        book = _book(project_id, side, chapters, language)
        payload = {
            "schema_version": "1.0.0",
            "book": book.to_dict(),
            "chapters": [chapter.to_dict() for chapter in chapters],
            "extraction": {"side": side, "format": "EPUB"},
        }
        atomic_write_json(runtime.project_extracted_dir(project_id) / f"{side}.json", payload)
    RuleAlignmentService(runtime, projects, extraction, AppConfig.load()).run(project_id)
    service = AiAlignmentService(
        runtime,
        projects,
        extraction,
        ProviderServiceStub(provider),
        PromptRegistry(),
        AppConfig.load(),
    )
    return runtime, projects, project_id, service


# --------------------------------------------------------------------------- configuration
def test_concurrency_constants_and_schema_defaults_and_bounds() -> None:
    assert PRODUCT_VERSION == "0.1.0-beta.4"
    assert __version__ == "0.1.0"
    assert DEFAULT_CONCURRENCY == 4
    assert MIN_CONCURRENCY == 1
    assert MAX_CONCURRENCY == 8
    cases = [
        (RunCreateRequest, {"chapter_id": "CH001", "provider_id": "PRV_1"}),
        (AiAlignmentRunRequest, {"provider_id": "PRV_1"}),
        (AiAlignmentRetryRequest, {"provider_id": "PRV_1"}),
        (AlignmentRealignRunRequest, {"provider_id": "PRV_1"}),
        (ReviewBatchCreateRequest, {"provider_id": "PRV_1"}),
    ]
    for cls, base in cases:
        assert cls(**base).concurrency == 4
        for value in range(1, 9):
            assert cls(**base, concurrency=value).concurrency == value
        for bad in (0, -1, 9, 2.5, 2.0, "4", True):
            with pytest.raises(ValidationError):
                cls(**base, concurrency=bad)
    assert validate_concurrency(8) == 8
    for bad in (0, 9, 2.5, "4", True):
        with pytest.raises(ValueError):
            validate_concurrency(bad)
    assert stored_concurrency(None) == 4
    assert stored_concurrency(8) == 8
    assert stored_concurrency(99) == 8
    assert stored_concurrency("not-a-number") == 4


def test_backend_api_rejects_invalid_concurrency_values(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    app = create_app(runtime_config=env.config, credential_store=MemoryCredentialStore())
    headers = {"X-Translation-Audit-Token": "test-token"}
    try:
        with TestClient(app) as client:
            endpoints = [
                (f"/api/projects/{env.project_id}/runs", {"chapter_id": "CH001", "provider_id": "PRV_1"}),
                (f"/api/projects/{env.project_id}/alignment/ai/run", {"provider_id": "PRV_1"}),
                (f"/api/projects/{env.project_id}/alignment/ai/realign/run", {"provider_id": "PRV_1"}),
                (f"/api/projects/{env.project_id}/alignment/ai/tasks/TASK_1/retry", {"provider_id": "PRV_1"}),
                (f"/api/projects/{env.project_id}/review-batches", {"provider_id": "PRV_1"}),
            ]
            for path, base in endpoints:
                for bad in (0, 9, 2.5, "4", True):
                    response = client.post(path, headers=headers, json={**base, "concurrency": bad})
                    assert response.status_code == 422, (path, bad, response.text)
                    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        env.close()


def test_services_reject_invalid_concurrency_without_normalizing(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        default_run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        assert default_run["config"]["concurrency"] == 4
        for bad in (0, 9, 2.5, True):
            with pytest.raises(ValueError):
                runs.create_run(
                    env.project_id,
                    "CH001",
                    provider["provider_id"],
                    concurrency=bad,
                )
        assert runs._run_concurrency({"config": {}}) == 4
        assert runs._run_concurrency({"config": {"concurrency": 8}}) == 8
        assert runs._run_concurrency({"config": {"concurrency": 99}}) == 8

        batch_service = ReviewBatchService(env.config, env.projects, runs, env.alignment)
        with pytest.raises(ValueError):
            batch_service.create(
                env.project_id,
                provider["provider_id"],
                concurrency=9,
            )
    finally:
        env.close()

    alignment_provider = AlignmentProvider(expected_concurrency=1)
    runtime, projects, project_id, service = _build_alignment_env(tmp_path / "alignment", alignment_provider)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99, groups_per_window=1)
        with pytest.raises(ValueError):
            service.run(
                project_id,
                "PRV_fake",
                task_ids=[plan["tasks"][0]["task_id"]],
                concurrency=9,
            )
        with pytest.raises(ValueError):
            service.retry(
                project_id,
                plan["tasks"][0]["task_id"],
                "PRV_fake",
                concurrency=0,
            )
        task_id = plan["tasks"][0]["task_id"]
        service.run(project_id, "PRV_fake", task_ids=[task_id], max_attempts=1)
        _wait_alignment_task(service, project_id, task_id, {"SUCCEEDED", "PARTIALLY_COMPLETED", "FAILED"})
        assert service.status(project_id)["effective_concurrency"] == 4
    finally:
        service.stop()
        projects.close()


# --------------------------------------------------------------------------- audit execution
@pytest.mark.parametrize("concurrency", [1, 2, 4, 8])
def test_audit_concurrency_peak_and_idempotent_results(tmp_path: Path, concurrency: int) -> None:
    env = make_env(tmp_path)
    provider = AuditBarrierProvider(env, concurrency)
    try:
        _, runs, worker, provider_record = make_run_service(env, provider)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id,
                "CH001",
                provider_record["provider_id"],
                concurrency=concurrency,
            )
            _clone_audit_tasks(env.config, env.project_id, run["run_id"], 8)
            runs.start(env.project_id, run["run_id"])
            final = _wait_audit_run(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED", final
            assert final["task_count"] == 8
            assert final["succeeded_tasks"] == 8
            assert provider.calls == 8
            assert provider.peak == concurrency
            assert provider.peak <= concurrency
            tasks = runs.list_tasks(env.project_id, run["run_id"])
            assert len(tasks) == 8
            assert len({task["task_id"] for task in tasks}) == 8
            assert all(task["status"] == "SUCCEEDED" for task in tasks)
            assert all(task["attempt"] == 1 for task in tasks)
            monitor = runs.monitor(env.project_id, run["run_id"])
            assert monitor["summary"]["configured_concurrency"] == concurrency
            assert monitor["summary"]["peak_concurrency"] <= concurrency
        finally:
            worker.stop()
    finally:
        env.close()


def test_audit_resume_preserves_concurrency_8(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    provider = AuditBarrierProvider(env, 8)
    try:
        _, runs, worker, provider_record = make_run_service(env, provider)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id,
                "CH001",
                provider_record["provider_id"],
                concurrency=8,
            )
            _clone_audit_tasks(env.config, env.project_id, run["run_id"], 8)
            cancelled = runs.cancel(env.project_id, run["run_id"])
            assert cancelled["status"] == "CANCELLED"
            resumed = runs.resume(env.project_id, run["run_id"])
            assert resumed["status"] == "RUNNING"
            assert resumed["config"]["concurrency"] == 8
            final = _wait_audit_run(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED", final
            assert provider.peak == 8
            assert runs.monitor(env.project_id, run["run_id"])["summary"]["configured_concurrency"] == 8
        finally:
            worker.stop()
    finally:
        env.close()


def test_audit_failed_task_releases_worker_slot(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    provider = AuditSlotReleaseProvider(env)
    try:
        _, runs, worker, provider_record = make_run_service(env, provider)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id,
                "CH001",
                provider_record["provider_id"],
                concurrency=2,
            )
            _clone_audit_tasks(env.config, env.project_id, run["run_id"], 3)
            runs.start(env.project_id, run["run_id"])
            assert provider.second_started.wait(timeout=10)
            assert provider.third_started.wait(timeout=10)
            provider.release_second.set()
            final = _wait_audit_run(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED_WITH_ERRORS"
            assert provider.calls == 3
            assert provider.peak <= 2
            assert final["succeeded_tasks"] == 2
            assert final["failed_tasks"] == 1
        finally:
            worker.stop()
    finally:
        env.close()


def test_audit_cancellation_releases_worker_slots(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    provider = AuditBlockingProvider(env)
    try:
        _, runs, worker, provider_record = make_run_service(env, provider)
        worker.start()
        try:
            run = runs.create_run(
                env.project_id,
                "CH001",
                provider_record["provider_id"],
                concurrency=2,
            )
            _clone_audit_tasks(env.config, env.project_id, run["run_id"], 4)
            runs.start(env.project_id, run["run_id"])
            assert provider.two_started.wait(timeout=10)
            cancelled = runs.cancel(env.project_id, run["run_id"])
            assert cancelled["status"] == "CANCELLED"
            provider.release.set()
            final = _wait_audit_run(runs, env.project_id, run["run_id"])
            assert final["status"] == "CANCELLED"
            deadline = time.time() + 10
            tasks = runs.list_tasks(env.project_id, run["run_id"])
            while time.time() < deadline and any(
                task["status"] in {"RUNNING", "CANCEL_REQUESTED"} for task in tasks
            ):
                time.sleep(0.02)
                tasks = runs.list_tasks(env.project_id, run["run_id"])
            assert all(task["status"] == "CANCELLED" for task in tasks)
            assert runs.monitor(env.project_id, run["run_id"])["summary"]["active_tasks"] == 0

            provider.blocking = False
            next_run = runs.create_run(
                env.project_id,
                "CH001",
                provider_record["provider_id"],
                concurrency=2,
            )
            _clone_audit_tasks(env.config, env.project_id, next_run["run_id"], 2)
            runs.start(env.project_id, next_run["run_id"])
            completed = _wait_audit_run(runs, env.project_id, next_run["run_id"])
            assert completed["status"] == "COMPLETED"
            assert provider.peak <= 2
        finally:
            worker.stop()
    finally:
        env.close()


# --------------------------------------------------------------------------- alignment execution
@pytest.mark.parametrize("concurrency", [1, 2, 4, 8])
def test_alignment_concurrency_peak_and_idempotent_results(tmp_path: Path, concurrency: int) -> None:
    provider = AlignmentProvider(expected_concurrency=concurrency, mode="barrier")
    runtime, projects, project_id, service = _build_alignment_env(tmp_path, provider)
    try:
        plan = service.plan(
            project_id,
            "PRV_fake",
            confidence_threshold=0.99,
            groups_per_window=1,
        )
        task_ids = [task["task_id"] for task in plan["tasks"]]
        assert len(task_ids) >= 8
        service.run(project_id, "PRV_fake", task_ids=task_ids, concurrency=concurrency)
        state = _wait_alignment_status(service, project_id, {"SUCCEEDED", "PARTIAL_SUCCESS", "PARTIAL_FAILURE"})
        assert state["status"] in {"SUCCEEDED", "PARTIAL_SUCCESS"}, state
        assert provider.calls == len(task_ids)
        assert provider.peak == concurrency
        assert provider.peak <= concurrency
        assert state["effective_concurrency"] == concurrency
        assert state["peak_concurrency"] == concurrency
        tasks = [service._load_task(project_id, task_id) for task_id in task_ids]
        assert len({task["task_id"] for task in tasks}) == len(task_ids)
        assert all(task["status"] == "SUCCEEDED" for task in tasks)
        assert all(task["attempt"] == 1 for task in tasks)
    finally:
        service.stop()
        projects.close()


def test_alignment_failed_task_releases_worker_slot(tmp_path: Path) -> None:
    provider = AlignmentProvider(expected_concurrency=1, mode="slot")
    runtime, projects, project_id, service = _build_alignment_env(tmp_path, provider)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99, groups_per_window=1)
        task_ids = [task["task_id"] for task in plan["tasks"]][:3]
        service.run(
            project_id,
            "PRV_fake",
            task_ids=task_ids,
            concurrency=2,
            max_attempts=1,
        )
        assert provider.second_started.wait(timeout=10)
        assert provider.third_started.wait(timeout=10)
        provider.release_second.set()
        for task_id in task_ids:
            _wait_alignment_task(service, project_id, task_id, {"SUCCEEDED", "PARTIALLY_COMPLETED", "FAILED"})
        tasks = [service._load_task(project_id, task_id) for task_id in task_ids]
        assert sum(1 for task in tasks if task["status"] == "FAILED") == 1
        assert sum(1 for task in tasks if task["status"] in {"SUCCEEDED", "PARTIALLY_COMPLETED"}) == 2
        assert provider.calls == 3
        assert provider.peak <= 2
    finally:
        service.stop()
        projects.close()


def test_alignment_cancellation_releases_slots_and_retry_keeps_concurrency(tmp_path: Path) -> None:
    provider = AlignmentProvider(expected_concurrency=1, mode="cancel")
    runtime, projects, project_id, service = _build_alignment_env(tmp_path, provider)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99, groups_per_window=1)
        task_ids = [task["task_id"] for task in plan["tasks"]]
        service.run(project_id, "PRV_fake", task_ids=task_ids, concurrency=2, max_attempts=1)
        assert provider.two_started.wait(timeout=10)
        cancelled = service.cancel(project_id)
        assert cancelled["counts"].get("CANCELLED", 0) >= len(task_ids) - 2
        provider.release.set()
        state = _wait_alignment_status(service, project_id, {"CANCELLED"})
        assert state["current_concurrency"] == 0
        assert state["peak_concurrency"] <= 2
        assert provider.calls == 2
        tasks = [service._load_task(project_id, task_id) for task_id in task_ids]
        assert all(task["status"] == "CANCELLED" for task in tasks)

        provider.mode = "normal"
        provider.blocking = False
        retried_id = task_ids[0]
        service.retry(project_id, retried_id, "PRV_fake", concurrency=8, max_attempts=1)
        task = _wait_alignment_task(service, project_id, retried_id, {"SUCCEEDED", "PARTIALLY_COMPLETED", "FAILED"})
        assert task["status"] in {"SUCCEEDED", "PARTIALLY_COMPLETED"}
        _wait_alignment_status(service, project_id, {"CANCELLED", "SUCCEEDED", "PARTIAL_SUCCESS", "PARTIAL_FAILURE"})
        assert service.status(project_id)["effective_concurrency"] == 8
        assert provider.calls == 3
    finally:
        service.stop()
        projects.close()
