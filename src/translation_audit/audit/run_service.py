"""Run lifecycle, worker coordination, resume and report queries."""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections import Counter
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from ..prompts.registry import PromptRegistry
from ..providers.models import ProviderUsage
from ..providers.service import ProviderService
from ..services.alignment_service import AlignmentService
from ..services.concurrency import (
    DEFAULT_CONCURRENCY,
    stored_concurrency,
    validate_concurrency,
)
from ..services.event_log import log_event
from ..services.project_service import ProjectService
from ..services.runtime import RuntimeConfig
from ..services.storage import ProjectDatabase, utc_now
from ..utils.hashing import sha256_json
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from .errors import (
    PlanRebuildRequiredError,
    ResponseValidationError,
    RunNotFoundError,
    RunStateError,
)
from .issue_context import IssueContextResolver
from .impact_assessment import summarize_impacts
from .models import RunStatus, TaskStatus
from .retry_policy import (
    CANCELLED_ERROR,
    OUTPUT_TRUNCATED,
    classify_failure,
    default_max_attempts,
    effective_max_attempts,
    retry_delay_seconds,
)
from .output_budget import load_recovery_settings
from .report_builder import build_report_dataset, render_markdown, write_report
from .response_validator import ResponseValidator
from .run_repository import RunRepository
from .task_builder import TaskBuilder
from .task_executor import TaskExecutor


