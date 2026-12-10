"""Structure-aware semantic block segmentation for v2 shadow alignment."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from ..config import AppConfig, Project
from ..epub.reader import load_book, load_chapters
from ..models.alignment import ChapterAlignment
from ..models.chapter import Chapter
from ..models.paragraph import Paragraph
from ..utils.hashing import sha256_text
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from ..utils.text import estimate_tokens, normalize_text, text_length
from .models import (
    BlockSet,
    Region,
    RegionAssignment,
    RegionMap,
    SemanticBlock,
    StructureType,
)
from .regions import load_region_map

_WORD_RE = re.compile(r"[A-Za-z]+(?:['’\-][A-Za-z]+)*")
_DIALOGUE_START = re.compile(r"^\s*(?:\"|“|‘|'|——)")
_SEPARATOR_RE = re.compile(r"^\s*(?:\*\s*){3,}$|^\s*—+\s*$")
_BODY_EXCLUDED_REGIONS = {
    Region.FRONT_MATTER,
    Region.APPENDIX,
    Region.BACK_MATTER,
    Region.FOOTNOTE,
    Region.ENDNOTE,
    Region.HEADER_FOOTER,
    Region.DECORATIVE,
}
_STRUCTURAL_REGIONS = {
    Region.TABLE,
    Region.LIST,
    Region.POETRY,
    Region.BLOCKQUOTE,
    Region.IMAGE_CAPTION,
    Region.UNCLASSIFIED_CONTENT,
}


def _word_count(text: str) -> int:
    return len(_WORD_RE.findall(text))


def _is_heading(paragraph: Paragraph) -> bool:
    return paragraph.node_type in {"CHAPTER_TITLE", "SECTION_HEADING"}


def _is_dialogue(paragraph: Paragraph) -> bool:
    return bool(_DIALOGUE_START.search(paragraph.normalized_text))


def _is_separator(paragraph: Paragraph) -> bool:
    return bool(_SEPARATOR_RE.match(paragraph.normalized_text))


def _token_count(paragraph: Paragraph) -> int:
    return estimate_tokens(paragraph.normalized_text, 4.0, 1.0)


def _block_id(side: str, chapter_id: str, ordinal: int) -> str:
    # chapter_id already carries the S_/T_ side prefix.
    return f"{chapter_id}_B{ordinal:04d}"


def _location(paragraph: Paragraph) -> dict[str, Any]:
    return {
        "paragraph_id": paragraph.paragraph_id,
        "epub_path": paragraph.source_location.epub_path,
        "spine_index": paragraph.source_location.spine_index,
        "dom_xpath": paragraph.source_location.dom_xpath,
        "text_sha256": paragraph.source_location.text_sha256,
        "text_mode": paragraph.source_location.text_mode,
    }


@dataclass
class _BlockDraft:
    chapter: Chapter
    paragraphs: list[Paragraph]
    region: str
    structure_id: str | None
    structure_type: str
    structural_role: str | None
    structural_review: bool
    cut_reason: str
    scene_break_before: bool = False
    warnings: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.warnings is None:
            self.warnings = []


def _split_prose(
    paragraphs: list[Paragraph],
    side: str,
    chapter: Chapter,
    config: AppConfig,
) -> list[_BlockDraft]:
    if not paragraphs:
        return []
    block_config = config.get("v2_alignment.blocks", {})
    minimum_source = int(block_config.get("minimum_source_words", 300))
    target_source = int(block_config.get("target_source_words", 1200))
    maximum_source = int(block_config.get("maximum_source_words", 2000))
    ratio = float(block_config.get("target_tokens_per_source_word", 1.7))
    minimum_target = int(block_config.get("minimum_target_tokens", 500))
    maximum_target = int(block_config.get("maximum_target_tokens", 3400))
    if side == "source":
        minimum_budget, target_budget, maximum_budget = (
            minimum_source,
            target_source,
            maximum_source,
        )
        unit = lambda p: _word_count(p.normalized_text)
    else:
        minimum_budget = minimum_target
        target_budget = max(minimum_target, int(target_source * ratio))
        maximum_budget = maximum_target
        unit = _token_count

    groups: list[list[Paragraph]] = []
    current: list[Paragraph] = []
    current_size = 0
    for index, paragraph in enumerate(paragraphs):
        size = unit(paragraph)
        next_paragraph = paragraphs[index + 1] if index + 1 < len(paragraphs) else None
        # A heading starts a new block, but remains attached to following body.
        if current and _is_heading(paragraph):
            groups.append(current)
            current = []
            current_size = 0
        if current and current_size + size > maximum_budget:
            groups.append(current)
            current = []
            current_size = 0
        # A separator is a natural boundary. Keep it with the block that
        # precedes it; it is not a semantic sentence.
        if current and _is_separator(paragraph):
            current.append(paragraph)
            groups.append(current)
            current = []
            current_size = 0
            continue
        current.append(paragraph)
        current_size += size
        if current_size >= target_budget:
            # Keep a continuous dialogue run together unless the maximum
            # budget is reached.
            if (
                next_paragraph is not None
                and _is_dialogue(paragraph)
                and _is_dialogue(next_paragraph)
                and current_size + unit(next_paragraph) <= maximum_budget
                and not _is_heading(next_paragraph)
            ):
                continue
            if next_paragraph is not None and _is_heading(next_paragraph):
                continue
            groups.append(current)
            current = []
            current_size = 0
    if current:
        groups.append(current)

    # Merge an undersized trailing block into the previous block if safe.
    if len(groups) >= 2:
        trailing_size = sum(unit(p) for p in groups[-1])
        previous_size = sum(unit(p) for p in groups[-2])
        if trailing_size < minimum_budget and previous_size + trailing_size <= maximum_budget:
            groups[-2].extend(groups[-1])
            groups.pop()

    drafts = []
    for group in groups:
        total = sum(unit(p) for p in group)
        drafts.append(
            _BlockDraft(
                chapter=chapter,
                paragraphs=list(group),
                region=Region.BODY_TEXT,
                structure_id=None,
                structure_type=StructureType.PROSE,
                structural_role="BODY",
                structural_review=False,
                cut_reason="TARGET_WORDS_REACHED" if total >= target_budget else "CHAPTER_END",
                scene_break_before=bool(group and _is_separator(group[0])),
                warnings=(
                    [f"prose block exceeds configured max ({total})"]
                    if total > maximum_budget
                    else []
                ),
            )
        )
    return drafts


def _structural_drafts(
    chapter: Chapter,
    assignment_map: dict[str, RegionAssignment],
    unit_map: dict[str, Any],
) -> list[_BlockDraft]:
    drafts: list[_BlockDraft] = []
    current_id: str | None = None
    current: list[Paragraph] = []

    def finish() -> None:
        nonlocal current_id, current
        if not current:
            return
        assignment = assignment_map[current[0].paragraph_id]
        unit = unit_map.get(current_id) if current_id else None
        drafts.append(
            _BlockDraft(
                chapter=chapter,
                paragraphs=list(current),
                region=assignment.region,
                structure_id=current_id,
                structure_type=assignment.structure_type,
                structural_role=assignment.structure_role,
                structural_review=bool(assignment.structural_review or (unit and unit.confidence < 0.60)),
                cut_reason="STRUCTURAL_UNIT",
                scene_break_before=_is_separator(current[0]),
                warnings=list(unit.structural_warnings) if unit else [],
            )
        )
        current = []
        current_id = None

    for paragraph in chapter.paragraphs:
        assignment = assignment_map[paragraph.paragraph_id]
        if assignment.structure_id:
            if current_id == assignment.structure_id and current:
                current.append(paragraph)
            else:
                finish()
                current_id = assignment.structure_id
                current = [paragraph]
        elif assignment.region in _BODY_EXCLUDED_REGIONS or assignment.region in _STRUCTURAL_REGIONS:
            key = assignment.region
            if current_id == key and current:
                current.append(paragraph)
            else:
                finish()
                current_id = key
                current = [paragraph]
        else:
            finish()
    finish()
    return drafts


def _block_from_draft(
    draft: _BlockDraft,
    *,
    book_id: str,
    side: str,
    ordinal: int,
    chapter_text_offsets: dict[str, tuple[int, int]],
    structure_unit: Any | None,
) -> SemanticBlock:
    paragraphs = draft.paragraphs
    chapter = draft.chapter
    raw_text = "\n".join(p.raw_text for p in paragraphs)
    normalized = "\n".join(p.normalized_text for p in paragraphs)
    first = paragraphs[0]
    last = paragraphs[-1]
    start_offset, _ = chapter_text_offsets.get(first.paragraph_id, (0, 0))
    _, end_offset = chapter_text_offsets.get(last.paragraph_id, (0, 0))
    structure_type = draft.structure_type
    structure_id = draft.structure_id or (structure_unit.structure_id if structure_unit else None)
    structure_confidence = structure_unit.confidence if structure_unit else (0.90 if draft.region == Region.BODY_TEXT else 0.75)
    exclusive = draft.region in _BODY_EXCLUDED_REGIONS
    content_structure = {
        "structure_type": structure_type,
        "structure_id": structure_id,
        "structural_role": draft.structural_role,
        "structure_confidence": round(float(structure_confidence), 6),
        "scene_break_before": draft.scene_break_before,
        "has_dialogue": any(_is_dialogue(p) for p in paragraphs),
        "line_like": all(len(p.normalized_text) <= 80 for p in paragraphs) and len(paragraphs) >= 2,
        "paragraph_count": len(paragraphs),
    }
    boundary = {
        "owned": True,
        "previous_block_id": None,
        "next_block_id": None,
        "context_before_paragraph_ids": [],
        "context_after_paragraph_ids": [],
        "cut_reason": draft.cut_reason,
        "cut_confidence": 0.85 if draft.cut_reason == "STRUCTURAL_UNIT" else 0.70,
        "overlap_is_context_only": True,
    }
    return SemanticBlock(
        block_id=_block_id(side, chapter.chapter_id, ordinal),
        book_id=book_id,
        chapter_id=chapter.chapter_id,
        side=side,
        language="en" if side == "source" else "zh",
        region=draft.region,
        block_ordinal=ordinal,
        ordered_paragraph_ids=[p.paragraph_id for p in paragraphs],
        node_types=[p.node_type for p in paragraphs],
        raw_text=raw_text,
        normalized_text=normalized,
        source_start={
            "paragraph_ordinal": first.ordinal,
            "char_offset": start_offset,
        },
        source_end={
            "paragraph_ordinal": last.ordinal,
            "char_offset": end_offset,
        },
        char_count=len(normalized),
        word_equivalents=_word_count(normalized) if side == "source" else len(normalized),
        token_estimate=estimate_tokens(normalized, 4.0, 1.0),
        original_epub_locations=[_location(p) for p in paragraphs],
        content_structure=content_structure,
        boundary_metadata=boundary,
        excluded_from_body=exclusive,
        structural_review=bool(draft.structural_review),
        warnings=list(draft.warnings),
    )


def _chapter_offsets(chapter: Chapter) -> dict[str, tuple[int, int]]:
    offsets: dict[str, tuple[int, int]] = {}
    cursor = 0
    for paragraph in chapter.paragraphs:
        length = len(paragraph.normalized_text)
        offsets[paragraph.paragraph_id] = (cursor, cursor + length)
        cursor += length + 1
    return offsets


def _populate_context(blocks: list[SemanticBlock], overlap: int) -> None:
    for index, block in enumerate(blocks):
        previous = blocks[index - 1] if index > 0 else None
        following = blocks[index + 1] if index + 1 < len(blocks) else None
        if previous is not None:
            block.boundary_metadata["previous_block_id"] = previous.block_id
            block.boundary_metadata["context_before_paragraph_ids"] = previous.ordered_paragraph_ids[-max(0, overlap):]
        if following is not None:
            block.boundary_metadata["next_block_id"] = following.block_id
            block.boundary_metadata["context_after_paragraph_ids"] = following.ordered_paragraph_ids[:max(0, overlap)]


def build_blocks_for_chapter(
    project: Project,
    config: AppConfig,
    chapter: Chapter,
    region_map: RegionMap,
    book_id: str,
) -> list[SemanticBlock]:
    assignment_map = region_map.assignments
    unit_map = {unit.structure_id: unit for unit in region_map.structures}
    overlap = int(config.get("v2_alignment.blocks.boundary_overlap_paragraphs", 2))
    chapter_offsets = _chapter_offsets(chapter)
    drafts: list[_BlockDraft] = []
    body_buffer: list[Paragraph] = []

    def flush_body() -> None:
        nonlocal body_buffer
        if not body_buffer:
            return
        drafts.extend(_split_prose(body_buffer, chapter.side, chapter, config))
        body_buffer = []

    # Structural units and excluded/atomic regions are handled separately.
    structural = _structural_drafts(chapter, assignment_map, unit_map)
    structural_ids = {p.paragraph_id for draft in structural for p in draft.paragraphs}
    # Body prose is all BODY_TEXT paragraphs not owned by a structural unit.
    for paragraph in chapter.paragraphs:
        assignment = assignment_map[paragraph.paragraph_id]
        if paragraph.paragraph_id in structural_ids:
            flush_body()
            continue
        if assignment.region == Region.BODY_TEXT and not assignment.structure_id:
            body_buffer.append(paragraph)
        else:
            flush_body()
    flush_body()

    # Recreate in original paragraph order by first owned paragraph ordinal.
    for draft in structural:
        drafts.append(draft)
    drafts.sort(key=lambda item: (item.chapter.ordinal, item.paragraphs[0].ordinal))
    blocks: list[SemanticBlock] = []
    for ordinal, draft in enumerate(drafts, start=1):
        unit = unit_map.get(draft.structure_id) if draft.structure_id else None
        blocks.append(
            _block_from_draft(
                draft,
                book_id=book_id,
                side=chapter.side,
                ordinal=ordinal,
                chapter_text_offsets=chapter_offsets,
                structure_unit=unit,
            )
        )
    _populate_context(blocks, overlap)
    # Verify exact ownership: every paragraph appears once.
    owned = [pid for block in blocks for pid in block.ordered_paragraph_ids]
    expected = [p.paragraph_id for p in chapter.paragraphs]
    if owned != expected:
        missing = [pid for pid in expected if pid not in owned]
        duplicate = [pid for pid in set(owned) if owned.count(pid) > 1]
        raise ValueError(
            f"v2 block ownership mismatch in {chapter.chapter_id}: "
            f"missing={missing[:5]}, duplicate={duplicate[:5]}"
        )
    return blocks


def build_block_sets(project: Project, config: AppConfig, *, persist: bool = True) -> dict[str, Any]:
    index_data = read_json(project.path.chapter_alignment_index)
    groups = [ChapterAlignment.from_dict(item) for item in index_data["groups"]]
    source_chapters = load_chapters(project, "source")
    target_chapters = load_chapters(project, "target")
    source_regions = {
        chapter_id: load_region_map(project, "source", chapter_id)
        for chapter_id in source_chapters
    }
    target_regions = {
        chapter_id: load_region_map(project, "target", chapter_id)
        for chapter_id in target_chapters
    }
    results: dict[str, Any] = {"book_id": project.book_id, "groups": {}, "warnings": []}
    for group in groups:
        if not group.source_chapter_ids or not group.target_chapter_ids:
            continue
        source_group = [source_chapters[cid] for cid in group.source_chapter_ids]
        target_group = [target_chapters[cid] for cid in group.target_chapter_ids]
        body_eligible = all(
            source_regions[chapter.chapter_id].chapter.body_eligible for chapter in source_group
        ) and all(
            target_regions[chapter.chapter_id].chapter.body_eligible for chapter in target_group
        )
        excluded_reason = None
        if not body_eligible:
            if any(source_regions[c.chapter_id].chapter.primary_region == Region.FRONT_MATTER for c in source_group) or any(
                target_regions[c.chapter_id].chapter.primary_region == Region.FRONT_MATTER for c in target_group
            ):
                excluded_reason = "FRONT_MATTER"
            elif any(source_regions[c.chapter_id].chapter.primary_region in {Region.APPENDIX, Region.BACK_MATTER} for c in source_group) or any(
                target_regions[c.chapter_id].chapter.primary_region in {Region.APPENDIX, Region.BACK_MATTER} for c in target_group
            ):
                excluded_reason = "BACK_MATTER"
            else:
                excluded_reason = "NON_BODY_CHAPTER"
        source_blocks = []
        target_blocks = []
        for chapter in source_group:
            source_blocks.extend(
                build_blocks_for_chapter(
                    project, config, chapter, source_regions[chapter.chapter_id], project.book_id
                )
            )
        for chapter in target_group:
            target_blocks.extend(
                build_blocks_for_chapter(
                    project, config, chapter, target_regions[chapter.chapter_id], project.book_id
                )
            )
        block_set = BlockSet(
            book_id=project.book_id,
            chapter_id=group.chapter_id,
            source_chapter_ids=list(group.source_chapter_ids),
            target_chapter_ids=list(group.target_chapter_ids),
            source_blocks=source_blocks,
            target_blocks=target_blocks,
            body_eligible=body_eligible,
            excluded_reason=excluded_reason,
            schema_version=config.versions["schema_version"],
            block_schema_version=config.versions.get("block_schema_version", "1.0.0"),
            warnings=[],
        )
        results["groups"][group.chapter_id] = block_set
        results["warnings"].extend(
            f"{group.chapter_id}: {warning}" for warning in block_set.warnings
        )
        if persist:
            ensure_dir(project.path.v2_blocks_dir)
            atomic_write_json(project.path.v2_block_file(group.chapter_id), block_set.to_dict())
    if persist:
        atomic_write_json(
            project.path.v2_blocks_dir / "index.json",
            {
                "schema_version": config.versions["schema_version"],
                "block_schema_version": config.versions.get("block_schema_version", "1.0.0"),
                "book_id": project.book_id,
                "groups": {
                    chapter_id: {
                        "body_eligible": block_set.body_eligible,
                        "excluded_reason": block_set.excluded_reason,
                        "source_blocks": len(block_set.source_blocks),
                        "target_blocks": len(block_set.target_blocks),
                    }
                    for chapter_id, block_set in results["groups"].items()
                },
            },
        )
    return results


def load_block_set(project: Project, chapter_id: str) -> BlockSet:
    path = project.path.v2_block_file(chapter_id)
    if not path.exists():
        raise FileNotFoundError(f"v2 block set missing: {path}")
    data = read_json(path)
    from .models import SemanticBlock

    def parse_block(item: dict[str, Any]) -> SemanticBlock:
        return SemanticBlock(
            block_id=item["block_id"],
            book_id=item["book_id"],
            chapter_id=item["chapter_id"],
            side=item["side"],
            language=item["language"],
            region=item["region"],
            block_ordinal=item["block_ordinal"],
            ordered_paragraph_ids=list(item["ordered_paragraph_ids"]),
            node_types=list(item["node_types"]),
            raw_text=item["raw_text"],
            normalized_text=item["normalized_text"],
            source_start=dict(item["source_start"]),
            source_end=dict(item["source_end"]),
            char_count=item["char_count"],
            word_equivalents=item["word_equivalents"],
            token_estimate=item["token_estimate"],
            original_epub_locations=list(item["original_epub_locations"]),
            content_structure=dict(item["content_structure"]),
            boundary_metadata=dict(item["boundary_metadata"]),
            excluded_from_body=bool(item.get("excluded_from_body", False)),
            structural_review=bool(item.get("structural_review", False)),
            warnings=list(item.get("warnings", [])),
            schema_version=item.get("schema_version", "1.0.0"),
        )

    return BlockSet(
        book_id=data["book_id"],
        chapter_id=data["chapter_id"],
        source_chapter_ids=list(data.get("source_chapter_ids", [])),
        target_chapter_ids=list(data.get("target_chapter_ids", [])),
        source_blocks=[parse_block(item) for item in data.get("source_blocks", [])],
        target_blocks=[parse_block(item) for item in data.get("target_blocks", [])],
        body_eligible=bool(data.get("body_eligible", False)),
        excluded_reason=data.get("excluded_reason"),
        schema_version=data.get("schema_version", "1.0.0"),
        block_schema_version=data.get("block_schema_version", "1.0.0"),
        warnings=list(data.get("warnings", [])),
    )
