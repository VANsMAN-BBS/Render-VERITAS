"""High-level task state transitions backed by SQLite and JSON."""

from __future__ import annotations

import logging
from typing import Any

from ..config import AppConfig, Project, utc_now
from ..models.task import ChapterStatus, TaskRecord
from ..utils.ids import make_task_id
from ..utils.paths import atomic_write_json, read_json
from .state_manager import (
    StateError,
    StateManager,
    load_status_file,
    write_status_file,
)

LOGGER = logging.getLogger(__name__)

_ALLOWED: dict[str, set[str]] = {
    ChapterStatus.PENDING: {
        ChapterStatus.PROCESSING,
        ChapterStatus.COMPLETED,
        ChapterStatus.FAILED,
        ChapterStatus.NEEDS_REVIEW,
    },
    ChapterStatus.PROCESSING: {
        ChapterStatus.COMPLETED,
        ChapterStatus.PARTIAL,
        ChapterStatus.FAILED,
        ChapterStatus.NEEDS_REVIEW,
        ChapterStatus.VERIFIED,
    },
    ChapterStatus.COMPLETED: {
        ChapterStatus.PARTIAL,
        ChapterStatus.FAILED,
        ChapterStatus.NEEDS_REVIEW,
        ChapterStatus.VERIFIED,
    },
    ChapterStatus.PARTIAL: {
        ChapterStatus.PROCESSING,
        ChapterStatus.COMPLETED,
        ChapterStatus.FAILED,
        ChapterStatus.NEEDS_REVIEW,
        ChapterStatus.VERIFIED,
    },
    ChapterStatus.FAILED: {
        ChapterStatus.PENDING,
        ChapterStatus.PROCESSING,
        ChapterStatus.PARTIAL,
        ChapterStatus.NEEDS_REVIEW,
    },
    ChapterStatus.NEEDS_REVIEW: {
        ChapterStatus.PROCESSING,
        ChapterStatus.PARTIAL,
        ChapterStatus.COMPLETED,
        ChapterStatus.FAILED,
        ChapterStatus.VERIFIED,
    },
    ChapterStatus.VERIFIED: {
        ChapterStatus.PROCESSING,
        ChapterStatus.NEEDS_REVIEW,
        ChapterStatus.FAILED,
    },
}


