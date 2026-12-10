"""Deterministic shadow provider for v2 infrastructure tests.

This is **not** an AI model. It is an offline baseline that consumes the v2 task
package and produces a schema-valid alignment result so the v2 ingestion, coverage
and validation path can be exercised without a model API. Results are labelled
``DETERMINISTIC_SHADOW_BASELINE`` and are not a measure of AI quality.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..alignment.paragraph_matcher import align_paragraphs
from ..alignment.similarity import TextProfile, score_profiles
from ..config import AppConfig, Project, utc_now
from ..models.alignment import ChapterAlignment, MatchStatus
from ..models.chapter import Chapter
from ..epub.reader import load_chapters
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from ..utils.text import text_length
from .models import RelationType, Region, StructureType
from .state import V2State

BASELINE_NAME = "DETERMINISTIC_SHADOW_BASELINE"


@dataclass
class _BlockSpan:
    source_ids: list[str]
    target_ids: list[str]
    score: float
    confidence: str
    method: str


def _block_profile(block: dict[str, Any], position: float) -> TextProfile:
    return TextProfile.from_text(
        block.get("normalized_text", ""),
        node_types=[block.get("content_structure", {}).get("structure_type", "PROSE")],
        position=position,
        title_text=block.get("normalized_text", "")[:80],
    )


def _expected_ratio(source_blocks: list[dict[str, Any]], target_blocks: list[dict[str, Any]]) -> float:
    source_length = sum(text_length(block.get("normalized_text", "")) for block in source_blocks)
    target_length = sum(text_length(block.get("normalized_text", "")) for block in target_blocks)
    if source_length <= 0 or target_length <= 0:
        return 0.8
    return max(0.1, min(4.0, target_length / source_length))


def _structure_of(block: dict[str, Any]) -> str:
    return str(block.get("content_structure", {}).get("structure_type", "PROSE"))


def _block_compatible(source: dict[str, Any], target: dict[str, Any]) -> bool:
    source_region = source.get("region")
    target_region = target.get("region")
    if source_region in {Region.TABLE, Region.LIST} or target_region in {Region.TABLE, Region.LIST}:
        return source_region == target_region
    if source_region == Region.IMAGE_CAPTION or target_region == Region.IMAGE_CAPTION:
        return source_region == target_region
    return True


def _score_span(
    source_blocks: list[dict[str, Any]],
    target_blocks: list[dict[str, Any]],
    source_indices: list[int],
    target_indices: list[int],
    expected_ratio: float,
) -> _BlockSpan | None:
    if not all(
        _block_compatible(source_blocks[i], target_blocks[j])
        for i in source_indices
        for j in target_indices
    ):
        return None
    source_text = "\n".join(source_blocks[i].get("normalized_text", "") for i in source_indices)
    target_text = "\n".join(target_blocks[j].get("normalized_text", "") for j in target_indices)
    source_profile = TextProfile.from_text(
        source_text,
        node_types=[_structure_of(source_blocks[i]) for i in source_indices],
        position=(sum(source_indices) / len(source_indices)) / max(1, len(source_blocks) - 1),
        title_text=source_text[:80],
    )
    target_profile = TextProfile.from_text(
        target_text,
        node_types=[_structure_of(target_blocks[j]) for j in target_indices],
        position=(sum(target_indices) / len(target_indices)) / max(1, len(target_blocks) - 1),
        title_text=target_text[:80],
    )
    result = score_profiles(
        source_profile,
        target_profile,
        expected_ratio=expected_ratio,
        length_sigma=0.95,
        weights={"length": 0.40, "context": 0.18, "numbers": 0.34},
        title_weight=0.08,
    )
    threshold = 0.34 if len(source_indices) == 1 and len(target_indices) == 1 else 0.30
    if result.score < threshold:
        return None
    return _BlockSpan(
        source_ids=[source_blocks[i]["block_id"] for i in source_indices],
        target_ids=[target_blocks[j]["block_id"] for j in target_indices],
        score=result.score,
        confidence=result.confidence,
        method=f"SHADOW_BLOCK_DP_{len(source_indices)}_TO_{len(target_indices)}",
    )


def _align_blocks(
    source_blocks: list[dict[str, Any]],
    target_blocks: list[dict[str, Any]],
) -> list[tuple[str, list[int], list[int], _BlockSpan | None]]:
    ns = len(source_blocks)
    nt = len(target_blocks)
    expected_ratio = _expected_ratio(source_blocks, target_blocks)
    dp = [[0.0] * (nt + 1) for _ in range(ns + 1)]
    back: list[list[tuple[str, int, int, _BlockSpan | None] | None]] = [
        [None] * (nt + 1) for _ in range(ns + 1)
    ]
    for i in range(1, ns + 1):
        back[i][0] = ("gap_source", 1, 0, None)
    for j in range(1, nt + 1):
        back[0][j] = ("gap_target", 0, 1, None)
    max_span = min(2, max(1, min(ns, nt)))
    for i in range(1, ns + 1):
        for j in range(1, nt + 1):
            best = dp[i - 1][j]
            best_op: tuple[str, int, int, _BlockSpan | None] = ("gap_source", 1, 0, None)
            if dp[i][j - 1] > best + 1e-12:
                best = dp[i][j - 1]
                best_op = ("gap_target", 0, 1, None)
            candidates = [(1, 1)]
            for span in range(2, max_span + 1):
                candidates.append((1, span))
                candidates.append((span, 1))
            for a, b in candidates:
                if a > i or b > j:
                    continue
                result = _score_span(
                    source_blocks,
                    target_blocks,
                    list(range(i - a, i)),
                    list(range(j - b, j)),
                    expected_ratio,
                )
                if result is None:
                    continue
                threshold = 0.34 if a == 1 and b == 1 else 0.30
                gain = result.score - threshold
                if gain <= 0:
                    continue
                candidate = dp[i - a][j - b] + gain
                if candidate > best + 1e-12:
                    best = candidate
                    best_op = ("match", a, b, result)
            dp[i][j] = best
            back[i][j] = best_op
    operations: list[tuple[str, int, int, _BlockSpan | None]] = []
    i, j = ns, nt
    while i > 0 or j > 0:
        operation = back[i][j]
        if operation is None:
            operation = ("gap_source", 1, 0, None) if i > 0 else ("gap_target", 0, 1, None)
        operations.append(operation)
        _, da, db, _ = operation
        i -= da
        j -= db
    operations.reverse()
    return operations


def _paragraph_texts(project: Project, source_chapter_ids: list[str], target_chapter_ids: list[str]):
    source_chapters = load_chapters(project, "source")
    target_chapters = load_chapters(project, "target")
    source = {
        p.paragraph_id: p
        for cid in source_chapter_ids if cid in source_chapters
        for p in source_chapters[cid].paragraphs
    }
    target = {
        p.paragraph_id: p
        for cid in target_chapter_ids if cid in target_chapters
        for p in target_chapters[cid].paragraphs
    }
    return source, target


def _temp_chapter(chapter_id: str, side: str, paragraphs: list[Any], ordinal: int) -> Chapter:
    return Chapter(
        chapter_id=chapter_id,
        side=side,
        book_id="SHADOW",
        ordinal=ordinal,
        title="SHADOW",
        nav_label=None,
        source_files=[],
        spine_indices=[],
        paragraphs=list(paragraphs),
    )


def _paragraph_groups_for_prose(
    project: Project,
    config: AppConfig,
    task: dict[str, Any],
    source_block_ids: list[str],
    target_block_ids: list[str],
    block_map: dict[str, dict[str, Any]],
    source_paragraphs: dict[str, Any],
    target_paragraphs: dict[str, Any],
) -> tuple[list[dict[str, Any]] | None, str | None]:
    source_ids = [
        pid
        for block_id in source_block_ids
        for pid in block_map[block_id].get("ordered_paragraph_ids", [])
    ]
    target_ids = [
        pid
        for block_id in target_block_ids
        for pid in block_map[block_id].get("ordered_paragraph_ids", [])
    ]
    if not source_ids or not target_ids:
        return None, "missing paragraph IDs"
    source_chapter = _temp_chapter("SHADOW_SOURCE", "source", [source_paragraphs[pid] for pid in source_ids], 1)
    target_chapter = _temp_chapter("SHADOW_TARGET", "target", [target_paragraphs[pid] for pid in target_ids], 1)
    group = ChapterAlignment(
        chapter_id=task["chapter_id"],
        source_chapter_ids=task.get("source_chapter_ids", []),
        target_chapter_ids=task.get("target_chapter_ids", []),
        relation="ONE_TO_ONE",
        status="HIGH",
        confidence=1.0,
        method="SHADOW_INTRABLOCK",
    )
    alignment = align_paragraphs(group, [source_chapter], [target_chapter], config)
    groups: list[dict[str, Any]] = []
    for item in alignment.groups:
        if item.status in {MatchStatus.UNMATCHED_SOURCE, MatchStatus.UNMATCHED_TARGET}:
            return None, "intra-block paragraph alignment has unmatched nodes"
        relation_type = (
            RelationType.ONE_TO_ONE
            if len(item.source_paragraph_ids) == 1 and len(item.target_paragraph_ids) == 1
            else RelationType.ONE_TO_MANY
            if len(item.source_paragraph_ids) == 1
            else RelationType.MANY_TO_ONE
            if len(item.target_paragraph_ids) == 1
            else RelationType.MANY_TO_MANY
        )
        groups.append(
            {
                "source_paragraph_ids": list(item.source_paragraph_ids),
                "target_paragraph_ids": list(item.target_paragraph_ids),
                "relation_type": relation_type,
                "model_confidence": item.confidence,
                "boundary_notes": "deterministic shadow baseline",
            }
        )
    return groups, None


def _quote_for(
    paragraph_id: str,
    source_paragraphs: dict[str, Any],
    target_paragraphs: dict[str, Any],
) -> dict[str, Any]:
    table = source_paragraphs if paragraph_id.startswith("S_") else target_paragraphs
    paragraph = table[paragraph_id]
    if paragraph_id.startswith("S_"):
        return {"source_paragraph_id": paragraph_id, "source_quote": paragraph.normalized_text}
    return {"target_paragraph_id": paragraph_id, "target_quote": paragraph.normalized_text}


def _evidence_for(
    source_ids: list[str],
    target_ids: list[str],
    source_paragraphs: dict[str, Any],
    target_paragraphs: dict[str, Any],
) -> list[dict[str, Any]]:
    if not source_ids or not target_ids:
        return []
    item = {
        "source_paragraph_id": source_ids[0],
        "source_quote": source_paragraphs[source_ids[0]].normalized_text,
        "target_paragraph_id": target_ids[0],
        "target_quote": target_paragraphs[target_ids[0]].normalized_text,
        "note": "deterministic shadow baseline evidence; not an AI semantic judgement",
    }
    return [item]


def _checked_scope(
    source_block_ids: list[str],
    target_block_ids: list[str],
    block_map: dict[str, dict[str, Any]],
) -> tuple[list[str], list[str]]:
    checked_blocks = [*source_block_ids, *target_block_ids]
    checked_paragraphs = [
        pid
        for block_id in checked_blocks
        for pid in block_map[block_id].get("ordered_paragraph_ids", [])
    ]
    return checked_blocks, checked_paragraphs


def _make_relation(
    task: dict[str, Any],
    relation_index: int,
    source_block_ids: list[str],
    target_block_ids: list[str],
    block_map: dict[str, dict[str, Any]],
    source_paragraphs: dict[str, Any],
    target_paragraphs: dict[str, Any],
    project: Project,
    config: AppConfig,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    source_ids = [
        pid
        for block_id in source_block_ids
        for pid in block_map[block_id].get("ordered_paragraph_ids", [])
    ]
    target_ids = [
        pid
        for block_id in target_block_ids
        for pid in block_map[block_id].get("ordered_paragraph_ids", [])
    ]
    relation_id = f"BA_{task['chapter_id']}_{task['window_id']}_{relation_index:04d}"
    regions = {
        block_map[block_id].get("region")
        for block_id in [*source_block_ids, *target_block_ids]
    }
    structural = bool(regions & {Region.TABLE, Region.LIST, Region.POETRY}) or any(
        _structure_of(block_map[block_id]) in {StructureType.TABLE, StructureType.LIST, StructureType.POETRY}
        for block_id in [*source_block_ids, *target_block_ids]
    )
    groups: list[dict[str, Any]] | None = None
    if structural:
        groups = [
            {
                "source_paragraph_ids": source_ids,
                "target_paragraph_ids": target_ids,
                "relation_type": (
                    RelationType.ONE_TO_ONE
                    if len(source_ids) == 1 and len(target_ids) == 1
                    else RelationType.MANY_TO_MANY
                ),
                "model_confidence": 0.60,
                "boundary_notes": "structural unit; internal mapping requires human review",
            }
        ]
        requires_review = True
    else:
        groups, error = _paragraph_groups_for_prose(
            project, config, task, source_block_ids, target_block_ids, block_map,
            source_paragraphs, target_paragraphs
        )
        if error or groups is None:
            checked_blocks, checked_paragraphs = _checked_scope(
                source_block_ids, target_block_ids, block_map
            )
            unresolved = {
                "alignment_id": f"BA_{task['chapter_id']}_{task['window_id']}_U{relation_index:04d}",
                "source_block_ids": source_block_ids,
                "target_block_ids": target_block_ids,
                "source_paragraph_ids": source_ids,
                "target_paragraph_ids": target_ids,
                "checked_block_ids": checked_blocks,
                "checked_paragraph_ids": checked_paragraphs,
                "model_confidence": 0.35,
                "reason": f"deterministic baseline could not resolve paragraph boundaries: {error}",
                "boundary_notes": "requires agent alignment",
                "requires_human_review": True,
            }
            return None, unresolved
        requires_review = any(
            group["relation_type"] == RelationType.MANY_TO_MANY or group["model_confidence"] < 0.62
            for group in groups
        )
    evidence = _evidence_for(source_ids, target_ids, source_paragraphs, target_paragraphs)
    if not evidence:
        checked_blocks, checked_paragraphs = _checked_scope(
            source_block_ids, target_block_ids, block_map
        )
        return None, {
            "alignment_id": f"BA_{task['chapter_id']}_{task['window_id']}_U{relation_index:04d}",
            "source_block_ids": source_block_ids,
            "target_block_ids": target_block_ids,
            "source_paragraph_ids": source_ids,
            "target_paragraph_ids": target_ids,
            "checked_block_ids": checked_blocks,
            "checked_paragraph_ids": checked_paragraphs,
            "model_confidence": 0.20,
            "reason": "no target evidence available for a structural relation",
            "boundary_notes": "requires agent alignment",
            "requires_human_review": True,
        }
    return (
        {
            "alignment_id": relation_id,
            "source_block_ids": source_block_ids,
            "target_block_ids": target_block_ids,
            "source_paragraph_ids": source_ids,
            "target_paragraph_ids": target_ids,
            "relation_type": (
                RelationType.ONE_TO_ONE
                if len(source_block_ids) == 1 and len(target_block_ids) == 1
                else RelationType.ONE_TO_MANY
                if len(source_block_ids) == 1
                else RelationType.MANY_TO_ONE
                if len(target_block_ids) == 1
                else RelationType.MANY_TO_MANY
            ),
            "model_confidence": 0.60 if structural else max(0.55, min(0.90, sum(g["model_confidence"] for g in groups) / len(groups))),
            "evidence": evidence,
            "paragraph_groups": groups,
            "reasoning_summary": "DETERMINISTIC_SHADOW_BASELINE: structural/rule alignment, not an AI judgement",
            "boundary_notes": "structured block" if structural else "rule paragraph mapping",
            "requires_human_review": requires_review,
            "seam_relation": False,
            "checked_block_ids": [],
            "checked_paragraph_ids": [],
            "rationale": "deterministic shadow baseline",
        },
        None,
    )


def generate_shadow_result(
    project: Project,
    config: AppConfig,
    task: dict[str, Any],
    source_paragraphs: dict[str, Any],
    target_paragraphs: dict[str, Any],
) -> dict[str, Any]:
    source_blocks = [block for block in task.get("source_blocks", []) if block["block_id"] in task.get("owned_source_block_ids", [])]
    target_blocks = [block for block in task.get("target_blocks", []) if block["block_id"] in task.get("owned_target_block_ids", [])]
    block_map = {
        block["block_id"]: block
        for block in [*task.get("source_blocks", []), *task.get("target_blocks", [])]
    }
    operations = _align_blocks(source_blocks, target_blocks)
    source_index = 0
    target_index = 0
    relations: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    relation_index = 0
    for op, da, db, span in operations:
        relation_index += 1
        if op == "match" and span is not None:
            relation, unresolved_item = _make_relation(
                task,
                relation_index,
                span.source_ids,
                span.target_ids,
                block_map,
                source_paragraphs,
                target_paragraphs,
                project,
                config,
            )
            if relation:
                relations.append(relation)
            if unresolved_item:
                unresolved.append(unresolved_item)
            source_index += da
            target_index += db
        elif op == "gap_source":
            block = source_blocks[source_index]
            source_index += 1
            checked_blocks = [block["block_id"]]
            checked_paragraphs = list(block.get("ordered_paragraph_ids", []))
            if target_index < len(target_blocks):
                neighbour = target_blocks[target_index]
                checked_blocks.append(neighbour["block_id"])
                checked_paragraphs.extend(neighbour.get("ordered_paragraph_ids", []))
            relations.append(
                {
                    "alignment_id": f"BA_{task['chapter_id']}_{task['window_id']}_{relation_index:04d}",
                    "source_block_ids": [block["block_id"]],
                    "target_block_ids": [],
                    "source_paragraph_ids": list(block.get("ordered_paragraph_ids", [])),
                    "target_paragraph_ids": [],
                    "relation_type": RelationType.UNMATCHED_SOURCE,
                    "model_confidence": 0.30,
                    "evidence": [
                        {
                            "source_paragraph_id": block["ordered_paragraph_ids"][0],
                            "source_quote": source_paragraphs[block["ordered_paragraph_ids"][0]].normalized_text,
                            "note": "no rule candidate above threshold",
                        }
                    ],
                    "paragraph_groups": [],
                    "reasoning_summary": "DETERMINISTIC_SHADOW_BASELINE: no block candidate above threshold",
                    "boundary_notes": "requires agent alignment",
                    "requires_human_review": True,
                    "seam_relation": False,
                    "checked_block_ids": checked_blocks,
                    "checked_paragraph_ids": checked_paragraphs,
                    "rationale": "deterministic baseline unmatched source",
                }
            )
        else:
            block = target_blocks[target_index]
            target_index += 1
            checked_blocks = [block["block_id"]]
            checked_paragraphs = list(block.get("ordered_paragraph_ids", []))
            if source_index < len(source_blocks):
                neighbour = source_blocks[source_index]
                checked_blocks.append(neighbour["block_id"])
                checked_paragraphs.extend(neighbour.get("ordered_paragraph_ids", []))
            relations.append(
                {
                    "alignment_id": f"BA_{task['chapter_id']}_{task['window_id']}_{relation_index:04d}",
                    "source_block_ids": [],
                    "target_block_ids": [block["block_id"]],
                    "source_paragraph_ids": [],
                    "target_paragraph_ids": list(block.get("ordered_paragraph_ids", [])),
                    "relation_type": RelationType.UNMATCHED_TARGET,
                    "model_confidence": 0.30,
                    "evidence": [
                        {
                            "target_paragraph_id": block["ordered_paragraph_ids"][0],
                            "target_quote": target_paragraphs[block["ordered_paragraph_ids"][0]].normalized_text,
                            "note": "no rule candidate above threshold",
                        }
                    ],
                    "paragraph_groups": [],
                    "reasoning_summary": "DETERMINISTIC_SHADOW_BASELINE: no block candidate above threshold",
                    "boundary_notes": "requires agent alignment",
                    "requires_human_review": True,
                    "seam_relation": False,
                    "checked_block_ids": checked_blocks,
                    "checked_paragraph_ids": checked_paragraphs,
                    "rationale": "deterministic baseline unmatched target",
                }
            )
    return {
        "schema_version": "1.0.0",
        "task_id": task["task_id"],
        "book_id": project.book_id,
        "chapter_id": task["chapter_id"],
        "agent": {
            "name": BASELINE_NAME,
            "run_id": f"shadow-{task['alignment_run_id']}",
            "model": None,
        },
        "relations": relations,
        "unresolved": unresolved,
        "notes": [
            "Deterministic shadow baseline, not an external AI result.",
            "Structural/table/poetry paragraph mappings require human/Agent review.",
        ],
    }


def build_shadow_results(project: Project, config: AppConfig, *, force: bool = False) -> dict[str, Any]:
    tasks_index_path = project.path.v2_tasks_dir / "index.json"
    if not tasks_index_path.exists():
        raise FileNotFoundError("v2 task index missing; build v2 tasks first")
    index = read_json(tasks_index_path)
    run_id = index["alignment_run_id"]
    results = []
    source_paragraphs_cache: dict[tuple[str, ...], dict[str, Any]] = {}
    target_paragraphs_cache: dict[tuple[str, ...], dict[str, Any]] = {}
    for item in index.get("tasks", []):
        task_dir = project.path.v2_task_dir(item["chapter_id"], item["window_id"])
        input_path = task_dir / "input.json"
        if not input_path.exists():
            raise FileNotFoundError(f"v2 task input missing: {input_path}")
        task = read_json(input_path)
        output_path = Path(task["output_path"])
        if output_path.exists() and not force:
            results.append({"task_id": task["task_id"], "status": "PRESERVED", "path": str(output_path)})
            continue
        source_key = tuple(task.get("source_chapter_ids", []))
        target_key = tuple(task.get("target_chapter_ids", []))
        if source_key not in source_paragraphs_cache or target_key not in target_paragraphs_cache:
            source_map, target_map = _paragraph_texts(
                project, task.get("source_chapter_ids", []), task.get("target_chapter_ids", [])
            )
            source_paragraphs_cache[source_key] = source_map
            target_paragraphs_cache[target_key] = target_map
        result = generate_shadow_result(
            project,
            config,
            task,
            source_paragraphs_cache[source_key],
            target_paragraphs_cache[target_key],
        )
        ensure_dir(output_path.parent)
        atomic_write_json(output_path, result)
        results.append({"task_id": task["task_id"], "status": "WRITTEN", "path": str(output_path)})
    return {"alignment_run_id": run_id, "results": results}
