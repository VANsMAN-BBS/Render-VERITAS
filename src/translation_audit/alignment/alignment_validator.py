"""Deterministic checks for chapter and paragraph alignment data."""

from __future__ import annotations

import re
from typing import Any, Iterable

from ..config import AppConfig
from ..models.alignment import (
    ChapterAlignmentIndex,
    ChapterRelation,
    MatchStatus,
    ParagraphAlignment,
)
from ..models.chapter import Chapter

_GROUP_CHAPTER_RE = re.compile(r"^CH\d{3,}$")
_ALIGNMENT_ID_RE = re.compile(r"^AL_CH\d{3,}_\d{4,}$")


def _result() -> dict[str, Any]:
    return {"valid": True, "errors": [], "warnings": [], "counts": {}}


def _error(result: dict[str, Any], message: str) -> None:
    result["valid"] = False
    result["errors"].append(message)


def validate_chapter_alignment(
    index: ChapterAlignmentIndex,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    config: AppConfig,
) -> dict[str, Any]:
    result = _result()
    source_map = {chapter.chapter_id: chapter for chapter in source_chapters}
    target_map = {chapter.chapter_id: chapter for chapter in target_chapters}
    seen_source: set[str] = set()
    seen_target: set[str] = set()
    seen_group_ids: set[str] = set()
    last_source_position = -1
    last_target_position = -1
    max_span = max(1, int(config.get("matching.chapter.max_group_span", 3)))

    for group in index.groups:
        if not _GROUP_CHAPTER_RE.match(group.chapter_id):
            _error(result, f"invalid group chapter id: {group.chapter_id!r}")
        if group.chapter_id in seen_group_ids:
            _error(result, f"duplicate group chapter id: {group.chapter_id}")
        seen_group_ids.add(group.chapter_id)
        if not group.source_chapter_ids and not group.target_chapter_ids:
            _error(result, f"{group.chapter_id} contains neither source nor target chapters")
        if len(group.source_chapter_ids) > max_span or len(group.target_chapter_ids) > max_span:
            _error(result, f"{group.chapter_id} exceeds configured chapter span {max_span}")
        if group.relation == ChapterRelation.ONE_TO_ONE and not (
            len(group.source_chapter_ids) == 1 and len(group.target_chapter_ids) == 1
        ):
            _error(result, f"{group.chapter_id} relation ONE_TO_ONE has invalid cardinality")
        if group.relation == ChapterRelation.ONE_TO_MANY and not (
            len(group.source_chapter_ids) == 1 and len(group.target_chapter_ids) > 1
        ):
            _error(result, f"{group.chapter_id} relation ONE_TO_MANY has invalid cardinality")
        if group.relation == ChapterRelation.MANY_TO_ONE and not (
            len(group.source_chapter_ids) > 1 and len(group.target_chapter_ids) == 1
        ):
            _error(result, f"{group.chapter_id} relation MANY_TO_ONE has invalid cardinality")
        if group.relation == ChapterRelation.UNMATCHED_SOURCE and not (
            len(group.source_chapter_ids) == 1 and not group.target_chapter_ids
        ):
            _error(result, f"{group.chapter_id} relation UNMATCHED_SOURCE has invalid cardinality")
        if group.relation == ChapterRelation.UNMATCHED_TARGET and not (
            len(group.target_chapter_ids) == 1 and not group.source_chapter_ids
        ):
            _error(result, f"{group.chapter_id} relation UNMATCHED_TARGET has invalid cardinality")
        if not 0.0 <= group.confidence <= 1.0:
            _error(result, f"{group.chapter_id} confidence outside 0..1")
        if group.status in {MatchStatus.UNMATCHED_SOURCE, MatchStatus.UNMATCHED_TARGET} and (
            group.source_chapter_ids and group.target_chapter_ids
        ):
            _error(result, f"{group.chapter_id} unmatched status has chapters on both sides")
        if group.status not in MatchStatus.ALL:
            _error(result, f"{group.chapter_id} has unknown status {group.status!r}")

        for chapter_id in group.source_chapter_ids:
            chapter = source_map.get(chapter_id)
            if chapter is None:
                _error(result, f"{group.chapter_id} references unknown source chapter {chapter_id}")
                continue
            if chapter_id in seen_source:
                _error(result, f"source chapter used more than once: {chapter_id}")
            seen_source.add(chapter_id)
            if chapter.ordinal < last_source_position:
                _error(result, f"source chapter order regressed at {group.chapter_id}")
            last_source_position = max(last_source_position, chapter.ordinal)
        for chapter_id in group.target_chapter_ids:
            chapter = target_map.get(chapter_id)
            if chapter is None:
                _error(result, f"{group.chapter_id} references unknown target chapter {chapter_id}")
                continue
            if chapter_id in seen_target:
                _error(result, f"target chapter used more than once: {chapter_id}")
            seen_target.add(chapter_id)
            if chapter.ordinal < last_target_position:
                _error(result, f"target chapter order regressed at {group.chapter_id}")
            last_target_position = max(last_target_position, chapter.ordinal)

    missing_source = sorted(set(source_map) - seen_source)
    missing_target = sorted(set(target_map) - seen_target)
    if missing_source:
        _error(result, f"source chapters missing from alignment: {missing_source}")
    if missing_target:
        _error(result, f"target chapters missing from alignment: {missing_target}")
    expected_unmatched_source = [
        group.source_chapter_ids[0]
        for group in index.groups
        if group.relation == ChapterRelation.UNMATCHED_SOURCE
    ]
    expected_unmatched_target = [
        group.target_chapter_ids[0]
        for group in index.groups
        if group.relation == ChapterRelation.UNMATCHED_TARGET
    ]
    if expected_unmatched_source != index.unmatched_source:
        _error(result, "unmatched_source list does not match unmatched groups")
    if expected_unmatched_target != index.unmatched_target:
        _error(result, "unmatched_target list does not match unmatched groups")
    low = [group.chapter_id for group in index.groups if group.status == MatchStatus.LOW]
    if low:
        result["warnings"].append(f"LOW confidence chapter matches: {low}")
    result["counts"] = {
        "groups": len(index.groups),
        "source_chapters": len(source_map),
        "target_chapters": len(target_map),
        "unmatched_source": len(index.unmatched_source),
        "unmatched_target": len(index.unmatched_target),
        "low_confidence": len(low),
    }
    return result


