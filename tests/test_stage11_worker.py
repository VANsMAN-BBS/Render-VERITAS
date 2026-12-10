"""Stage 11 worker, retry, cancel/resume, recovery and persistence tests."""

from __future__ import annotations

import json
import time
from pathlib import Path

from translation_audit.audit.run_service import RunService
from translation_audit.audit.response_validator import ResponseValidator
from translation_audit.audit.worker import LocalWorker
from translation_audit.prompts.registry import PromptRegistry
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.providers.service import ProviderService
from translation_audit.services.alignment_service import AlignmentService
from translation_audit.services.project_service import ProjectService
from translation_audit.services.storage import ProjectDatabase, utc_now
from tests.stage11_helpers import FakeProvider, make_env, make_provider_service, make_run_service, valid_response


def _wait(runs: RunService, project_id: str, run_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = runs.get_run(project_id, run_id)
        if run["status"] not in {"CREATED", "RUNNING"}:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run did not finish: {runs.get_run(project_id, run_id)}")


def _run_with_fake(tmp_path: Path, fake: FakeProvider):
    env = make_env(tmp_path)
    _, runs, worker, provider = make_run_service(env, fake)
    worker.start()
    try:
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        runs.start(env.project_id, run["run_id"])
        return env, runs, worker, run, _wait(runs, env.project_id, run["run_id"])
    except Exception:
        worker.stop()
        env.close()
        raise


def test_worker_completes_persists_raw_validated_and_report(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
            started = runs.start(env.project_id, run["run_id"])
            assert started["status"] == "RUNNING"
            final = _wait(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED"
            assert final["succeeded_tasks"] == 1
            assert final["failed_tasks"] == 0
            assert final["issue_count"] == 1
            tasks = runs.list_tasks(env.project_id, run["run_id"])
            assert tasks[0]["status"] == "SUCCEEDED"
            assert tasks[0]["response_path"].endswith(".raw.json")
            assert tasks[0]["validated_path"].endswith(".json")
            run_dir = env.config.project_runs_dir(env.project_id) / run["run_id"]
            assert (run_dir / "run.json").is_file()
            assert (run_dir / "manifest.json").is_file()
            assert (run_dir / "tasks" / tasks[0]["task_id"] / "prompt.md").is_file()
            assert (run_dir / tasks[0]["response_path"]).is_file()
            assert (run_dir / tasks[0]["validated_path"]).is_file()
            assert (run_dir / "report" / "report_dataset.json").is_file()
            assert (run_dir / "report" / "stage11_chapter_report.md").is_file()
            dataset = runs.get_report_dataset(env.project_id, run["run_id"])
            assert len(dataset["issues"]) == 1
            assert dataset["issues"][0]["issue_id"] == "ISS_TASK_CH001_TEST_0001"
            assert dataset["metadata"]["human_verification_performed"] is False
            manifest_text = (run_dir / "manifest.json").read_text(encoding="utf-8")
            assert "sk-test-secret" not in manifest_text
            assert "fake-model" in manifest_text
        finally:
            worker.stop()
    finally:
        env.close()

    # Process-restart persistence: reopen the project/run/report without the old
    # service instance or worker.
    projects = ProjectService(env.config)
    try:
        providers = ProviderService(
            projects.app_db,
            env.config.data_dir,
            credentials=MemoryCredentialStore(),
        )
        runs = RunService(
            env.config,
            projects,
            providers,
            PromptRegistry(),
            AlignmentService(env.config, projects),
            ResponseValidator(__import__("translation_audit.config", fromlist=["AppConfig"]).AppConfig.load()),
        )
        reopened = runs.get_run(env.project_id, run["run_id"])
        assert reopened["status"] == "COMPLETED"
        assert len(runs.get_report_dataset(env.project_id, run["run_id"])["issues"]) == 1
    finally:
        projects.close()


def test_worker_retries_transient_provider_error(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(
        valid_response(env.source_paragraphs[1], env.target_paragraphs[1]),
        failures=1,
    )
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
            runs.start(env.project_id, run["run_id"])
            final = _wait(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED"
            task = runs.list_tasks(env.project_id, run["run_id"])[0]
            assert task["attempt"] == 2
            assert len(fake.calls) == 2
        finally:
            worker.stop()
    finally:
        env.close()


def test_invalid_response_fails_task_and_does_not_create_issue(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider("this is not json")
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
            runs.start(env.project_id, run["run_id"])
            final = _wait(runs, env.project_id, run["run_id"])
            assert final["status"] == "FAILED"
            assert final["failed_tasks"] == 1
            assert final["validation_failures"] == 1
            assert final["issue_count"] == 0
            task = runs.list_tasks(env.project_id, run["run_id"])[0]
            assert task["status"] == "FAILED"
            assert task["validation"] is not None
            run_dir = env.config.project_runs_dir(env.project_id) / run["run_id"]
            assert (run_dir / "responses" / f"{task['task_id']}.raw.json").is_file()
            assert (run_dir / "responses" / f"{task['task_id']}.repair1.json").is_file()
            assert len(runs.get_report_dataset(env.project_id, run["run_id"])["issues"]) == 0
        finally:
            worker.stop()
    finally:
        env.close()


def test_cancel_before_start_then_resume_completes(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        cancelled = runs.cancel(env.project_id, run["run_id"])
        assert cancelled["status"] == "CANCELLED"
        assert all(
            task["status"] == "CANCELLED"
            for task in runs.list_tasks(env.project_id, run["run_id"])
        )
        worker.start()
        try:
            resumed = runs.resume(env.project_id, run["run_id"])
            assert resumed["status"] == "RUNNING"
            final = _wait(runs, env.project_id, run["run_id"])
            assert final["status"] == "COMPLETED"
            assert final["issue_count"] == 1
        finally:
            worker.stop()
    finally:
        env.close()


def test_recovery_marks_interrupted_run_and_resume_finishes(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        run_id = run["run_id"]
        task = runs.list_tasks(env.project_id, run_id)[0]
        with ProjectDatabase(env.config.project_db_path(env.project_id)) as db:
            with db.connection:
                db.connection.execute(
                    "UPDATE audit_runs SET status='RUNNING' WHERE run_id=?", (run_id,)
                )
                db.connection.execute(
                    "UPDATE run_tasks SET status='RUNNING', attempt=1 WHERE task_id=?",
                    (task["task_id"],),
                )
        recovered = runs.recover_incomplete()
        assert run_id in recovered
        interrupted = runs.get_run(env.project_id, run_id)
        assert interrupted["status"] == "INTERRUPTED"
        assert runs.list_tasks(env.project_id, run_id)[0]["status"] == "PENDING"
        worker.start()
        try:
            resumed = runs.resume(env.project_id, run_id)
            assert resumed["status"] == "RUNNING"
            final = _wait(runs, env.project_id, run_id)
            assert final["status"] == "COMPLETED"
        finally:
            worker.stop()
    finally:
        env.close()
