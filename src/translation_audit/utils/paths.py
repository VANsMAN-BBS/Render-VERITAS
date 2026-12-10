"""Path safety, atomic file writes and project layout helpers."""

from __future__ import annotations

import json
import os
import posixpath
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote


class PathSafetyError(ValueError):
    """Raised when an archive or workspace path is unsafe."""


def normalize_zip_path(name: str) -> str:
    """Return a canonical, safe EPUB-internal POSIX path.

    Backslashes are treated as path separators for compatibility with
    malformed-but-common archives. Absolute paths, drive letters, empty
    segments and parent traversal are rejected.
    """

    if not isinstance(name, str) or not name or "\x00" in name:
        raise PathSafetyError(f"invalid empty or NUL-containing ZIP path: {name!r}")
    candidate = name.replace("\\", "/")
    if candidate.startswith("/"):
        raise PathSafetyError(f"absolute ZIP path rejected: {name!r}")
    if len(candidate) >= 2 and candidate[1] == ":":
        raise PathSafetyError(f"drive-letter ZIP path rejected: {name!r}")
    decoded = unquote(candidate)
    normalized = posixpath.normpath(decoded)
    if normalized in ("", ".") or normalized.startswith("../") or normalized == "..":
        raise PathSafetyError(f"path traversal rejected: {name!r}")
    if any(part in ("", ".", "..") for part in PurePosixPath(normalized).parts):
        raise PathSafetyError(f"unsafe path segment rejected: {name!r}")
    return normalized


def resolve_relative(base_dir: str, href: str) -> tuple[str, str | None]:
    """Resolve a manifest/navigation href relative to an archive directory.

    Returns ``(archive_path, fragment)``. Query strings are removed and both
    path and fragment are percent-decoded. The resulting archive path is
    validated but never written to disk.
    """

    raw_path, _, fragment = href.partition("#")
    raw_path = raw_path.split("?", 1)[0]
    if not raw_path:
        raise PathSafetyError(f"empty href path: {href!r}")
    combined = posixpath.join(base_dir, unquote(raw_path)) if base_dir else unquote(raw_path)
    path = normalize_zip_path(combined)
    return path, unquote(fragment) if fragment else None


def safe_child(root: Path, *parts: str) -> Path:
    """Join *parts* beneath *root* and reject escape attempts."""

    root_resolved = root.resolve()
    target = root_resolved.joinpath(*parts).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError as exc:
        raise PathSafetyError(f"path escapes workspace root: {target}") from exc
    return target


