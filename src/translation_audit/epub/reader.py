"""EPUB reader facade and extracted-data persistence.

Direct ZIP/OPF/XHTML parsing is authoritative. EbookLib is used only as an
optional cross-check and metadata aid; it is never trusted to define
paragraph locations or text.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project
from ..models.book import Book
from ..models.chapter import Chapter
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from .container import EpubError
from .extractor import ExtractionResult, extract_epub

LOGGER = logging.getLogger(__name__)


class EpubReader:
    """Small object facade around the functional extraction API."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def read(self, path: str | Path, book_id: str, side: str) -> ExtractionResult:
        return read_epub(path, book_id, side, self.config)

    def persist(self, project: Project, result: ExtractionResult) -> None:
        persist_extraction(project, result)


def read_epub(path: str | Path, book_id: str, side: str, config: AppConfig) -> ExtractionResult:
    """Extract a book and attach a non-authoritative EbookLib cross-check."""

    result = extract_epub(path, book_id, side, config)
    cross_check = _ebooklib_cross_check(Path(path), result)
    result.book.parse_report["ebooklib_cross_check"] = cross_check
    for warning in cross_check.get("warnings", []):
        if warning not in result.warnings:
            result.warnings.append(warning)
    return result


def _ebooklib_cross_check(path: Path, result: ExtractionResult) -> dict[str, Any]:
    try:
        from ebooklib import epub
    except ImportError:
        return {
            "available": False,
            "warnings": ["EbookLib is not installed; direct ZIP parser remains authoritative"],
        }
    try:
        book = epub.read_epub(str(path))
    except Exception as exc:  # third-party parser; direct parsing already succeeded
        return {
            "available": True,
            "parsed": False,
            "warnings": [f"EbookLib could not parse this EPUB: {type(exc).__name__}: {exc}"],
        }
    metadata = getattr(book, "metadata", {}) or {}
    title_values = metadata.get("http://purl.org/dc/elements/1.1/", {}).get("title", [])
    title = title_values[0][0] if title_values else ""
    spine_count = len(getattr(book, "spine", []) or [])
    warnings: list[str] = []
    if title and result.book.metadata.title and title.strip() != result.book.metadata.title.strip():
        warnings.append(
            "EbookLib and direct parser disagree on title: "
            f"{title!r} vs {result.book.metadata.title!r}"
        )
    if spine_count and spine_count != len(result.book.spine):
        warnings.append(
            "EbookLib and direct parser disagree on spine length: "
            f"{spine_count} vs {len(result.book.spine)}"
        )
    return {
        "available": True,
        "parsed": True,
        "title": title,
        "spine_count": spine_count,
        "warnings": warnings,
    }


def persist_extraction(project: Project, result: ExtractionResult) -> None:
    """Write a book and its chapter files atomically.

    Old extracted chapter JSON files no longer produced by the current
    extraction are removed. Imported EPUBs and agent results are untouched.
    """

    side = result.book.side
    book_path = project.path.side_book(side)
    chapters_dir = project.path.side_chapters_dir(side)
    ensure_dir(chapters_dir)
    atomic_write_json(book_path, result.book.to_dict())
    produced: set[str] = set()
    for chapter in result.chapters:
        chapter_path = project.path.side_chapter(side, chapter.chapter_id)
        atomic_write_json(chapter_path, chapter.to_dict())
        produced.add(chapter_path.name)
    for existing in chapters_dir.glob("*_CH*.json"):
        if existing.name not in produced:
            LOGGER.warning("removing stale extracted chapter file: %s", existing)
            existing.unlink()


def load_book(project: Project, side: str) -> Book:
    path = project.path.side_book(side)
    if not path.exists():
        raise FileNotFoundError(f"extracted {side} book not found: {path}")
    data = read_json(path)
    return Book.from_dict(data)


def load_chapter(project: Project, side: str, chapter_id: str) -> Chapter:
    path = project.path.side_chapter(side, chapter_id)
    if not path.exists():
        raise FileNotFoundError(f"extracted chapter not found: {path}")
    data = read_json(path)
    return Chapter.from_dict(data)


def load_chapters(project: Project, side: str) -> dict[str, Chapter]:
    book = load_book(project, side)
    result: dict[str, Chapter] = {}
    for summary in book.chapters:
        chapter_id = str(summary["chapter_id"])
        result[chapter_id] = load_chapter(project, side, chapter_id)
    return result


def load_chapter_file(path: str | Path) -> Chapter:
    data = read_json(Path(path))
    return Chapter.from_dict(data)


def extraction_summary(book: Book) -> dict[str, Any]:
    return {
        "book_id": book.book_id,
        "side": book.side,
        "title": book.metadata.title,
        "epub_version": book.epub_version,
        "chapter_count": len(book.chapters),
        "paragraph_count": sum(int(item.get("paragraph_count", 0)) for item in book.chapters),
        "nav_path": book.nav_path,
        "ncx_path": book.ncx_path,
        "warnings": list(book.parse_report.get("warnings", [])),
    }


__all__ = [
    "EpubError",
    "EpubReader",
    "ExtractionResult",
    "extraction_summary",
    "load_book",
    "load_chapter",
    "load_chapter_file",
    "load_chapters",
    "persist_extraction",
    "read_epub",
]
