"""Serializable data models shared by extraction, alignment and reporting."""

from __future__ import annotations

from .alignment import (
    AlignmentGroup,
    ChapterAlignment,
    ChapterAlignmentIndex,
    ParagraphAlignment,
)
from .book import Book, BookMetadata, NavigationEntry, SpineItem
from .chapter import Chapter
from .issue import Issue, IssueReview
from .paragraph import Paragraph, ParagraphLocation
from .task import ChapterStatus, TaskRecord

__all__ = [
    "AlignmentGroup",
    "Book",
    "BookMetadata",
    "Chapter",
    "ChapterAlignment",
    "ChapterAlignmentIndex",
    "ChapterStatus",
    "Issue",
    "IssueReview",
    "NavigationEntry",
    "Paragraph",
    "ParagraphAlignment",
    "ParagraphLocation",
    "SpineItem",
    "TaskRecord",
]
