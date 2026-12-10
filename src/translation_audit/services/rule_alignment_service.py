"""Product-level rule-based chapter and paragraph alignment.

This service reuses the Stage 6 structural alignment matchers
(``alignment.chapter_matcher`` and ``alignment.paragraph_matcher``) but reads
the extracted book data stored by the Stage 10/12 product project. Results are
written to the same ``alignment/`` layout that the audit Run builder already
consumes, so a project imported through the browser can move from extraction to
alignment without any historical Stage 6/7 workspace.
"""

from __future__ import annotations

import logging
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..alignment.alignment_validator import (
    validate_chapter_alignment,
    validate_paragraph_alignment,
)
from ..alignment.chapter_matcher import match_chapters
from ..alignment.global_aligner import align_paragraphs_global
from ..alignment.paragraph_matcher import align_paragraphs
from ..config import AppConfig
from ..models.alignment import (
    ChapterAlignmentIndex,
    ChapterRelation,
    MatchStatus,
    ParagraphAlignment,
)
from ..models.book import Book
from ..models.chapter import Chapter
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from .errors import ExtractionError, ProjectNotFoundError
from .event_log import log_event
from .extraction_service import ExtractionService
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import ProjectDatabase, utc_now

LOGGER = logging.getLogger(__name__)


class RuleAlignmentService:
    def __init__(
        self,
        config: RuntimeConfig,
        project_service: ProjectService,
        extraction_service: ExtractionService,
        app_config: AppConfig | None = None,
    ) -> None:
        self.config = config
        self.projects = project_service
        self.extraction = extraction_service
        self.app_config = app_config or AppConfig.load()
        self._lock = threading.Lock()
        self._running: set[str] = set()

    def _alignment_dir(self, project_id: str) -> Path:
        return ensure_dir(self.config.project_alignment_dir(project_id))

    def _stats_path(self, project_id: str) -> Path:
        return self.config.project_alignment_dir(project_id) / "alignment_stats.json"

    def _job_path(self, project_id: str) -> Path:
        return self.config.project_alignment_dir(project_id) / "alignment_job.json"

    def _archive_stale_alignment(self, project_id: str) -> str | None:
        alignment_dir = self.config.project_alignment_dir(project_id)
        marker = alignment_dir / "stale.json"
        if not marker.is_file() or not (alignment_dir / "chapters.json").is_file():
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        destination = alignment_dir / "history" / stamp
        destination.mkdir(parents=True, exist_ok=True)
        for name in ("chapters.json", "alignment_stats.json", "alignment_job.json"):
            source = alignment_dir / name
            if source.is_file():
                shutil.copy2(source, destination / name)
        paragraphs = alignment_dir / "paragraphs"
        if paragraphs.is_dir():
            shutil.copytree(paragraphs, destination / "paragraphs")
        shutil.copy2(marker, destination / "stale.json")
        return str(destination.relative_to(alignment_dir))

    def _write_compatibility(self, project_id: str, archived: str | None) -> None:
        state = {}
        with ProjectDatabase(self.config.project_db_path(project_id)) as db:
            for side in ("source", "target"):
                version = db.get_active_extraction_version(project_id, side)
                state[side] = (
                    {
                        "version_id": version.get("version_id"),
                        "version_number": version.get("version_number"),
                        "result_sha256": version.get("result_sha256"),
                    }
                    if version
                    else None
                )
        atomic_write_json(
            self.config.project_alignment_dir(project_id) / "compatibility.json",
            {
                "schema_version": "1.0.0",
                "project_id": project_id,
                "generated_at": utc_now(),
                "extraction_versions": state,
                "archived_previous_alignment": archived,
                "formal_chapters_only": True,
            },
        )

    @staticmethod
    def _load_side(payload: dict[str, Any]) -> tuple[Book, list[Chapter]]:
        if "book" not in payload or "chapters" not in payload:
            raise ExtractionError("extraction payload is incomplete")
        book = Book.from_dict(payload["book"])
        chapters = [Chapter.from_dict(item) for item in payload["chapters"]]
        return book, chapters

    @staticmethod
    def _paragraph_group_counts(alignment: ParagraphAlignment) -> dict[str, int]:
        groups = alignment.groups
        return {
            "group_count": len(groups),
            "matched_group_count": sum(1 for group in groups if group.is_matched),
            "unmatched_source": sum(
                1 for group in groups if group.status == MatchStatus.UNMATCHED_SOURCE
            ),
            "unmatched_target": sum(
                1 for group in groups if group.status == MatchStatus.UNMATCHED_TARGET
            ),
            "one_to_many": sum(
                1
                for group in groups
                if len(group.source_paragraph_ids) == 1 and len(group.target_paragraph_ids) > 1
            ),
            "many_to_one": sum(
                1
                for group in groups
                if len(group.source_paragraph_ids) > 1 and len(group.target_paragraph_ids) == 1
            ),
            "ai_candidate_groups": sum(1 for group in groups if group.needs_agent_alignment),
        }

    def _build_stats(
        self,
        project_id: str,
        index: ChapterAlignmentIndex,
        alignments: dict[str, ParagraphAlignment],
    ) -> dict[str, Any]:
        groups = [group for alignment in alignments.values() for group in alignment.groups]
        matched = [group for group in groups if group.is_matched]
        total_source = sum(len(alignment.source_paragraph_ids) for alignment in alignments.values())
        total_target = sum(len(alignment.target_paragraph_ids) for alignment in alignments.values())
        matched_source = len({pid for group in matched for pid in group.source_paragraph_ids})
        matched_target = len({pid for group in matched for pid in group.target_paragraph_ids})
        chapter_rows: list[dict[str, Any]] = []
        for group in index.groups:
            alignment = alignments.get(group.chapter_id)
            counts = self._paragraph_group_counts(alignment) if alignment else {}
            chapter_rows.append(
                {
                    "chapter_id": group.chapter_id,
                    "source_chapter_ids": list(group.source_chapter_ids),
                    "target_chapter_ids": list(group.target_chapter_ids),
                    "relation": group.relation,
                    "status": group.status,
                    "confidence": round(float(group.confidence), 6),
                    "method": group.method,
                    "needs_agent_alignment": bool(group.needs_agent_alignment),
                    "source_paragraph_count": (
                        len(alignment.source_paragraph_ids) if alignment else 0
                    ),
                    "target_paragraph_count": (
                        len(alignment.target_paragraph_ids) if alignment else 0
                    ),
                    **counts,
                }
            )
        quality_counts: dict[str, int] = {}
        anomaly_counts: dict[str, int] = {}
        repaired_window_count = 0
        ai_review_window_count = 0
        for alignment in alignments.values():
            report = alignment.quality_report or {}
            for key, value in (report.get("quality_counts") or {}).items():
                quality_counts[key] = quality_counts.get(key, 0) + int(value)
            for key, value in (report.get("anomaly_counts") or {}).items():
                anomaly_counts[key] = anomaly_counts.get(key, 0) + int(value)
            repaired_window_count += len(report.get("repaired_windows") or [])
            ai_review_window_count += int(report.get("ai_review_windows") or 0)
        return {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "generated_at": utc_now(),
            "engine": "GLOBAL_SEMANTIC_V2",
            "quality_counts": quality_counts,
            "anomaly_counts": anomaly_counts,
            "anomaly_count": sum(anomaly_counts.values()),
            "repaired_window_count": repaired_window_count,
            "ai_review_window_count": ai_review_window_count,
            "calibration_version": "UNCALIBRATED_STRUCTURAL_V2",
            "chapter_group_count": len(index.groups),
            "matched_chapter_groups": sum(
                1
                for group in index.groups
                if group.source_chapter_ids and group.target_chapter_ids
            ),
            "unmatched_source_chapters": len(index.unmatched_source),
            "unmatched_target_chapters": len(index.unmatched_target),
            "one_to_many_chapter_groups": sum(
                1 for group in index.groups if group.relation == ChapterRelation.ONE_TO_MANY
            ),
            "many_to_one_chapter_groups": sum(
                1 for group in index.groups if group.relation == ChapterRelation.MANY_TO_ONE
            ),
            "chapter_groups_needing_agent_alignment": sum(
                1 for group in index.groups if group.needs_agent_alignment
            ),
            "source_paragraph_count": total_source,
            "target_paragraph_count": total_target,
            "paragraph_group_count": len(groups),
            "matched_paragraph_groups": len(matched),
            "matched_source_paragraphs": matched_source,
            "matched_target_paragraphs": matched_target,
            "unmatched_source_paragraphs": sum(
                1 for group in groups if group.status == MatchStatus.UNMATCHED_SOURCE
            ),
            "unmatched_target_paragraphs": sum(
                1 for group in groups if group.status == MatchStatus.UNMATCHED_TARGET
            ),
            "one_to_many_paragraph_groups": sum(
                1
                for group in groups
                if len(group.source_paragraph_ids) == 1 and len(group.target_paragraph_ids) > 1
            ),
            "many_to_one_paragraph_groups": sum(
                1
                for group in groups
                if len(group.source_paragraph_ids) > 1 and len(group.target_paragraph_ids) == 1
            ),
            "rule_coverage": round(matched_source / total_source, 6) if total_source else 0.0,
            "ai_candidate_paragraph_groups": sum(
                1 for group in groups if group.needs_agent_alignment
            ),
            "chapters": chapter_rows,
            "warnings": list(index.warnings),
        }

    def run(
        self,
        project_id: str,
        *,
        progress: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        archived = self._archive_stale_alignment(project_id)
        source_payload = self.extraction.load_extracted(project_id, "source")
        target_payload = self.extraction.load_extracted(project_id, "target")
        source_book, source_all = self._load_side(source_payload)
        target_book, target_all = self._load_side(target_payload)
        source_chapters = [item for item in source_all if item.is_formal_chapter]
        target_chapters = [item for item in target_all if item.is_formal_chapter]
        excluded_source = len(source_all) - len(source_chapters)
        excluded_target = len(target_all) - len(target_chapters)
        if not source_chapters or not target_chapters:
            raise ExtractionError(
                "both sides need formal body chapters before alignment"
            )

        index = match_chapters(
            source_book,
            target_book,
            source_chapters,
            target_chapters,
            self.app_config,
        )
        chapter_check = validate_chapter_alignment(
            index, source_chapters, target_chapters, self.app_config
        )
        if not chapter_check["valid"]:
            raise ExtractionError(
                "chapter alignment validation failed: "
                + "; ".join(chapter_check["errors"][:5])
            )
        if excluded_source or excluded_target:
            index.warnings.append(
                "non-formal structural chapters excluded from rule alignment: "
                f"source={excluded_source}, target={excluded_target}"
            )

        source_map = {chapter.chapter_id: chapter for chapter in source_chapters}
        target_map = {chapter.chapter_id: chapter for chapter in target_chapters}
        alignment_dir = self._alignment_dir(project_id)
        paragraphs_dir = ensure_dir(alignment_dir / "paragraphs")
        atomic_write_json(alignment_dir / "chapters.json", index.to_dict())

        alignments: dict[str, ParagraphAlignment] = {}
        produced: set[str] = set()
        total_groups = sum(
            1 for group in index.groups if group.source_chapter_ids and group.target_chapter_ids
        )
        completed = 0
        for group in index.groups:
            if not group.source_chapter_ids or not group.target_chapter_ids:
                continue
            source_group = [source_map[cid] for cid in group.source_chapter_ids]
            target_group = [target_map[cid] for cid in group.target_chapter_ids]
            engine = str(
                self.app_config.get(
                    "matching.paragraph.engine", "STRUCTURE_SEQUENCE_DP"
                )
            )
            if engine == "GLOBAL_SEMANTIC_V2":
                alignment = align_paragraphs_global(
                    group,
                    source_group,
                    target_group,
                    self.app_config,
                )
            else:
                alignment = align_paragraphs(
                    group,
                    source_group,
                    target_group,
                    self.app_config,
                )
            paragraph_check = validate_paragraph_alignment(
                alignment, source_group, target_group, self.app_config
            )
            if not paragraph_check["valid"]:
                raise ExtractionError(
                    f"paragraph alignment validation failed for {group.chapter_id}: "
                    + "; ".join(paragraph_check["errors"][:5])
                )
            path = paragraphs_dir / f"{group.chapter_id}.json"
            atomic_write_json(path, alignment.to_dict())
            alignments[group.chapter_id] = alignment
            produced.add(path.name)
            completed += 1
            if progress is not None:
                progress(completed, total_groups)

        for existing in paragraphs_dir.glob("CH*.json"):
            if existing.name not in produced:
                LOGGER.warning("removing stale paragraph alignment file: %s", existing)
                existing.unlink()

        stats = self._build_stats(project_id, index, alignments)
        stats["formal_chapters_only"] = True
        stats["non_formal_chapters_excluded"] = {
            "source": excluded_source,
            "target": excluded_target,
        }
        atomic_write_json(self._stats_path(project_id), stats)
        marker = self.config.project_alignment_dir(project_id) / "stale.json"
        marker.unlink(missing_ok=True)
        self._write_compatibility(project_id, archived)
        return stats

    def start(self, project_id: str) -> dict[str, Any]:
        """Run rule alignment in a background thread and return the job state."""

        self.projects.get_project(project_id)
        with self._lock:
            if project_id in self._running:
                return self.job_status(project_id)
            self._running.add(project_id)
        job = {
            "project_id": project_id,
            "status": "RUNNING",
            "started_at": utc_now(),
            "finished_at": None,
            "chapters_done": 0,
            "chapters_total": 0,
            "error": None,
        }
        atomic_write_json(self._job_path(project_id), job)
        log_event(
            "INFO",
            "alignment.rule.started",
            "Rule alignment started",
            project_id=project_id,
            stage="alignment",
        )

        def progress(done: int, total: int) -> None:
            current = dict(job)
            current.update({"chapters_done": done, "chapters_total": total})
            atomic_write_json(self._job_path(project_id), current)

        def worker() -> None:
            try:
                stats = self.run(project_id, progress=progress)
                final = dict(job)
                final.update(
                    {
                        "status": "DONE",
                        "finished_at": utc_now(),
                        "chapters_done": stats.get("matched_chapter_groups", 0),
                        "chapters_total": stats.get("matched_chapter_groups", 0),
                        "stats": stats,
                    }
                )
                atomic_write_json(self._job_path(project_id), final)
                log_event(
                    "INFO",
                    "alignment.rule.completed",
                    "Rule alignment completed",
                    project_id=project_id,
                    stage="alignment",
                    details={
                        "chapter_groups": stats.get("chapter_group_count"),
                        "paragraph_groups": stats.get("paragraph_group_count"),
                        "rule_coverage": stats.get("rule_coverage"),
                    },
                )
            except Exception as exc:  # background job must always record failure
                final = dict(job)
                final.update(
                    {
                        "status": "FAILED",
                        "finished_at": utc_now(),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                atomic_write_json(self._job_path(project_id), final)
                log_event(
                    "ERROR",
                    "alignment.rule.failed",
                    "Rule alignment failed",
                    project_id=project_id,
                    stage="alignment",
                    error_type=type(exc).__name__,
                )
            finally:
                with self._lock:
                    self._running.discard(project_id)

        threading.Thread(
            target=worker,
            name=f"rule-alignment-{project_id}",
            daemon=True,
        ).start()
        return self.job_status(project_id)

    def job_status(self, project_id: str) -> dict[str, Any]:
        path = self._job_path(project_id)
        if path.is_file():
            return read_json(path)
        if self.is_aligned(project_id):
            return {
                "project_id": project_id,
                "status": "DONE",
                "chapters_done": 0,
                "chapters_total": 0,
            }
        return {
            "project_id": project_id,
            "status": "IDLE",
            "chapters_done": 0,
            "chapters_total": 0,
        }

    def stale_marker(self, project_id: str) -> dict[str, Any] | None:
        path = self.config.project_alignment_dir(project_id) / "stale.json"
        return read_json(path) if path.is_file() else None

    def stats(self, project_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        path = self._stats_path(project_id)
        job = self.job_status(project_id)
        if not path.is_file():
            return {
                "project_id": project_id,
                "status": job.get("status", "NOT_RUN"),
                "stale": self.stale_marker(project_id),
                "job": job,
                "message": "rule alignment has not been run for this project",
            }
        payload = read_json(path)
        stale = self.stale_marker(project_id)
        payload["status"] = "STALE" if stale else "ALIGNED"
        payload["stale"] = stale
        payload["job"] = job
        return payload

    def is_aligned(self, project_id: str) -> bool:
        return (
            (self.config.project_alignment_dir(project_id) / "chapters.json").is_file()
            and (self.config.project_alignment_dir(project_id) / "alignment_stats.json").is_file()
        )


__all__ = ["RuleAlignmentService"]