def _paragraph_order(
    paragraph_id: str,
    source_map: dict[str, dict[str, int]],
    target_map: dict[str, dict[str, int]],
    chapter_positions: dict[str, int],
) -> tuple[int, int] | None:
    side = "source" if paragraph_id.startswith("S_") else "target"
    table = source_map if side == "source" else target_map
    chapter_id = paragraph_id.rsplit("_P", 1)[0]
    ordinal = table.get(chapter_id, {}).get(paragraph_id)
    if ordinal is None:
        return None
    return chapter_positions.get(chapter_id, 0), ordinal


def validate_paragraph_alignment(
    alignment: ParagraphAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    config: AppConfig,
) -> dict[str, Any]:
    result = _result()
    source_map = {
        chapter.chapter_id: {
            paragraph.paragraph_id: paragraph.ordinal for paragraph in chapter.paragraphs
        }
        for chapter in source_chapters
    }
    target_map = {
        chapter.chapter_id: {
            paragraph.paragraph_id: paragraph.ordinal for paragraph in chapter.paragraphs
        }
        for chapter in target_chapters
    }
    source_chapter_positions = {
        chapter.chapter_id: index for index, chapter in enumerate(source_chapters)
    }
    target_chapter_positions = {
        chapter.chapter_id: index for index, chapter in enumerate(target_chapters)
    }
    chapter_positions = {**source_chapter_positions, **target_chapter_positions}
    expected_source = [
        paragraph.paragraph_id
        for chapter in source_chapters
        for paragraph in chapter.paragraphs
    ]
    expected_target = [
        paragraph.paragraph_id
        for chapter in target_chapters
        for paragraph in chapter.paragraphs
    ]
    if alignment.source_paragraph_ids != expected_source:
        _error(result, "source_paragraph_ids does not exactly match chapter paragraph order")
    if alignment.target_paragraph_ids != expected_target:
        _error(result, "target_paragraph_ids does not exactly match chapter paragraph order")
    seen_source: set[str] = set()
    seen_target: set[str] = set()
    seen_alignment_ids: set[str] = set()
    last_source_order: tuple[int, int] = (-1, -1)
    last_target_order: tuple[int, int] = (-1, -1)
    max_group = max(1, int(config.get("matching.paragraph.max_group_size", 3)))

    for group in alignment.groups:
        if not _ALIGNMENT_ID_RE.match(group.alignment_id):
            _error(result, f"invalid alignment id: {group.alignment_id!r}")
        if group.alignment_id in seen_alignment_ids:
            _error(result, f"duplicate alignment id: {group.alignment_id}")
        seen_alignment_ids.add(group.alignment_id)
        if not group.source_paragraph_ids and not group.target_paragraph_ids:
            _error(result, f"{group.alignment_id} has no paragraph IDs")
        if len(group.source_paragraph_ids) > max_group or len(group.target_paragraph_ids) > max_group:
            _error(result, f"{group.alignment_id} exceeds paragraph group size {max_group}")
        if not 0.0 <= group.confidence <= 1.0:
            _error(result, f"{group.alignment_id} confidence outside 0..1")
        if group.status == MatchStatus.UNMATCHED_SOURCE and group.target_paragraph_ids:
            _error(result, f"{group.alignment_id} UNMATCHED_SOURCE has target paragraphs")
        if group.status == MatchStatus.UNMATCHED_TARGET and group.source_paragraph_ids:
            _error(result, f"{group.alignment_id} UNMATCHED_TARGET has source paragraphs")
        if group.status not in MatchStatus.ALL:
            _error(result, f"{group.alignment_id} has unknown status {group.status!r}")
        if group.status not in {
            MatchStatus.UNMATCHED_SOURCE,
            MatchStatus.UNMATCHED_TARGET,
        } and (not group.source_paragraph_ids or not group.target_paragraph_ids):
            _error(result, f"{group.alignment_id} matched status lacks one side")

        for paragraph_id in group.source_paragraph_ids:
            if paragraph_id in seen_source:
                _error(result, f"source paragraph used more than once: {paragraph_id}")
            seen_source.add(paragraph_id)
            order = _paragraph_order(paragraph_id, source_map, target_map, chapter_positions)
            if order is None:
                _error(result, f"unknown source paragraph: {paragraph_id}")
                continue
            if order < last_source_order:
                _error(result, f"source paragraph order regressed at {group.alignment_id}")
            last_source_order = max(last_source_order, order)
        for paragraph_id in group.target_paragraph_ids:
            if paragraph_id in seen_target:
                _error(result, f"target paragraph used more than once: {paragraph_id}")
            seen_target.add(paragraph_id)
            order = _paragraph_order(paragraph_id, source_map, target_map, chapter_positions)
            if order is None:
                _error(result, f"unknown target paragraph: {paragraph_id}")
                continue
            if order < last_target_order:
                _error(result, f"target paragraph order regressed at {group.alignment_id}")
            last_target_order = max(last_target_order, order)

    missing_source = [item for item in expected_source if item not in seen_source]
    missing_target = [item for item in expected_target if item not in seen_target]
    if missing_source:
        _error(result, f"source paragraphs missing from alignment: {missing_source[:10]}")
    if missing_target:
        _error(result, f"target paragraphs missing from alignment: {missing_target[:10]}")
    unmatched_source = [
        group.alignment_id
        for group in alignment.groups
        if group.status == MatchStatus.UNMATCHED_SOURCE
    ]
    unmatched_target = [
        group.alignment_id
        for group in alignment.groups
        if group.status == MatchStatus.UNMATCHED_TARGET
    ]
    low = [group.alignment_id for group in alignment.groups if group.status == MatchStatus.LOW]
    if low:
        result["warnings"].append(f"LOW confidence paragraph matches: {len(low)}")
    if unmatched_source or unmatched_target:
        result["warnings"].append(
            f"unmatched paragraphs retained for agent review: "
            f"source={len(unmatched_source)}, target={len(unmatched_target)}"
        )
    result["counts"] = {
        "groups": len(alignment.groups),
        "source_paragraphs": len(expected_source),
        "target_paragraphs": len(expected_target),
        "matched_groups": sum(
            1
            for group in alignment.groups
            if group.status
            not in {MatchStatus.UNMATCHED_SOURCE, MatchStatus.UNMATCHED_TARGET}
        ),
        "unmatched_source": len(unmatched_source),
        "unmatched_target": len(unmatched_target),
        "low_confidence": len(low),
    }
    return result
