"""One-click review batches over multiple chapter runs.

A batch is a JSON manifest over existing per-chapter runs. It gives the user a
single workflow object while the existing LocalWorker and RunService keep their
stable per-chapter behavior.
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

from ..audit.run_service import RunService
from ..services.alignment_service import AlignmentService
from ..services.concurrency import (
    DEFAULT_CONCURRENCY,
    stored_concurrency,
    validate_concurrency,
)
from ..services.event_log import log_event
from ..services.project_service import ProjectService
from ..services.runtime import RuntimeConfig
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from .errors import ServiceError
from .storage import utc_now


class ReviewBatchError(ServiceError):
    code = "REVIEW_BATCH_ERROR"
    status_code = 400


class ReviewBatchService:
    def __init__(
        self,
        config: RuntimeConfig,
        projects: ProjectService,
        runs: RunService,
        alignment: AlignmentService,
    ) -> None:
        self.config = config
        self.projects = projects
        self.runs = runs
        self.alignment = alignment

    def _batches_dir(self, project_id: str) -> Path:
        return ensure_dir(self.config.project_runs_dir(project_id) / "batches")

    def _path(self, project_id: str, batch_id: str) -> Path:
        return self._batches_dir(project_id) / f"{batch_id}.json"

    def _load(self, project_id: str, batch_id: str) -> dict[str, Any]:
        path = self._path(project_id, batch_id)
        if not path.is_file():
            raise ReviewBatchError(f"review batch not found: {batch_id}")
        return read_json(path)

    def estimate(
        self,
        project_id: str,
        *,
        chapter_ids: list[str] | None = None,
        prompt_id: str = "translation_audit.chapter_audit",
        prompt_version: str = "1.1.0",
        max_task_tokens: int = 12_000,
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        try:
            groups = self.alignment.list_groups(project_id)
        except Exception as exc:
            raise ReviewBatchError(
                "chapter alignment is not available; run rule alignment first"
            ) from exc
        eligible = [
            group
            for group in groups
            if len(group.get("source_chapter_ids", [])) == 1
            and len(group.get("target_chapter_ids", [])) == 1
        ]
        if chapter_ids:
            wanted = set(chapter_ids)
            eligible = [group for group in eligible if group["chapter_id"] in wanted]
        tasks = []
        for group in eligible:
            estimate = self.runs.estimate_run(
                project_id,
                group["chapter_id"],
                prompt_id=prompt_id,
                prompt_version=prompt_version,
                max_task_tokens=max_task_tokens,
            )
            tasks.append(
                {
                    "chapter_id": group["chapter_id"],
                    "task_count": estimate["task_count"],
                    "estimated_input_tokens": estimate["estimated_input_tokens"],
                }
            )
        return {
            "chapter_count": len(tasks),
            "task_count": sum(int(item["task_count"]) for item in tasks),
            "estimated_input_tokens": sum(
                int(item["estimated_input_tokens"]) for item in tasks
            ),
            "chapters": tasks,
            "max_task_tokens": max_task_tokens,
            "prompt_id": prompt_id,
            "prompt_version": prompt_version,
        }

    def create(
        self,
        project_id: str,
        provider_id: str,
        *,
        chapter_ids: list[str] | None = None,
        prompt_id: str = "translation_audit.chapter_audit",
        prompt_version: str = "1.1.0",
        max_task_tokens: int = 12_000,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> dict[str, Any]:
        effective_concurrency = validate_concurrency(concurrency)
        self.projects.get_project(project_id)
        try:
            groups = self.alignment.list_groups(project_id)
        except Exception as exc:
            raise ReviewBatchError(
                "chapter alignment is not available; run rule alignment first"
            ) from exc
        eligible = [
            group
            for group in groups
            if len(group.get("source_chapter_ids", [])) == 1
            and len(group.get("target_chapter_ids", [])) == 1
        ]
        if chapter_ids:
            wanted = set(chapter_ids)
            eligible = [group for group in eligible if group["chapter_id"] in wanted]
        if not eligible:
            raise ReviewBatchError(
                "no aligned one-to-one chapters are available for a review batch"
            )
        batch_id = "BATCH_" + secrets.token_hex(6)
        run_ids: list[str] = []
        chapters: list[str] = []
        for group in eligible:
            run = self.runs.create_run(
                project_id,
                group["chapter_id"],
                provider_id,
                prompt_id=prompt_id,
                prompt_version=prompt_version,
                max_task_tokens=max_task_tokens,
                concurrency=concurrency,
            )
            run_ids.append(run["run_id"])
            chapters.append(group["chapter_id"])
        batch = {
            "schema_version": "1.0.0",
            "batch_id": batch_id,
            "project_id": project_id,
            "provider_id": provider_id,
            "prompt_id": prompt_id,
            "prompt_version": prompt_version,
            "concurrency": effective_concurrency,
            "chapter_ids": chapters,
            "run_ids": run_ids,
            "status": "CREATED",
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        atomic_write_json(self._path(project_id, batch_id), batch)
        log_event(
            "INFO",
            "review.batch.created",
            "Review batch created",
            project_id=project_id,
            stage="audit",
            provider_id=provider_id,
            details={"batch_id": batch_id, "chapters": chapters, "runs": run_ids},
        )
        return self.status(project_id, batch_id)

    def start(self, project_id: str, batch_id: str) -> dict[str, Any]:
        batch = self._load(project_id, batch_id)
        started = 0
        for run_id in batch["run_ids"]:
            run = self.runs.get_run(project_id, run_id)
            if run["status"] == "CREATED":
                self.runs.start(project_id, run_id)
                started += 1
        batch["status"] = "RUNNING"
        batch["updated_at"] = utc_now()
        atomic_write_json(self._path(project_id, batch_id), batch)
        log_event(
            "INFO",
            "review.batch.started",
            "Review batch started",
            project_id=project_id,
            stage="audit",
            details={"batch_id": batch_id, "started_runs": started},
        )
        return self.status(project_id, batch_id)

    def cancel(self, project_id: str, batch_id: str) -> dict[str, Any]:
        batch = self._load(project_id, batch_id)
        for run_id in batch["run_ids"]:
            run = self.runs.get_run(project_id, run_id)
            if run["status"] in {"CREATED", "RUNNING", "INTERRUPTED"}:
                try:
                    self.runs.cancel(project_id, run_id)
                except Exception:
                    continue
        batch["status"] = "CANCELLED"
        batch["updated_at"] = utc_now()
        atomic_write_json(self._path(project_id, batch_id), batch)
        log_event(
            "WARNING",
            "review.batch.cancelled",
            "Review batch cancelled",
            project_id=project_id,
            stage="audit",
            details={"batch_id": batch_id},
        )
        return self.status(project_id, batch_id)

    def retry(self, project_id: str, batch_id: str) -> dict[str, Any]:
        from ..audit.errors import PlanRebuildRequiredError

        batch = self._load(project_id, batch_id)
        resumed = 0
        blocked: list[dict[str, str]] = []
        for run_id in batch["run_ids"]:
            run = self.runs.get_run(project_id, run_id)
            if run["status"] in {
                "INTERRUPTED",
                "FAILED",
                "COMPLETED_WITH_ERRORS",
                "CANCELLED",
            }:
                block_reason = getattr(self.runs, "resume_block_reason", None)
                reason = block_reason(project_id, run_id) if callable(block_reason) else None
                if reason:
                    blocked.append({"run_id": run_id, "reason": reason})
                    continue
                try:
                    self.runs.resume(project_id, run_id)
                    resumed += 1
                except PlanRebuildRequiredError as exc:
                    blocked.append({"run_id": run_id, "reason": exc.message})
        if blocked and resumed == 0:
            raise ReviewBatchError(
                "retry blocked: every resumable run requires a rebuilt task plan",
                details={"blocked": blocked},
            )
        batch["status"] = "RUNNING" if resumed else batch.get("status", "FAILED")
        batch["retry_blocked"] = blocked
        batch["updated_at"] = utc_now()
        atomic_write_json(self._path(project_id, batch_id), batch)
        log_event(
            "INFO" if not blocked else "WARNING",
            "review.batch.retried",
            "Review batch failed runs resumed",
            project_id=project_id,
            stage="audit",
            details={"batch_id": batch_id, "resumed_runs": resumed, "blocked": blocked},
        )
        return self.status(project_id, batch_id)

    def status(
        self,
        project_id: str,
        batch_id: str,
        *,
        include_retry: bool = True,
        check_project: bool = True,
    ) -> dict[str, Any]:
        if check_project:
            self.projects.get_project(project_id)
        batch = self._load(project_id, batch_id)
        if hasattr(self.runs, "get_runs"):
            runs = self.runs.get_runs(project_id, list(batch["run_ids"]))
        else:
            runs = [
                self.runs.get_run(project_id, run_id)
                for run_id in batch["run_ids"]
            ]
        statuses = [run["status"] for run in runs]
        terminal = {
            "COMPLETED",
            "COMPLETED_WITH_ERRORS",
            "FAILED",
            "CANCEL_REQUESTED",
            "CANCELLED",
        }
        cancelled_statuses = {"CANCELLED", "CANCEL_REQUESTED"}
        completed_statuses = {"COMPLETED", "COMPLETED_WITH_ERRORS"}
        if all(status == "CREATED" for status in statuses):
            phase = "CREATED"
        elif any(status == "RUNNING" for status in statuses):
            phase = "RUNNING"
        elif any(status == "INTERRUPTED" for status in statuses):
            # An interrupted run must never leave the batch looking healthy.
            phase = "INTERRUPTED"
        elif all(status == "COMPLETED" for status in statuses):
            phase = "COMPLETED"
        elif all(status in cancelled_statuses for status in statuses):
            phase = "CANCELLED"
        elif all(status == "FAILED" for status in statuses):
            phase = "FAILED"
        elif all(status in terminal for status in statuses):
            has_completed = any(status in completed_statuses for status in statuses)
            has_failed = any(status == "FAILED" for status in statuses)
            has_cancelled = any(status in cancelled_statuses for status in statuses)
            if has_completed and has_cancelled and not has_failed:
                phase = "PARTIALLY_COMPLETED"
            elif has_completed:
                phase = "COMPLETED_WITH_ERRORS"
            else:
                phase = "FAILED"
        else:
            # Some runs are still CREATED/pending.
            phase = "RUNNING"
        completed = sum(1 for status in statuses if status == "COMPLETED")
        finished_with_errors = sum(
            1 for status in statuses if status == "COMPLETED_WITH_ERRORS"
        )
        failed = sum(1 for status in statuses if status == "FAILED")
        cancelled = sum(1 for status in statuses if status in cancelled_statuses)
        interrupted = sum(1 for status in statuses if status == "INTERRUPTED")
        running = sum(1 for status in statuses if status == "RUNNING")
        pending = sum(1 for status in statuses if status == "CREATED")
        current = next(
            (
                run["chapter_id"]
                for run in runs
                if run["status"] in {"RUNNING", "INTERRUPTED"}
            ),
            None,
        )
        updated = max(
            [run.get("finished_at") or run.get("started_at") or run.get("created_at") or "" for run in runs]
            or [batch.get("updated_at", "")]
        )
        resumable: list[str] = []
        retry_blocked: list[dict[str, str]] = []
        for run in runs if include_retry else []:
            if run["status"] not in {
                "INTERRUPTED",
                "FAILED",
                "COMPLETED_WITH_ERRORS",
                "CANCELLED",
            }:
                continue
            block_reason = getattr(self.runs, "resume_block_reason", None)
            try:
                reason = (
                    block_reason(project_id, run["run_id"])
                    if callable(block_reason)
                    else None
                )
            except Exception:
                reason = "run cannot be inspected safely"
            if reason:
                retry_blocked.append({"run_id": run["run_id"], "reason": reason})
            else:
                resumable.append(run["run_id"])
        task_cancelled = sum(
            int(
                ((run.get("manifest") or {}).get("final_task_counts") or {}).get(
                    "cancelled", 0
                )
                or 0
            )
            for run in runs
        )
        if batch.get("status") in {"RUNNING", "CREATED"} and phase != batch.get("status"):
            # The batch manifest can lag behind per-chapter runs (they finish
            # independently and a service restart can interrupt them).
            # Reconcile from run facts so the persisted state matches reality.
            batch["status"] = phase
            batch["updated_at"] = utc_now()
            atomic_write_json(self._path(project_id, batch_id), batch)
        return {
            "batch_id": batch_id,
            "project_id": project_id,
            "batch_status": batch.get("status"),
            "provider_id": batch.get("provider_id"),
            "prompt_id": batch.get("prompt_id"),
            "prompt_version": batch.get("prompt_version"),
            "concurrency": stored_concurrency(batch.get("concurrency")),
            "phase": phase,
            "chapters_total": len(runs),
            "chapters_completed": completed,
            "chapters_completed_with_errors": finished_with_errors,
            "chapters_failed": failed,
            "chapters_cancelled": cancelled,
            "chapters_interrupted": interrupted,
            "chapters_running": running,
            "chapters_pending": pending,
            "current_chapter": current,
            "task_total": sum(int(run.get("task_count") or 0) for run in runs),
            "task_succeeded": sum(int(run.get("succeeded_tasks") or 0) for run in runs),
            "task_partially_completed": sum(
                int(run.get("partially_completed_tasks") or 0) for run in runs
            ),
            "task_failed": sum(int(run.get("failed_tasks") or 0) for run in runs),
            "task_cancelled": task_cancelled,
            "task_validation_failures": sum(
                int(run.get("validation_failures") or 0) for run in runs
            ),
            "issue_count": sum(int(run.get("issue_count") or 0) for run in runs),
            "input_tokens": sum(int(run.get("input_tokens") or 0) for run in runs),
            "output_tokens": sum(int(run.get("output_tokens") or 0) for run in runs),
            "last_updated": updated,
            "can_cancel": phase in {"CREATED", "RUNNING"},
            "can_retry": bool(resumable),
            "retry_blocked": retry_blocked,
            "runs": [
                {
                    "run_id": run["run_id"],
                    "chapter_id": run["chapter_id"],
                    "status": run["status"],
                    "task_count": run.get("task_count", 0),
                    "succeeded_tasks": run.get("succeeded_tasks", 0),
                    "partially_completed_tasks": run.get(
                        "partially_completed_tasks", 0
                    ),
                    "failed_tasks": run.get("failed_tasks", 0),
                    "cancelled_tasks": (
                        ((run.get("manifest") or {}).get("final_task_counts") or {}).get(
                            "cancelled", 0
                        )
                        or 0
                    ),
                    "validation_failures": run.get("validation_failures", 0),
                    "issue_count": run.get("issue_count", 0),
                    "error_message": run.get("error_message"),
                    "report_path": run.get("report_path"),
                }
                for run in runs
            ],
        }

    def list_batches(
        self, project_id: str, project: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        project = project or self.projects.get_project(project_id)
        result = []
        for path in sorted(
            self._batches_dir(project_id).glob("BATCH_*.json"), reverse=True
        ):
            try:
                batch = read_json(path)
            except (OSError, ValueError):
                continue
            batch_id = batch.get("batch_id")
            if not batch_id:
                continue
            summary: dict[str, Any] = {
                "batch_id": batch_id,
                "project_id": project_id,
                "project_name": project.get("name"),
                "status": batch.get("status"),
                "phase": batch.get("status"),
                "chapter_count": len(batch.get("chapter_ids", [])),
                "run_count": len(batch.get("run_ids", [])),
                "run_ids": list(batch.get("run_ids", [])),
                "created_at": batch.get("created_at"),
                "updated_at": batch.get("updated_at"),
            }
            try:
                live = self.status(
                    project_id,
                    batch_id,
                    include_retry=False,
                    check_project=False,
                )
            except Exception:
                live = None
            if live is not None:
                summary.update(
                    {
                        "status": live.get("batch_status"),
                        "phase": live.get("phase"),
                        "chapter_count": live.get("chapters_total"),
                        "run_count": len(live.get("runs", [])),
                        "task_total": live.get("task_total"),
                        "task_succeeded": live.get("task_succeeded"),
                        "task_partially_completed": live.get(
                            "task_partially_completed"
                        ),
                        "task_failed": live.get("task_failed"),
                        "task_cancelled": live.get("task_cancelled"),
                        "issue_count": live.get("issue_count"),
                        "error_summary": self._error_summary(live),
                        "updated_at": live.get("last_updated") or summary.get(
                            "updated_at"
                        ),
                    }
                )
            result.append(summary)
        return result

    def list_all_batches(
        self, *, project_id: str | None = None, phase: str | None = None
    ) -> list[dict[str, Any]]:
        """Cross-project batch list built from live run facts."""

        if project_id:
            projects = [self.projects.get_project(project_id)]
        else:
            projects = self.projects.list_projects()
        result: list[dict[str, Any]] = []
        for project in projects:
            result.extend(self.list_batches(project["project_id"], project=project))
        if phase:
            wanted = phase.upper()
            result = [item for item in result if str(item.get("phase")) == wanted]
        result.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        return result

    @staticmethod
    def _error_summary(live: dict[str, Any]) -> str | None:
        failed = int(live.get("task_failed") or 0)
        partial = int(live.get("task_partially_completed") or 0)
        interrupted = int(live.get("chapters_interrupted") or 0)
        if live.get("phase") == "INTERRUPTED" or interrupted:
            return f"{interrupted or 1} chapter run(s) interrupted"
        if failed:
            return f"{failed} task(s) failed"
        if partial:
            return f"{partial} task(s) partially completed"
        return None


__all__ = ["ReviewBatchError", "ReviewBatchService"]