class TaskManager:
    def __init__(self, project: Project, config: AppConfig) -> None:
        self.project = project
        self.config = config
        self.state = StateManager(project.path.state_db)

    def close(self) -> None:
        self.state.close()

    def __enter__(self) -> "TaskManager":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def get(self, chapter_id: str) -> TaskRecord | None:
        file_record = load_status_file(self.project, chapter_id)
        db_record = self.state.get(chapter_id)
        if file_record is not None:
            return file_record
        return db_record

    def get_or_create(
        self,
        chapter_id: str,
        source_chapter_ids: list[str],
        target_chapter_ids: list[str],
    ) -> TaskRecord:
        existing = self.get(chapter_id)
        if existing is not None:
            existing.source_chapter_ids = list(source_chapter_ids)
            existing.target_chapter_ids = list(target_chapter_ids)
            existing.task_id = make_task_id(chapter_id)
            return existing
        record = TaskRecord(
            chapter_id=chapter_id,
            task_id=make_task_id(chapter_id),
            source_chapter_ids=list(source_chapter_ids),
            target_chapter_ids=list(target_chapter_ids),
            status=ChapterStatus.PENDING,
            package_status="NOT_BUILT",
            updated_at=utc_now(),
            history=[],
        )
        self.save(record, reason="task state created", force=True)
        return record

    def save(self, record: TaskRecord, *, reason: str, force: bool = False) -> TaskRecord:
        previous = self.get(record.chapter_id)
        if previous is not None and previous.status != record.status and not force:
            allowed = _ALLOWED.get(previous.status, set())
            if record.status not in allowed:
                raise StateError(
                    f"illegal task status transition for {record.chapter_id}: "
                    f"{previous.status} -> {record.status}"
                )
        record.updated_at = utc_now()
        changed = previous is None or any(
            getattr(previous, field) != getattr(record, field)
            for field in (
                "status",
                "package_status",
                "validation_status",
                "verification_status",
                "report_status",
                "input_sha256",
                "result_sha256",
                "error",
                "metadata",
            )
        )
        if changed:
            record.history.append(
                {
                    "from": previous.status if previous else None,
                    "status": record.status,
                    "at": record.updated_at,
                    "reason": reason,
                }
            )
            record.history = record.history[-200:]
        write_status_file(self.project, record)
        self._sync_manifest_status(record)
        self.state.upsert(record, event_detail=reason)
        LOGGER.debug(
            "task=%s chapter=%s status=%s reason=%s",
            record.task_id,
            record.chapter_id,
            record.status,
            reason,
        )
        return record

    def _sync_manifest_status(self, record: TaskRecord) -> None:
        """Keep the agent-facing manifest status in step with status.json."""

        path = self.project.path.task_file(record.chapter_id, "task_manifest.json")
        if not path.exists():
            return
        try:
            manifest = read_json(path)
        except (OSError, ValueError) as exc:
            LOGGER.warning(
                "task=%s chapter=%s could not refresh task manifest status: %s",
                record.task_id,
                record.chapter_id,
                exc,
            )
            return
        if not isinstance(manifest, dict):
            return
        manifest["status"] = record.status
        manifest["package_status"] = record.package_status
        manifest["updated_at"] = record.updated_at
        manifest["verification_status"] = record.verification_status
        atomic_write_json(path, manifest)

    def update(
        self,
        chapter_id: str,
        *,
        status: str | None = None,
        reason: str,
        force: bool = False,
        **fields: Any,
    ) -> TaskRecord:
        record = self.get(chapter_id)
        if record is None:
            raise StateError(f"task state not found for chapter {chapter_id}")
        if status is not None:
            record.status = status
        for key, value in fields.items():
            if not hasattr(record, key):
                raise StateError(f"unknown task field: {key}")
            setattr(record, key, value)
        return self.save(record, reason=reason, force=force)

    def list_records(self) -> list[TaskRecord]:
        return self.state.list()

    def counts(self) -> dict[str, int]:
        return self.state.counts()

    def events(self, chapter_id: str) -> list[dict[str, Any]]:
        return self.state.events(chapter_id)

    def set_package_status(
        self,
        chapter_id: str,
        package_status: str,
        *,
        input_sha256: str | None = None,
        reason: str,
        needs_review: bool = False,
    ) -> TaskRecord:
        status = ChapterStatus.NEEDS_REVIEW if needs_review else None
        record = self.get(chapter_id)
        if record is None:
            raise StateError(f"task state not found for chapter {chapter_id}")
        record.package_status = package_status
        if input_sha256 is not None:
            record.input_sha256 = input_sha256
        if status is not None:
            record.status = status
        return self.save(record, reason=reason, force=True)

    def mark_result_imported(self, chapter_id: str, result_sha256: str, reason: str) -> TaskRecord:
        record = self.get(chapter_id)
        if record is None:
            raise StateError(f"task state not found for chapter {chapter_id}")
        record.result_sha256 = result_sha256
        record.validation_status = "NOT_RUN"
        record.report_status = "NOT_GENERATED"
        record.status = ChapterStatus.PROCESSING
        return self.save(record, reason=reason, force=True)

    def mark_validation(
        self,
        chapter_id: str,
        validation_status: str,
        *,
        status: str,
        reason: str,
        error: str | None = None,
    ) -> TaskRecord:
        record = self.get(chapter_id)
        if record is None:
            raise StateError(f"task state not found for chapter {chapter_id}")
        record.validation_status = validation_status
        record.error = error
        record.status = status
        return self.save(record, reason=reason, force=True)

    def mark_verification(self, chapter_id: str, verification_status: str, reason: str) -> TaskRecord:
        record = self.get(chapter_id)
        if record is None:
            raise StateError(f"task state not found for chapter {chapter_id}")
        record.verification_status = verification_status
        return self.save(record, reason=reason, force=True)

    def mark_report(self, chapter_id: str, report_status: str, reason: str) -> TaskRecord:
        record = self.get(chapter_id)
        if record is None:
            raise StateError(f"task state not found for chapter {chapter_id}")
        record.report_status = report_status
        return self.save(record, reason=reason, force=True)
