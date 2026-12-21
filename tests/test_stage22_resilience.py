"""Stage 22 regression tests: partial validation, structural plans, live counts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from translation_audit.audit.response_validator import ResponseValidator
from translation_audit.audit.task_builder import TaskBuilder
from translation_audit.config import AppConfig
from translation_audit.services.review_batch_service import ReviewBatchService
from translation_audit.utils.paths import atomic_write_json
from tests.stage11_helpers import FakeProvider, make_env, make_run_service, valid_response


def _task(tmp_path: Path):
    env = make_env(tmp_path)
    builder = TaskBuilder(env.config, env.projects, env.alignment)
    built = builder.build(
        env.project_id,
        "CH001",
        "RUN_STAGE22",
        prompt_id="translation_audit.chapter_audit",
        prompt_version="1.0.0",
    )
    return env, built["tasks"][0]


def test_valid_issue_survives_normalizable_and_invalid_siblings(tmp_path: Path) -> None:
    env, task = _task(tmp_path)
    try:
        validator = ResponseValidator(AppConfig.load())
        payload = json.loads(
            valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
        )
        normalized = json.loads(
            valid_response(
                env.source_paragraphs[2],
                env.target_paragraphs[2],
                issue_id="ISS_TASK_CH001_TEST_0002",
            )
        )["issues"][0]
        # The subtype's authoritative category is CONTENT_COMPLETENESS.
        normalized["category"] = "SEMANTIC_ACCURACY"
        normalized["subtype"] = "UNJUSTIFIED_ADDITION"
        payload["issues"].append(normalized)
        invalid = json.loads(
            valid_response(
                env.source_paragraphs[1],
                env.target_paragraphs[1],
                issue_id="ISS_TASK_CH001_TEST_0003",
            )
        )["issues"][0]
        invalid["subtype"] = "MISSED_TRANSLATION"
        invalid["target_evidence"]["quote"] = "quote that is not in the paragraph"
        payload["issues"].append(invalid)

        result = validator.validate_partial(json.dumps(payload), task)
        assert result.valid is True
        assert result.partial is True
        assert len(result.issues) == 2
        assert len(result.rejected_issues) == 1
        assert any(
            warning.get("code") == "CATEGORY_NORMALIZED"
            for warning in result.warnings
        )
        normalized_issue = next(
            issue
            for issue in result.issues
            if issue["issue_id"] == "ISS_TASK_CH001_TEST_0002"
        )
        assert normalized_issue["original_category"] == "SEMANTIC_ACCURACY"
        assert normalized_issue["normalized_category"] == "CONTENT_COMPLETENESS"
        assert normalized_issue["category_normalized"] is True
    finally:
        env.close()


def test_validate_partial_keeps_schema_envelope_failures_repairable(tmp_path: Path) -> None:
    env, task = _task(tmp_path)
    try:
        validator = ResponseValidator(AppConfig.load())
        result = validator.validate_partial(json.dumps({"issues": []}), task)
        assert result.valid is False
        assert any(error.code == "SCHEMA_ERROR" for error in result.errors)

        empty = {
            "issues": [],
            "chapter_summary": {"overall_assessment": "没有发现问题。", "notes": []},
            "notes": [],
        }
        result = validator.validate_partial(json.dumps(empty), task)
        assert result.valid is True
        assert result.issues == []
        assert result.partial is False
    finally:
        env.close()


def test_local_estimate_never_blocks_plan_or_resume(tmp_path: Path) -> None:
    env, task = _task(tmp_path)
    try:
        budget = task["token_budget"]
        assert budget["admission"] == "DIAGNOSTIC_ONLY"
        assert budget["budget_status"] in {"OK", "OK_CONTEXT_UNKNOWN", "INPUT_BUDGET_EXCEEDED"}
        # Even a plan that the estimate considers over budget must be built.
        assert task["structural_window"]["group_count"] >= 1
    finally:
        env.close()


def test_alignment_partial_validation_keeps_valid_suggestions() -> None:
    from translation_audit.services.ai_alignment_service import AlignmentResponseValidator

    task = {
        "candidate_alignment_ids": ["AL_CH001_0001", "AL_CH001_0002", "AL_CH001_0003"],
        "source_paragraphs": [
            {"paragraph_id": "S_CH001_P0001"},
            {"paragraph_id": "S_CH001_P0002"},
        ],
        "target_paragraphs": [
            {"paragraph_id": "T_CH001_P0001"},
            {"paragraph_id": "T_CH001_P0002"},
        ],
    }
    payload = {
        "relations": [
            {
                "alignment_id": "AL_CH001_0001",
                "source_paragraph_ids": ["S_CH001_P0001"],
                "target_paragraph_ids": ["T_CH001_P0001"],
                "status": "HIGH",
                "confidence": 0.9,
            },
            {
                "alignment_id": "AL_CH001_0002",
                "source_paragraph_ids": ["S_CH001_P0001"],
                "target_paragraph_ids": ["T_CH001_P0002"],
                "status": "MEDIUM",
                "confidence": 0.6,
            },
            {
                "alignment_id": "AL_CH001_0003",
                "source_paragraph_ids": ["S_CH001_P0002"],
                "target_paragraph_ids": ["T_CH001_P0002"],
                "status": "HIGH",
                "confidence": 0.8,
            },
        ],
        "unresolved": [],
    }
    validator = AlignmentResponseValidator(AppConfig.load())
    result = validator.validate_partial(json.dumps(payload), task)
    assert result["valid"] is True
    assert result["partial"] is True
    assert [item["alignment_id"] for item in result["relations"]] == [
        "AL_CH001_0001",
        "AL_CH001_0003",
    ]
    assert len(result["rejected"]) == 1
    assert "used more than once" in " ".join(result["rejected"][0]["errors"])

    assert validator.validate_partial("not json", task)["valid"] is False
    assert (
        validator.validate_partial(
            json.dumps({"relations": "not-a-list", "unresolved": []}), task
        )["valid"]
        is False
    )


class _TruncatedProvider(FakeProvider):
    """Synthetic provider reporting finish_reason=length with complete JSON."""

    def chat(self, messages, *, response_format=None):
        result = super().chat(messages, response_format=response_format)
        result.finish_reason = "length"
        result.truncated = True
        return result


def test_truncated_response_is_never_salvaged_as_formal_result(tmp_path: Path) -> None:
    import pytest
    from translation_audit.providers.errors import ProviderOutputTruncatedError

    env = make_env(tmp_path)
    try:
        _, run_service, worker, provider = make_run_service(
            env,
            _TruncatedProvider(
                content=valid_response(
                    env.source_paragraphs[1], env.target_paragraphs[1]
                )
            ),
        )
        try:
            run = run_service.create_run(
                env.project_id, "CH001", provider["provider_id"]
            )
            task = run_service.list_tasks(env.project_id, run["run_id"])[0]
            with pytest.raises(ProviderOutputTruncatedError):
                run_service.executor.execute(run, task)
            run_dir = env.config.project_runs_dir(env.project_id) / run["run_id"]
            assert not (run_dir / "validated" / f"{task['task_id']}.json").exists()
            error_payload = json.loads(
                (run_dir / "responses" / f"{task['task_id']}.attempt1.error.json").read_text(
                    encoding="utf-8"
                )
            )
            assert error_payload["failure_stage"] == "output_truncated"
            assert error_payload["code"] == "OUTPUT_TRUNCATED"
            assert not (run_dir / "responses" / f"{task['task_id']}.repair1.json").exists()
        finally:
            worker.stop()
    finally:
        env.close()


def test_executor_persists_partial_issues_and_rejections(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        payload = json.loads(
            valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
        )
        broken = json.loads(
            valid_response(
                env.source_paragraphs[1],
                env.target_paragraphs[1],
                issue_id="ISS_TASK_CH001_TEST_BROKEN",
            )
        )["issues"][0]
        broken["subtype"] = "MISSED_TRANSLATION"
        broken["target_evidence"]["quote"] = "not present in target"
        payload["issues"].append(broken)
        _, run_service, worker, provider = make_run_service(
            env, FakeProvider(content=json.dumps(payload, ensure_ascii=False))
        )
        try:
            run = run_service.create_run(
                env.project_id, "CH001", provider["provider_id"]
            )
            task = run_service.list_tasks(env.project_id, run["run_id"])[0]
            result = run_service.executor.execute(run, task)
            assert result.partial is True
            assert len(result.issues) == 1
            assert len(result.validation["rejected_issues"]) == 1
            run_dir = env.config.project_runs_dir(env.project_id) / run["run_id"]
            assert (run_dir / result.validated_path).is_file()
            task_dir = run_dir / "tasks" / task["task_id"]
            assert (task_dir / "validation_partial.json").is_file()
        finally:
            worker.stop()
    finally:
        env.close()


class _StubRuns:
    def __init__(self, runs: dict[str, dict[str, Any]]) -> None:
        self._runs = runs

    def get_run(self, project_id: str, run_id: str) -> dict[str, Any]:
        return self._runs[run_id]

    def resume_block_reason(self, project_id: str, run_id: str) -> None:
        return None

    def resume(self, project_id: str, run_id: str) -> dict[str, Any]:
        self._runs[run_id]["status"] = "RUNNING"
        return self._runs[run_id]


def test_batch_phase_never_reports_running_for_interrupted_run(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        runs = {
            "RUN_A": {
                "run_id": "RUN_A",
                "chapter_id": "CH001",
                "status": "INTERRUPTED",
                "task_count": 4,
                "succeeded_tasks": 3,
                "partially_completed_tasks": 0,
                "failed_tasks": 0,
                "issue_count": 4,
                "manifest": {},
            }
        }
        service = ReviewBatchService(env.config, env.projects, _StubRuns(runs), env.alignment)
        batch = {
            "schema_version": "1.0.0",
            "batch_id": "BATCH_STAGE22",
            "project_id": env.project_id,
            "provider_id": "PRV_TEST",
            "prompt_id": "translation_audit.chapter_audit",
            "prompt_version": "1.0.0",
            "chapter_ids": ["CH001"],
            "run_ids": ["RUN_A"],
            "status": "RUNNING",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        }
        atomic_write_json(
            service._batches_dir(env.project_id) / "BATCH_STAGE22.json", batch
        )
        status = service.status(env.project_id, "BATCH_STAGE22")
        assert status["phase"] == "INTERRUPTED"
        assert status["batch_status"] == "INTERRUPTED"
        assert status["chapters_interrupted"] == 1
        assert status["task_succeeded"] == 3
    finally:
        env.close()


def test_run_reads_live_task_counts_for_stale_rows(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        from translation_audit.audit.models import TaskStatus

        _, run_service, worker, provider = make_run_service(
            env, FakeProvider(content="{}")
        )
        try:
            run = run_service.create_run(
                env.project_id, "CH001", provider["provider_id"]
            )
            repo = run_service._repo(env.project_id)
            with repo:
                tasks = repo.list_tasks(run["run_id"])
                assert len(tasks) == 1
                repo.update_task(
                    tasks[0]["task_id"],
                    {"status": TaskStatus.PARTIALLY_COMPLETED.value},
                )
            live = run_service.get_run(env.project_id, run["run_id"])
            assert live["succeeded_tasks"] == 0
            assert live["partially_completed_tasks"] == 1
            assert live["failed_tasks"] == 0
            assert live["task_count"] == 1
            with run_service._repo(env.project_id) as repo2:
                repo2.update_task(
                    tasks[0]["task_id"], {"status": TaskStatus.FAILED.value}
                )
            live = run_service.get_run(env.project_id, run["run_id"])
            assert live["partially_completed_tasks"] == 0
            assert live["failed_tasks"] == 1
        finally:
            worker.stop()
    finally:
        env.close()
