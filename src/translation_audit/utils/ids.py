"""Stable identifier helpers.

Paragraph and chapter identifiers are derived only from deterministic
sequence information. Random identifiers are never used for primary
locations. Temporary file names may use UUIDs, but those are not data IDs.
"""

from __future__ import annotations

import re
from typing import Literal

Side = Literal["source", "target"]

_ISSUE_ID_RE = re.compile(r"^ISS_[A-Za-z0-9][A-Za-z0-9_.:-]{1,120}$")
_PARAGRAPH_ID_RE = re.compile(r"^(S|T)_CH\d{3,}_P\d{4,}$")
_CHAPTER_ID_RE = re.compile(r"^(S|T)_CH\d{3,}$")
_GROUP_ID_RE = re.compile(r"^CH\d{3,}$")


def make_book_id(source_sha256: str, target_sha256: str) -> str:
    """Build a deterministic, path-safe book identifier."""

    return f"BOOK_{source_sha256[:8].upper()}_{target_sha256[:8].upper()}"


def make_chapter_id(side: Side, ordinal: int) -> str:
    """Return a side-scoped chapter ID such as ``S_CH001``."""

    if ordinal < 1:
        raise ValueError("chapter ordinal must be >= 1")
    prefix = "S" if side == "source" else "T"
    return f"{prefix}_CH{ordinal:03d}"


def make_group_chapter_id(ordinal: int) -> str:
    """Return the neutral chapter-group ID used for task directories."""

    if ordinal < 1:
        raise ValueError("group ordinal must be >= 1")
    return f"CH{ordinal:03d}"


def make_paragraph_id(chapter_id: str, ordinal: int) -> str:
    """Return a paragraph ID such as ``S_CH001_P0001``."""

    if not _CHAPTER_ID_RE.match(chapter_id):
        raise ValueError(f"invalid chapter_id: {chapter_id!r}")
    if ordinal < 1:
        raise ValueError("paragraph ordinal must be >= 1")
    return f"{chapter_id}_P{ordinal:04d}"


def make_alignment_id(group_chapter_id: str, ordinal: int) -> str:
    """Return a deterministic paragraph-alignment group ID."""

    if not _GROUP_ID_RE.match(group_chapter_id):
        raise ValueError(f"invalid group chapter_id: {group_chapter_id!r}")
    return f"AL_{group_chapter_id}_{ordinal:04d}"


def make_task_id(group_chapter_id: str) -> str:
    """Return the stable task ID for a chapter group."""

    if not _GROUP_ID_RE.match(group_chapter_id):
        raise ValueError(f"invalid group chapter_id: {group_chapter_id!r}")
    return f"TASK_{group_chapter_id}"


def make_review_id(issue_id: str) -> str:
    """Return a stable review ID for an issue."""

    return f"REV_{issue_id}"


def is_paragraph_id(value: str) -> bool:
    return bool(_PARAGRAPH_ID_RE.match(value))


def is_chapter_id(value: str) -> bool:
    return bool(_CHAPTER_ID_RE.match(value))


def is_group_chapter_id(value: str) -> bool:
    return bool(_GROUP_ID_RE.match(value))


def is_issue_id(value: str) -> bool:
    return bool(_ISSUE_ID_RE.match(value))


def side_of_paragraph_id(value: str) -> Side | None:
    match = _PARAGRAPH_ID_RE.match(value)
    if not match:
        return None
    return "source" if match.group(1) == "S" else "target"
