"""Import and read historical alignment artifacts for a Stage 10 project.

The historical Stage 6/7 workspace is treated as read-only. Alignment files are
copied into the isolated product project under ``alignment/`` and hashed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..utils.hashing import sha256_file
from ..utils.paths import atomic_copy_file, atomic_write_json, ensure_dir, read_json
from .errors import FileValidationError, ProjectNotFoundError
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import utc_now

class AlignmentService:
    def __init__(self, config: RuntimeConfig, project_service: ProjectService) -> None:
        self.config = config
        self.projects = project_service

    def _alignment_dir(self, project_id: str) -> Path:
        return ensure_dir(self.config.project_alignment_dir(project_id))

    @staticmethod
    def _copy_tree(source_root: Path, target_root: Path, relative_paths: list[Path]) -> list[dict[str, str]]:
        copied: list[dict[str, str]] = []
        for relative in relative_paths:
            source = source_root / relative
            if not source.is_file():
                continue
            target = target_root / relative
            ensure_dir(target.parent)
            atomic_copy_file(source, target)
            copied.append(
                {
                    "path": str(relative).replace("\\", "/"),
                    "sha256": sha256_file(target),
                }
            )
        return copied

    def import_from_book_dir(self, project_id: str, book_dir: str | Path) -> dict[str, Any]:
        project = self.projects.get_project(project_id)
        source_book = Path(book_dir)
        if not source_book.is_dir():
            raise FileValidationError("alignment source book directory is missing")
        project_input = self.config.project_input_dir(project_id)
        for side in ("source", "target"):
            project_file = project_input / f"{side}.epub"
            book_file = source_book / "input" / f"{side}.epub"
            if not project_file.is_file() or not book_file.is_file():
                raise FileValidationError(f"{side} EPUB is missing for alignment import")
            if sha256_file(project_file) != sha256_file(book_file):
                raise FileValidationError(
                    f"{side} EPUB hash does not match the alignment source book"
                )

        relative_files: list[Path] = [Path("chapters.json")]
        for pattern in (
            "paragraphs/*.json",
            "v2/blocks/*.json",
            "v2/validation/*.json",
            "v2/results/*/*.json",
            "v2/tasks/*/*/input.json",
        ):
            relative_files.extend(
                path.relative_to(source_book / "alignment")
                for path in sorted((source_book / "alignment").glob(pattern))
                if path.is_file()
            )
        target_root = self._alignment_dir(project_id)
        copied = self._copy_tree(
            source_book / "alignment",
            target_root,
            sorted(set(relative_files), key=lambda item: str(item)),
        )
        manifest = {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "source_book_id": sha256_file(source_book / "input" / "source.epub")[:16],
            "imported_at": utc_now(),
            "source_book_dir_name": source_book.name,
            "files": copied,
            "read_only_source": True,
        }
        atomic_write_json(target_root / "alignment_import.json", manifest)
        return manifest

    def list_groups(self, project_id: str) -> list[dict[str, Any]]:
        self.projects.get_project(project_id)
        path = self.config.project_alignment_dir(project_id) / "chapters.json"
        if not path.is_file():
            raise ProjectNotFoundError("project alignment has not been imported")
        payload = read_json(path)
        return list(payload.get("groups", []))

    def get_group(self, project_id: str, chapter_id: str) -> dict[str, Any]:
        for group in self.list_groups(project_id):
            if group.get("chapter_id") == chapter_id:
                return group
        raise ProjectNotFoundError(f"alignment chapter not found: {chapter_id}")

    def get_paragraph_alignment(self, project_id: str, chapter_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        overlay_path = self.config.project_alignment_dir(project_id) / "overlay" / "manual.json"
        if overlay_path.is_file():
            overlay = read_json(overlay_path)
            chapter = overlay.get("chapters", {}).get(chapter_id)
            if chapter and chapter.get("relations"):
                groups = [
                    {
                        "alignment_id": item["alignment_id"],
                        "source_paragraph_ids": list(item.get("source_paragraph_ids", [])),
                        "target_paragraph_ids": list(item.get("target_paragraph_ids", [])),
                        "status": item.get("status", "LOW"),
                        "method": item.get("method", item.get("origin", "MANUAL")),
                        "confidence": float(item.get("confidence", 0.0)),
                        "needs_agent_alignment": item.get("status") not in {"HIGH"},
                    }
                    for item in chapter["relations"]
                ]
                index_path = self.config.project_alignment_dir(project_id) / "chapters.json"
                source_chapters: list[str] = []
                target_chapters: list[str] = []
                if index_path.is_file():
                    index = read_json(index_path)
                    for group in index.get("groups", []):
                        if str(group.get("chapter_id")) == chapter_id:
                            source_chapters = list(group.get("source_chapter_ids", []))
                            target_chapters = list(group.get("target_chapter_ids", []))
                            break
                return {
                    "schema_version": "1.0.0",
                    "alignment_version": "1.0.0",
                    "chapter_id": chapter_id,
                    "source_chapter_ids": source_chapters,
                    "target_chapter_ids": target_chapters,
                    "source_paragraph_ids": [
                        pid for item in groups for pid in item["source_paragraph_ids"]
                    ],
                    "target_paragraph_ids": [
                        pid for item in groups for pid in item["target_paragraph_ids"]
                    ],
                    "groups": groups,
                    "warnings": ["effective alignment includes manual calibration"],
                }
        path = (
            self.config.project_alignment_dir(project_id)
            / "paragraphs"
            / f"{chapter_id}.json"
        )
        if not path.is_file():
            raise ProjectNotFoundError(f"paragraph alignment not found: {chapter_id}")
        return read_json(path)

    def get_v2_validation(self, project_id: str, chapter_id: str) -> dict[str, Any] | None:
        self.projects.get_project(project_id)
        path = (
            self.config.project_alignment_dir(project_id)
            / "v2"
            / "validation"
            / f"{chapter_id}.json"
        )
        if not path.is_file():
            return None
        return read_json(path)

    def get_alignment_manifest(self, project_id: str) -> dict[str, Any] | None:
        path = self.config.project_alignment_dir(project_id) / "alignment_import.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


__all__ = ["AlignmentService"]