def ensure_dir(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def atomic_write_bytes(path: str | Path, data: bytes) -> Path:
    """Write bytes with a same-directory temporary file and atomic replace."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return target


def atomic_copy_file(source: str | Path, target: str | Path) -> Path:
    """Copy a file to *target* using a temporary file and atomic replace."""

    import shutil

    src = Path(source)
    dst = Path(target)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=dst.parent)
    temp_path = Path(temp_name)
    try:
        with src.open("rb") as reader, os.fdopen(fd, "wb") as writer:
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(temp_path, dst)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return dst


def atomic_write_text(path: str | Path, text: str, encoding: str = "utf-8") -> Path:
    """Atomically write UTF-8 text with Unix newlines."""

    canonical = text.replace("\r\n", "\n").replace("\r", "\n")
    return atomic_write_bytes(path, canonical.encode(encoding))


def atomic_write_json(path: str | Path, data: Any) -> Path:
    """Atomically write readable, deterministic JSON."""

    payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False)
    return atomic_write_text(path, payload + "\n")


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def unique_temp_suffix() -> str:
    """Return a process-local unique suffix for non-data temporary names."""

    return uuid.uuid4().hex


@dataclass(frozen=True)
class ProjectPaths:
    """All important paths inside one imported book workspace."""

    book_dir: Path

    @property
    def manifest(self) -> Path:
        return self.book_dir / "project.json"

    @property
    def input_dir(self) -> Path:
        return self.book_dir / "input"

    @property
    def source_epub(self) -> Path:
        return self.input_dir / "source.epub"

    @property
    def target_epub(self) -> Path:
        return self.input_dir / "target.epub"

    @property
    def extracted_dir(self) -> Path:
        return self.book_dir / "extracted"

    @property
    def source_dir(self) -> Path:
        return self.extracted_dir / "source"

    @property
    def target_dir(self) -> Path:
        return self.extracted_dir / "target"

    def side_dir(self, side: str) -> Path:
        return self.source_dir if side == "source" else self.target_dir

    def side_book(self, side: str) -> Path:
        return self.side_dir(side) / "book.json"

    def side_chapters_dir(self, side: str) -> Path:
        return self.side_dir(side) / "chapters"

    def side_chapter(self, side: str, chapter_id: str) -> Path:
        return self.side_chapters_dir(side) / f"{chapter_id}.json"

    @property
    def alignment_dir(self) -> Path:
        return self.book_dir / "alignment"

    @property
    def chapter_alignment_index(self) -> Path:
        return self.alignment_dir / "chapters.json"

    @property
    def paragraph_alignment_dir(self) -> Path:
        return self.alignment_dir / "paragraphs"

    def paragraph_alignment(self, group_chapter_id: str) -> Path:
        return self.paragraph_alignment_dir / f"{group_chapter_id}.json"

    @property
    def chapters_dir(self) -> Path:
        return self.book_dir / "chapters"

    def task_dir(self, group_chapter_id: str) -> Path:
        return self.chapters_dir / group_chapter_id

    def task_file(self, group_chapter_id: str, name: str) -> Path:
        return self.task_dir(group_chapter_id) / name

    @property
    def reports_dir(self) -> Path:
        return self.book_dir / "reports"

    @property
    def state_db(self) -> Path:
        return self.book_dir / "state.db"

    @property
    def verification_dir(self) -> Path:
        return self.book_dir / "verification"

    def verification_task_dir(self, group_chapter_id: str) -> Path:
        return self.verification_dir / group_chapter_id / "tasks"

    def verification_result_dir(self, group_chapter_id: str) -> Path:
        return self.verification_dir / group_chapter_id / "results"

    def verification_index(self, group_chapter_id: str) -> Path:
        return self.verification_dir / group_chapter_id / "index.json"

    # Additive v2 paths. Legacy alignment paths above are not changed.
    @property
    def alignment_v2_dir(self) -> Path:
        return self.alignment_dir / "v2"

    @property
    def v2_runs_dir(self) -> Path:
        return self.alignment_v2_dir / "runs"

    @property
    def v2_regions_dir(self) -> Path:
        return self.alignment_v2_dir / "regions"

    @property
    def v2_structures_dir(self) -> Path:
        return self.alignment_v2_dir / "structures"

    @property
    def v2_blocks_dir(self) -> Path:
        return self.alignment_v2_dir / "blocks"

    @property
    def v2_tasks_dir(self) -> Path:
        return self.alignment_v2_dir / "tasks"

    @property
    def v2_results_dir(self) -> Path:
        return self.alignment_v2_dir / "results"

    @property
    def v2_validation_dir(self) -> Path:
        return self.alignment_v2_dir / "validation"

    @property
    def v2_materialized_dir(self) -> Path:
        return self.alignment_v2_dir / "materialized"

    @property
    def v2_shadow_dir(self) -> Path:
        return self.alignment_v2_dir / "shadow"

    def v2_region_file(self, side: str, chapter_id: str) -> Path:
        return self.v2_regions_dir / f"{chapter_id}.json"

    def v2_structure_file(self, side: str, chapter_id: str) -> Path:
        return self.v2_structures_dir / f"{chapter_id}.json"

    def v2_block_file(self, group_chapter_id: str) -> Path:
        return self.v2_blocks_dir / f"{group_chapter_id}.json"

    def v2_task_dir(self, group_chapter_id: str, window_id: str) -> Path:
        return self.v2_tasks_dir / group_chapter_id / window_id

    def v2_result_file(self, group_chapter_id: str, window_id: str) -> Path:
        return self.v2_results_dir / group_chapter_id / f"{window_id}.json"

    def v2_validation_file(self, group_chapter_id: str) -> Path:
        return self.v2_validation_dir / f"{group_chapter_id}.json"
