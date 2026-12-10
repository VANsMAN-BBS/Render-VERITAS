"""Conservative chapter matching with split/merge support.

A monotonic dynamic program can choose one-to-one, one-to-many or many-to-one
groups. Candidates below the configured threshold are left unmatched; they
are never converted into omission findings by this module.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable

from ..config import AppConfig
from ..models.alignment import (
    ChapterAlignment,
    ChapterAlignmentIndex,
    ChapterRelation,
    MatchStatus,
)
from ..models.book import Book
from ..models.chapter import Chapter
from ..utils.text import cjk_char_count, text_length
from .similarity import (
    TextProfile,
    _position,
    confidence_band,
    score_profiles,
)

LOGGER = logging.getLogger(__name__)


@dataclass
class _Span:
    source_ids: list[str]
    target_ids: list[str]
    score: float
    confidence: str
    evidence: list[str]
    components: dict[str, float]
    method: str


def _normalized_length(chapter: Chapter) -> float:
    details = 0
    for paragraph in chapter.paragraphs:
        details += text_length(paragraph.normalized_text)
    return float(details or 1)


def expected_char_ratio(source_chapters: Iterable[Chapter], target_chapters: Iterable[Chapter]) -> float:
    source_length = sum(_normalized_length(chapter) for chapter in source_chapters)
    target_length = sum(_normalized_length(chapter) for chapter in target_chapters)
    if source_length <= 0 or target_length <= 0:
        return 0.80
    ratio = target_length / source_length
    return max(0.10, min(4.0, ratio))


def _chapter_text(chapter: Chapter) -> str:
    return "\n".join(paragraph.normalized_text for paragraph in chapter.paragraphs)


def _combined_profile(
    chapters: list[Chapter],
    indices: list[int],
    total: int,
) -> TextProfile:
    text = "\n".join(_chapter_text(chapters[index]) for index in indices)
    types = [
        paragraph.node_type
        for index in indices
        for paragraph in chapters[index].paragraphs
    ] or ["UNKNOWN"]
    titles = " ".join(chapters[index].title for index in indices)
    midpoint = sum(indices) / len(indices)
    return TextProfile.from_text(
        text,
        node_types=types,
        position=_position(round(midpoint), total),
        title_text=titles,
    )


def _score_span(
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    source_indices: list[int],
    target_indices: list[int],
    *,
    expected_ratio: float,
    config: AppConfig,
) -> tuple[float, str, list[str], dict[str, float]]:
    source_profile = _combined_profile(source_chapters, source_indices, len(source_chapters))
    target_profile = _combined_profile(target_chapters, target_indices, len(target_chapters))
    chapter_config = config.get("matching.chapter", {})
    weights = {
        "length": float(chapter_config.get("length_weight", 0.25)),
        "context": float(chapter_config.get("position_weight", 0.25)),
        "numbers": float(chapter_config.get("number_weight", 0.30)),
    }
    score = score_profiles(
        source_profile,
        target_profile,
        expected_ratio=expected_ratio,
        length_sigma=0.9,
        weights=weights,
        title_weight=float(chapter_config.get("title_weight", 0.20)),
    )
    return score.score, score.confidence, score.evidence, score.components


def match_chapters(
    source_book: Book,
    target_book: Book,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    config: AppConfig,
) -> ChapterAlignmentIndex:
    """Align chapter sequences and retain anomalous/unmatched chapters."""

    source_chapters = sorted(source_chapters, key=lambda item: item.ordinal)
    target_chapters = sorted(target_chapters, key=lambda item: item.ordinal)
    if not source_chapters or not target_chapters:
        raise ValueError("chapter matching requires chapters on both sides")
    expected_ratio = expected_char_ratio(source_chapters, target_chapters)
    matching_config = config.get("matching.chapter", {})
    min_pair = float(matching_config.get("min_pair_score", 0.38))
    min_group = float(matching_config.get("min_group_score", 0.32))
    max_span = max(1, int(matching_config.get("max_group_span", 3)))
    group_penalty = float(matching_config.get("group_size_penalty", 0.015))

    ns = len(source_chapters)
    nt = len(target_chapters)
    dp = [[0.0] * (nt + 1) for _ in range(ns + 1)]
    back: list[list[tuple[str, int, int, _Span | None] | None]] = [
        [None] * (nt + 1) for _ in range(ns + 1)
    ]
    for i in range(1, ns + 1):
        dp[i][0] = dp[i - 1][0]
        back[i][0] = ("gap_source", 1, 0, None)
    for j in range(1, nt + 1):
        dp[0][j] = dp[0][j - 1]
        back[0][j] = ("gap_target", 0, 1, None)

    for i in range(1, ns + 1):
        for j in range(1, nt + 1):
            best = dp[i - 1][j]
            best_op: tuple[str, int, int, _Span | None] = ("gap_source", 1, 0, None)
            if dp[i][j - 1] > best + 1e-12:
                best = dp[i][j - 1]
                best_op = ("gap_target", 0, 1, None)
            candidates: list[tuple[int, int]] = [(1, 1)]
            for span in range(2, max_span + 1):
                candidates.append((1, span))
                candidates.append((span, 1))
            for a, b in candidates:
                if a > i or b > j:
                    continue
                source_ids = [
                    source_chapters[index].chapter_id for index in range(i - a, i)
                ]
                target_ids = [
                    target_chapters[index].chapter_id for index in range(j - b, j)
                ]
                threshold = min_pair if a == 1 and b == 1 else min_group
                score, confidence, evidence, components = _score_span(
                    source_chapters,
                    target_chapters,
                    list(range(i - a, i)),
                    list(range(j - b, j)),
                    expected_ratio=expected_ratio,
                    config=config,
                )
                if score < threshold:
                    continue
                gain = score - threshold - group_penalty * max(0, a + b - 2)
                if gain <= 0:
                    continue
                candidate_score = dp[i - a][j - b] + gain
                if candidate_score > best + 1e-12:
                    best = candidate_score
                    method = "SPAN_1_TO_1" if a == 1 and b == 1 else f"SPAN_{a}_TO_{b}"
                    span_obj = _Span(
                        source_ids=source_ids,
                        target_ids=target_ids,
                        score=score,
                        confidence=confidence,
                        evidence=evidence,
                        components=components,
                        method=method,
                    )
                    best_op = ("match", a, b, span_obj)
            dp[i][j] = best
            back[i][j] = best_op

    operations: list[tuple[str, int, int, _Span | None]] = []
    i, j = ns, nt
    while i > 0 or j > 0:
        operation = back[i][j]
        if operation is None:
            if i > 0:
                operation = ("gap_source", 1, 0, None)
            else:
                operation = ("gap_target", 0, 1, None)
        op, da, db, span = operation
        operations.append(operation)
        i -= da
        j -= db
        if i < 0 or j < 0:
            raise RuntimeError("chapter alignment backtracking escaped the DP matrix")
    operations.reverse()

    groups, warnings = _rebuild_groups_from_operations(
        operations,
        source_chapters,
        target_chapters,
    )
    unmatched_source = [
        group.source_chapter_ids[0]
        for group in groups
        if group.relation == ChapterRelation.UNMATCHED_SOURCE
    ]
    unmatched_target = [
        group.target_chapter_ids[0]
        for group in groups
        if group.relation == ChapterRelation.UNMATCHED_TARGET
    ]
    return ChapterAlignmentIndex(
        book_id=source_book.book_id,
        groups=groups,
        unmatched_source=unmatched_source,
        unmatched_target=unmatched_target,
        warnings=warnings,
        schema_version=config.versions["schema_version"],
        alignment_version=config.versions["alignment_version"],
        source_sha256=source_book.source_sha256,
        target_sha256=target_book.source_sha256,
    )


def _rebuild_groups_from_operations(
    operations: list[tuple[str, int, int, _Span | None]],
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
) -> tuple[list[ChapterAlignment], list[str]]:
    """Forward rebuild avoids index ambiguity in reversed gap backtracking."""

    source_index = 0
    target_index = 0
    groups: list[ChapterAlignment] = []
    warnings: list[str] = []
    for ordinal, (op, da, db, span) in enumerate(operations, start=1):
        group_id = f"CH{ordinal:03d}"
        if op == "match" and span is not None:
            source_slice = source_chapters[source_index : source_index + da]
            target_slice = target_chapters[target_index : target_index + db]
            source_index += da
            target_index += db
            if [item.chapter_id for item in source_slice] != span.source_ids:
                raise RuntimeError("chapter alignment source span mismatch during rebuild")
            if [item.chapter_id for item in target_slice] != span.target_ids:
                raise RuntimeError("chapter alignment target span mismatch during rebuild")
            relation = (
                ChapterRelation.ONE_TO_ONE
                if da == 1 and db == 1
                else (ChapterRelation.ONE_TO_MANY if da == 1 else ChapterRelation.MANY_TO_ONE)
            )
            status = span.confidence
            if da > 1 or db > 1:
                status = MatchStatus.MEDIUM if span.score >= 0.62 else MatchStatus.LOW
            if status == MatchStatus.LOW:
                warnings.append(
                    f"{group_id} chapter match is LOW confidence; agent alignment is required"
                )
            groups.append(
                ChapterAlignment(
                    chapter_id=group_id,
                    source_chapter_ids=list(span.source_ids),
                    target_chapter_ids=list(span.target_ids),
                    relation=relation,
                    status=status,
                    confidence=span.score,
                    method=span.method,
                    evidence=list(span.evidence),
                    needs_agent_alignment=status != MatchStatus.HIGH or da > 1 or db > 1,
                )
            )
        elif op == "gap_source":
            chapter = source_chapters[source_index]
            source_index += 1
            warnings.append(f"source chapter has no target match: {chapter.chapter_id}")
            groups.append(
                ChapterAlignment(
                    chapter_id=group_id,
                    source_chapter_ids=[chapter.chapter_id],
                    target_chapter_ids=[],
                    relation=ChapterRelation.UNMATCHED_SOURCE,
                    status=MatchStatus.UNMATCHED_SOURCE,
                    confidence=0.0,
                    method="NO_MATCH",
                    evidence=["no target chapter candidate exceeded the conservative threshold"],
                    needs_agent_alignment=True,
                )
            )
        else:
            chapter = target_chapters[target_index]
            target_index += 1
            warnings.append(f"target chapter has no source match: {chapter.chapter_id}")
            groups.append(
                ChapterAlignment(
                    chapter_id=group_id,
                    source_chapter_ids=[],
                    target_chapter_ids=[chapter.chapter_id],
                    relation=ChapterRelation.UNMATCHED_TARGET,
                    status=MatchStatus.UNMATCHED_TARGET,
                    confidence=0.0,
                    method="NO_MATCH",
                    evidence=["no source chapter candidate exceeded the conservative threshold"],
                    needs_agent_alignment=True,
                )
            )
    return groups, warnings
