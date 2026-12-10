"""Extraction service for EPUB and TXT inputs."""

from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..epub.reader import read_epub
from ..models.book import Book
from ..models.chapter import Chapter
from ..txt.reader import extract_txt_book
from ..utils.hashing import sha256_text
from ..utils.paths import atomic_write_json, read_json
from .event_log import log_event
from .errors import ExtractionError, FileValidationError, ProjectNotFoundError, redact_absolute_paths
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import ProjectDatabase, utc_now


class ExtractionService:
    def __init__(
        self,
        config: RuntimeConfig,
        project_service: ProjectService,
        app_config: AppConfig | None = None,
    ) -> None:
        self.config = config
        self.projects = project_service
        self.app_config = app_config or AppConfig.load()

    def _project_db(self, project_id: str) -> ProjectDatabase:
        return ProjectDatabase(self.config.project_db_path(project_id))

    def _epub_config(self) -> AppConfig:
        """Clamp core EPUB limits to the product runtime limits."""

        data = copy.deepcopy(self.app_config.raw)
        epub = data.setdefault("epub", {})
        limits = epub.setdefault("limits", {})
        limits["max_file_bytes"] = min(
            int(limits.get("max_file_bytes", 52_428_800)),
            self.config.max_extracted_bytes,
        )
        limits["max_total_bytes"] = min(
            int(limits.get("max_total_bytes", 536_870_912)),
            self.config.max_extracted_bytes,
        )
        return replace(self.app_config, raw=data)

    def _manifest_path(self, project_id: str) -> Path:
        return self.config.project_extracted_dir(project_id) / "extraction_manifest.json"

    def _payload_path(self, project_id: str, side: str) -> Path:
        return self.config.project_extracted_dir(project_id) / f"{side}.json"

    def _chapter_metadata(self, book: Book, chapter: Chapter, index: int) -> dict[str, Any]:
        summary = book.chapters[index] if index < len(book.chapters) else {}
        method = book.parse_report.get("segmentation_method", "UNKNOWN")
        confidence = chapter.structure_confidence
        return {
            "chapter_id": chapter.chapter_id,
            "ordinal": chapter.ordinal,
            "title": chapter.title,
            "source_files": chapter.source_files,
            "spine_indices": chapter.spine_indices,
            "paragraph_count": len(chapter.paragraphs),
            "node_type_counts": chapter.node_type_counts(),
            "detection_method": method,
            "confidence": confidence,
            "text_sha256": sha256_text(
                "\n".join(paragraph.normalized_text for paragraph in chapter.paragraphs)
            ),
        }

    def build_side(
        self,
        project_id: str,
        side: str,
        *,
        encoding: str | None = None,
        chapter_separator: str | None = None,
        paragraph_separator: str | None = None,
    ) -> dict[str, Any]:
        """Extract one side in memory without touching the active projection."""

        with self._project_db(project_id) as db:
            file_record = db.get_file(side)
        if not file_record:
            raise FileValidationError(f"no {side} file imported")
        input_path = self.config.project_input_dir(project_id) / file_record["stored_filename"]
        if not input_path.exists():
            raise FileValidationError(f"stored {side} file is missing")
        fmt = file_record["format"]
        selected_encoding = encoding or file_record.get("encoding")
        generated_at = utc_now()
        try:
            if fmt == "EPUB":
                result = read_epub(input_path, project_id, side, self._epub_config())
                book = result.book
                chapters = result.chapters
                warnings = list(result.warnings)
            elif fmt == "TXT":
                book, chapters, decoded = extract_txt_book(
                    input_path,
                    book_id=project_id,
                    side=side,
                    schema_version=self.app_config.versions.get("schema_version", "1.0.0"),
                    encoding=selected_encoding,
                    chapter_separator=chapter_separator,
                    paragraph_separator=paragraph_separator,
                    max_bytes=self.config.max_extracted_bytes,
                )
                warnings = list(decoded.warnings)
                selected_encoding = decoded.encoding
            else:
                raise ExtractionError(f"unsupported stored format: {fmt}")
        except Exception as exc:
            log_event(
                "ERROR",
                "extraction.failed",
                f"{fmt} extraction failed for {side}",
                project_id=project_id,
                stage="extraction",
                error_type=type(exc).__name__,
            )
            if isinstance(exc, (ExtractionError, FileValidationError)):
                raise
            raise ExtractionError(
                f"{fmt} extraction failed: {redact_absolute_paths(str(exc))}"
            ) from exc

        chapter_rows = []
        paragraph_rows = []
        for index, chapter in enumerate(chapters):
            chapter_rows.append(self._chapter_metadata(book, chapter, index))
            for paragraph in chapter.paragraphs:
                attributes = paragraph.source_location.attributes or {}
                paragraph_rows.append(
                    {
                        "paragraph_id": paragraph.paragraph_id,
                        "chapter_id": paragraph.chapter_id,
                        "ordinal": paragraph.ordinal,
                        "node_type": paragraph.node_type,
                        "text_preview": paragraph.normalized_text[:300],
                        "text_sha256": paragraph.source_location.text_sha256,
                        "char_start": attributes.get("char_start"),
                        "char_end": attributes.get("char_end"),
                        "locator": paragraph.source_location.to_dict(),
                    }
                )
        summary = {
            "side": side,
            "format": fmt,
            "source_sha256": file_record["sha256"],
            "encoding": selected_encoding,
            "chapter_count": len(chapters),
            "formal_chapter_count": sum(
                1 for chapter in chapters if chapter.is_formal_chapter
            ),
            "non_formal_chapter_count": sum(
                1 for chapter in chapters if not chapter.is_formal_chapter
            ),
            "paragraph_count": len(paragraph_rows),
            "generated_at": generated_at,
            "parser_version": book.parser_version,
            "warnings": warnings,
        }
        payload = {
            "schema_version": self.app_config.versions.get("schema_version", "1.0.0"),
            "book": book.to_dict(),
            "chapters": [chapter.to_dict() for chapter in chapters],
            "extraction": summary,
        }
        return {
            "project_id": project_id,
            "side": side,
            "format": fmt,
            "payload": payload,
            "chapter_rows": chapter_rows,
            "paragraph_rows": paragraph_rows,
            "summary": summary,
            "warnings": warnings,
        }

    def _extract_side(
        self,
        project_id: str,
        side: str,
        *,
        encoding: str | None = None,
        chapter_separator: str | None = None,
        paragraph_separator: str | None = None,
    ) -> dict[str, Any]:
        built = self.build_side(
            project_id,
            side,
            encoding=encoding,
            chapter_separator=chapter_separator,
            paragraph_separator=paragraph_separator,
        )
        summary = built["summary"]
        extracted_dir = self.config.project_extracted_dir(project_id)
        extracted_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self._payload_path(project_id, side), built["payload"])
        with self._project_db(project_id) as db:
            db.replace_extraction(
                side,
                chapters=built["chapter_rows"],
                paragraphs=built["paragraph_rows"],
                summary=summary,
                status="EXTRACTED",
            )
        manifest_path = self._manifest_path(project_id)
        manifest = read_json(manifest_path) if manifest_path.exists() else {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "sides": {},
        }
        manifest["project_id"] = project_id
        manifest["updated_at"] = summary["generated_at"]
        manifest.setdefault("sides", {})[side] = summary
        atomic_write_json(manifest_path, manifest)
        self.projects.refresh_status(project_id)
        log_event(
            "INFO",
            "extraction.side.completed",
            f"Extracted {side} book",
            project_id=project_id,
            stage="extraction",
            details={
                "side": side,
                "format": summary["format"],
                "chapters": summary["chapter_count"],
                "paragraphs": summary["paragraph_count"],
                "warnings": len(built["warnings"]),
            },
        )
        return summary

    def extract(
        self,
        project_id: str,
        side: str | None = None,
        *,
        encoding: str | None = None,
        chapter_separator: str | None = None,
        paragraph_separator: str | None = None,
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        sides = [side] if side else ["source", "target"]
        log_event(
            "INFO",
            "extraction.started",
            "Chapter/paragraph extraction started",
            project_id=project_id,
            stage="extraction",
            details={"sides": sides},
        )
        results = {}
        for current in sides:
            if current not in {"source", "target"}:
                raise FileValidationError("side must be 'source' or 'target'")
            with self._project_db(project_id) as db:
                if db.get_file(current) is None:
                    if side:
                        raise FileValidationError(f"no {current} file imported")
                    continue
            results[current] = self._extract_side(
                project_id,
                current,
                encoding=encoding,
                chapter_separator=chapter_separator,
                paragraph_separator=paragraph_separator,
            )
        if not results:
            raise FileValidationError("no files available for extraction")
        return {"project_id": project_id, "sides": results}

    def get_extraction(self, project_id: str, side: str | None = None) -> dict[str, Any]:
        self.projects.get_project(project_id)
        sides = [side] if side else ["source", "target"]
        result = {}
        with self._project_db(project_id) as db:
            for current in sides:
                if current not in {"source", "target"}:
                    raise FileValidationError("side must be 'source' or 'target'")
                item = db.get_extraction(current)
                if item:
                    chapters = db.get_chapters(current)
                    payload_path = self._payload_path(project_id, current)
                    if payload_path.is_file():
                        payload = read_json(payload_path)
                        structure = {
                            str(chapter.get("chapter_id")): chapter
                            for chapter in payload.get("chapters", [])
                        }
                        for chapter in chapters:
                            source = structure.get(str(chapter.get("chapter_id")), {})
                            for key in (
                                "structure_type",
                                "structure_confidence",
                                "structure_evidence",
                                "is_formal_chapter",
                                "part_label",
                                "toc_node_id",
                                "toc_label",
                            ):
                                if key in source:
                                    chapter[key] = source[key]
                        book = payload.get("book") or {}
                        parse_report = book.get("parse_report") or {}
                        item["structure"] = parse_report.get("structure") or {}
                        item["navigation"] = book.get("navigation") or []
                    item["chapters"] = chapters
                result[current] = item
        return {"project_id": project_id, "sides": result}

    def get_paragraphs(
        self, project_id: str, side: str, chapter_id: str | None = None
    ) -> list[dict[str, Any]]:
        self.projects.get_project(project_id)
        with self._project_db(project_id) as db:
            return db.get_paragraphs(side, chapter_id)

    def load_extracted(self, project_id: str, side: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        path = self._payload_path(project_id, side)
        if not path.exists():
            raise ProjectNotFoundError(f"{side} extraction is not available")
        return read_json(path)


__all__ = ["ExtractionService"]
