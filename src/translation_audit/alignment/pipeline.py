"""Alignment pipeline and persistence."""

from __future__ import annotations

import logging
from typing import Any

from ..config import AppConfig, Project
from ..epub.reader import load_book, load_chapters
from ..utils.paths import atomic_write_json, ensure_dir
from .alignment_validator import validate_chapter_alignment, validate_paragraph_alignment
from .chapter_matcher import match_chapters
from .paragraph_matcher import align_paragraphs

LOGGER = logging.getLogger(__name__)


def run_alignment(project: Project, config: AppConfig) -> dict[str, Any]:
    """Match all chapters and write alignment JSON files."""

    source_book = load_book(project, "source")
    target_book = load_book(project, "target")
    source_chapters = load_chapters(project, "source")
    target_chapters = load_chapters(project, "target")
    index = match_chapters(
        source_book,
        target_book,
        list(source_chapters.values()),
        list(target_chapters.values()),
        config,
    )
    chapter_check = validate_chapter_alignment(
        index,
        list(source_chapters.values()),
        list(target_chapters.values()),
        config,
    )
    if not chapter_check["valid"]:
        raise ValueError(f"chapter alignment validation failed: {chapter_check['errors']}")

    ensure_dir(project.path.alignment_dir)
    ensure_dir(project.path.paragraph_alignment_dir)
    atomic_write_json(project.path.chapter_alignment_index, index.to_dict())
    produced: set[str] = set()
    produced_by_group: dict[str, Any] = {}
    for group in index.groups:
        if not group.source_chapter_ids or not group.target_chapter_ids:
            continue
        source_group = [source_chapters[chapter_id] for chapter_id in group.source_chapter_ids]
        target_group = [target_chapters[chapter_id] for chapter_id in group.target_chapter_ids]
        alignment = align_paragraphs(
            group,
            source_group,
            target_group,
            config,
        )
        check = validate_paragraph_alignment(alignment, source_group, target_group, config)
        if not check["valid"]:
            raise ValueError(
                f"paragraph alignment validation failed for {group.chapter_id}: "
                f"{check['errors']}"
            )
        path = project.path.paragraph_alignment(group.chapter_id)
        atomic_write_json(path, alignment.to_dict())
        produced.add(path.name)
        produced_by_group[group.chapter_id] = {
            "check": check,
            "alignment": alignment.to_dict(),
        }
    for existing in project.path.paragraph_alignment_dir.glob("CH*.json"):
        if existing.name not in produced:
            LOGGER.warning("removing stale paragraph alignment file: %s", existing)
            existing.unlink()
    return {
        "chapter_validation": chapter_check,
        "paragraph_groups": produced_by_group,
        "index": index.to_dict(),
    }
