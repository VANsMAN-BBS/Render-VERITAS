"""Rebuild task status from durable files after interruption."""

from __future__ import annotations

import logging
from typing import Any

from ..config import AppConfig, Project
from ..models.alignment import ChapterAlignment
from ..models.task import ChapterStatus
from ..utils.paths import read_json
from .review_manager import review_summary
from .state_manager import load_status_file
from .task_manager import TaskManager

LOGGER = logging.getLogger(__name__)


def _read_json(path: Any) -> dict[str, Any] | None:
    try:
        value = read_json(path)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def run_recovery(project: Project, config: AppConfig) -> dict[str, Any]:
    """Derive status from package, agent result and verification files."""

    if not project.path.chapter_alignment_index.exists():
        raise FileNotFoundError("alignment has not been built; cannot recover chapter tasks")
    index = read_json(project.path.chapter_alignment_index)
    groups = [ChapterAlignment.from_dict(item) for item in index.get("groups", [])]
    actions: list[dict[str, Any]] = []
    with TaskManager(project, config) as manager:
        for group in groups:
            record = manager.get_or_create(
                group.chapter_id, group.source_chapter_ids, group.target_chapter_ids
            )
            task_dir = project.path.task_dir(group.chapter_id)
            manifest_path = task_dir / "task_manifest.json"
            result_path = task_dir / "agent_result.json"
            verification_path = task_dir / "verification.json"
            report_path = task_dir / "report.md"
            previous = (record.status, record.package_status, record.validation_status)
            if not group.source_chapter_ids or not group.target_chapter_ids:
                record.status = ChapterStatus.NEEDS_REVIEW
                record.package_status = "NOT_APPLICABLE"
                action = "unmatched chapter group retained for review"
            elif not manifest_path.exists():
                record.package_status = "NOT_BUILT"
                if record.status == ChapterStatus.VERIFIED:
                    record.status = ChapterStatus.NEEDS_REVIEW
                action = "package missing"
            else:
                manifest = _read_json(manifest_path)
                record.package_status = str(
                    (manifest or {}).get("package_status", "BUILT")
                )
                if not result_path.exists():
                    if record.status not in {ChapterStatus.PENDING, ChapterStatus.FAILED}:
                        record.status = ChapterStatus.PENDING
                    action = "package present; waiting for agent result"
                else:
                    verification = _read_json(verification_path)
                    if verification is not None:
                        completion = str(verification.get("completion_status", "NEEDS_REVIEW"))
                        record.validation_status = {
                            "VERIFIED": "PASS",
                            "NEEDS_REVIEW": "PASS_WITH_PENDING_REVIEW",
                            "INCOMPLETE": "INCOMPLETE",
                            "FAILED": "FAILED",
                        }.get(completion, "UNKNOWN")
                        record.status = {
                            "VERIFIED": ChapterStatus.VERIFIED,
                            "NEEDS_REVIEW": ChapterStatus.NEEDS_REVIEW,
                            "INCOMPLETE": ChapterStatus.PARTIAL,
                            "FAILED": ChapterStatus.FAILED,
                        }.get(completion, ChapterStatus.NEEDS_REVIEW)
                        result = _read_json(result_path)
                        if result is not None:
                            summary = review_summary(project, config, group, result)
                            record.verification_status = str(summary["status"])
                        action = "verification file restored state"
                    else:
                        record.status = ChapterStatus.PROCESSING
                        record.validation_status = "NOT_RUN"
                        action = "agent result present; validation pending"
            if report_path.exists():
                record.report_status = "GENERATED"
            if (record.status, record.package_status, record.validation_status) != previous:
                manager.save(
                    record,
                    reason=f"recovery: {action}",
                    force=True,
                )
                actions.append(
                    {
                        "chapter_id": group.chapter_id,
                        "action": action,
                        "status": record.status,
                    }
                )
        counts = manager.counts()
    return {"book_id": project.book_id, "actions": actions, "counts": counts}
