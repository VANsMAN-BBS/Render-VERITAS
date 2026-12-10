"""Alignment re-check used during result validation."""

from __future__ import annotations

from typing import Any

from ..alignment.alignment_validator import validate_paragraph_alignment
from ..config import AppConfig
from ..models.alignment import ParagraphAlignment
from ..models.chapter import Chapter


def validate_alignment_files(
    alignment: ParagraphAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    config: AppConfig,
) -> dict[str, Any]:
    return validate_paragraph_alignment(
        alignment, source_chapters, target_chapters, config
    )
