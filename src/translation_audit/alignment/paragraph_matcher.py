"""Paragraph alignment within one chapter group using a monotonic sequence DP."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from ..config import AppConfig
from ..models.alignment import AlignmentGroup, ChapterAlignment, MatchStatus, ParagraphAlignment
from ..models.chapter import Chapter
from ..models.paragraph import Paragraph
from ..utils.ids import make_alignment_id
from ..utils.text import text_length
from .similarity import (
    SimilarityProvider,
    TextProfile,
    _position,
    confidence_band,
    score_profiles,
)

LOGGER = logging.getLogger(__name__)


@dataclass
class _ParagraphSpan:
    source_ids: list[str]
    target_ids: list[str]
    score: float
    confidence: str
    evidence: list[str]
    components: dict[str, float]
    method: str


def _ordered_paragraphs(chapters: list[Chapter]) -> list[Paragraph]:
    result: list[Paragraph] = []
    for chapter in chapters:
        result.extend(chapter.paragraphs)
    return result


def _combined_profile(
    paragraphs: list[Paragraph],
    indices: list[int],
    total: int,
) -> TextProfile:
    text = "\n".join(paragraphs[index].normalized_text for index in indices)
    types = [paragraphs[index].node_type for index in indices]
    midpoint = sum(indices) / len(indices)
    return TextProfile.from_text(
        text,
        node_types=types,
        position=_position(round(midpoint), total),
    )


def _expected_ratio(paragraphs_source: list[Paragraph], paragraphs_target: list[Paragraph]) -> float:
    source_length = sum(text_length(paragraph.normalized_text) for paragraph in paragraphs_source)
    target_length = sum(text_length(paragraph.normalized_text) for paragraph in paragraphs_target)
    if source_length <= 0 or target_length <= 0:
        return 0.8
    return max(0.10, min(4.0, target_length / source_length))


def align_paragraphs(
    group: ChapterAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    config: AppConfig,
    *,
    similarity_provider: SimilarityProvider | None = None,
) -> ParagraphAlignment:
    """Align all paragraphs in a matched chapter group.

    Matched groups with more than one paragraph on a side are still marked
    for agent alignment; Python never asserts that a split/merge is a
    translation omission or addition.
    """

    source_chapters = sorted(source_chapters, key=lambda item: item.ordinal)
    target_chapters = sorted(target_chapters, key=lambda item: item.ordinal)
    source_paragraphs = _ordered_paragraphs(source_chapters)
    target_paragraphs = _ordered_paragraphs(target_chapters)
    if not source_paragraphs or not target_paragraphs:
        raise ValueError("paragraph alignment requires text on both sides")
    expected_ratio = _expected_ratio(source_paragraphs, target_paragraphs)
    paragraph_config = config.get("matching.paragraph", {})
    min_pair = float(paragraph_config.get("min_pair_score", 0.38))
    min_group = float(paragraph_config.get("min_group_score", 0.34))
    max_group = max(1, int(paragraph_config.get("max_group_size", 3)))
    group_penalty = float(paragraph_config.get("group_size_penalty", 0.01))
    sigma = float(paragraph_config.get("length_sigma", 1.15))
    weights = {
        "length": float(paragraph_config.get("length_weight", 0.45)),
        "context": float(paragraph_config.get("context_weight", 0.20)),
        "numbers": float(paragraph_config.get("number_weight", 0.35)),
    }
    ns = len(source_paragraphs)
    nt = len(target_paragraphs)
    dp = [[0.0] * (nt + 1) for _ in range(ns + 1)]
    back: list[list[tuple[str, int, int, _ParagraphSpan | None] | None]] = [
        [None] * (nt + 1) for _ in range(ns + 1)
    ]
    for i in range(1, ns + 1):
        dp[i][0] = dp[i - 1][0]
        back[i][0] = ("gap_source", 1, 0, None)
    for j in range(1, nt + 1):
        dp[0][j] = dp[0][j - 1]
        back[0][j] = ("gap_target", 0, 1, None)
    provider_cache: dict[tuple[int, int, int, int], tuple[float | None, str | None]] = {}

    def span_score(i: int, j: int, a: int, b: int) -> _ParagraphSpan | None:
        threshold = min_pair if a == 1 and b == 1 else min_group
        source_indices = list(range(i - a, i))
        target_indices = list(range(j - b, j))
        source_profile = _combined_profile(source_paragraphs, source_indices, ns)
        target_profile = _combined_profile(target_paragraphs, target_indices, nt)
        provider_score = None
        provider_name = None
        if similarity_provider is not None:
            key = (i, j, a, b)
            if key not in provider_cache:
                try:
                    value = similarity_provider.score(
                        source_profile.text,
                        target_profile.text,
                        context={
                            "chapter_id": group.chapter_id,
                            "source_paragraph_ids": [
                                source_paragraphs[index].paragraph_id for index in source_indices
                            ],
                            "target_paragraph_ids": [
                                target_paragraphs[index].paragraph_id for index in target_indices
                            ],
                        },
                    )
                    provider_cache[key] = (value, similarity_provider.name)
                except (RuntimeError, ValueError, OSError) as exc:
                    provider_cache[key] = (None, f"{similarity_provider.name} failed: {exc}")
            provider_score, provider_name = provider_cache[key]
        result = score_profiles(
            source_profile,
            target_profile,
            expected_ratio=expected_ratio,
            length_sigma=sigma,
            weights=weights,
            provider_name=provider_name,
            provider_score=provider_score,
        )
        if result.score < threshold:
            return None
        method = (
            "STRUCTURE_SEQUENCE_DP_1_TO_1"
            if a == 1 and b == 1
            else f"STRUCTURE_SEQUENCE_DP_{a}_TO_{b}"
        )
        return _ParagraphSpan(
            source_ids=[source_paragraphs[index].paragraph_id for index in source_indices],
            target_ids=[target_paragraphs[index].paragraph_id for index in target_indices],
            score=result.score,
            confidence=result.confidence,
            evidence=result.evidence,
            components=result.components,
            method=method,
        )

    for i in range(1, ns + 1):
        for j in range(1, nt + 1):
            best = dp[i - 1][j]
            best_op: tuple[str, int, int, _ParagraphSpan | None] = ("gap_source", 1, 0, None)
            if dp[i][j - 1] > best + 1e-12:
                best = dp[i][j - 1]
                best_op = ("gap_target", 0, 1, None)
            candidates: list[tuple[int, int]] = [(1, 1)]
            for span in range(2, max_group + 1):
                candidates.append((1, span))
                candidates.append((span, 1))
            for a, b in candidates:
                if a > i or b > j:
                    continue
                span = span_score(i, j, a, b)
                if span is None:
                    continue
                threshold = min_pair if a == 1 and b == 1 else min_group
                gain = span.score - threshold - group_penalty * max(0, a + b - 2)
                if gain <= 0:
                    continue
                candidate = dp[i - a][j - b] + gain
                if candidate > best + 1e-12:
                    best = candidate
                    best_op = ("match", a, b, span)
            dp[i][j] = best
            back[i][j] = best_op

    operations: list[tuple[str, int, int, _ParagraphSpan | None]] = []
    i, j = ns, nt
    while i > 0 or j > 0:
        operation = back[i][j]
        if operation is None:
            operation = ("gap_source", 1, 0, None) if i > 0 else ("gap_target", 0, 1, None)
        operations.append(operation)
        _, da, db, _ = operation
        i -= da
        j -= db
        if i < 0 or j < 0:
            raise RuntimeError("paragraph alignment backtracking escaped the DP matrix")
    operations.reverse()

    source_index = 0
    target_index = 0
    groups: list[AlignmentGroup] = []
    warnings: list[str] = []
    for ordinal, (op, da, db, span) in enumerate(operations, start=1):
        alignment_id = make_alignment_id(group.chapter_id, ordinal)
        if op == "match" and span is not None:
            source_slice = source_paragraphs[source_index : source_index + da]
            target_slice = target_paragraphs[target_index : target_index + db]
            source_index += da
            target_index += db
            if [item.paragraph_id for item in source_slice] != span.source_ids:
                raise RuntimeError("paragraph source span mismatch during reconstruction")
            if [item.paragraph_id for item in target_slice] != span.target_ids:
                raise RuntimeError("paragraph target span mismatch during reconstruction")
            status = span.confidence
            if status == "UNMATCHED":
                status = MatchStatus.LOW
            if da > 1 or db > 1:
                status = MatchStatus.MEDIUM if span.score >= 0.62 else MatchStatus.LOW
            if status == MatchStatus.LOW:
                warnings.append(
                    f"{alignment_id} is LOW confidence and requires agent alignment"
                )
            groups.append(
                AlignmentGroup(
                    alignment_id=alignment_id,
                    source_paragraph_ids=list(span.source_ids),
                    target_paragraph_ids=list(span.target_ids),
                    status=status,
                    method=span.method,
                    confidence=span.score,
                    evidence=list(span.evidence),
                    needs_agent_alignment=status != MatchStatus.HIGH,
                )
            )
        elif op == "gap_source":
            paragraph = source_paragraphs[source_index]
            source_index += 1
            warnings.append(f"unmatched source paragraph: {paragraph.paragraph_id}")
            groups.append(
                AlignmentGroup(
                    alignment_id=alignment_id,
                    source_paragraph_ids=[paragraph.paragraph_id],
                    target_paragraph_ids=[],
                    status=MatchStatus.UNMATCHED_SOURCE,
                    method="NO_MATCH",
                    confidence=0.0,
                    evidence=["no target paragraph candidate exceeded the threshold"],
                    needs_agent_alignment=True,
                )
            )
        else:
            paragraph = target_paragraphs[target_index]
            target_index += 1
            warnings.append(f"unmatched target paragraph: {paragraph.paragraph_id}")
            groups.append(
                AlignmentGroup(
                    alignment_id=alignment_id,
                    source_paragraph_ids=[],
                    target_paragraph_ids=[paragraph.paragraph_id],
                    status=MatchStatus.UNMATCHED_TARGET,
                    method="NO_MATCH",
                    confidence=0.0,
                    evidence=["no source paragraph candidate exceeded the threshold"],
                    needs_agent_alignment=True,
                )
            )
    if source_index != ns or target_index != nt:
        raise RuntimeError("paragraph alignment did not consume all paragraphs")
    return ParagraphAlignment(
        chapter_id=group.chapter_id,
        source_chapter_ids=list(group.source_chapter_ids),
        target_chapter_ids=list(group.target_chapter_ids),
        groups=groups,
        source_paragraph_ids=[paragraph.paragraph_id for paragraph in source_paragraphs],
        target_paragraph_ids=[paragraph.paragraph_id for paragraph in target_paragraphs],
        warnings=warnings,
        schema_version=config.versions["schema_version"],
        alignment_version=config.versions["alignment_version"],
    )