class RunService:
    def __init__(
        self,
        config: RuntimeConfig,
        projects: ProjectService,
        providers: ProviderService,
        prompts: PromptRegistry,
        alignment: AlignmentService,
        validator: ResponseValidator,
        app_config: Any | None = None,
    ) -> None:
        self.config = config
        self.projects = projects
        self.providers = providers
        self.prompts = prompts
        self.alignment = alignment
        self.validator = validator
        self.app_config = app_config
        self.task_builder = TaskBuilder(
            config, projects, alignment, prompts, app_config=app_config
        )
        self.executor = TaskExecutor(config, providers, prompts, validator)
        self.worker = None

    def attach_worker(self, worker: Any) -> None:
        self.worker = worker

    def _repo(self, project_id: str) -> RunRepository:
        return RunRepository(ProjectDatabase(self.config.project_db_path(project_id)))

    def _run_dir(self, project_id: str, run_id: str) -> Path:
        return ensure_dir(self.config.project_runs_dir(project_id) / run_id)

    def _context_resolver(self, project_id: str) -> IssueContextResolver:
        extracted = self.config.project_extracted_dir(project_id)
        source_path = extracted / "source.json"
        target_path = extracted / "target.json"
        source_payload = read_json(source_path) if source_path.is_file() else {}
        target_payload = read_json(target_path) if target_path.is_file() else {}
        return IssueContextResolver(source_payload, target_payload)

    def _write_run_files(self, run: dict[str, Any], tasks: list[dict[str, Any]] | None = None) -> None:
        run_dir = self._run_dir(run["project_id"], run["run_id"])
        atomic_write_json(run_dir / "run.json", run)
        manifest = dict(run.get("manifest") or {})
        if tasks is not None:
            manifest["tasks"] = [
                {
                    "task_id": task["task_id"],
                    "window_id": task["window_id"],
                    "status": task["status"],
                    "source_paragraph_ids": task.get("source_paragraph_ids", []),
                    "target_paragraph_ids": task.get("target_paragraph_ids", []),
                    "attempt": task.get("attempt", 0),
                    "input_hash": task.get("input_hash"),
                }
                for task in tasks
            ]
            run["manifest"] = manifest
        atomic_write_json(run_dir / "manifest.json", manifest)

    def create_run(
        self,
        project_id: str,
        chapter_id: str,
        provider_id: str,
        *,
        prompt_id: str = "translation_audit.chapter_audit",
        prompt_version: str = "1.3.0",
        max_task_tokens: int = 12_000,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> dict[str, Any]:
        effective_concurrency = validate_concurrency(concurrency)
        max_attempts = default_max_attempts()
        project = self.projects.get_project(project_id)
        provider = self.providers.get(provider_id)
        prompt = self.prompts.get(prompt_id, prompt_version)
        run_id = "RUN_" + secrets.token_hex(8)
        built = self.task_builder.build(
            project_id,
            chapter_id,
            run_id,
            prompt_id=prompt.prompt_id,
            prompt_version=prompt.version,
            max_task_tokens=max_task_tokens,
            provider=provider,
        )
        run_dir = self._run_dir(project_id, run_id)
        for task in built["tasks"]:
            task_dir = ensure_dir(run_dir / "tasks" / task["task_id"])
            atomic_write_json(task_dir / "input.json", task)
        source_files = {}
        target_files = {}
        with ProjectDatabase(self.config.project_db_path(project_id)) as db:
            for record in db.get_files():
                target = source_files if record["side"] == "source" else target_files
                target[record["side"]] = {
                    "original_filename": record["original_filename"],
                    "format": record["format"],
                    "sha256": record["sha256"],
                    "size_bytes": record["size_bytes"],
                    "encoding": record.get("encoding"),
                }
        provider_safe = {
            key: provider.get(key)
            for key in (
                "provider_id",
                "name",
                "provider_type",
                "base_url",
                "model",
                "temperature",
                "top_p",
                "max_output_tokens",
                "timeout_seconds",
                "has_api_key",
            )
        }
        manifest = {
            "schema_version": "1.0.0",
            "stage": "11",
            "run_id": run_id,
            "project_id": project_id,
            "project_name": project["name"],
            "chapter_id": chapter_id,
            "source_chapter_id": built["source_chapter_id"],
            "target_chapter_id": built["target_chapter_id"],
            "source_title": built["source_title"],
            "target_title": built["target_title"],
            "source_language": project.get("source_language") or "en",
            "target_language": project.get("target_language") or "zh-CN",
            "input_files": {
                "source": source_files.get("source"),
                "target": target_files.get("target"),
            },
            "alignment_coverage": {
                "source_paragraph_count": built["source_paragraph_count"],
                "target_paragraph_count": built["target_paragraph_count"],
                "alignment_group_count": built["alignment_group_count"],
                "v2_shadow_coverage": built["v2_shadow_coverage"],
                "task_count": built["task_count"],
            },
            "prompt": {
                "prompt_id": prompt.prompt_id,
                "version": prompt.version,
                "template_sha256": prompt.template_sha256,
            },
            "provider": provider_safe,
            "model": provider["model"],
            "model_config": {
                "temperature": provider["temperature"],
                "top_p": provider["top_p"],
                "max_output_tokens": provider["max_output_tokens"],
                "timeout_seconds": provider["timeout_seconds"],
            },
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "window_id": task["window_id"],
                    "status": TaskStatus.PENDING.value,
                    "source_paragraph_ids": task["review_scope"]["source_paragraph_ids"],
                    "target_paragraph_ids": task["review_scope"]["target_paragraph_ids"],
                    "attempt": 0,
                    "input_hash": task["input_hash"],
                }
                for task in built["tasks"]
            ],
            "usage": {
                "input_tokens": 0,
                "output_tokens": 0,
                "usage_available": False,
                "cost_estimate": None,
                "cost_basis": "UNKNOWN",
            },
            "concurrency": effective_concurrency,
            "budget": built.get("budget", {}),
            "planner": {
                "engine": (built.get("planner") or {}).get(
                    "engine", "STRUCTURAL_GROUPS_V1"
                ),
                "groups_per_window": (built.get("planner") or {}).get(
                    "groups_per_window"
                ),
                "admission": "DIAGNOSTIC_ONLY",
                "max_task_tokens_deprecated": max_task_tokens,
                "context_groups": 1,
            },
        }
        run_record = {
            "run_id": run_id,
            "project_id": project_id,
            "chapter_id": chapter_id,
            "source_chapter_id": built["source_chapter_id"],
            "target_chapter_id": built["target_chapter_id"],
            "status": RunStatus.CREATED.value,
            "provider_id": provider["provider_id"],
            "provider_name": provider["name"],
            "provider_type": provider["provider_type"],
            "model": provider["model"],
            "prompt_id": prompt.prompt_id,
            "prompt_version": prompt.version,
            "prompt_sha256": prompt.template_sha256,
            "input_hash": built["input_hash"],
            "task_count": built["task_count"],
            "cost_estimate": {
                "estimated": None,
                "basis": "UNKNOWN",
                "note": "actual usage is filled from provider responses",
            },
            "config": {
                "prompt_id": prompt.prompt_id,
                "prompt_version": prompt.version,
                "max_task_tokens": max_task_tokens,
                "concurrency": effective_concurrency,
                "validation_max_attempts": max_attempts,
                "engine": "STAGE21_BOUNDED_TASK_POOL",
                "planner_engine": (built.get("planner") or {}).get(
                    "engine", "STRUCTURAL_GROUPS_V1"
                ),
                "estimator_version": (built.get("budget") or {}).get("estimator_version"),
                "output_budget_tokens": (built.get("budget") or {}).get("output_budget_tokens"),
            },
            "manifest": manifest,
        }
        with self._repo(project_id) as repo:
            repo.create_run(run_record)
            repo.create_tasks(
                [
                    {
                        "task_id": task["task_id"],
                        "run_id": run_id,
                        "chapter_id": chapter_id,
                        "window_id": task["window_id"],
                        "status": TaskStatus.PENDING.value,
                        "attempt": 0,
                        "max_attempts": max_attempts,
                        "source_paragraph_ids": task["review_scope"]["source_paragraph_ids"],
                        "target_paragraph_ids": task["review_scope"]["target_paragraph_ids"],
                        "alignment_refs": task["alignment_groups"],
                        "input": task,
                        "input_hash": task["input_hash"],
                        "prompt_id": prompt.prompt_id,
                        "prompt_version": prompt.version,
                        "prompt_sha256": prompt.template_sha256,
                    }
                    for task in built["tasks"]
                ]
            )
            repo.add_event(run_id, "RUN_CREATED", "audit run created")
        run = self.get_run(project_id, run_id)
        self._write_run_files(run)
        return run

    def get_run(self, project_id: str, run_id: str) -> dict[str, Any]:
        with self._repo(project_id) as repo:
            run = repo.get_run(run_id)
            if run is None:
                raise RunNotFoundError(f"run not found: {run_id}")
            return self._with_live_counts(repo, run)

    def list_runs(self, project_id: str) -> list[dict[str, Any]]:
        self.projects.get_project(project_id)
        with self._repo(project_id) as repo:
            return [
                self._with_live_counts(repo, run)
                for run in repo.list_runs(project_id)
            ]

    def get_runs(
        self, project_id: str, run_ids: list[str]
    ) -> list[dict[str, Any]]:
        """Load several runs with one database connection (batch aggregation)."""

        with self._repo(project_id) as repo:
            result = []
            for run_id in run_ids:
                run = repo.get_run(run_id)
                if run is not None:
                    result.append(self._with_live_counts(repo, run))
            return result

    @staticmethod
    def _with_live_counts(repo: RunRepository, run: dict[str, Any]) -> dict[str, Any]:
        """Overlay task facts read-only so stale persisted counters never lie.

        Historical interrupted runs keep their stored status. Only the counters
        are derived from the authoritative run_tasks rows and run_issues table.
        This is idempotent and never rewrites history.
        """

        tasks = repo.list_tasks(run["run_id"])
        if not tasks:
            return run
        invalidated = sum(
            1 for task in tasks if task["status"] == TaskStatus.INVALIDATED.value
        )
        effective_tasks = [
            task for task in tasks if task["status"] != TaskStatus.INVALIDATED.value
        ]
        counts = Counter(task["status"] for task in effective_tasks)
        succeeded = counts.get(TaskStatus.SUCCEEDED.value, 0)
        partial = counts.get(TaskStatus.PARTIALLY_COMPLETED.value, 0)
        failed = counts.get(TaskStatus.FAILED.value, 0)
        cancelled = (
            counts.get(TaskStatus.CANCELLED.value, 0)
            + counts.get(TaskStatus.CANCEL_REQUESTED.value, 0)
        )
        running = counts.get(TaskStatus.RUNNING.value, 0)
        pending = (
            counts.get(TaskStatus.PENDING.value, 0)
            + counts.get(TaskStatus.QUEUED.value, 0)
            + counts.get(TaskStatus.RETRYING.value, 0)
        )
        result = dict(run)
        result.update(
            {
                "task_count": len(effective_tasks),
                "invalidated_tasks": invalidated,
                "succeeded_tasks": succeeded,
                "partially_completed_tasks": partial,
                "failed_tasks": failed,
                "cancelled_tasks": cancelled,
                "running_tasks": running,
                "pending_tasks": pending,
                "issue_count": repo.count_issues(run["run_id"]),
            }
        )
        manifest = dict(run.get("manifest") or {})
        manifest["live_task_counts"] = {
            "total": len(effective_tasks),
            "raw_total": len(tasks),
            "invalidated": invalidated,
            "succeeded": succeeded,
            "partially_completed": partial,
            "failed": failed,
            "cancelled": cancelled,
            "running": running,
            "pending": pending,
        }
        result["manifest"] = manifest
        return result

    def list_events(self, project_id: str, run_id: str) -> list[dict[str, Any]]:
        with self._repo(project_id) as repo:
            if repo.get_run(run_id) is None:
                raise RunNotFoundError(f"run not found: {run_id}")
            return repo.list_events(run_id)

    def list_tasks(self, project_id: str, run_id: str) -> list[dict[str, Any]]:
        with self._repo(project_id) as repo:
            if repo.get_run(run_id) is None:
                raise RunNotFoundError(f"run not found: {run_id}")
            tasks = repo.list_tasks(run_id)
            for task in tasks:
                request = task.get("request") or {}
                failure = request.get("failure") if isinstance(request, dict) else {}
                task["failure_stage"] = (failure or {}).get("stage")
                task["failure_code"] = (failure or {}).get("code")
                task["failure_category"] = (failure or {}).get("category")
                task["retryable"] = (failure or {}).get("retryable")
                task["cancel_requested"] = task.get("status") == TaskStatus.CANCEL_REQUESTED.value
                recovery = request.get("recovery") if isinstance(request, dict) else None
                recovery = recovery if isinstance(recovery, dict) else {}
                task["parent_task_id"] = recovery.get("parent_task_id") or (
                    request.get("parent_task_id") if isinstance(request, dict) else None
                )
                task["recovery"] = recovery
                task["invalidated"] = task.get("status") == TaskStatus.INVALIDATED.value
            return tasks

    def start(self, project_id: str, run_id: str) -> dict[str, Any]:
        run = self.get_run(project_id, run_id)
        if run["status"] != RunStatus.CREATED.value:
            raise RunStateError(f"run cannot start from status {run['status']}")
        if self.worker is None:
            raise RunStateError("local worker is not running")
        # Verify the secure credential/config before claiming the run started.
        provider = self.providers.build_provider(run["provider_id"])
        close = getattr(provider, "close", None)
        if callable(close):
            close()
        with self._repo(project_id) as repo:
            repo.update_run(
                run_id,
                {
                    "status": RunStatus.RUNNING.value,
                    "started_at": utc_now(),
                    "error_message": None,
                },
            )
            repo.add_event(run_id, "RUN_STARTED", "worker queued the run")
        self.worker.enqueue(project_id, run_id)
        return self.get_run(project_id, run_id)

    def cancel(self, project_id: str, run_id: str) -> dict[str, Any]:
        run = self.get_run(project_id, run_id)
        if run["status"] not in {
            RunStatus.CREATED.value,
            RunStatus.RUNNING.value,
            RunStatus.INTERRUPTED.value,
            RunStatus.COMPLETED_WITH_ERRORS.value,
        }:
            raise RunStateError(f"run cannot be cancelled from status {run['status']}")
        tasks = self.list_tasks(project_id, run_id)
        in_flight = [
            task["task_id"]
            for task in tasks
            if task["status"] == TaskStatus.RUNNING.value
        ]
        cancellation = {
            "source": "USER",
            "requested_at": utc_now(),
            "after_start": bool(run.get("started_at")),
            "in_flight_tasks": in_flight,
            "request_may_still_complete": bool(in_flight),
        }
        with self._repo(project_id) as repo:
            manifest = dict(run.get("manifest") or {})
            manifest["cancellation"] = cancellation
            repo.update_run(
                run_id,
                {
                    "status": RunStatus.CANCELLED.value,
                    "finished_at": utc_now(),
                    "manifest": manifest,
                },
            )
            with repo.db.connection:
                repo.db.connection.execute(
                    "UPDATE run_tasks SET status=?, updated_at=? WHERE run_id=? "
                    "AND status=?",
                    (
                        TaskStatus.CANCEL_REQUESTED.value,
                        utc_now(),
                        run_id,
                        TaskStatus.RUNNING.value,
                    ),
                )
                repo.db.connection.execute(
                    "UPDATE run_tasks SET status=?, updated_at=? WHERE run_id=? "
                    "AND status IN (?,?,?)",
                    (
                        TaskStatus.CANCELLED.value,
                        utc_now(),
                        run_id,
                        TaskStatus.PENDING.value,
                        TaskStatus.QUEUED.value,
                        TaskStatus.RETRYING.value,
                    ),
                )
            for task in tasks:
                if task["status"] in {
                    TaskStatus.PENDING.value,
                    TaskStatus.QUEUED.value,
                    TaskStatus.RETRYING.value,
                }:
                    repo.add_event(
                        run_id,
                        "TASK_CANCELLED",
                        "task cancelled before it started",
                        task_id=task["task_id"],
                        payload={"previous_status": task["status"]},
                    )
            repo.add_event(
                run_id,
                "RUN_CANCELLED",
                "run cancelled by user",
                payload=cancellation,
            )
            self._update_recovery_states(repo, run_id)
            (
                succeeded,
                partial_tasks,
                failed,
                validation_failures,
                cancelled_tasks,
                invalidated_tasks,
                input_tokens,
                output_tokens,
                cost_estimate,
            ) = self._task_summary(repo, run_id)
            updated_manifest = dict(manifest)
            updated_manifest["usage"] = {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "usage_available": input_tokens > 0 or output_tokens > 0,
                "cost_estimate": cost_estimate,
                "cost_basis": "UNKNOWN",
            }
            updated_manifest["final_task_counts"] = {
                "succeeded": succeeded,
                "partially_completed": partial_tasks,
                "failed": failed,
                "validation_failures": validation_failures,
                "cancelled": cancelled_tasks,
                "invalidated": invalidated_tasks,
            }
            repo.update_run(
                run_id,
                {
                    "succeeded_tasks": succeeded,
                    "failed_tasks": failed,
                    "validation_failures": validation_failures,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "manifest": updated_manifest,
                },
            )
        cancelled_run = self.get_run(project_id, run_id)
        self._write_run_files(cancelled_run, self.list_tasks(project_id, run_id))
        return cancelled_run

    def _resume_block_reason(self, project_id: str, run: dict[str, Any]) -> str | None:
        manifest = run.get("manifest") or {}
        cancellation = manifest.get("cancellation") or {}
        if cancellation.get("source") == "USER" and cancellation.get("after_start"):
            return (
                "PLAN_REQUIRES_REBUILD: the run was cancelled by the user after "
                "tasks started; do not resume the old plan. Create a new run with "
                "the repaired planner instead."
            )
        try:
            current_prompt = self.prompts.get(run["prompt_id"], run["prompt_version"])
            if current_prompt.template_sha256 != run.get("prompt_sha256"):
                return (
                    "PLAN_REQUIRES_REBUILD: the prompt template changed since the "
                    "run was created. Create a new run instead of resuming."
                )
        except Exception:
            return (
                "PLAN_REQUIRES_REBUILD: the run prompt is no longer available. "
                "Create a new run instead of resuming."
            )
        tasks = self.list_tasks(project_id, run["run_id"])
        for task in tasks:
            input_payload = task.get("input") or {}
            # Local token estimates are diagnostic only: no budget gate here.
            # Provider usage and structural coverage decide success, not an
            # estimate that can differ from the real tokenizer.
            check_payload = {
                key: value
                for key, value in input_payload.items()
                if key != "input_hash"
            }
            if sha256_json(check_payload) != task.get("input_hash"):
                return (
                    "PLAN_REQUIRES_REBUILD: the task input no longer matches its "
                    "input hash. Rebuild the task plan before retrying."
                )
            if task.get("prompt_sha256") and run.get("prompt_sha256") != task.get("prompt_sha256"):
                return (
                    "PLAN_REQUIRES_REBUILD: prompt hash changed since the task plan "
                    "was built. Create a new run instead of resuming."
                )
        try:
            provider = self.providers.get(run["provider_id"])
        except Exception:
            provider = None
        if provider is not None:
            manifest_model_config = manifest.get("model_config") or {}
            if run.get("model") != provider.get("model"):
                return (
                    "PLAN_REQUIRES_REBUILD: provider model changed since the run "
                    "was created. Create a new run instead of resuming."
                )
            if manifest_model_config.get("max_output_tokens") != provider.get("max_output_tokens"):
                return (
                    "PLAN_REQUIRES_REBUILD: provider output budget changed since the "
                    "run was created. Create a new run instead of resuming."
                )
        return None

    def resume_block_reason(self, project_id: str, run_id: str) -> str | None:
        return self._resume_block_reason(project_id, self.get_run(project_id, run_id))

    def resume(self, project_id: str, run_id: str) -> dict[str, Any]:
        run = self.get_run(project_id, run_id)
        if run["status"] not in {
            RunStatus.INTERRUPTED.value,
            RunStatus.FAILED.value,
            RunStatus.COMPLETED_WITH_ERRORS.value,
            RunStatus.CANCELLED.value,
        }:
            raise RunStateError(f"run cannot resume from status {run['status']}")
        blocked = self._resume_block_reason(project_id, run)
        if blocked:
            raise PlanRebuildRequiredError(blocked, details={"run_id": run_id})
        if self.worker is None:
            raise RunStateError("local worker is not running")
        provider = self.providers.build_provider(run["provider_id"])
        close = getattr(provider, "close", None)
        if callable(close):
            close()
        with self._repo(project_id) as repo:
            with repo.db.connection:
                # Keep the attempt count of interrupted PENDING tasks so a
                # crash cannot erase retries already consumed.  Explicitly
                # failed/cancelled tasks still get a fresh manual resume.
                repo.db.connection.execute(
                    "UPDATE run_tasks SET status=?, error_message=NULL, updated_at=? "
                    "WHERE run_id=? AND status='PENDING'",
                    (TaskStatus.PENDING.value, utc_now(), run_id),
                )
                repo.db.connection.execute(
                    "UPDATE run_tasks SET status=?, attempt=0, error_message=NULL, "
                    "updated_at=? WHERE run_id=? AND status IN "
                    "('FAILED','RETRYING','CANCEL_REQUESTED','CANCELLED')",
                    (TaskStatus.PENDING.value, utc_now(), run_id),
                )
            repo.update_run(
                run_id,
                {
                    "status": RunStatus.RUNNING.value,
                    "finished_at": None,
                    "error_message": None,
                },
            )
            repo.add_event(run_id, "RUN_RESUMED", "run resumed from checkpoint")
        self.worker.enqueue(project_id, run_id)
        return self.get_run(project_id, run_id)

    def recover_incomplete(self) -> list[str]:
        """Mark interrupted running runs for explicit resume, without API calls."""

        recovered: list[str] = []
        for project in self.projects.list_projects():
            project_id = project["project_id"]
            with self._repo(project_id) as repo:
                for run in repo.list_runs_by_status(RunStatus.RUNNING.value):
                    repo.reset_interrupted_tasks(run["run_id"])
                    repo.update_run(
                        run["run_id"],
                        {
                            "status": RunStatus.INTERRUPTED.value,
                            "error_message": "process restarted before completion; call resume",
                        },
                    )
                    repo.add_event(
                        run["run_id"],
                        "RUN_INTERRUPTED",
                        "process restart detected; incomplete tasks reset to PENDING",
                    )
                    recovered.append(run["run_id"])
        return recovered

    def _task_summary(
        self, repo: RunRepository, run_id: str
    ) -> tuple[int, int, int, int, int, int, int, int, float | None]:
        tasks = repo.list_tasks(run_id)
        counts = Counter(task["status"] for task in tasks)
        succeeded = counts.get(TaskStatus.SUCCEEDED.value, 0)
        partial = counts.get(TaskStatus.PARTIALLY_COMPLETED.value, 0)
        failed = counts.get(TaskStatus.FAILED.value, 0)
        cancelled = (
            counts.get(TaskStatus.CANCELLED.value, 0)
            + counts.get(TaskStatus.CANCEL_REQUESTED.value, 0)
        )
        invalidated = counts.get(TaskStatus.INVALIDATED.value, 0)
        validation_failures = sum(
            1
            for task in tasks
            if task["status"] == TaskStatus.FAILED.value and task.get("validation")
        )
        input_tokens = sum(int(task.get("input_tokens") or 0) for task in tasks)
        output_tokens = sum(int(task.get("output_tokens") or 0) for task in tasks)
        costs = []
        for task in tasks:
            request_payload = task.get("request") or {}
            usage_payload = (
                request_payload.get("usage") if isinstance(request_payload, dict) else None
            )
            if isinstance(usage_payload, dict) and usage_payload.get("cost_estimate") is not None:
                costs.append(usage_payload.get("cost_estimate"))
        cost_estimate = sum(float(value) for value in costs) if costs else None
        return (
            succeeded,
            partial,
            failed,
            validation_failures,
            cancelled,
            invalidated,
            input_tokens,
            output_tokens,
            cost_estimate,
        )

    @staticmethod
    def _usage_from_exception(exc: Exception) -> ProviderUsage:
        details = getattr(exc, "details", None)
        if not isinstance(details, dict):
            return ProviderUsage()
        usage = details.get("usage")
        if not isinstance(usage, dict):
            raw = details.get("raw_response")
            if isinstance(raw, dict) and isinstance(raw.get("usage"), dict):
                usage = raw["usage"]
        return ProviderUsage.from_openai_usage(
            usage if isinstance(usage, dict) else None
        )

    def _persist_attempt_usage(
        self,
        repo: RunRepository,
        task_id: str,
        *,
        attempt: int,
        usage: ProviderUsage,
        failure: dict[str, Any] | None = None,
        cancelled: bool = False,
        validation_result: str = "NOT_RUN",
        provider_finish_reason: str | None = None,
        provider_model: str | None = None,
        provider_id: str | None = None,
        retry_decision: str | None = None,
        retry_reason: str | None = None,
        output_truncated: bool = False,
        error_category: str | None = None,
        final_status: str | None = None,
    ) -> dict[str, Any]:
        task = repo.get_task(task_id)
        if task is None:
            return {}
        current_input = int(task.get("input_tokens") or 0)
        current_output = int(task.get("output_tokens") or 0)
        request_json = task.get("request") or {}
        if not isinstance(request_json, dict):
            request_json = {}
        attempts = list(request_json.get("attempts") or [])
        existing_ids = {
            str(item.get("attempt_id"))
            for item in attempts
            if isinstance(item, dict) and item.get("attempt_id")
        }
        attempt_id = f"{task_id}:A{attempt}"
        if attempt_id in existing_ids:
            attempt_id = f"{attempt_id}:{len(attempts) + 1}"
        parent_id = None
        for container in (request_json, task, request_json.get("recovery")):
            if isinstance(container, dict):
                parent_id = (
                    container.get("parent_task_id")
                    or parent_id
                )
        if not parent_id:
            recovery = request_json.get("recovery")
            if isinstance(recovery, dict):
                parent_id = recovery.get("parent_task_id")
        recorded_at = utc_now()
        failure_payload = failure or {}
        attempt_record = {
            "attempt_id": attempt_id,
            "parent_task_id": parent_id,
            "attempt_number": attempt,
            "attempt": attempt,
            "started_at": task.get("started_at"),
            "finished_at": recorded_at,
            "error_category": error_category
            or (failure_payload.get("category") if failure_payload else None),
            "validation_result": validation_result,
            "provider_finish_reason": provider_finish_reason,
            "retry_decision": retry_decision,
            "retry_reason": retry_reason,
            "output_truncated": bool(output_truncated),
            "usage": usage.model_dump(),
            "cancelled": cancelled,
            "failure": failure_payload,
            "model": provider_model or task.get("provider_model"),
            "provider_id": provider_id,
            "final_status": final_status or task.get("status"),
            "recorded_at": recorded_at,
        }
        attempts.append(attempt_record)
        existing_usage = request_json.get("usage")
        existing_usage = existing_usage if isinstance(existing_usage, dict) else {}
        request_json["attempts"] = attempts
        request_json["usage"] = {
            "input_tokens": current_input + usage.input_tokens,
            "output_tokens": current_output + usage.output_tokens,
            "total_tokens": int(existing_usage.get("total_tokens") or 0)
            + usage.total_tokens,
            "reasoning_tokens": (
                int(existing_usage.get("reasoning_tokens") or 0)
                + int(usage.reasoning_tokens or 0)
                if existing_usage.get("reasoning_usage_available")
                or usage.reasoning_usage_available
                else None
            ),
            "cached_tokens": (
                int(existing_usage.get("cached_tokens") or 0)
                + int(usage.cached_tokens or 0)
                if existing_usage.get("cached_usage_available")
                or usage.cached_usage_available
                else None
            ),
            "reasoning_usage_available": bool(
                existing_usage.get("reasoning_usage_available")
                or usage.reasoning_usage_available
            ),
            "cached_usage_available": bool(
                existing_usage.get("cached_usage_available")
                or usage.cached_usage_available
            ),
            "usage_available": bool(
                existing_usage.get("usage_available") or usage.usage_available
            ),
        }
        if failure:
            request_json["failure"] = failure
        repo.update_task(
            task_id,
            {
                "input_tokens": current_input + usage.input_tokens,
                "output_tokens": current_output + usage.output_tokens,
                "request_json": request_json,
            },
        )
        return attempt_record

    @staticmethod
    def _issue_signature(issue: dict[str, Any]) -> str:
        def evidence_key(items: Any) -> list[Any]:
            result = []
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                result.append(
                    [
                        item.get("status"),
                        item.get("paragraph_id"),
                        item.get("quote"),
                    ]
                )
            return result

        return json.dumps(
            {
                "category": issue.get("normalized_category") or issue.get("category"),
                "subtype": issue.get("normalized_subtype") or issue.get("subtype"),
                "source": evidence_key(issue.get("source_evidence")),
                "target": evidence_key(issue.get("target_evidence")),
            },
            ensure_ascii=False,
            sort_keys=True,
        )

    def _persist_issues_deduped(
        self,
        repo: RunRepository,
        run_id: str,
        issues: list[dict[str, Any]],
        *,
        dedupe: bool = False,
    ) -> int:
        existing = (
            {self._issue_signature(item) for item in repo.list_issues(run_id)}
            if dedupe
            else set()
        )
        added = 0
        for issue in issues:
            signature = self._issue_signature(issue)
            if dedupe and signature in existing:
                repo.add_event(
                    run_id,
                    "TASK_ISSUE_DUPLICATE_SKIPPED",
                    "duplicate issue evidence skipped during recovery merge",
                    task_id=issue.get("task_id"),
                    payload={"issue_id": issue.get("issue_id")},
                )
                continue
            repo.add_issue(run_id, issue)
            existing.add(signature)
            added += 1
        return added

    def _schedule_recovery(
        self,
        repo: RunRepository,
        project_id: str,
        run_id: str,
        task: dict[str, Any],
        error: Exception,
    ) -> dict[str, Any] | None:
        """Create bounded child windows for an OUTPUT_TRUNCATED task."""

        settings = load_recovery_settings(self.app_config)
        if not settings.get("enabled", True):
            return None
        current_task = repo.get_task(task["task_id"]) or task
        request = current_task.get("request") or {}
        request = request if isinstance(request, dict) else {}
        depth = int(request.get("recovery_depth") or 0)
        max_depth = int(settings.get("max_depth", 1))
        if depth >= max_depth:
            return None
        tasks = repo.list_tasks(run_id)
        recovery_tasks = [
            item
            for item in tasks
            if isinstance(item.get("request"), dict)
            and (item["request"].get("recovery") or {}).get("parent_task_id")
        ]
        max_per_run = int(settings.get("max_subtasks_per_run", 12))
        if len(recovery_tasks) >= max_per_run:
            return None
        max_per_task = int(settings.get("max_subtasks_per_task", 2))
        allowed = min(max_per_task, max_per_run - len(recovery_tasks))
        if allowed < 2:
            return None
        task_input = task.get("input") or {}
        output_budget = int(
            ((task_input.get("token_budget") or {}).get("output_budget_tokens")) or 0
        )
        if output_budget < 8192:
            return None
        children = self.task_builder.split_task_input(
            task_input,
            parts=allowed,
            depth=depth + 1,
            parent_task_id=task["task_id"],
        )
        if len(children) < 2:
            return None
        parent_source = set(task.get("source_paragraph_ids") or [])
        parent_target = set(task.get("target_paragraph_ids") or [])
        child_source = {
            pid for child in children for pid in child["review_scope"]["source_paragraph_ids"]
        }
        child_target = {
            pid for child in children for pid in child["review_scope"]["target_paragraph_ids"]
        }
        coverage_ok = child_source == parent_source and child_target == parent_target
        if not coverage_ok:
            repo.add_event(
                run_id,
                "TASK_RECOVERY_COVERAGE_FAILED",
                "refused to split a window with incomplete child coverage",
                task_id=task["task_id"],
                payload={
                    "missing_source": sorted(parent_source - child_source),
                    "missing_target": sorted(parent_target - child_target),
                },
            )
            return None

        child_records = []
        inherited_max_attempts = effective_max_attempts(current_task.get("max_attempts"))
        for child in children:
            child_request = {
                "recovery": child.get("recovery") or {},
                "recovery_depth": depth + 1,
                "parent_task_id": task["task_id"],
            }
            child_records.append(
                {
                    "task_id": child["task_id"],
                    "run_id": run_id,
                    "chapter_id": task["chapter_id"],
                    "window_id": child["window_id"],
                    "status": TaskStatus.PENDING.value,
                    "attempt": 0,
                    "max_attempts": inherited_max_attempts,
                    "source_paragraph_ids": child["review_scope"]["source_paragraph_ids"],
                    "target_paragraph_ids": child["review_scope"]["target_paragraph_ids"],
                    "alignment_refs": child.get("alignment_groups") or [],
                    "input": child,
                    "input_hash": child["input_hash"],
                    "prompt_id": task.get("prompt_id"),
                    "prompt_version": task.get("prompt_version"),
                    "prompt_sha256": task.get("prompt_sha256"),
                    "request": child_request,
                }
            )
        repo.create_tasks(child_records)
        for record in child_records:
            repo.update_task(
                record["task_id"],
                {"request_json": record.get("request") or {}},
            )
        for child in children:
            child_dir = self._run_dir(project_id, run_id) / "tasks" / child["task_id"]
            ensure_dir(child_dir)
            atomic_write_json(child_dir / "input.json", child)
        recovery = {
            "depth": depth + 1,
            "parent_status": TaskStatus.INVALIDATED.value,
            "invalidation_reason": "OUTPUT_TRUNCATED",
            "children": [child["task_id"] for child in children],
            "coverage_ok": coverage_ok,
            "error_code": getattr(error, "code", "OUTPUT_TRUNCATED"),
            "failure_stage": getattr(error, "details", {}).get("failure_stage")
            if isinstance(getattr(error, "details", None), dict)
            else "output_truncated",
        }
        request["recovery"] = recovery
        request["recovery_depth"] = depth
        repo.update_task(
            task["task_id"],
            {
                "status": TaskStatus.INVALIDATED.value,
                "finished_at": utc_now(),
                "error_message": (
                    "output truncated; original task invalidated and split into "
                    f"{len(children)} recovery tasks"
                ),
                "validation_json": {
                    "valid": False,
                    "partial": False,
                    "invalidated": True,
                    "invalidation_reason": "OUTPUT_TRUNCATED",
                    "recovery": recovery,
                    "issues": [],
                    "errors": [],
                    "warnings": [
                        {
                            "code": "OUTPUT_TRUNCATED_RECOVERY_SPLIT",
                            "children": recovery["children"],
                            "remaining_work": "CHILD_TASKS_PENDING",
                        }
                    ],
                },
                "request_json": request,
            },
        )
        repo.add_event(
            run_id,
            "TASK_SPLIT_FOR_RECOVERY",
            "output-truncated task split into complete-group child windows",
            task_id=task["task_id"],
            payload={
                "depth": depth + 1,
                "children": recovery["children"],
                "coverage_ok": coverage_ok,
                "error_code": recovery["error_code"],
            },
        )
        return recovery

    def _is_cancelled(self, repo: RunRepository, run_id: str) -> bool:
        current = repo.get_run(run_id)
        return current is None or current["status"] == RunStatus.CANCELLED.value

    def _run_concurrency(self, run: dict[str, Any]) -> int:
        config = run.get("config") or {}
        return stored_concurrency(config.get("concurrency"))

    def _execute_task_attempts(
        self,
        project_id: str,
        run_id: str,
        task_id: str,
        run_snapshot: dict[str, Any],
    ) -> None:
        """Execute one independent task, including its own retries.

        Each task owns its SQLite connection. No transaction is held while the
        provider request is in flight.
        """

        repo = self._repo(project_id)
        try:
            with repo:
                while True:
                    current = repo.get_run(run_id)
                    if current is None or current["status"] != RunStatus.RUNNING.value:
                        return
                    claimed, fresh = repo.claim_task(task_id)
                    if not claimed or fresh is None:
                        return
                    attempt = int(fresh.get("attempt") or 1)
                    task_request = fresh.get("request") or {}
                    if isinstance(task_request, dict):
                        task_request["worker"] = threading.current_thread().name
                        repo.update_task(task_id, {"request_json": task_request})
                    repo.add_event(
                        run_id,
                        "TASK_CLAIMED",
                        "task claimed by worker",
                        task_id=task_id,
                        payload={
                            "attempt": attempt,
                            "worker": threading.current_thread().name,
                        },
                    )
                    repo.add_event(
                        run_id,
                        "TASK_STARTED",
                        "task execution started",
                        task_id=task_id,
                        payload={"attempt": attempt},
                    )

                    def task_event(event_type: str, message: str, payload: dict[str, Any]) -> None:
                        repo.add_event(
                            run_id,
                            event_type,
                            message,
                            task_id=task_id,
                            payload=payload,
                        )

                    try:
                        result = self.executor.execute(
                            run_snapshot,
                            fresh,
                            is_cancelled=lambda: self._is_cancelled(repo, run_id),
                            event_cb=task_event,
                        )
                    except Exception as exc:
                        details = getattr(exc, "details", None)
                        details = details if isinstance(details, dict) else {}
                        usage = self._usage_from_exception(exc)
                        classification = classify_failure(exc)
                        category = classification["category"]
                        retryable = bool(classification["retryable"])
                        output_truncated = bool(classification["output_truncated"])
                        is_validation = isinstance(exc, ResponseValidationError)
                        failure = {
                            "stage": classification["failure_stage"],
                            "code": classification["failure_code"],
                            "category": category,
                            "message": str(exc)[:1000],
                            "retryable": retryable,
                            "finish_reason": classification.get("finish_reason"),
                        }
                        finish_reason = classification.get("finish_reason")
                        provider_model = (
                            classification.get("model")
                            or (fresh.get("request") or {}).get("model")
                            or run_snapshot.get("model")
                        )
                        provider_id = run_snapshot.get("provider_id")
                        max_attempts = effective_max_attempts(
                            fresh.get("max_attempts")
                        )
                        validation_result = "FAILED" if is_validation else "NOT_RUN"
                        if self._is_cancelled(repo, run_id):
                            self._persist_attempt_usage(
                                repo,
                                fresh["task_id"],
                                attempt=attempt,
                                usage=usage,
                                failure={**failure, "retryable": False},
                                cancelled=True,
                                validation_result=validation_result,
                                provider_finish_reason=finish_reason,
                                provider_model=provider_model,
                                provider_id=provider_id,
                                retry_decision="CANCELLED",
                                retry_reason="USER_CANCELLED",
                                output_truncated=output_truncated,
                                error_category=CANCELLED_ERROR
                                if category == CANCELLED_ERROR
                                else category,
                                final_status=TaskStatus.CANCELLED.value,
                            )
                            cancelled_fields: dict[str, Any] = {
                                "status": TaskStatus.CANCELLED.value,
                                "finished_at": utc_now(),
                                "error_message": f"cancelled after late response: {str(exc)[:900]}",
                            }
                            if is_validation:
                                cancelled_fields["validation_json"] = details
                            repo.update_task(fresh["task_id"], cancelled_fields)
                            repo.add_event(
                                run_id,
                                "TASK_CANCELLED_LATE_RESPONSE",
                                "task cancelled after a late provider response",
                                task_id=fresh["task_id"],
                                payload={
                                    "attempt": attempt,
                                    "usage": usage.model_dump(),
                                    "failure": failure,
                                },
                            )
                            return
                        if output_truncated or category == OUTPUT_TRUNCATED:
                            recovery = self._schedule_recovery(
                                repo, project_id, run_id, fresh, exc
                            )
                            if recovery is not None:
                                self._persist_attempt_usage(
                                    repo,
                                    fresh["task_id"],
                                    attempt=attempt,
                                    usage=usage,
                                    failure={**failure, "retryable": False},
                                    validation_result=validation_result,
                                    provider_finish_reason=finish_reason,
                                    provider_model=provider_model,
                                    provider_id=provider_id,
                                    retry_decision="SPLIT_FOR_RECOVERY",
                                    retry_reason=OUTPUT_TRUNCATED,
                                    output_truncated=True,
                                    error_category=OUTPUT_TRUNCATED,
                                    final_status=TaskStatus.INVALIDATED.value,
                                )
                                return
                            self._persist_attempt_usage(
                                repo,
                                fresh["task_id"],
                                attempt=attempt,
                                usage=usage,
                                failure={**failure, "retryable": False},
                                validation_result=validation_result,
                                provider_finish_reason=finish_reason,
                                provider_model=provider_model,
                                provider_id=provider_id,
                                retry_decision="FAILED_FINAL",
                                retry_reason="RECOVERY_UNAVAILABLE",
                                output_truncated=True,
                                error_category=OUTPUT_TRUNCATED,
                                final_status=TaskStatus.FAILED.value,
                            )
                            repo.update_task(
                                fresh["task_id"],
                                {
                                    "status": TaskStatus.FAILED.value,
                                    "finished_at": utc_now(),
                                    "error_message": str(exc)[:1000],
                                },
                            )
                            repo.add_event(
                                run_id,
                                "TASK_FAILED",
                                str(exc),
                                task_id=fresh["task_id"],
                                payload={
                                    "failure": failure,
                                    "usage": usage.model_dump(),
                                    "retry_decision": "FAILED_FINAL",
                                },
                            )
                            return
                        if retryable and attempt < max_attempts:
                            delay = retry_delay_seconds(
                                attempt, category=category, details=details
                            )
                            self._persist_attempt_usage(
                                repo,
                                fresh["task_id"],
                                attempt=attempt,
                                usage=usage,
                                failure=failure,
                                validation_result=validation_result,
                                provider_finish_reason=finish_reason,
                                provider_model=provider_model,
                                provider_id=provider_id,
                                retry_decision="RETRY_SCHEDULED",
                                retry_reason=category,
                                output_truncated=output_truncated,
                                error_category=category,
                                final_status=TaskStatus.RETRYING.value,
                            )
                            retry_fields: dict[str, Any] = {
                                "status": TaskStatus.RETRYING.value,
                                "error_message": str(exc)[:1000],
                                "finished_at": None,
                            }
                            if is_validation:
                                retry_fields["validation_json"] = details
                            repo.update_task(fresh["task_id"], retry_fields)
                            repo.add_event(
                                run_id,
                                "TASK_RETRYING",
                                str(exc),
                                task_id=fresh["task_id"],
                                payload={
                                    "attempt": attempt,
                                    "next_attempt": attempt + 1,
                                    "max_attempts": max_attempts,
                                    "category": category,
                                    "failure": failure,
                                    "validation_result": validation_result,
                                    "retry_decision": "RETRY_SCHEDULED",
                                    "retry_reason": category,
                                    "usage": usage.model_dump(),
                                    "retry_delay_seconds": delay,
                                },
                            )
                            time.sleep(delay)
                            continue
                        exhausted = retryable and attempt >= max_attempts
                        retry_decision = (
                            "RETRY_EXHAUSTED" if exhausted else "FAILED_FINAL"
                        )
                        self._persist_attempt_usage(
                            repo,
                            fresh["task_id"],
                            attempt=attempt,
                            usage=usage,
                            failure=failure,
                            validation_result=validation_result,
                            provider_finish_reason=finish_reason,
                            provider_model=provider_model,
                            provider_id=provider_id,
                            retry_decision=retry_decision,
                            retry_reason=category,
                            output_truncated=output_truncated,
                            error_category=category,
                            final_status=TaskStatus.FAILED.value,
                        )
                        failed_fields: dict[str, Any] = {
                            "status": TaskStatus.FAILED.value,
                            "finished_at": utc_now(),
                            "error_message": str(exc)[:1000],
                        }
                        if is_validation:
                            failed_fields["validation_json"] = details
                        repo.update_task(fresh["task_id"], failed_fields)
                        event_type = (
                            "TASK_VALIDATION_FAILED" if is_validation else "TASK_FAILED"
                        )
                        event_payload: dict[str, Any] = {
                            "attempt": attempt,
                            "max_attempts": max_attempts,
                            "failure": failure,
                            "category": category,
                            "validation_result": validation_result,
                            "retry_decision": retry_decision,
                            "retry_reason": category,
                            "usage": usage.model_dump(),
                        }
                        if is_validation:
                            event_payload.update(
                                {
                                    "errors": details.get("errors", []),
                                    "failure_stage": failure["stage"],
                                    "failure_code": failure["code"],
                                }
                            )
                        repo.add_event(
                            run_id,
                            event_type,
                            str(exc),
                            task_id=fresh["task_id"],
                            payload=event_payload,
                        )
                        return
                    else:
                        if self._is_cancelled(repo, run_id):
                            self._persist_attempt_usage(
                                repo,
                                fresh["task_id"],
                                attempt=attempt,
                                usage=result.usage,
                                cancelled=True,
                                validation_result="PASSED",
                                provider_finish_reason=getattr(result, "finish_reason", None),
                                provider_model=result.model,
                                provider_id=run_snapshot.get("provider_id"),
                                retry_decision="CANCELLED",
                                retry_reason="USER_CANCELLED_AFTER_RESPONSE",
                                final_status=TaskStatus.CANCELLED.value,
                            )
                            repo.update_task(
                                fresh["task_id"],
                                {
                                    "status": TaskStatus.CANCELLED.value,
                                    "finished_at": utc_now(),
                                    "response_path": result.response_path,
                                    "validated_path": result.validated_path,
                                    "provider_model": result.model,
                                    "error_message": "cancelled after response; issues were not persisted",
                                },
                            )
                            repo.add_event(
                                run_id,
                                "TASK_CANCELLED_LATE_RESPONSE",
                                "task cancelled after a late successful response",
                                task_id=fresh["task_id"],
                                payload={
                                    "attempt": attempt,
                                    "usage": result.usage.model_dump(),
                                    "issues_discarded": len(result.issues),
                                },
                            )
                            return
                        final_status = (
                            TaskStatus.PARTIALLY_COMPLETED.value
                            if result.partial
                            else TaskStatus.SUCCEEDED.value
                        )
                        self._persist_attempt_usage(
                            repo,
                            fresh["task_id"],
                            attempt=attempt,
                            usage=result.usage,
                            validation_result="PASSED",
                            provider_finish_reason=getattr(result, "finish_reason", None),
                            provider_model=result.model,
                            provider_id=run_snapshot.get("provider_id"),
                            retry_decision=(
                                "COMPLETED_PARTIAL"
                                if result.partial
                                else "SUCCEEDED"
                            ),
                            retry_reason=None,
                            final_status=final_status,
                        )
                        added = self._persist_issues_deduped(
                            repo,
                            run_id,
                            result.issues,
                            dedupe=bool(
                                attempt > 1
                                or (fresh.get("request") or {}).get("recovery")
                                or (fresh.get("input") or {}).get("recovery")
                            ),
                        )
                        current_task = repo.get_task(fresh["task_id"]) or {}
                        current_request = current_task.get("request") or {}
                        if not isinstance(current_request, dict):
                            current_request = {}
                        current_request.update(
                            {
                                "request_path": result.request_path,
                                "rendered_prompt_sha256": result.rendered_prompt_sha256,
                                "validation": result.validation,
                                "streaming": {
                                    "used": result.streaming_used,
                                    "first_token_ms": result.first_token_ms,
                                    "preview_path": result.preview_path,
                                },
                            }
                        )
                        repo.update_task(
                            fresh["task_id"],
                            {
                                "status": final_status,
                                "finished_at": utc_now(),
                                "response_path": result.response_path,
                                "validated_path": result.validated_path,
                                "request_json": current_request,
                                "rendered_prompt_sha256": result.rendered_prompt_sha256,
                                "validation_json": result.validation,
                                "provider_model": result.model,
                            },
                        )
                        repo.add_event(
                            run_id,
                            "TASK_COMPLETED",
                            "task validated and stored",
                            task_id=fresh["task_id"],
                            payload={
                                "attempt": attempt,
                                "status": final_status,
                                "partial": bool(result.partial),
                                "issues": len(result.issues),
                                "issues_added": added,
                                "repair_count": result.repair_count,
                                "usage": result.usage.model_dump(),
                                "streaming": result.streaming_used,
                                "first_token_ms": result.first_token_ms,
                            },
                        )
                        return
        finally:
            repo.close()

    def _update_recovery_states(self, repo: RunRepository, run_id: str) -> None:
        tasks = repo.list_tasks(run_id)
        children_by_parent: dict[str, list[dict[str, Any]]] = {}
        for task in tasks:
            request = task.get("request") or {}
            if not isinstance(request, dict):
                continue
            parent_id = (request.get("recovery") or {}).get("parent_task_id")
            if parent_id:
                children_by_parent.setdefault(str(parent_id), []).append(task)
        for parent_id, children in children_by_parent.items():
            parent = next((item for item in tasks if item["task_id"] == parent_id), None)
            if parent is None:
                continue
            succeeded = sum(1 for item in children if item["status"] == TaskStatus.SUCCEEDED.value)
            partial = sum(
                1 for item in children if item["status"] == TaskStatus.PARTIALLY_COMPLETED.value
            )
            failed = sum(1 for item in children if item["status"] == TaskStatus.FAILED.value)
            active = sum(
                1
                for item in children
                if item["status"]
                in {
                    TaskStatus.PENDING.value,
                    TaskStatus.QUEUED.value,
                    TaskStatus.RETRYING.value,
                    TaskStatus.RUNNING.value,
                    TaskStatus.CANCEL_REQUESTED.value,
                }
            )
            cancelled = sum(
                1 for item in children if item["status"] == TaskStatus.CANCELLED.value
            )
            if succeeded == len(children):
                state = "RECOVERED"
                remaining = "NONE"
            elif active > 0 and failed == 0 and partial == 0:
                state = "IN_PROGRESS"
                remaining = "CHILD_TASKS_PENDING"
            elif succeeded + partial > 0:
                state = "PARTIAL"
                remaining = "SOME_CHILD_WINDOWS_INCOMPLETE"
            elif active > 0:
                state = "IN_PROGRESS"
                remaining = "CHILD_TASKS_PENDING"
            elif failed == 0 and cancelled == len(children):
                state = "CANCELLED"
                remaining = "CHILD_TASKS_CANCELLED"
            else:
                state = "FAILED"
                remaining = "ALL_CHILD_WINDOWS_FAILED"
            request = parent.get("request") or {}
            request = request if isinstance(request, dict) else {}
            recovery = dict(request.get("recovery") or {})
            recovery.update(
                {
                    "state": state,
                    "remaining_work": remaining,
                    "child_total": len(children),
                    "child_succeeded": succeeded,
                    "child_partial": partial,
                    "child_failed": failed,
                    "child_active": active,
                    "child_cancelled": cancelled,
                }
            )
            request["recovery"] = recovery
            validation = parent.get("validation") or {}
            validation = validation if isinstance(validation, dict) else {}
            validation["recovery"] = recovery
            repo.update_task(
                parent_id,
                {"request_json": request, "validation_json": validation},
            )

    def _finalize_run(self, project_id: str, run_id: str) -> None:
        repo = self._repo(project_id)
        try:
            with repo:
                final = repo.get_run(run_id)
                if final is None:
                    return
                self._update_recovery_states(repo, run_id)
                (
                    succeeded,
                    partial_tasks,
                    failed,
                    validation_failures,
                    cancelled,
                    invalidated_tasks,
                    input_tokens,
                    output_tokens,
                    cost_estimate,
                ) = self._task_summary(repo, run_id)
                issues = repo.list_issues(run_id)
                manifest = dict(final.get("manifest") or {})
                manifest["impact_summary"] = summarize_impacts(issues)
                manifest["usage"] = {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "reasoning_tokens": sum(
                        int((task.get("request") or {}).get("usage", {}).get("reasoning_tokens") or 0)
                        for task in repo.list_tasks(run_id)
                    ),
                    "usage_available": input_tokens > 0 or output_tokens > 0,
                    "cost_estimate": cost_estimate,
                    "cost_basis": (
                        "PROVIDER_USAGE_WITH_CONFIGURED_PRICE"
                        if cost_estimate is not None
                        else "UNKNOWN"
                    ),
                }
                manifest["final_task_counts"] = {
                    "succeeded": succeeded,
                    "partially_completed": partial_tasks,
                    "failed": failed,
                    "validation_failures": validation_failures,
                    "cancelled": cancelled,
                    "invalidated": invalidated_tasks,
                }
                all_tasks = repo.list_tasks(run_id)
                recovery_tasks = [
                    task
                    for task in all_tasks
                    if isinstance(task.get("request"), dict)
                    and (task["request"].get("recovery") or {}).get("parent_task_id")
                ]
                manifest["task_count_total"] = len(all_tasks)
                manifest["recovery"] = {
                    "child_task_count": len(recovery_tasks),
                    "parent_task_count": len(
                        {
                            (task["request"].get("recovery") or {}).get("parent_task_id")
                            for task in recovery_tasks
                        }
                    ),
                    "child_succeeded": sum(
                        1
                        for task in recovery_tasks
                        if task["status"] == TaskStatus.SUCCEEDED.value
                    ),
                    "child_partial": sum(
                        1
                        for task in recovery_tasks
                        if task["status"] == TaskStatus.PARTIALLY_COMPLETED.value
                    ),
                    "child_failed": sum(
                        1
                        for task in recovery_tasks
                        if task["status"] == TaskStatus.FAILED.value
                    ),
                }
                if final["status"] == RunStatus.CANCELLED.value:
                    cancelled_payload = {
                        **final,
                        "succeeded_tasks": succeeded,
                        "failed_tasks": failed,
                        "validation_failures": validation_failures,
                        "issue_count": len(issues),
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "manifest": manifest,
                    }
                    self._write_run_files(cancelled_payload, repo.list_tasks(run_id))
                    repo.update_run(
                        run_id,
                        {
                            "succeeded_tasks": succeeded,
                            "failed_tasks": failed,
                            "validation_failures": validation_failures,
                            "issue_count": len(issues),
                            "input_tokens": input_tokens,
                            "output_tokens": output_tokens,
                            "cost_estimate": {
                                "estimated": cost_estimate,
                                "basis": (
                                    "PROVIDER_USAGE_WITH_CONFIGURED_PRICE"
                                    if cost_estimate is not None
                                    else "UNKNOWN"
                                ),
                            },
                            "manifest": manifest,
                        },
                    )
                    repo.add_event(
                        run_id,
                        "RUN_FINALIZED_CANCELLED",
                        "cancelled run finalized from task facts",
                        payload={
                            "succeeded_tasks": succeeded,
                            "failed_tasks": failed,
                            "validation_failures": validation_failures,
                            "cancelled_tasks": cancelled,
                            "input_tokens": input_tokens,
                            "output_tokens": output_tokens,
                        },
                    )
                    return
                effective_task_count = len(all_tasks) - invalidated_tasks
                if (
                    failed == 0
                    and partial_tasks == 0
                    and effective_task_count > 0
                    and succeeded == effective_task_count
                ):
                    status = RunStatus.COMPLETED.value
                elif succeeded == 0 and partial_tasks == 0:
                    status = RunStatus.FAILED.value
                else:
                    status = RunStatus.COMPLETED_WITH_ERRORS.value
                report_run = {
                    **final,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "succeeded_tasks": succeeded,
                    "failed_tasks": failed,
                    "validation_failures": validation_failures,
                    "issue_count": len(issues),
                }
                report_paths = write_report(
                    self._run_dir(project_id, run_id),
                    report_run,
                    issues,
                    context_resolver=self._context_resolver(project_id),
                )
                manifest["report"] = report_paths
                finished_at = utc_now()
                run_file_payload = {
                    **final,
                    "status": status,
                    "succeeded_tasks": succeeded,
                    "failed_tasks": failed,
                    "validation_failures": validation_failures,
                    "issue_count": len(issues),
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "finished_at": finished_at,
                    "report_path": report_paths["dataset_path"],
                    "manifest": manifest,
                }
                self._write_run_files(run_file_payload, repo.list_tasks(run_id))
                repo.update_run(
                    run_id,
                    {
                        "status": status,
                        "succeeded_tasks": succeeded,
                        "failed_tasks": failed,
                        "validation_failures": validation_failures,
                        "issue_count": len(issues),
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "cost_estimate": {
                            "estimated": cost_estimate,
                            "basis": (
                                "PROVIDER_USAGE_WITH_CONFIGURED_PRICE"
                                if cost_estimate is not None
                                else "UNKNOWN"
                            ),
                        },
                        "finished_at": finished_at,
                        "report_path": report_paths["dataset_path"],
                        "manifest": manifest,
                    },
                )
                repo.add_event(
                    run_id,
                    "RUN_FINISHED",
                    f"run finished with status {status}",
                    payload={
                        "issues": len(issues),
                        "failed_tasks": failed,
                        "validation_failures": validation_failures,
                        "cancelled_tasks": cancelled,
                    },
                )
                log_event(
                    "INFO" if status == RunStatus.COMPLETED.value else "WARNING",
                    "run.completed",
                    f"Audit run finished with status {status}",
                    project_id=project_id,
                    run_id=run_id,
                    stage="audit",
                    chapter_id=final.get("chapter_id"),
                    details={
                        "status": status,
                        "issues": len(issues),
                        "succeeded_tasks": succeeded,
                        "failed_tasks": failed,
                        "validation_failures": validation_failures,
                        "cancelled_tasks": cancelled,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                    },
                )
        finally:
            repo.close()

    def _handle_run_execution_error(
        self, project_id: str, run_id: str, exc: Exception
    ) -> None:
        current = self.get_run(project_id, run_id)
        if current is not None and current["status"] == RunStatus.CANCELLED.value:
            self._finalize_run(project_id, run_id)
            return
        repo = self._repo(project_id)
        try:
            with repo:
                repo.update_run(
                    run_id,
                    {
                        "status": RunStatus.FAILED.value,
                        "finished_at": utc_now(),
                        "error_message": str(exc)[:1000],
                    },
                )
                repo.add_event(run_id, "RUN_FAILED", str(exc))
            log_event(
                "ERROR",
                "run.failed",
                "Audit run failed",
                project_id=project_id,
                run_id=run_id,
                stage="audit",
                error_type=type(exc).__name__,
            )
            final = self.get_run(project_id, run_id)
            if final is not None:
                self._write_run_files(final, self.list_tasks(project_id, run_id))
        finally:
            repo.close()

    def execute_run(self, project_id: str, run_id: str) -> None:
        repo = self._repo(project_id)
        try:
            with repo:
                run_snapshot = repo.get_run(run_id)
                if run_snapshot is None or run_snapshot["status"] != RunStatus.RUNNING.value:
                    return
                concurrency = self._run_concurrency(run_snapshot)
                initial_ids = [
                    task["task_id"]
                    for task in repo.list_tasks(run_id)
                    if task["status"]
                    in {
                        TaskStatus.PENDING.value,
                        TaskStatus.QUEUED.value,
                        TaskStatus.RETRYING.value,
                    }
                ]
                for task_id in initial_ids:
                    repo.add_event(
                        run_id,
                        "TASK_QUEUED",
                        "task queued for execution",
                        task_id=task_id,
                        payload={"concurrency": concurrency},
                    )
        finally:
            repo.close()

        if not initial_ids:
            self._finalize_run(project_id, run_id)
            return

        processed: set[str] = set()
        execution_limit = len(initial_ids) + int(
            load_recovery_settings(self.app_config).get("max_subtasks_per_run", 12)
        ) + 4
        try:
            while len(processed) < execution_limit:
                with self._repo(project_id) as live_repo:
                    pending_ids = [
                        task["task_id"]
                        for task in live_repo.list_tasks(run_id)
                        if task["status"]
                        in {
                            TaskStatus.PENDING.value,
                            TaskStatus.QUEUED.value,
                            TaskStatus.RETRYING.value,
                        }
                        and task["task_id"] not in processed
                    ]
                    current = live_repo.get_run(run_id)
                if current is None or current["status"] != RunStatus.RUNNING.value:
                    break
                if not pending_ids:
                    break
                pending_ids = pending_ids[: max(0, execution_limit - len(processed))]
                if not pending_ids:
                    break
                if concurrency <= 1:
                    for task_id in pending_ids:
                        self._execute_task_attempts(
                            project_id, run_id, task_id, run_snapshot
                        )
                        processed.add(task_id)
                else:
                    with ThreadPoolExecutor(
                        max_workers=concurrency,
                        thread_name_prefix="audit-task",
                    ) as pool:
                        futures = {
                            pool.submit(
                                self._execute_task_attempts,
                                project_id,
                                run_id,
                                task_id,
                                run_snapshot,
                            ): task_id
                            for task_id in pending_ids
                        }
                        for future in as_completed(futures):
                            future.result()
                            processed.add(futures[future])
        except Exception as exc:
            self._handle_run_execution_error(project_id, run_id, exc)
            return
        self._finalize_run(project_id, run_id)

    @staticmethod
    def _sanitize_monitor_payload(value: Any) -> Any:
        hidden = {
            "reasoning_content",
            "reasoning",
            "reasoning_details",
            "thinking",
            "thoughts",
            "internal_reasoning",
            "api_key",
            "authorization",
            "x-api-key",
            "csrf_token",
        }
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if str(key).lower() in hidden:
                    continue
                result[str(key)] = RunService._sanitize_monitor_payload(item)
            return result
        if isinstance(value, list):
            return [RunService._sanitize_monitor_payload(item) for item in value]
        return value

    def _read_monitor_json(self, path: Path) -> Any:
        if not path.is_file():
            return None
        try:
            return self._sanitize_monitor_payload(read_json(path))
        except (OSError, ValueError):
            return None

    def _preview_meta(
        self, project_id: str, run_id: str, task_id: str, attempt: int
    ) -> dict[str, Any] | None:
        run_dir = self.config.project_runs_dir(project_id) / run_id
        path = run_dir / "responses" / f"{task_id}.attempt{attempt}.preview.json"
        if not path.is_file():
            return None
        try:
            payload = read_json(path)
        except (OSError, ValueError):
            return None
        return {
            "attempt": attempt,
            "content_length": int(payload.get("content_length") or 0),
            "complete": bool(payload.get("complete")),
            "phase": payload.get("phase"),
            "first_token_at": payload.get("first_token_at"),
            "updated_at": payload.get("updated_at"),
            "path": str(path.relative_to(run_dir)).replace("\\", "/"),
        }

    def monitor(
        self,
        project_id: str,
        run_id: str,
        *,
        after_sequence: int = 0,
        event_limit: int = 500,
    ) -> dict[str, Any]:
        run = self.get_run(project_id, run_id)
        with self._repo(project_id) as repo:
            tasks = repo.list_tasks(run_id)
            events = repo.list_events(
                run_id,
                after_sequence=max(0, int(after_sequence)),
                limit=max(1, min(int(event_limit), 2000)),
            )
        counts = Counter(task["status"] for task in tasks)
        succeeded = counts.get(TaskStatus.SUCCEEDED.value, 0)
        partially_completed = counts.get(TaskStatus.PARTIALLY_COMPLETED.value, 0)
        failed = counts.get(TaskStatus.FAILED.value, 0)
        invalidated = counts.get(TaskStatus.INVALIDATED.value, 0)
        cancelled = counts.get(TaskStatus.CANCELLED.value, 0) + counts.get(
            TaskStatus.CANCEL_REQUESTED.value, 0
        )
        active = (
            counts.get(TaskStatus.RUNNING.value, 0)
            + counts.get(TaskStatus.CANCEL_REQUESTED.value, 0)
        )
        queued = (
            counts.get(TaskStatus.PENDING.value, 0)
            + counts.get(TaskStatus.QUEUED.value, 0)
            + counts.get(TaskStatus.RETRYING.value, 0)
        )
        config = run.get("config") or {}
        started = run.get("started_at")
        finished = run.get("finished_at")
        def _to_ms(value: Any) -> float | None:
            if not value:
                return None
            try:
                return (
                    datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
                    * 1000
                )
            except (TypeError, ValueError):
                return None

        started_ms = _to_ms(started)
        finished_ms = _to_ms(finished) if finished else (time.time() * 1000 if started else None)
        task_views = []
        for task in tasks:
            request = task.get("request") or {}
            request = request if isinstance(request, dict) else {}
            attempts = list(request.get("attempts") or [])
            attempt_views = []
            for item in attempts:
                if not isinstance(item, dict):
                    continue
                attempt_number = int(item.get("attempt") or 0)
                attempt_views.append(
                    {
                        "attempt": attempt_number,
                        "attempt_number": attempt_number,
                        "attempt_id": item.get("attempt_id"),
                        "parent_task_id": item.get("parent_task_id"),
                        "started_at": item.get("started_at"),
                        "finished_at": item.get("finished_at"),
                        "error_category": item.get("error_category"),
                        "validation_result": item.get("validation_result"),
                        "provider_finish_reason": item.get("provider_finish_reason"),
                        "retry_decision": item.get("retry_decision"),
                        "retry_reason": item.get("retry_reason"),
                        "output_truncated": bool(item.get("output_truncated")),
                        "provider_model": item.get("model"),
                        "provider_id": item.get("provider_id"),
                        "final_status": item.get("final_status"),
                        "usage": item.get("usage") or {},
                        "cancelled": bool(item.get("cancelled")),
                        "failure": item.get("failure") or {},
                        "recorded_at": item.get("recorded_at"),
                        "preview": self._preview_meta(
                            project_id, run_id, task["task_id"], attempt_number
                        ),
                    }
                )
            if not attempt_views and int(task.get("attempt") or 0) > 0:
                attempt_number = int(task.get("attempt") or 0)
                attempt_views.append(
                    {
                        "attempt": attempt_number,
                        "attempt_number": attempt_number,
                        "usage": {},
                        "cancelled": False,
                        "failure": {},
                        "recorded_at": None,
                        "preview": self._preview_meta(
                            project_id, run_id, task["task_id"], attempt_number
                        ),
                    }
                )
            validation = task.get("validation") or {}
            validation = validation if isinstance(validation, dict) else {}
            task_input = task.get("input") or {}
            task_input = task_input if isinstance(task_input, dict) else {}
            recovery = request.get("recovery") if isinstance(request.get("recovery"), dict) else {}
            task_views.append(
                {
                    "task_id": task["task_id"],
                    "chapter_id": task["chapter_id"],
                    "window_id": task["window_id"],
                    "status": task["status"],
                    "invalidated": task["status"] == TaskStatus.INVALIDATED.value,
                    "parent_task_id": recovery.get("parent_task_id")
                    or request.get("parent_task_id"),
                    "recovery": recovery,
                    "attempt": int(task.get("attempt") or 0),
                    "max_attempts": int(task.get("max_attempts") or 2),
                    "worker": request.get("worker"),
                    "started_at": task.get("started_at"),
                    "finished_at": task.get("finished_at"),
                    "input_tokens": int(task.get("input_tokens") or 0),
                    "output_tokens": int(task.get("output_tokens") or 0),
                    "provider_model": task.get("provider_model"),
                    "error_message": task.get("error_message"),
                    "failure_stage": (request.get("failure") or {}).get("stage"),
                    "failure_code": (request.get("failure") or {}).get("code"),
                    "retryable": (request.get("failure") or {}).get("retryable"),
                    "cancel_requested": task["status"]
                    == TaskStatus.CANCEL_REQUESTED.value,
                    "response_path": task.get("response_path"),
                    "validated_path": task.get("validated_path"),
                    "streaming": request.get("streaming") or {},
                    "structural_window": task_input.get("structural_window"),
                    "partial": bool(validation.get("partial")),
                    "accepted_issue_count": len(validation.get("issues") or []),
                    "rejected_issue_count": len(
                        validation.get("rejected_issues") or []
                    ),
                    "validation_warnings": validation.get("warnings") or [],
                    "attempts": attempt_views,
                }
            )
        intervals: list[tuple[float, int]] = []
        now_ms = time.time() * 1000
        for task in tasks:
            start_ms = _to_ms(task.get("started_at"))
            if start_ms is None:
                continue
            end_ms = _to_ms(task.get("finished_at"))
            if end_ms is None and task["status"] in {
                TaskStatus.RUNNING.value,
                TaskStatus.CANCEL_REQUESTED.value,
            }:
                end_ms = now_ms
            if end_ms is not None and end_ms >= start_ms:
                intervals.append((start_ms, 1))
                intervals.append((end_ms, -1))
        peak_concurrency = 0
        current_active = 0
        for _, delta in sorted(intervals, key=lambda item: (item[0], item[1])):
            current_active += delta
            peak_concurrency = max(peak_concurrency, current_active)
        next_cursor = (
            int(events[-1]["sequence"]) if events else int(after_sequence)
        )
        manifest = run.get("manifest") or {}
        return {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "run_id": run_id,
            "run": {
                "run_id": run_id,
                "chapter_id": run.get("chapter_id"),
                "status": run.get("status"),
                "provider_id": run.get("provider_id"),
                "provider_name": run.get("provider_name"),
                "provider_type": run.get("provider_type"),
                "model": run.get("model"),
                "prompt_id": run.get("prompt_id"),
                "prompt_version": run.get("prompt_version"),
                "task_count": run.get("task_count"),
                "issue_count": run.get("issue_count"),
                "input_tokens": run.get("input_tokens"),
                "output_tokens": run.get("output_tokens"),
                "created_at": run.get("created_at"),
                "started_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
                "error_message": run.get("error_message"),
                "report_path": run.get("report_path"),
                "concurrency": stored_concurrency(config.get("concurrency")),
                "cancellation": manifest.get("cancellation"),
            },
            "summary": {
                "total_tasks": len(tasks) - invalidated,
                "raw_total_tasks": len(tasks),
                "invalidated_tasks": invalidated,
                "queued_tasks": queued,
                "active_tasks": active,
                "succeeded_tasks": succeeded,
                "partially_completed_tasks": partially_completed,
                "failed_tasks": failed,
                "cancelled_tasks": cancelled,
                "configured_concurrency": stored_concurrency(config.get("concurrency")),
                "actual_concurrency": active,
                "peak_concurrency": peak_concurrency,
                "input_tokens": int(run.get("input_tokens") or 0),
                "output_tokens": int(run.get("output_tokens") or 0),
                "elapsed_ms": (
                    int(finished_ms - started_ms)
                    if started_ms is not None and finished_ms is not None
                    else None
                ),
            },
            "tasks": task_views,
            "events": events,
            "next_cursor": next_cursor,
            "server_time": utc_now(),
        }

    def monitor_task(
        self, project_id: str, run_id: str, task_id: str
    ) -> dict[str, Any]:
        self.get_run(project_id, run_id)
        with self._repo(project_id) as repo:
            task = repo.get_task(task_id)
        if task is None or task.get("run_id") != run_id:
            raise RunNotFoundError(f"task not found: {task_id}")
        run_dir = self.config.project_runs_dir(project_id) / run_id
        request = self._sanitize_monitor_payload(task.get("request") or {})
        attempts = []
        max_attempt = max(1, int(task.get("attempt") or 1))
        for attempt_number in range(1, max_attempt + 1):
            preview_path = (
                run_dir
                / "responses"
                / f"{task_id}.attempt{attempt_number}.preview.json"
            )
            preview = self._read_monitor_json(preview_path) or {}
            attempts.append(
                {
                    "attempt": attempt_number,
                    "preview": {
                        "content": preview.get("content", ""),
                        "content_length": preview.get("content_length", 0),
                        "complete": bool(preview.get("complete")),
                        "phase": preview.get("phase"),
                        "first_token_at": preview.get("first_token_at"),
                        "updated_at": preview.get("updated_at"),
                    },
                    "raw_response": self._read_monitor_json(
                        run_dir
                        / "responses"
                        / f"{task_id}.attempt{attempt_number}.raw.json"
                    ),
                    "error": self._read_monitor_json(
                        run_dir
                        / "responses"
                        / f"{task_id}.attempt{attempt_number}.error.json"
                    ),
                    "validation_failure": self._read_monitor_json(
                        run_dir
                        / "responses"
                        / f"{task_id}.attempt{attempt_number}.validation_failed.json"
                    ),
                    "repairs": [
                        {
                            "repair_index": repair_index,
                            "response": self._read_monitor_json(
                                run_dir
                                / "responses"
                                / f"{task_id}.attempt{attempt_number}.repair{repair_index}.json"
                            ),
                            "preview": self._read_monitor_json(
                                run_dir
                                / "responses"
                                / f"{task_id}.attempt{attempt_number}.repair{repair_index}.preview.json"
                            ),
                        }
                        for repair_index in range(1, 2)
                        if (
                            run_dir
                            / "responses"
                            / f"{task_id}.attempt{attempt_number}.repair{repair_index}.json"
                        ).is_file()
                    ],
                }
            )
        safe_task = {
            key: value
            for key, value in task.items()
            if key not in {"input", "request", "validation"}
        }
        return {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "run_id": run_id,
            "task": self._sanitize_monitor_payload(safe_task),
            "request": request,
            "attempts": attempts,
            "validated_result": self._read_monitor_json(
                run_dir / "validated" / f"{task_id}.json"
            ),
            "server_time": utc_now(),
        }

    def get_report_dataset(self, project_id: str, run_id: str) -> dict[str, Any]:
        run = self.get_run(project_id, run_id)
        resolver = self._context_resolver(project_id)
        path = self.config.project_runs_dir(project_id) / run_id / "report" / "report_dataset.json"
        if path.is_file():
            dataset = read_json(path)
            # Historical datasets may predate context enrichment. Enrich in
            # memory only; never rewrite the stored historical report.
            dataset["issues"] = [
                resolver.enrich(issue) for issue in dataset.get("issues", [])
            ]
            return dataset
        with self._repo(project_id) as repo:
            issues = repo.list_issues(run_id)
        return write_report(
            self._run_dir(project_id, run_id),
            run,
            issues,
            context_resolver=resolver,
        )

    def estimate_run(
        self,
        project_id: str,
        chapter_id: str,
        *,
        prompt_id: str = "translation_audit.chapter_audit",
        prompt_version: str = "1.3.0",
        max_task_tokens: int = 12_000,
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        prompt = self.prompts.get(prompt_id, prompt_version)
        built = self.task_builder.build(
            project_id,
            chapter_id,
            "RUN_ESTIMATE",
            prompt_id=prompt.prompt_id,
            prompt_version=prompt.version,
            max_task_tokens=max_task_tokens,
            allow_oversized_windows=True,
        )
        return {
            "chapter_id": built["chapter_id"],
            "source_chapter_id": built["source_chapter_id"],
            "target_chapter_id": built["target_chapter_id"],
            "task_count": built["task_count"],
            "source_paragraph_count": built["source_paragraph_count"],
            "target_paragraph_count": built["target_paragraph_count"],
            "alignment_group_count": built["alignment_group_count"],
            "estimated_input_tokens": sum(
                task["estimated_input_tokens"] for task in built["tasks"]
            ),
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "window_id": task["window_id"],
                    "estimated_input_tokens": task["estimated_input_tokens"],
                }
                for task in built["tasks"]
            ],
            "v2_shadow_coverage": built["v2_shadow_coverage"],
        }

    def get_report_file(self, project_id: str, run_id: str, format_name: str) -> Path:
        run = self.get_run(project_id, run_id)
        if format_name not in {"json", "md"}:
            raise RunNotFoundError("report format must be json or md")
        run_dir = self.config.project_runs_dir(project_id) / run_id
        dataset_path = run_dir / "report" / "report_dataset.json"
        resolver = self._context_resolver(project_id)
        if dataset_path.is_file():
            dataset = read_json(dataset_path)
            dataset["issues"] = [
                resolver.enrich(issue) for issue in dataset.get("issues", [])
            ]
        else:
            with self._repo(project_id) as repo:
                issues = repo.list_issues(run_id)
            dataset = build_report_dataset(
                run, issues, context_resolver=resolver
            )
        exports = ensure_dir(self.config.data_dir / "logs" / "exports")
        # Export an enriched copy. Never rewrite the historical report file.
        if format_name == "json":
            target = exports / f"{run_id}_report.json"
            atomic_write_json(target, dataset)
            return target
        target = exports / f"{run_id}_report.md"
        target.write_text(render_markdown(dataset), encoding="utf-8")
        return target


__all__ = ["RunService"]
