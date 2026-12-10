"""Dynamic semantic blocks over immutable original paragraphs.

L0 paragraphs are never changed. L1 blocks are only views used for candidate
generation, context and diagnostics; every block keeps the exact paragraph ids
it contains.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from ..models.paragraph import Paragraph
from ..utils.text import normalize_text, sentence_count, text_length

STRUCTURAL_NODE_TYPES = {
    "CHAPTER_TITLE",
    "SECTION_HEADING",
    "IMAGE",
    "DECORATIVE_TEXT",
    "HEADER_FOOTER",
}
DIALOGUE_MARKERS = ('"', "“", "”", "‘", "’", "「", "」", "『", "』")


@dataclass
class SemanticBlock:
    block_id: str
    chapter_id: str
    side: str
    paragraph_ids: list[str]
    text: str
    characters: int
    sentences: int
    token_estimate: int
    kind: str
    boundary_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "chapter_id": self.chapter_id,
            "side": self.side,
            "paragraph_ids": list(self.paragraph_ids),
            "text_preview": self.text[:500],
            "characters": self.characters,
            "sentences": self.sentences,
            "token_estimate": self.token_estimate,
            "kind": self.kind,
            "boundary_reasons": list(self.boundary_reasons),
        }


def _is_dialogue(text: str) -> bool:
    return any(marker in text for marker in DIALOGUE_MARKERS)


def _estimate_tokens(text: str) -> int:
    # Conservative diagnostic estimate; it never decides alignment validity.
    return max(1, (len(text) + 2) // 3)


def build_semantic_blocks(
    paragraphs: Iterable[Paragraph],
    *,
    side: str,
    chapter_id: str,
    max_characters: int = 700,
    max_paragraphs: int = 4,
    max_tokens: int = 260,
    long_paragraph_characters: int = 360,
    short_paragraph_characters: int = 220,
) -> list[SemanticBlock]:
    values = list(paragraphs)
    blocks: list[SemanticBlock] = []
    current: list[Paragraph] = []
    reasons: list[str] = []

    def flush(kind: str = "MERGED_SEMANTIC") -> None:
        nonlocal current, reasons
        if not current:
            return
        text = "\n".join(item.normalized_text for item in current)
        blocks.append(
            SemanticBlock(
                block_id=f"{chapter_id}_{side[:1].upper()}B{len(blocks) + 1:04d}",
                chapter_id=chapter_id,
                side=side,
                paragraph_ids=[item.paragraph_id for item in current],
                text=text,
                characters=sum(text_length(item.normalized_text) for item in current),
                sentences=sum(sentence_count(item.normalized_text) for item in current),
                token_estimate=_estimate_tokens(text),
                kind=kind if len(current) > 1 else "SINGLE",
                boundary_reasons=list(reasons),
            )
        )
        current = []
        reasons = []

    for paragraph in values:
        text = normalize_text(paragraph.normalized_text)
        length = text_length(text)
        if paragraph.node_type in STRUCTURAL_NODE_TYPES or not text:
            flush()
            current = [paragraph]
            reasons = ["structural_or_empty_paragraph"]
            flush("STRUCTURAL")
            continue
        if not current:
            current = [paragraph]
            reasons = ["block_start"]
            if length >= long_paragraph_characters:
                flush("LONG_PARAGRAPH")
            continue
        combined = sum(text_length(item.normalized_text) for item in current) + length
        current_tokens = _estimate_tokens(
            "\n".join(item.normalized_text for item in current)
        )
        previous = normalize_text(current[-1].normalized_text)
        previous_length = text_length(previous)
        dialogue_continuity = _is_dialogue(previous) and _is_dialogue(text)
        short_continuity = (
            previous_length <= short_paragraph_characters
            and length <= short_paragraph_characters
        )
        within_limits = (
            len(current) < max_paragraphs
            and combined <= max_characters
            and current_tokens + _estimate_tokens(text) <= max_tokens
        )
        if within_limits and (short_continuity or dialogue_continuity):
            current.append(paragraph)
            reasons.append("short_or_dialogue_continuity")
            continue
        flush()
        current = [paragraph]
        reasons = ["limit_or_length_boundary"]
        if length >= long_paragraph_characters:
            flush("LONG_PARAGRAPH")
    flush()
    return blocks


def blocks_for_chapters(
    chapters: Iterable[Any],
    *,
    side: str,
    config: dict[str, Any] | None = None,
) -> list[SemanticBlock]:
    values = dict(config or {})
    blocks: list[SemanticBlock] = []
    for chapter in chapters:
        blocks.extend(
            build_semantic_blocks(
                chapter.paragraphs,
                side=side,
                chapter_id=chapter.chapter_id,
                max_characters=int(values.get("max_characters", 700)),
                max_paragraphs=int(values.get("max_paragraphs", 4)),
                max_tokens=int(values.get("max_tokens", 260)),
                long_paragraph_characters=int(
                    values.get("long_paragraph_characters", 360)
                ),
                short_paragraph_characters=int(
                    values.get("short_paragraph_characters", 220)
                ),
            )
        )
    return blocks


__all__ = ["SemanticBlock", "build_semantic_blocks", "blocks_for_chapters"]
