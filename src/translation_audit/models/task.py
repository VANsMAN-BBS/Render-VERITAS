"""Task state model shared by SQLite and JSON status files."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ChapterStatus:
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    VERIFIED = "VERIFIED"

    ALL = {PENDING, PROCESSING, COMPLETED, PARTIAL, FAILED, NEEDS_REVIEW, VERIFIED}
    TERMINAL = {VERIFIED}


@dataclass
class TaskRecord:
    chapter_id: str
    task_id: str
    source_chapter_ids: list[str]
    target_chapter_ids: list[str]
    status: str = ChapterStatus.PENDING
    package_status: str = "NOT_BUILT"
    validation_status: str = "NOT_RUN"
    verification_status: str = "NOT_REQUIRED"
    report_status: str = "NOT_GENERATED"
    input_sha256: str | None = None
    result_sha256: str | None = None
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id,
            "task_id": self.task_id,
            "source_chapter_ids": list(self.source_chapter_ids),
            "target_chapter_ids": list(self.target_chapter_ids),
            "status": self.status,
            "package_status": self.package_status,
            "validation_status": self.validation_status,
            "verification_status": self.verification_status,
            "report_status": self.report_status,
            "input_sha256": self.input_sha256,
            "result_sha256": self.result_sha256,
            "error": self.error,
            "metadata": dict(self.metadata),
            "updated_at": self.updated_at,
            "history": list(self.history),
        }
