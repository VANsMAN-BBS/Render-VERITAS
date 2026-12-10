"""Build model-agnostic v2 semantic alignment task packages."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project, utc_now
from ..models.alignment import ChapterAlignment, ParagraphAlignment
from ..utils.hashing import sha256_json, sha256_text
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from ..utils.text import estimate_tokens
from .blocks import load_block_set
from .models import BlockSet, Region, SemanticBlock
from .state import V2State

EXCLUDED_TASK_REGIONS = {
    Region.FRONT_MATTER,
    Region.APPENDIX,
    Region.BACK_MATTER,
    Region.FOOTNOTE,
    Region.ENDNOTE,
    Region.HEADER_FOOTER,
    Region.DECORATIVE,
}


def _result_relative(project: Project, chapter_id: str, window_id: str) -> str:
    path = project.path.v2_result_file(chapter_id, window_id)
    return str(path.relative_to(project.path.book_dir)).replace("\\", "/")


def _run_id(project: Project, block_sets: dict[str, BlockSet], config: AppConfig) -> str:
    payload = {
        "book_id": project.book_id,
        "source": project.manifest.get("source", {}).get("sha256"),
        "target": project.manifest.get("target", {}).get("sha256"),
        "engine": "HYBRID_BLOCKS_1",
        "engine_version": config.versions.get("alignment_engine_version", "1.0.0"),
        "block_config": config.get("v2_alignment.blocks", {}),
        "tasks": {
            chapter_id: {
                "body_eligible": block_set.body_eligible,
                "source": [b.block_id for b in block_set.source_blocks],
                "target": [b.block_id for b in block_set.target_blocks],
            }
            for chapter_id, block_set in sorted(block_sets.items())
        },
    }
    return "ALRUN_" + sha256_json(payload)[:20]


def _split_indices(blocks: list[SemanticBlock], parts: int) -> list[tuple[int, int]]:
    if parts <= 1 or len(blocks) <= 1:
        return [(0, len(blocks))]
    total = sum(max(1, block.token_estimate) for block in blocks)
    boundaries: list[tuple[int, int]] = []
    start = 0
    running = 0
    target_step = total / parts
    part = 1
    for index, block in enumerate(blocks):
        running += max(1, block.token_estimate)
        remaining_parts = parts - part
        if part < parts and running >= target_step * part and len(blocks) - index - 1 >= remaining_parts:
            boundaries.append((start, index + 1))
            start = index + 1
            part += 1
    boundaries.append((start, len(blocks)))
    return boundaries


def _legacy_suggestions(
    project: Project,
    chapter_id: str,
    source_blocks: list[SemanticBlock],
    target_blocks: list[SemanticBlock],
) -> list[dict[str, Any]]:
    path = project.path.paragraph_alignment(chapter_id)
    if not path.exists():
        return []
    try:
        alignment = ParagraphAlignment.from_dict(read_json(path))
    except (OSError, ValueError):
        return []
    source_block_of = {
        pid: block.block_id for block in source_blocks for pid in block.ordered_paragraph_ids
    }
    target_block_of = {
        pid: block.block_id for block in target_blocks for pid in block.ordered_paragraph_ids
    }
    support: dict[tuple[str, str], int] = {}
    for group in alignment.groups:
        source_ids = [source_block_of[pid] for pid in group.source_paragraph_ids if pid in source_block_of]
        target_ids = [target_block_of[pid] for pid in group.target_paragraph_ids if pid in target_block_of]
        for source_id in set(source_ids):
            for target_id in set(target_ids):
                support[(source_id, target_id)] = support.get((source_id, target_id), 0) + 1
    suggestions: list[dict[str, Any]] = []
    for (source_id, target_id), count in sorted(support.items(), key=lambda item: (-item[1], item[0])):
        suggestions.append(
            {
                "source_block_ids": [source_id],
                "target_block_ids": [target_id],
                "method": "LEGACY_DP_OVERLAP_HINT",
                "supporting_legacy_groups": count,
                "status": "HINT_ONLY_NOT_VALIDATED",
            }
        )
    return suggestions[:40]


def _excluded_blocks(block_set: BlockSet) -> list[dict[str, Any]]:
    result = []
    for block in [*block_set.source_blocks, *block_set.target_blocks]:
        if block.region in EXCLUDED_TASK_REGIONS or block.excluded_from_body:
            result.append(
                {
                    "block_id": block.block_id,
                    "chapter_id": block.chapter_id,
                    "side": block.side,
                    "region": block.region,
                    "paragraph_ids": list(block.ordered_paragraph_ids),
                    "reason": "NON_BODY_REGION",
                }
            )
    return result


def _task_payload(
    project: Project,
    config: AppConfig,
    run_id: str,
    chapter_id: str,
    source_chapter_ids: list[str],
    target_chapter_ids: list[str],
    source_owned: list[SemanticBlock],
    target_owned: list[SemanticBlock],
    source_context: list[SemanticBlock],
    target_context: list[SemanticBlock],
    source_all: list[SemanticBlock],
    target_all: list[SemanticBlock],
    excluded: list[dict[str, Any]],
    window_index: int,
    parent_task_id: str | None,
    suggestions: list[dict[str, Any]],
) -> dict[str, Any]:
    window_id = f"W{window_index:03d}"
    task_id = f"ALIGN_{chapter_id}_{window_id}"
    token_estimate = (
        sum(
            block.token_estimate
            for block in [*source_owned, *target_owned, *source_context, *target_context]
        )
        + 1200
    )
    result_relative = _result_relative(project, chapter_id, window_id)
    result_absolute = project.path.v2_result_file(chapter_id, window_id)
    return {
        "schema_version": config.versions["schema_version"],
        "task_id": task_id,
        "book_id": project.book_id,
        "chapter_id": chapter_id,
        "source_chapter_ids": list(source_chapter_ids),
        "target_chapter_ids": list(target_chapter_ids),
        "engine": "HYBRID_BLOCKS_1",
        "engine_version": config.versions.get("alignment_engine_version", "1.0.0"),
        "mode": "SHADOW",
        "window_id": window_id,
        "status": "PENDING",
        "source_block_ids": [block.block_id for block in source_all],
        "target_block_ids": [block.block_id for block in target_all],
        "owned_source_block_ids": [block.block_id for block in source_owned],
        "owned_target_block_ids": [block.block_id for block in target_owned],
        "context_source_block_ids": [block.block_id for block in source_context],
        "context_target_block_ids": [block.block_id for block in target_context],
        "source_blocks": [block.to_dict() for block in source_all],
        "target_blocks": [block.to_dict() for block in target_all],
        "rule_suggestions": suggestions,
        "excluded_regions": excluded,
        "token_estimate": token_estimate,
        "output_path": str(result_absolute),
        "output_path_relative": result_relative,
        "result_schema_path": str(config.schema_dir / "semantic_alignment_result.schema.json"),
        "result_schema_version": "1.0.0",
        "created_at": utc_now(),
        "parent_task_id": parent_task_id,
        "warnings": [],
        "alignment_run_id": run_id,
    }


def build_alignment_tasks(
    project: Project,
    config: AppConfig,
    *,
    chapter_filter: set[str] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    chapter_index = read_json(project.path.chapter_alignment_index)
    groups = [ChapterAlignment.from_dict(item) for item in chapter_index["groups"]]
    block_sets = {
        group.chapter_id: load_block_set(project, group.chapter_id)
        for group in groups
        if group.source_chapter_ids and group.target_chapter_ids
        and project.path.v2_block_file(group.chapter_id).exists()
    }
    run_id = _run_id(project, block_sets, config)
    tasks: list[dict[str, Any]] = []
    for group in groups:
        if chapter_filter and group.chapter_id not in chapter_filter:
            continue
        block_set = block_sets.get(group.chapter_id)
        if block_set is None or not block_set.body_eligible:
            continue
        source_blocks = [
            block for block in block_set.source_blocks
            if not block.excluded_from_body and block.region not in EXCLUDED_TASK_REGIONS
        ]
        target_blocks = [
            block for block in block_set.target_blocks
            if not block.excluded_from_body and block.region not in EXCLUDED_TASK_REGIONS
        ]
        if not source_blocks or not target_blocks:
            continue
        total_tokens = sum(block.token_estimate for block in source_blocks + target_blocks)
        max_tokens = int(config.get("v2_alignment.max_task_input_tokens", 60000))
        parts = max(1, math.ceil(total_tokens / max(1, max_tokens)))
        parts = min(parts, len(source_blocks), len(target_blocks))
        if parts <= 0:
            continue
        source_ranges = _split_indices(source_blocks, parts)
        target_ranges = _split_indices(target_blocks, parts)
        excluded = _excluded_blocks(block_set)
        suggestions = _legacy_suggestions(project, group.chapter_id, source_blocks, target_blocks)
        parent_task_id = f"ALIGN_{group.chapter_id}_ALL" if parts > 1 else None
        for index in range(parts):
            s_start, s_end = source_ranges[index]
            t_start, t_end = target_ranges[index]
            source_owned = source_blocks[s_start:s_end]
            target_owned = target_blocks[t_start:t_end]
            source_context = []
            target_context = []
            if s_start > 0:
                source_context.append(source_blocks[s_start - 1])
            if s_end < len(source_blocks):
                source_context.append(source_blocks[s_end])
            if t_start > 0:
                target_context.append(target_blocks[t_start - 1])
            if t_end < len(target_blocks):
                target_context.append(target_blocks[t_end])
            source_before = [source_blocks[s_start - 1]] if s_start > 0 else []
            source_after = [source_blocks[s_end]] if s_end < len(source_blocks) else []
            target_before = [target_blocks[t_start - 1]] if t_start > 0 else []
            target_after = [target_blocks[t_end]] if t_end < len(target_blocks) else []
            source_all = source_before + source_owned + source_after
            target_all = target_before + target_owned + target_after
            task = _task_payload(
                project,
                config,
                run_id,
                group.chapter_id,
                group.source_chapter_ids,
                group.target_chapter_ids,
                source_owned,
                target_owned,
                source_context,
                target_context,
                source_all,
                target_all,
                excluded,
                index + 1,
                parent_task_id,
                suggestions,
            )
            tasks.append(task)
            if persist:
                task_dir = project.path.v2_task_dir(group.chapter_id, task["window_id"])
                ensure_dir(task_dir)
                atomic_write_json(task_dir / "input.json", task)
                manifest = {
                    "schema_version": config.versions["schema_version"],
                    "task_id": task["task_id"],
                    "alignment_run_id": run_id,
                    "book_id": project.book_id,
                    "chapter_id": group.chapter_id,
                    "window_id": task["window_id"],
                    "engine": task["engine"],
                    "mode": task["mode"],
                    "status": task["status"],
                    "owned_source_block_ids": task["owned_source_block_ids"],
                    "owned_target_block_ids": task["owned_target_block_ids"],
                    "context_source_block_ids": task["context_source_block_ids"],
                    "context_target_block_ids": task["context_target_block_ids"],
                    "token_estimate": task["token_estimate"],
                    "input_path": str((task_dir / "input.json").relative_to(project.path.book_dir)).replace("\\", "/"),
                    "output_path": task["output_path"],
                    "output_path_relative": task["output_path_relative"],
                    "result_schema_path": task["result_schema_path"],
                    "created_at": task["created_at"],
                    "parent_task_id": task["parent_task_id"],
                }
                atomic_write_json(task_dir / "task_manifest.json", manifest)
                template = {
                    "schema_version": "1.0.0",
                    "task_id": task["task_id"],
                    "book_id": project.book_id,
                    "chapter_id": group.chapter_id,
                    "agent": {"name": "REPLACE_ME", "run_id": "REPLACE_ME", "model": None},
                    "relations": [],
                    "unresolved": [],
                    "notes": [],
                }
                atomic_write_json(task_dir / "output.template.json", template)
                task["_input_sha256"] = sha256_json(task)
    run_manifest = {
        "schema_version": config.versions["schema_version"],
        "alignment_run_id": run_id,
        "book_id": project.book_id,
        "engine": "HYBRID_BLOCKS_1",
        "engine_version": config.versions.get("alignment_engine_version", "1.0.0"),
        "source_sha256": project.manifest.get("source", {}).get("sha256", ""),
        "target_sha256": project.manifest.get("target", {}).get("sha256", ""),
        "config_hash": sha256_json(config.get("v2_alignment", {})),
        "status": "TASKS_READY",
        "created_at": utc_now(),
        "completed_at": None,
        "task_ids": [task["task_id"] for task in tasks],
        "chapters": sorted({task["chapter_id"] for task in tasks}),
        "warnings": [],
    }
    if persist:
        ensure_dir(project.path.v2_runs_dir)
        atomic_write_json(project.path.v2_runs_dir / f"{run_id}.json", run_manifest)
        atomic_write_json(
            project.path.v2_tasks_dir / "index.json",
            {
                "schema_version": config.versions["schema_version"],
                "alignment_run_id": run_id,
                "book_id": project.book_id,
                "task_count": len(tasks),
                "tasks": [
                    {
                        "task_id": task["task_id"],
                        "chapter_id": task["chapter_id"],
                        "window_id": task["window_id"],
                        "owned_source_blocks": len(task["owned_source_block_ids"]),
                        "owned_target_blocks": len(task["owned_target_block_ids"]),
                        "token_estimate": task["token_estimate"],
                        "status": task["status"],
                    }
                    for task in tasks
                ],
            },
        )
        with V2State(project.path.state_db) as state:
            state.upsert_run(run_manifest)
            for block_set in block_sets.values():
                for block in [*block_set.source_blocks, *block_set.target_blocks]:
                    state.upsert_block(run_id, block.to_dict(), sha256_json(block.to_dict()))
            state.commit()
            for task in tasks:
                state.upsert_task(run_id, task, task.get("_input_sha256", sha256_json(task)))
    for task in tasks:
        task.pop("_input_sha256", None)
    return {"alignment_run_id": run_id, "run": run_manifest, "tasks": tasks}
