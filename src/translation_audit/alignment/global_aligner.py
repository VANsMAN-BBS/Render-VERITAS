"""Global semantic paragraph alignment with drift detection and window repair.

The base monotonic DP is retained, but its score is extended with cross-language
numeric/entity anchors and the result is checked for sequence drift. Suspect
windows are re-aligned as complete windows instead of fixing only the first
bad pair.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import Any, Iterable

from ..config import AppConfig
from ..models.alignment import AlignmentGroup, ChapterAlignment, MatchStatus, ParagraphAlignment
from ..models.chapter import Chapter
from ..models.paragraph import Paragraph
from ..utils.ids import make_alignment_id
from ..utils.text import normalize_text, text_length
from .features import (
    EmbeddingProvider,
    ParagraphFeatures,
    SpanFeatures,
    build_paragraph_features,
    build_span_features,
)
from .paragraph_matcher import align_paragraphs
from .semantic_blocks import SemanticBlock, blocks_for_chapters

ENGINE_NAME = "GLOBAL_SEMANTIC_V2"
CALIBRATION_VERSION = "UNCALIBRATED_STRUCTURAL_V2"
ANOMALY_AI_TYPES = {
    "SEMANTIC_MISMATCH",
    "SEQUENCE_DRIFT",
    "ALIGNMENT_CASCADE",
    "ANCHOR_CONFLICT",
    "NEIGHBORING_MATCH_CONFLICT",
    "LOCAL_COVERAGE_ANOMALY",
    "GAP_ANOMALY",
    "OFFSET_SHIFT",
}


def _ordered(chapters: Iterable[Chapter]) -> list[Paragraph]:
    result: list[Paragraph] = []
    for chapter in sorted(chapters, key=lambda item: item.ordinal):
        result.extend(chapter.paragraphs)
    return result


def _subset_chapter(chapter: Chapter, paragraphs: list[Paragraph], suffix: str) -> Chapter:
    ids = {item.paragraph_id for item in paragraphs}
    return Chapter(
        chapter_id=f"{chapter.chapter_id}{suffix}",
        side=chapter.side,
        book_id=chapter.book_id,
        ordinal=chapter.ordinal,
        title=chapter.title,
        nav_label=chapter.nav_label,
        source_files=chapter.source_files,
        spine_indices=chapter.spine_indices,
        paragraphs=[item for item in chapter.paragraphs if item.paragraph_id in ids],
    )


def _span_features_for(
    group: AlignmentGroup,
    source_features: list[ParagraphFeatures],
    target_features: list[ParagraphFeatures],
    source_index: dict[str, int],
    target_index: dict[str, int],
    *,
    embedder: EmbeddingProvider | None = None,
    cache=None,
    language: str = "",
) -> SpanFeatures:
    source_indices = [
        source_index[pid]
        for pid in group.source_paragraph_ids
        if pid in source_index
    ]
    target_indices = [
        target_index[pid]
        for pid in group.target_paragraph_ids
        if pid in target_index
    ]
    source = [source_features[index] for index in source_indices]
    target = [target_features[index] for index in target_indices]
    if not source or not target:
        return SpanFeatures(
            source_ids=list(group.source_paragraph_ids),
            target_ids=list(group.target_paragraph_ids),
            source_text="",
            target_text="",
            source_characters=sum(item.characters for item in source),
            target_characters=sum(item.characters for item in target),
            source_sentences=sum(item.sentences for item in source),
            target_sentences=sum(item.sentences for item in target),
            numbers=tuple(dict.fromkeys(n for item in source for n in item.numbers)),
            target_numbers=tuple(
                dict.fromkeys(n for item in target for n in item.numbers)
            ),
            latin_tokens=tuple(
                dict.fromkeys(t for item in source for t in item.latin_tokens)
            ),
            target_latin_tokens=tuple(
                dict.fromkeys(t for item in target for t in item.latin_tokens)
            ),
            source_position=0.5,
            target_position=0.5,
        )
    return build_span_features(
        source,
        target,
        embedder=embedder,
        cache=cache,
        language=language,
    )


def _quality(
    group: AlignmentGroup,
    span: SpanFeatures,
    expected_ratio: float,
) -> tuple[str, float, list[str]]:
    reasons: list[str] = []
    base = float(group.confidence)
    ratio = (
        span.target_characters / span.source_characters
        if span.source_characters
        else 0.0
    )
    length_conflict = (
        span.source_characters > 40
        and span.target_characters > 0
        and (ratio < expected_ratio * 0.35 or ratio > expected_ratio * 2.8)
    )
    if length_conflict:
        reasons.append(f"length_ratio_conflict={ratio:.3f}")
    penalty = 0.0
    if span.mismatch_penalty:
        penalty += span.mismatch_penalty
        reasons.append("anchor_or_entity_conflict")
    if length_conflict:
        penalty += 0.12
    score = max(0.0, min(1.0, base - penalty))
    if group.status in {MatchStatus.UNMATCHED_SOURCE, MatchStatus.UNMATCHED_TARGET}:
        return "UNRESOLVED", 0.0, ["unmatched"]
    if score >= 0.82 and span.entity_anchor >= 0.35 and not length_conflict:
        return "HIGH", score, reasons
    if score >= 0.62 and not length_conflict:
        return "MEDIUM", score, reasons
    if score >= 0.40:
        return "LOW", score, reasons
    return "UNRESOLVED", score, reasons or ["score_below_quality_floor"]


def _anomaly(
    *,
    anomaly_type: str,
    severity: str,
    group: AlignmentGroup,
    evidence: list[str],
    recommendation: str,
) -> dict[str, Any]:
    return {
        "type": anomaly_type,
        "severity": severity,
        "alignment_id": group.alignment_id,
        "source_paragraph_ids": list(group.source_paragraph_ids),
        "target_paragraph_ids": list(group.target_paragraph_ids),
        "evidence": evidence,
        "recommendation": recommendation,
        "needs_ai_review": anomaly_type in ANOMALY_AI_TYPES
        and severity in {"HIGH", "MEDIUM"},
    }


def _detect_offset_shift(
    groups: list[AlignmentGroup],
    source_index: dict[str, int] | None,
    target_index: dict[str, int] | None,
    *,
    run_length: int = 4,
    min_deviation: float = 2.0,
) -> list[dict[str, Any]]:
    """Detect a sustained local ordinal offset.

    Offsets are normalised by the chapter paragraph-count ratio so that normal
    1:N/N:1 splits do not look like drift. The baseline is the chapter median;
    only a sustained deviation of at least two paragraphs is reported.
    """

    if not source_index or not target_index:
        return []
    matched: list[tuple[AlignmentGroup, int, int]] = []
    for group in groups:
        if not group.source_paragraph_ids or not group.target_paragraph_ids:
            continue
        source_positions = [
            source_index[pid]
            for pid in group.source_paragraph_ids
            if pid in source_index
        ]
        target_positions = [
            target_index[pid]
            for pid in group.target_paragraph_ids
            if pid in target_index
        ]
        if not source_positions or not target_positions:
            continue
        matched.append((group, min(source_positions), min(target_positions)))
    if len(matched) < run_length:
        return []
    ratio = max(0.1, len(target_index) / max(1, len(source_index)))
    offsets = [target - source * ratio for _, source, target in matched]
    ordered = sorted(offsets)
    middle = len(ordered) // 2
    baseline = (
        ordered[middle]
        if len(ordered) % 2
        else (ordered[middle - 1] + ordered[middle]) / 2
    )
    anomalies: list[dict[str, Any]] = []
    index = 0
    while index <= len(offsets) - run_length:
        deviations = [offsets[i] - baseline for i in range(index, index + run_length)]
        if all(abs(value) >= min_deviation for value in deviations) and (
            all(value > 0 for value in deviations)
            or all(value < 0 for value in deviations)
        ):
            run = list(range(index, index + run_length))
            sign = deviations[0] > 0
            while run[-1] + 1 < len(offsets):
                nxt = offsets[run[-1] + 1] - baseline
                if (nxt > 0) == sign and abs(nxt) >= min_deviation:
                    run.append(run[-1] + 1)
                else:
                    break
            window = [matched[position] for position in run]
            anomalies.append(
                {
                    "type": "OFFSET_SHIFT",
                    "severity": "MEDIUM",
                    "alignment_id": window[0][0].alignment_id,
                    "source_paragraph_ids": [
                        pid
                        for group, _, _ in window
                        for pid in group.source_paragraph_ids
                    ],
                    "target_paragraph_ids": [
                        pid
                        for group, _, _ in window
                        for pid in group.target_paragraph_ids
                    ],
                    "evidence": [
                        f"sustained ordinal offset={deviations[0]:+.1f} paragraphs over {len(window)} groups",
                        f"chapter paragraph ratio={ratio:.3f}",
                        "ordinal offset only; verify with anchors before acceptance",
                    ],
                    "recommendation": "recompute the local window; do not auto-confirm",
                    "needs_ai_review": True,
                }
            )
            index = run[-1] + 1
        else:
            index += 1
    return anomalies


def _detect_anomalies(
    groups: list[AlignmentGroup],
    spans: list[SpanFeatures],
    expected_ratio: float,
    *,
    window_size: int = 5,
    source_index: dict[str, int] | None = None,
    target_index: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    run_start = None
    run_length = 0

    def low_or_unmatched(index: int) -> bool:
        group = groups[index]
        return group.status in {
            MatchStatus.LOW,
            MatchStatus.UNMATCHED_SOURCE,
            MatchStatus.UNMATCHED_TARGET,
        }

    for index, group in enumerate(groups):
        span = spans[index]
        quality, adjusted, reasons = _quality(group, span, expected_ratio)
        group.quality = quality
        group.confidence = adjusted
        group.score_components = {
            "base_score": float(group.confidence),
            "semantic_similarity": span.semantic_similarity or 0.0,
            "numeric_anchor": span.numeric_anchor,
            "entity_anchor": span.entity_anchor,
            "terminology_overlap": span.terminology_overlap,
            "mismatch_penalty": span.mismatch_penalty,
            "source_characters": float(span.source_characters),
            "target_characters": float(span.target_characters),
        }
        if span.numeric_evidence.startswith("NUMERIC_CONFLICT"):
            anomalies.append(
                _anomaly(
                    anomaly_type="ANCHOR_CONFLICT",
                    severity="HIGH",
                    group=group,
                    evidence=[span.numeric_evidence, *reasons],
                    recommendation="recompute local window; do not auto-confirm",
                )
            )
            anomalies.append(
                _anomaly(
                    anomaly_type="SEMANTIC_MISMATCH",
                    severity="HIGH",
                    group=group,
                    evidence=[span.numeric_evidence],
                    recommendation="compare neighboring anchors before confirmation",
                )
            )
        if group.status in {
            MatchStatus.UNMATCHED_SOURCE,
            MatchStatus.UNMATCHED_TARGET,
        }:
            anomalies.append(
                _anomaly(
                    anomaly_type="GAP_ANOMALY",
                    severity="MEDIUM",
                    group=group,
                    evidence=["no reliable candidate above threshold"],
                    recommendation="expand local window and re-run global DP",
                )
            )
        if group.status in {MatchStatus.LOW, MatchStatus.MEDIUM} and quality in {
            "LOW",
            "UNRESOLVED",
        }:
            anomalies.append(
                _anomaly(
                    anomaly_type="SEQUENCE_DRIFT",
                    severity="MEDIUM" if quality == "LOW" else "HIGH",
                    group=group,
                    evidence=[f"quality={quality}", *group.evidence[:3]],
                    recommendation="recompute the full local window",
                )
            )
        if len(group.source_paragraph_ids) > 1 or len(group.target_paragraph_ids) > 1:
            if span.entity_anchor < 0.2:
                anomalies.append(
                    _anomaly(
                        anomaly_type=(
                            "UNEXPECTED_MERGE"
                            if len(group.source_paragraph_ids) > len(group.target_paragraph_ids)
                            else "UNEXPECTED_SPLIT"
                        ),
                        severity="LOW",
                        group=group,
                        evidence=[
                            f"{len(group.source_paragraph_ids)}:{len(group.target_paragraph_ids)} without strong anchor",
                            *span.evidence,
                        ],
                        recommendation="retain as review candidate; do not split text",
                    )
                )
        if low_or_unmatched(index):
            if run_start is None:
                run_start = index
            run_length += 1
        else:
            if run_start is not None and run_length >= 2:
                anomalies.append(
                    {
                        "type": "ALIGNMENT_CASCADE",
                        "severity": "HIGH",
                        "alignment_id": groups[run_start].alignment_id,
                        "source_paragraph_ids": [
                            pid
                            for item in groups[run_start : run_start + run_length]
                            for pid in item.source_paragraph_ids
                        ],
                        "target_paragraph_ids": [
                            pid
                            for item in groups[run_start : run_start + run_length]
                            for pid in item.target_paragraph_ids
                        ],
                        "evidence": [f"{run_length} consecutive low/unmatched groups"],
                        "recommendation": "recompute the complete cascade window",
                        "needs_ai_review": True,
                    }
                )
            run_start = None
            run_length = 0
    if run_start is not None and run_length >= 2:
        anomalies.append(
            {
                "type": "ALIGNMENT_CASCADE",
                "severity": "HIGH",
                "alignment_id": groups[run_start].alignment_id,
                "source_paragraph_ids": [
                    pid
                    for item in groups[run_start : run_start + run_length]
                    for pid in item.source_paragraph_ids
                ],
                "target_paragraph_ids": [
                    pid
                    for item in groups[run_start : run_start + run_length]
                    for pid in item.target_paragraph_ids
                ],
                "evidence": [f"{run_length} consecutive low/unmatched groups"],
                "recommendation": "recompute the complete cascade window",
                "needs_ai_review": True,
            }
        )

    # Adjacent conflicts/cascades.
    for index in range(1, len(groups)):
        if (
            groups[index - 1].quality in {"LOW", "UNRESOLVED"}
            and groups[index].quality in {"LOW", "UNRESOLVED"}
        ):
            anomalies.append(
                _anomaly(
                    anomaly_type="NEIGHBORING_MATCH_CONFLICT",
                    severity="MEDIUM",
                    group=groups[index],
                    evidence=["adjacent groups are both low quality"],
                    recommendation="recompute both neighboring windows",
                )
            )

    # Sliding local coverage.
    for start in range(0, max(1, len(groups) - window_size + 1)):
        window = groups[start : start + window_size]
        if len(window) < 3:
            continue
        coverage = sum(
            1 for item in window if item.source_paragraph_ids and item.target_paragraph_ids
        ) / len(window)
        if coverage < 0.45:
            anomalies.append(
                {
                    "type": "LOCAL_COVERAGE_ANOMALY",
                    "severity": "MEDIUM",
                    "alignment_id": window[0].alignment_id,
                    "source_paragraph_ids": [
                        pid for item in window for pid in item.source_paragraph_ids
                    ],
                    "target_paragraph_ids": [
                        pid for item in window for pid in item.target_paragraph_ids
                    ],
                    "evidence": [f"local coverage={coverage:.3f}"],
                    "recommendation": "recompute local coverage window",
                    "needs_ai_review": True,
                }
            )
    anomalies.extend(
        _detect_offset_shift(groups, source_index, target_index)
    )
    return anomalies


def _merge_windows(
    anomalies: list[dict[str, Any]],
    groups: list[AlignmentGroup],
    source_index: dict[str, int],
    target_index: dict[str, int],
    *,
    context: int = 2,
    max_source_span: int = 14,
    max_target_span: int = 16,
    max_windows: int = 6,
    source_blocks: list[SemanticBlock] | None = None,
    target_blocks: list[SemanticBlock] | None = None,
) -> list[tuple[int, int, int, int]]:
    source_block_map: dict[str, tuple[int, int]] = {}
    for block in source_blocks or []:
        positions = [
            source_index[item]
            for item in block.paragraph_ids
            if item in source_index
        ]
        if positions:
            for item in block.paragraph_ids:
                source_block_map[item] = (min(positions), max(positions))
    target_block_map: dict[str, tuple[int, int]] = {}
    for block in target_blocks or []:
        positions = [
            target_index[item]
            for item in block.paragraph_ids
            if item in target_index
        ]
        if positions:
            for item in block.paragraph_ids:
                target_block_map[item] = (min(positions), max(positions))
    spans: list[tuple[int, int, int, int]] = []
    for anomaly in anomalies:
        source_positions = sorted(
            source_index[pid]
            for pid in anomaly.get("source_paragraph_ids", [])
            if pid in source_index
        )
        target_positions = sorted(
            target_index[pid]
            for pid in anomaly.get("target_paragraph_ids", [])
            if pid in target_index
        )
        if not source_positions or not target_positions:
            continue
        source_start = min(source_positions)
        source_end = max(source_positions)
        target_start = min(target_positions)
        target_end = max(target_positions)
        for pid in anomaly.get("source_paragraph_ids", []):
            if pid in source_block_map:
                source_start = min(source_start, source_block_map[pid][0])
                source_end = max(source_end, source_block_map[pid][1])
        for pid in anomaly.get("target_paragraph_ids", []):
            if pid in target_block_map:
                target_start = min(target_start, target_block_map[pid][0])
                target_end = max(target_end, target_block_map[pid][1])
        spans.append(
            (
                max(0, source_start - context),
                source_end + context,
                max(0, target_start - context),
                target_end + context,
            )
        )
    merged: list[tuple[int, int, int, int]] = []
    for span in sorted(spans):
        if not merged:
            merged.append(span)
            continue
        last = merged[-1]
        merged_source = (min(last[0], span[0]), max(last[1], span[1]))
        merged_target = (min(last[2], span[2]), max(last[3], span[3]))
        overlaps = span[0] <= last[1] + 1 or span[2] <= last[3] + 1
        if (
            overlaps
            and merged_source[1] - merged_source[0] + 1 <= max_source_span
            and merged_target[1] - merged_target[0] + 1 <= max_target_span
        ):
            merged[-1] = (
                merged_source[0],
                merged_source[1],
                merged_target[0],
                merged_target[1],
            )
        else:
            merged.append(span)
        if len(merged) >= max_windows:
            break
    return merged


def _order_alignment_groups(
    groups: list[AlignmentGroup],
    source_index: dict[str, int],
    target_index: dict[str, int],
) -> list[AlignmentGroup]:
    """Order groups so source and target paragraph order stay monotonic.

    Matched groups are sorted by source position. Source-only unmatched groups
    are merged in source order; target-only unmatched groups are merged in
    target order. The validator ignores the missing side, so this keeps both
    order checks valid without weakening them.
    """

    def min_position(item: AlignmentGroup, index: dict[str, int], attr: str) -> int | None:
        positions = [index[pid] for pid in getattr(item, attr) if pid in index]
        return min(positions) if positions else None

    matched: list[AlignmentGroup] = []
    source_only: list[AlignmentGroup] = []
    target_only: list[AlignmentGroup] = []
    empty: list[AlignmentGroup] = []
    for item in groups:
        has_source = bool(item.source_paragraph_ids)
        has_target = bool(item.target_paragraph_ids)
        if has_source and has_target:
            matched.append(item)
        elif has_source:
            source_only.append(item)
        elif has_target:
            target_only.append(item)
        else:
            empty.append(item)

    matched.sort(
        key=lambda item: (
            min_position(item, source_index, "source_paragraph_ids") or 0,
            min_position(item, target_index, "target_paragraph_ids") or 0,
        )
    )
    source_only.sort(
        key=lambda item: min_position(item, source_index, "source_paragraph_ids") or 0
    )
    target_only.sort(
        key=lambda item: min_position(item, target_index, "target_paragraph_ids") or 0
    )

    merged: list[AlignmentGroup] = []
    source_cursor = 0
    for item in matched:
        source_position = min_position(item, source_index, "source_paragraph_ids")
        while source_cursor < len(source_only):
            candidate = min_position(
                source_only[source_cursor], source_index, "source_paragraph_ids"
            )
            if (
                source_position is not None
                and candidate is not None
                and candidate < source_position
            ):
                merged.append(source_only[source_cursor])
                source_cursor += 1
            else:
                break
        merged.append(item)
    merged.extend(source_only[source_cursor:])

    ordered: list[AlignmentGroup] = []
    target_cursor = 0
    for item in merged:
        target_position = min_position(item, target_index, "target_paragraph_ids")
        if target_position is not None:
            while target_cursor < len(target_only):
                candidate = min_position(
                    target_only[target_cursor], target_index, "target_paragraph_ids"
                )
                if candidate is not None and candidate < target_position:
                    ordered.append(target_only[target_cursor])
                    target_cursor += 1
                else:
                    break
        ordered.append(item)
    ordered.extend(target_only[target_cursor:])
    ordered.extend(empty)
    return ordered


def align_paragraphs_global(
    group: ChapterAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    config: AppConfig,
    *,
    embedder: EmbeddingProvider | None = None,
    cache=None,
    enable_window_repair: bool = True,
) -> ParagraphAlignment:
    source_paragraphs = _ordered(source_chapters)
    target_paragraphs = _ordered(target_chapters)
    baseline = align_paragraphs(
        group,
        source_chapters,
        target_chapters,
        config,
    )
    source_features = build_paragraph_features(source_paragraphs)
    target_features = build_paragraph_features(target_paragraphs)
    source_index = {
        item.paragraph_id: index for index, item in enumerate(source_paragraphs)
    }
    target_index = {
        item.paragraph_id: index for index, item in enumerate(target_paragraphs)
    }
    expected_ratio = (
        sum(item.characters for item in target_features)
        / max(1, sum(item.characters for item in source_features))
    )
    expected_ratio = max(0.10, min(4.0, expected_ratio or 0.8))
    source_blocks = blocks_for_chapters(
        source_chapters,
        side="source",
        config=(config.get("matching.semantic_blocks", {}) if hasattr(config, "get") else {}),
    )
    target_blocks = blocks_for_chapters(
        target_chapters,
        side="target",
        config=(config.get("matching.semantic_blocks", {}) if hasattr(config, "get") else {}),
    )

    groups = list(baseline.groups)
    spans = [
        _span_features_for(
            item,
            source_features,
            target_features,
            source_index,
            target_index,
            embedder=embedder,
            cache=cache,
            language=group.chapter_id,
        )
        for item in groups
    ]
    anomalies = _detect_anomalies(
        groups,
        spans,
        expected_ratio,
        source_index=source_index,
        target_index=target_index,
    )
    repaired_windows: list[dict[str, Any]] = []

    repair_types = {
        "ANCHOR_CONFLICT",
        "GAP_ANOMALY",
        "ALIGNMENT_CASCADE",
        "SEQUENCE_DRIFT",
    }
    repair_anomalies = [
        anomaly
        for anomaly in anomalies
        if anomaly.get("type") in repair_types
        and anomaly.get("severity") in {"HIGH", "MEDIUM"}
    ]
    if enable_window_repair and repair_anomalies:
        windows = _merge_windows(
            repair_anomalies,
            groups,
            source_index,
            target_index,
            context=2,
            max_source_span=14,
            max_target_span=16,
            max_windows=6,
        )

        source_chapter = sorted(source_chapters, key=lambda item: item.ordinal)[0]
        target_chapter = sorted(target_chapters, key=lambda item: item.ordinal)[0]
        for window_index, (s0, s1, t0, t1) in enumerate(windows, start=1):
            if s1 - s0 < 1 and t1 - t0 < 1:
                continue
            source_subset = source_paragraphs[s0 : s1 + 1]
            target_subset = target_paragraphs[t0 : t1 + 1]
            if not source_subset or not target_subset:
                continue
            local_group = ChapterAlignment(
                chapter_id=f"CH{group.chapter_id[-3:]}" if group.chapter_id[-3:].isdigit() else "CH999",
                source_chapter_ids=list(group.source_chapter_ids),
                target_chapter_ids=list(group.target_chapter_ids),
                relation=group.relation,
                status=group.status,
                confidence=group.confidence,
                method="WINDOW_REPAIR",
            )
            local = align_paragraphs(
                local_group,
                [_subset_chapter(source_chapter, source_subset, f"_W{window_index}")],
                [_subset_chapter(target_chapter, target_subset, f"_W{window_index}")],
                config,
            )
            removed = []
            residuals = []
            for item in groups:
                inside_source = [
                    pid
                    for pid in item.source_paragraph_ids
                    if pid in source_index and s0 <= source_index[pid] <= s1
                ]
                outside_source = [
                    pid
                    for pid in item.source_paragraph_ids
                    if pid not in inside_source
                ]
                inside_target = [
                    pid
                    for pid in item.target_paragraph_ids
                    if pid in target_index and t0 <= target_index[pid] <= t1
                ]
                outside_target = [
                    pid
                    for pid in item.target_paragraph_ids
                    if pid not in inside_target
                ]
                if not inside_source and not inside_target:
                    continue
                removed.append(item)
                if outside_source and outside_target:
                    residuals.append(
                        AlignmentGroup(
                            alignment_id=item.alignment_id + "_S",
                            source_paragraph_ids=outside_source,
                            target_paragraph_ids=[],
                            status=MatchStatus.UNMATCHED_SOURCE,
                            method="WINDOW_BOUNDARY_RESIDUAL",
                            confidence=0.0,
                            evidence=[
                                "group crossed repaired window; both sides kept unresolved"
                            ],
                            needs_agent_alignment=True,
                            quality="UNRESOLVED",
                        )
                    )
                    residuals.append(
                        AlignmentGroup(
                            alignment_id=item.alignment_id + "_T",
                            source_paragraph_ids=[],
                            target_paragraph_ids=outside_target,
                            status=MatchStatus.UNMATCHED_TARGET,
                            method="WINDOW_BOUNDARY_RESIDUAL",
                            confidence=0.0,
                            evidence=[
                                "group crossed repaired window; both sides kept unresolved"
                            ],
                            needs_agent_alignment=True,
                            quality="UNRESOLVED",
                        )
                    )
                elif outside_source or outside_target:
                    residuals.append(
                        AlignmentGroup(
                            alignment_id=item.alignment_id,
                            source_paragraph_ids=outside_source,
                            target_paragraph_ids=outside_target,
                            status=(
                                MatchStatus.UNMATCHED_SOURCE
                                if outside_source
                                else MatchStatus.UNMATCHED_TARGET
                            ),
                            method="WINDOW_BOUNDARY_RESIDUAL",
                            confidence=0.0,
                            evidence=["residual of a group crossing the repaired window"],
                            needs_agent_alignment=True,
                            quality="UNRESOLVED",
                        )
                    )
            groups = [item for item in groups if item not in removed]
            groups.extend(local.groups)
            groups.extend(residuals)
            repaired_windows.append(
                {
                    "window": window_index,
                    "source_paragraph_ids": [item.paragraph_id for item in source_subset],
                    "target_paragraph_ids": [item.paragraph_id for item in target_subset],
                    "removed_group_count": len(removed),
                    "recomputed_group_count": len(local.groups),
                }
            )

        groups = _order_alignment_groups(groups, source_index, target_index)
        for ordinal, item in enumerate(groups, start=1):
            item.alignment_id = make_alignment_id(group.chapter_id, ordinal)
        spans = [
            _span_features_for(
                item,
                source_features,
                target_features,
                source_index,
                target_index,
                embedder=embedder,
                cache=cache,
                language=group.chapter_id,
            )
            for item in groups
        ]

    anomalies = _detect_anomalies(
        groups,
        spans,
        expected_ratio,
        source_index=source_index,
        target_index=target_index,
    )
    anomaly_by_group: dict[str, list[dict[str, Any]]] = {}
    for anomaly in anomalies:
        anomaly_by_group.setdefault(anomaly.get("alignment_id"), []).append(anomaly)
    for item in groups:
        item.anomalies = anomaly_by_group.get(item.alignment_id, [])
        if item.anomalies:
            item.needs_agent_alignment = True
        if item.quality in {"HIGH", "MEDIUM"} and not item.anomalies:
            item.needs_agent_alignment = False
        elif item.quality == "HIGH":
            item.needs_agent_alignment = bool(item.anomalies)

    quality_counts = Counter(item.quality for item in groups)
    anomaly_counts = Counter(item["type"] for item in anomalies)
    relation_counts = Counter(
        (
            "UNMATCHED_TARGET"
            if not item.source_paragraph_ids
            else (
                "UNMATCHED_SOURCE"
                if not item.target_paragraph_ids
                else (
                    "1:1"
                    if len(item.source_paragraph_ids) == 1
                    and len(item.target_paragraph_ids) == 1
                    else (
                        "1:N"
                        if len(item.source_paragraph_ids) == 1
                        else ("N:1" if len(item.target_paragraph_ids) == 1 else "N:M")
                    )
                )
            )
        )
        for item in groups
    )
    matched = [item for item in groups if item.source_paragraph_ids and item.target_paragraph_ids]
    report = {
        "engine": ENGINE_NAME,
        "calibration_version": CALIBRATION_VERSION,
        "calibration_note": "Scores are uncalibrated structural/anchor scores, not correctness probabilities.",
        "expected_ratio": round(expected_ratio, 6),
        "group_count": len(groups),
        "matched_count": len(matched),
        "unmatched_source": sum(
            1 for item in groups if item.status == MatchStatus.UNMATCHED_SOURCE
        ),
        "unmatched_target": sum(
            1 for item in groups if item.status == MatchStatus.UNMATCHED_TARGET
        ),
        "relation_counts": dict(relation_counts),
        "quality_counts": dict(quality_counts),
        "anomaly_count": len(anomalies),
        "anomaly_counts": dict(anomaly_counts),
        "ai_review_windows": sum(
            1 for item in anomalies if item.get("needs_ai_review")
        ),
        "repaired_windows": repaired_windows,
        "source_coverage": (
            sum(len(item.source_paragraph_ids) for item in matched)
            / max(1, len(source_paragraphs))
        ),
        "target_coverage": (
            sum(len(item.target_paragraph_ids) for item in matched)
            / max(1, len(target_paragraphs))
        ),
        "semantic_blocks": {
            "source": len(source_blocks),
            "target": len(target_blocks),
        },
        "embedding": {
            "available": bool(embedder and getattr(embedder, "available", False)),
            "provider": getattr(embedder, "name", None),
            "version": getattr(embedder, "version", None),
            "note": "No embedding provider is configured; scores are structural/anchor only."
            if not (embedder and getattr(embedder, "available", False))
            else "Embedding provider configured.",
        },
    }
    return ParagraphAlignment(
        chapter_id=group.chapter_id,
        source_chapter_ids=list(group.source_chapter_ids),
        target_chapter_ids=list(group.target_chapter_ids),
        groups=groups,
        source_paragraph_ids=[item.paragraph_id for item in source_paragraphs],
        target_paragraph_ids=[item.paragraph_id for item in target_paragraphs],
        warnings=list(baseline.warnings),
        schema_version=config.versions["schema_version"],
        alignment_version=config.versions["alignment_version"],
        method=ENGINE_NAME,
        engine=ENGINE_NAME,
        quality_report=report,
        anomalies=anomalies,
        semantic_blocks={
            "source": [block.to_dict() for block in source_blocks],
            "target": [block.to_dict() for block in target_blocks],
        },
        feature_report={
            "embedding": report["embedding"],
            "calibration_version": CALIBRATION_VERSION,
        },
    )


__all__ = ["ENGINE_NAME", "align_paragraphs_global"]
