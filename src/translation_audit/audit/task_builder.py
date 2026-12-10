"""Deterministic chapter-to-task builder with structural group windows.

Tasks are cut on complete alignment groups (which never split a source or
target paragraph).  Local token estimates are retained only as diagnostics:
they never reject a run, never split a window and never make a Resume fail.
"""

from __future__ import annotations

import json
from typing import Any

from ..prompts.registry import PromptRegistry
from ..services.alignment_service import AlignmentService
from ..services.project_service import ProjectService
from ..services.runtime import RuntimeConfig
from ..utils.hashing import sha256_json
from ..utils.paths import read_json
from .errors import TaskBuildError
from .output_budget import (
    OUTPUT_RISK_VERSION,
    estimate_output_risk,
    load_output_risk_settings,
    plan_group_windows,
)
from .token_budget import (
    RenderedPromptEstimator,
    TOKEN_ESTIMATE_METHOD,
    build_task_budget,
)


STRUCTURAL_PLANNER_VERSION = "STRUCTURAL_GROUPS_V1"
DEFAULT_GROUPS_PER_WINDOW = 8
MAX_TASKS_PER_CHAPTER = 200


class TaskBuilder:
    def __init__(
        self,
        config: RuntimeConfig,
        projects: ProjectService,
        alignment: AlignmentService,
        prompts: PromptRegistry | None = None,
        app_config: Any | None = None,
    ) -> None:
        self.config = config
        self.projects = projects
        self.alignment = alignment
        self.prompts = prompts
        self.app_config = app_config

    def _load_chapter_payload(self, project_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        extracted = self.config.project_extracted_dir(project_id)
        source_path = extracted / "source.json"
        target_path = extracted / "target.json"
        if not source_path.is_file() or not target_path.is_file():
            raise TaskBuildError("both source and target extraction payloads are required")
        return read_json(source_path), read_json(target_path)

    @staticmethod
    def _paragraph_maps(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        chapters = {
            str(chapter["chapter_id"]): chapter
            for chapter in payload.get("chapters", [])
        }
        paragraphs: dict[str, dict[str, Any]] = {}
        for chapter in payload.get("chapters", []):
            for paragraph in chapter.get("paragraphs", []):
                paragraphs[str(paragraph["paragraph_id"])] = paragraph
        return chapters, paragraphs

    @staticmethod
    def _paragraph_card(paragraph: dict[str, Any], *, context_only: bool = False) -> dict[str, Any]:
        card = {
            "paragraph_id": paragraph["paragraph_id"],
            "chapter_id": paragraph.get("chapter_id"),
            "node_type": paragraph.get("node_type"),
            "ordinal": paragraph.get("ordinal"),
            "text": paragraph.get("normalized_text", paragraph.get("raw_text", "")),
            "raw_text": paragraph.get("raw_text", ""),
            "text_sha256": (paragraph.get("source_location") or {}).get("text_sha256"),
            "locator": paragraph.get("source_location") or {},
        }
        if context_only:
            card["context_only"] = True
        return card

    def _compose_task_input(
        self,
        *,
        project_id: str,
        chapter_id: str,
        source_chapter_id: str,
        target_chapter_id: str,
        run_id: str,
        prompt_id: str,
        prompt_version: str,
        window: list[dict[str, Any]],
        window_index: int,
        window_count: int,
        all_groups: list[dict[str, Any]],
        source_paragraphs: dict[str, dict[str, Any]],
        target_paragraphs: dict[str, dict[str, Any]],
        context_groups: int,
        expected_source: set[str],
        expected_target: set[str],
        alignment: dict[str, Any],
        v2_coverage: dict[str, Any],
        task_id: str | None = None,
    ) -> dict[str, Any]:
        source_ids = [pid for item in window for pid in item["source_paragraph_ids"]]
        target_ids = [pid for item in window for pid in item["target_paragraph_ids"]]
        context_source_ids: list[str] = []
        context_target_ids: list[str] = []
        if context_groups > 0 and window:
            first = all_groups.index(window[0])
            last = all_groups.index(window[-1])
            for index in range(max(0, first - context_groups), first):
                context_source_ids.extend(all_groups[index]["source_paragraph_ids"])
                context_target_ids.extend(all_groups[index]["target_paragraph_ids"])
            for index in range(last + 1, min(len(all_groups), last + 1 + context_groups)):
                context_source_ids.extend(all_groups[index]["source_paragraph_ids"])
                context_target_ids.extend(all_groups[index]["target_paragraph_ids"])
        context_source_ids = list(dict.fromkeys(context_source_ids))
        context_target_ids = list(dict.fromkeys(context_target_ids))
        resolved_task_id = task_id or f"TASK_{chapter_id}_{run_id}_W{window_index:03d}"
        return {
            "schema_version": "1.0.0",
            "task_id": resolved_task_id,
            "run_id": run_id,
            "project_id": project_id,
            "chapter_id": chapter_id,
            "source_chapter_id": source_chapter_id,
            "target_chapter_id": target_chapter_id,
            "window_id": f"W{window_index:03d}",
            "prompt_id": prompt_id,
            "prompt_version": prompt_version,
            "review_scope": {
                "source_paragraph_ids": source_ids,
                "target_paragraph_ids": target_ids,
            },
            "source_paragraphs": [
                self._paragraph_card(source_paragraphs[pid]) for pid in source_ids
            ],
            "target_paragraphs": [
                self._paragraph_card(target_paragraphs[pid]) for pid in target_ids
            ],
            "alignment_groups": window,
            "context": {
                "source_paragraphs": [
                    self._paragraph_card(source_paragraphs[pid], context_only=True)
                    for pid in context_source_ids
                ],
                "target_paragraphs": [
                    self._paragraph_card(target_paragraphs[pid], context_only=True)
                    for pid in context_target_ids
                ],
            },
            "chapter_coverage": {
                "source_paragraph_count": len(expected_source),
                "target_paragraph_count": len(expected_target),
                "window_source_paragraph_count": len(source_ids),
                "window_target_paragraph_count": len(target_ids),
                "window_index": window_index,
                "window_count": window_count,
                "alignment_method": alignment.get("method"),
                "v2_shadow_coverage": v2_coverage,
            },
            "alignment_review_notes": (
                [
                    "v2 shadow alignment has unresolved paragraphs; do not treat "
                    "unresolved alignment as omission."
                ]
                if v2_coverage.get("body_unresolved")
                else []
            ),
        }

    def split_task_input(
        self,
        task_input: dict[str, Any],
        *,
        parts: int = 2,
        depth: int = 1,
        parent_task_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Split one task window into contiguous, complete-group child windows.

        Used only for OUTPUT_TRUNCATED recovery.  Paragraph IDs and alignment
        groups are preserved; no paragraph is split or renumbered.
        """

        groups = list(task_input.get("alignment_groups") or [])
        if len(groups) < 2 or parts < 2:
            return []
        source_cards = {
            str(item["paragraph_id"]): item
            for item in task_input.get("source_paragraphs", [])
        }
        target_cards = {
            str(item["paragraph_id"]): item
            for item in task_input.get("target_paragraphs", [])
        }
        max_output = int(
            ((task_input.get("token_budget") or {}).get("output_budget_tokens"))
            or 16384
        )
        settings = load_output_risk_settings(self.app_config)
        group_risks = [
            estimate_output_risk(
                [group],
                source_cards,
                target_cards,
                max_output_tokens=max_output,
                settings=settings,
            )
            for group in groups
        ]
        total = sum(item["estimated_total_completion_tokens"] for item in group_risks)
        target = total / max(2, parts)
        boundaries: list[int] = [0]
        accumulated = 0
        for index, risk in enumerate(group_risks[:-1], start=1):
            accumulated += risk["estimated_total_completion_tokens"]
            remaining_parts = parts - len(boundaries)
            if accumulated >= target and len(groups) - index >= remaining_parts:
                boundaries.append(index)
                accumulated = 0
        boundaries.append(len(groups))
        # Guarantee at least two non-empty child windows.
        if len(boundaries) < 3 and len(groups) >= 2:
            boundaries = [0, max(1, len(groups) // 2), len(groups)]
        ranges: list[tuple[int, int]] = []
        for left, right in zip(boundaries, boundaries[1:]):
            if right > left:
                ranges.append((left, right))
        if len(ranges) < 2:
            return []

        parent_id = parent_task_id or str(task_input.get("task_id"))
        parent_window = str(task_input.get("window_id") or "W000")
        total_source_chars = sum(
            len(self._card_text_for_risk(source_cards.get(pid)))
            for group in groups
            for pid in group.get("source_paragraph_ids") or []
        )
        total_target_chars = sum(
            len(self._card_text_for_risk(target_cards.get(pid)))
            for group in groups
            for pid in group.get("target_paragraph_ids") or []
        )
        children: list[dict[str, Any]] = []
        for part_index, (left, right) in enumerate(ranges, start=1):
            part_groups = groups[left:right]
            source_ids = [
                pid for group in part_groups for pid in group.get("source_paragraph_ids") or []
            ]
            target_ids = [
                pid for group in part_groups for pid in group.get("target_paragraph_ids") or []
            ]
            source_chars = sum(
                len(self._card_text_for_risk(source_cards.get(pid))) for pid in source_ids
            )
            target_chars = sum(
                len(self._card_text_for_risk(target_cards.get(pid))) for pid in target_ids
            )
            child_id = f"{parent_id}_R{depth}_{part_index}"
            child = dict(task_input)
            child["task_id"] = child_id
            child["run_id"] = task_input.get("run_id")
            child["parent_task_id"] = parent_id
            child["window_id"] = f"{parent_window}_R{depth}_{part_index}"
            child["review_scope"] = {
                "source_paragraph_ids": source_ids,
                "target_paragraph_ids": target_ids,
            }
            child["source_paragraphs"] = [source_cards[pid] for pid in source_ids if pid in source_cards]
            child["target_paragraphs"] = [target_cards[pid] for pid in target_ids if pid in target_cards]
            child["alignment_groups"] = part_groups
            child["context"] = task_input.get("context") or {}
            coverage = dict(task_input.get("chapter_coverage") or {})
            coverage["window_source_paragraph_count"] = len(source_ids)
            coverage["window_target_paragraph_count"] = len(target_ids)
            coverage["recovery_parent_task_id"] = parent_id
            coverage["recovery_part"] = f"{part_index}/{len(ranges)}"
            child["chapter_coverage"] = coverage
            output_risk = estimate_output_risk(
                part_groups,
                source_cards,
                target_cards,
                max_output_tokens=max_output,
                settings=settings,
            )
            parent_budget = task_input.get("token_budget") or {}
            child["token_budget"] = {
                **parent_budget,
                "window_index": part_index,
                "window_count": len(ranges),
                "group_count": len(part_groups),
                "split_reason": "TRUNCATION_RECOVERY_SPLIT",
                "output_risk": output_risk,
                "estimated_input_tokens": max(
                    1,
                    int(
                        float(parent_budget.get("estimated_input_tokens") or 1)
                        * (
                            (source_chars + target_chars)
                            / max(1, total_source_chars + total_target_chars)
                        )
                    ),
                ),
                "input_estimate_basis": "LINEAR_SCALED_FROM_PARENT",
            }
            estimates = child["token_budget"]
            estimates["diagnostic_estimate_over_budget"] = bool(
                float(estimates.get("estimated_input_tokens") or 0)
                > float(estimates.get("input_budget_tokens") or 0)
            )
            child["structural_window"] = {
                "planner": STRUCTURAL_PLANNER_VERSION,
                "group_count": len(part_groups),
                "alignment_group_start": part_groups[0].get("alignment_id"),
                "alignment_group_end": part_groups[-1].get("alignment_id"),
                "groups_per_window": len(part_groups),
                "admission": "DIAGNOSTIC_ONLY",
                "output_risk": output_risk,
                "recovery": {
                    "parent_task_id": parent_id,
                    "depth": depth,
                    "part": part_index,
                    "parts": len(ranges),
                    "source_group_range": [left, right],
                },
            }
            child["recovery"] = {
                "parent_task_id": parent_id,
                "depth": depth,
                "part": part_index,
                "parts": len(ranges),
                "reason": "OUTPUT_TRUNCATED",
                "source_group_range": [left, right],
            }
            child_input_hash = {k: v for k, v in child.items() if k != "input_hash"}
            child["input_hash"] = sha256_json(child_input_hash)
            children.append(child)
        return children

    @staticmethod
    def _card_text_for_risk(card: Any) -> str:
        if not isinstance(card, dict):
            return ""
        value = card.get("text")
        if not isinstance(value, str) or not value:
            value = card.get("raw_text") or ""
        return value if isinstance(value, str) else ""

    def build(
        self,
        project_id: str,
        chapter_id: str,
        run_id: str,
        *,
        prompt_id: str,
        prompt_version: str,
        max_task_tokens: int | None = None,
        context_groups: int = 1,
        provider: dict[str, Any] | None = None,
        context_window_tokens: int | None = None,
        allow_oversized_windows: bool = False,
        max_tasks_per_chapter: int = MAX_TASKS_PER_CHAPTER,
        groups_per_window: int = DEFAULT_GROUPS_PER_WINDOW,
    ) -> dict[str, Any]:
        # ``max_task_tokens`` and ``allow_oversized_windows`` are kept for
        # call compatibility but no longer gate execution or splitting.
        del allow_oversized_windows
        if groups_per_window < 1:
            raise TaskBuildError("groups_per_window must be positive")
        project = self.projects.get_project(project_id)
        group = self.alignment.get_group(project_id, chapter_id)
        source_chapter_ids = list(group.get("source_chapter_ids", []))
        target_chapter_ids = list(group.get("target_chapter_ids", []))
        if len(source_chapter_ids) != 1 or len(target_chapter_ids) != 1:
            raise TaskBuildError("Stage 11 requires one source and one target chapter per audit group")
        source_chapter_id = source_chapter_ids[0]
        target_chapter_id = target_chapter_ids[0]
        source_payload, target_payload = self._load_chapter_payload(project_id)
        source_chapters, source_paragraphs = self._paragraph_maps(source_payload)
        target_chapters, target_paragraphs = self._paragraph_maps(target_payload)
        if source_chapter_id not in source_chapters or target_chapter_id not in target_chapters:
            raise TaskBuildError("alignment chapter IDs are missing from extracted chapters")
        alignment = self.alignment.get_paragraph_alignment(project_id, chapter_id)
        groups = list(alignment.get("groups", []))
        if not groups:
            raise TaskBuildError("paragraph alignment contains no groups")
        v2_validation = self.alignment.get_v2_validation(project_id, chapter_id) or {}
        v2_coverage = v2_validation.get("coverage", {})

        seen_source: set[str] = set()
        seen_target: set[str] = set()
        normalized_groups: list[dict[str, Any]] = []
        for item in groups:
            source_ids = list(item.get("source_paragraph_ids", []))
            target_ids = list(item.get("target_paragraph_ids", []))
            if not source_ids and not target_ids:
                continue
            if seen_source.intersection(source_ids) or seen_target.intersection(target_ids):
                raise TaskBuildError("paragraph alignment contains duplicate paragraph ownership")
            missing_source = [pid for pid in source_ids if pid not in source_paragraphs]
            missing_target = [pid for pid in target_ids if pid not in target_paragraphs]
            if missing_source or missing_target:
                raise TaskBuildError("paragraph alignment references unknown paragraphs")
            seen_source.update(source_ids)
            seen_target.update(target_ids)
            normalized_groups.append(
                {
                    "alignment_id": item.get("alignment_id"),
                    "source_paragraph_ids": source_ids,
                    "target_paragraph_ids": target_ids,
                    "status": item.get("status"),
                    "method": item.get("method"),
                    "confidence": item.get("confidence"),
                    "needs_agent_alignment": bool(item.get("needs_agent_alignment")),
                }
            )

        expected_source = {
            paragraph["paragraph_id"]
            for paragraph in source_chapters[source_chapter_id].get("paragraphs", [])
        }
        expected_target = {
            paragraph["paragraph_id"]
            for paragraph in target_chapters[target_chapter_id].get("paragraphs", [])
        }
        missing_source = sorted(expected_source - seen_source)
        missing_target = sorted(expected_target - seen_target)
        extra_source = sorted(seen_source - expected_source)
        extra_target = sorted(seen_target - expected_target)
        if missing_source or missing_target or extra_source or extra_target:
            raise TaskBuildError(
                "paragraph alignment does not cover the complete chapter: "
                f"missing_source={len(missing_source)}, missing_target={len(missing_target)}, "
                f"extra_source={len(extra_source)}, extra_target={len(extra_target)}"
            )

        prompts = self.prompts or PromptRegistry()
        prompt = prompts.get(prompt_id, prompt_version)
        # Estimates stay available for diagnostics and cost previews only.
        budget = build_task_budget(
            max_task_tokens=max(1, int(max_task_tokens or 12_000)),
            max_output_tokens=int((provider or {}).get("max_output_tokens") or 16384),
            context_window_tokens=context_window_tokens
            or (provider or {}).get("context_window_tokens")
            or (provider or {}).get("context_window"),
        )
        base_variables = {
            "book_title": source_chapters[source_chapter_id].get("title", ""),
            "source_language": project.get("source_language") or "en",
            "target_language": project.get("target_language") or "zh-CN",
            "chapter_id": chapter_id,
            "source_chapter_id": source_chapter_id,
            "target_chapter_id": target_chapter_id,
            "task_id": "TASK_BUDGET_PLACEHOLDER",
            "task_json": "",
        }
        base_system_text = prompts.render(
            prompt.prompt_id, base_variables, version=prompt.version
        ).content
        estimator = RenderedPromptEstimator(base_system_text=base_system_text)

        # Structural split: consecutive complete alignment groups only.  The
        # planner also estimates visible-output demand plus a reasoning reserve,
        # because both share the provider's max_output_tokens.
        output_settings = load_output_risk_settings(self.app_config)
        max_output_tokens = int((provider or {}).get("max_output_tokens") or 16384)
        windows, window_risks = plan_group_windows(
            normalized_groups,
            source_paragraphs,
            target_paragraphs,
            max_output_tokens=max_output_tokens,
            groups_per_window=groups_per_window,
            settings=output_settings,
        )
        if not windows:
            raise TaskBuildError("no audit windows were produced")
        if len(windows) > max_tasks_per_chapter:
            raise TaskBuildError(
                "TASK_COUNT_LIMIT_EXCEEDED: the structural plan would produce "
                f"{len(windows)} tasks for one chapter (safety limit "
                f"{max_tasks_per_chapter}); raise groups_per_window or split "
                "the chapter alignment manually",
                details={
                    "window_count": len(windows),
                    "groups_per_window": groups_per_window,
                    "max_tasks_per_chapter": max_tasks_per_chapter,
                },
            )

        tasks: list[dict[str, Any]] = []
        for window_index, window in enumerate(windows, start=1):
            task_id = f"TASK_{chapter_id}_{run_id}_W{window_index:03d}"
            task_input = self._compose_task_input(
                project_id=project_id,
                chapter_id=chapter_id,
                source_chapter_id=source_chapter_id,
                target_chapter_id=target_chapter_id,
                run_id=run_id,
                prompt_id=prompt.prompt_id,
                prompt_version=prompt.version,
                window=window,
                window_index=window_index,
                window_count=len(windows),
                all_groups=normalized_groups,
                source_paragraphs=source_paragraphs,
                target_paragraphs=target_paragraphs,
                context_groups=context_groups,
                expected_source=expected_source,
                expected_target=expected_target,
                alignment=alignment,
                v2_coverage=v2_coverage,
                task_id=task_id,
            )
            task_json = json.dumps(task_input, ensure_ascii=False, indent=2)
            final_estimate = estimator.estimate(task_json)
            evaluation = budget.evaluate(final_estimate)
            output_risk = dict(window_risks[window_index - 1])
            evaluation.update(
                {
                    "window_index": window_index,
                    "window_count": len(windows),
                    "group_count": len(window),
                    "rendered_prompt_chars": len(base_system_text) + len(task_json),
                    "task_json_chars": len(task_json),
                    "split_reason": output_risk.get("split_reason", "STRUCTURAL_GROUP_WINDOW"),
                    "planner": STRUCTURAL_PLANNER_VERSION,
                    "admission": "DIAGNOSTIC_ONLY",
                    "output_risk": output_risk,
                    "output_risk_version": OUTPUT_RISK_VERSION,
                    "diagnostic_estimate_over_budget": not evaluation["budget_ok"],
                    "diagnostic_note": (
                        "Local estimates never block execution; output risk may "
                        "split windows before the request."
                    ),
                }
            )
            task_input["structural_window"] = {
                "planner": STRUCTURAL_PLANNER_VERSION,
                "group_count": len(window),
                "alignment_group_start": window[0].get("alignment_id"),
                "alignment_group_end": window[-1].get("alignment_id"),
                "groups_per_window": groups_per_window,
                "admission": "DIAGNOSTIC_ONLY",
                "output_risk": output_risk,
            }
            task_input["estimated_input_tokens"] = evaluation["estimated_input_tokens"]
            task_input["token_estimate_method"] = TOKEN_ESTIMATE_METHOD
            task_input["token_budget"] = evaluation
            task_input["input_hash"] = sha256_json(task_input)
            tasks.append(task_input)

        ownership_source = [pid for task in tasks for pid in task["review_scope"]["source_paragraph_ids"]]
        ownership_target = [pid for task in tasks for pid in task["review_scope"]["target_paragraph_ids"]]
        if len(ownership_source) != len(set(ownership_source)):
            raise TaskBuildError("task windows duplicate source paragraphs")
        if len(ownership_target) != len(set(ownership_target)):
            raise TaskBuildError("task windows duplicate target paragraphs")
        over_budget_tasks = [
            task["task_id"]
            for task in tasks
            if task["token_budget"].get("diagnostic_estimate_over_budget")
        ]
        output_risk_tasks = [
            task["task_id"]
            for task in tasks
            if (task["token_budget"].get("output_risk") or {}).get("risk_level")
            in {"HIGH", "EXCEEDS"}
        ]
        return {
            "chapter_id": chapter_id,
            "source_chapter_id": source_chapter_id,
            "target_chapter_id": target_chapter_id,
            "source_title": source_chapters[source_chapter_id].get("title", ""),
            "target_title": target_chapters[target_chapter_id].get("title", ""),
            "task_count": len(tasks),
            "source_paragraph_count": len(expected_source),
            "target_paragraph_count": len(expected_target),
            "alignment_group_count": len(normalized_groups),
            "v2_shadow_coverage": v2_coverage,
            "tasks": tasks,
            "planner": {
                "engine": STRUCTURAL_PLANNER_VERSION,
                "groups_per_window": groups_per_window,
                "admission": "DIAGNOSTIC_ONLY",
                "max_tasks_per_chapter": max_tasks_per_chapter,
                "output_risk_version": OUTPUT_RISK_VERSION,
                "output_risk_settings": output_settings,
                "window_split_reasons": [
                    plan.get("split_reason") for plan in window_risks
                ],
            },
            "budget": {
                "estimator_version": budget.estimator_version,
                "method": budget.method,
                "input_budget_tokens": budget.input_budget_tokens,
                "output_budget_tokens": budget.output_budget_tokens,
                "output_safety_margin_tokens": budget.output_safety_margin_tokens,
                "context_window_tokens": budget.context_window_tokens,
                "context_check": "CHECKED" if budget.context_window_tokens else "UNKNOWN",
                "plan_status": "OK",
                "admission": "DIAGNOSTIC_ONLY",
                "output_risk_version": OUTPUT_RISK_VERSION,
                "diagnostic_over_budget_tasks": over_budget_tasks,
                "diagnostic_output_risk_tasks": output_risk_tasks,
                "task_estimates": [
                    {
                        "task_id": task["task_id"],
                        "window_id": task["window_id"],
                        "estimated_input_tokens": task["estimated_input_tokens"],
                        "budget_ok": task["token_budget"]["budget_ok"],
                        "budget_status": task["token_budget"]["budget_status"],
                        "output_risk_level": (
                            task["token_budget"].get("output_risk") or {}
                        ).get("risk_level"),
                        "output_utilization": (
                            task["token_budget"].get("output_risk") or {}
                        ).get("estimated_utilization"),
                    }
                    for task in tasks
                ],
            },
            "input_hash": sha256_json([task["input_hash"] for task in tasks]),
        }


__all__ = [
    "DEFAULT_GROUPS_PER_WINDOW",
    "MAX_TASKS_PER_CHAPTER",
    "STRUCTURAL_PLANNER_VERSION",
    "TaskBuilder",
]
