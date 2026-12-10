"""Build bounded AI-review windows from local alignment anomalies.

This module never calls a Provider and never changes the formal alignment. It
produces review candidates for the existing Stage24 AI alignment executor.
"""

from __future__ import annotations

from typing import Any

from ..models.alignment import ParagraphAlignment

REVIEW_TYPES = {
    "SEMANTIC_MISMATCH",
    "SEQUENCE_DRIFT",
    "ALIGNMENT_CASCADE",
    "ANCHOR_CONFLICT",
    "NEIGHBORING_MATCH_CONFLICT",
    "LOCAL_COVERAGE_ANOMALY",
    "GAP_ANOMALY",
    "OFFSET_SHIFT",
}


def build_review_windows(
    alignment: ParagraphAlignment,
    *,
    max_windows: int = 5,
    context_groups: int = 3,
) -> list[dict[str, Any]]:
    groups = alignment.groups
    group_index = {group.alignment_id: index for index, group in enumerate(groups)}
    priority = {
        "ANCHOR_CONFLICT": 0,
        "SEMANTIC_MISMATCH": 0,
        "GAP_ANOMALY": 1,
        "ALIGNMENT_CASCADE": 2,
        "SEQUENCE_DRIFT": 3,
        "NEIGHBORING_MATCH_CONFLICT": 4,
        "LOCAL_COVERAGE_ANOMALY": 4,
        "OFFSET_SHIFT": 5,
    }
    ordered = sorted(
        alignment.anomalies,
        key=lambda item: (
            priority.get(str(item.get("type")), 9),
            0 if item.get("severity") == "HIGH" else 1,
            (
                (item.get("source_paragraph_ids") or [""])[0]
                or (item.get("target_paragraph_ids") or [""])[0]
            ),
        ),
    )
    windows: list[dict[str, Any]] = []
    for anomaly in ordered:
        if anomaly.get("type") not in REVIEW_TYPES:
            continue
        if not anomaly.get("needs_ai_review"):
            continue
        index = group_index.get(anomaly.get("alignment_id"))
        if index is None:
            continue
        start = max(0, index - context_groups)
        end = min(len(groups) - 1, index + context_groups)
        window_groups = groups[start : end + 1]
        source_ids = [
            pid for group in window_groups for pid in group.source_paragraph_ids
        ]
        target_ids = [
            pid for group in window_groups for pid in group.target_paragraph_ids
        ]
        windows.append(
            {
                "window_id": f"REVIEW_{alignment.chapter_id}_{len(windows) + 1:03d}",
                "chapter_id": alignment.chapter_id,
                "anomaly_type": anomaly.get("type"),
                "severity": anomaly.get("severity"),
                "evidence": list(anomaly.get("evidence", [])),
                "source_paragraph_ids": source_ids,
                "target_paragraph_ids": target_ids,
                "current_relations": [
                    {
                        "alignment_id": group.alignment_id,
                        "source_paragraph_ids": list(group.source_paragraph_ids),
                        "target_paragraph_ids": list(group.target_paragraph_ids),
                        "status": group.status,
                        "quality": group.quality,
                        "confidence": group.confidence,
                        "method": group.method,
                        "anomalies": [item.get("type") for item in group.anomalies],
                    }
                    for group in window_groups
                ],
                "local_candidates": [
                    {
                        "source_paragraph_ids": list(group.source_paragraph_ids),
                        "target_paragraph_ids": list(group.target_paragraph_ids),
                        "quality": group.quality,
                        "confidence": group.confidence,
                        "components": dict(group.score_components),
                    }
                    for group in window_groups
                ],
                "instructions": {
                    "allow_unresolved": True,
                    "do_not_cross_chapter": True,
                    "use_only_given_paragraph_ids": True,
                    "return_schema": [
                        "proposed_relations",
                        "source_ids",
                        "target_ids",
                        "relation_type",
                        "confidence",
                        "evidence",
                        "unresolved_reason",
                        "warnings",
                    ],
                },
            }
        )
        if len(windows) >= max_windows:
            break
    return windows


__all__ = ["build_review_windows"]
