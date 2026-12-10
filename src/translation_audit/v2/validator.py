"""Deterministic validation of v2 semantic block alignment results."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project, utc_now
from ..epub.container import EpubLimits
from ..epub.locator import EpubLocator
from ..epub.reader import load_book, load_chapters
from ..models.alignment import ChapterAlignment
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from ..utils.text import normalize_for_evidence
from ..validation.schema_validator import SchemaValidator
from .blocks import load_block_set
from .models import (
    AlignmentRelation,
    AlignmentValidation,
    NodeState,
    ParagraphGroup,
    ParagraphState,
    Region,
    RelationType,
)
from .state import V2State
from .tasks import EXCLUDED_TASK_REGIONS

LOGGER = logging.getLogger(__name__)


def _now() -> str:
    return utc_now()


def _quote_in(text: str, quote: str) -> bool:
    if not quote.strip():
        return False
    return normalize_for_evidence(quote) in normalize_for_evidence(text)


def _relation_cardinality_ok(relation_type: str, source_blocks: int, target_blocks: int) -> bool:
    if relation_type == RelationType.ONE_TO_ONE:
        return source_blocks == 1 and target_blocks == 1
    if relation_type == RelationType.ONE_TO_MANY:
        return source_blocks == 1 and target_blocks > 1
    if relation_type == RelationType.MANY_TO_ONE:
        return source_blocks > 1 and target_blocks == 1
    if relation_type == RelationType.MANY_TO_MANY:
        return source_blocks > 1 and target_blocks > 1
    if relation_type == RelationType.UNMATCHED_SOURCE:
        return source_blocks > 0 and target_blocks == 0
    if relation_type == RelationType.UNMATCHED_TARGET:
        return source_blocks == 0 and target_blocks > 0
    return False


def _paragraph_group_type(source_ids: list[str], target_ids: list[str]) -> str:
    if source_ids and not target_ids:
        return RelationType.UNMATCHED_SOURCE
    if target_ids and not source_ids:
        return RelationType.UNMATCHED_TARGET
    if len(source_ids) == 1 and len(target_ids) == 1:
        return RelationType.ONE_TO_ONE
    if len(source_ids) == 1:
        return RelationType.ONE_TO_MANY
    if len(target_ids) == 1:
        return RelationType.MANY_TO_ONE
    return RelationType.MANY_TO_MANY


def _structure_compatible(source_regions: set[str], target_regions: set[str]) -> tuple[bool, str | None]:
    if not source_regions or not target_regions:
        return True, None
    if Region.TABLE in source_regions or Region.TABLE in target_regions:
        if not (source_regions <= {Region.TABLE} and target_regions <= {Region.TABLE}):
            return False, "table block paired with non-table content"
    if Region.LIST in source_regions or Region.LIST in target_regions:
        if not (source_regions <= {Region.LIST} and target_regions <= {Region.LIST}):
            return False, "list block paired with non-list content"
    if Region.IMAGE_CAPTION in source_regions or Region.IMAGE_CAPTION in target_regions:
        if not (
            source_regions <= {Region.IMAGE_CAPTION}
            and target_regions <= {Region.IMAGE_CAPTION}
        ):
            return False, "image/caption block paired with other content"
    # Poetry and blockquote are allowed to meet body text because the two
    # editions can represent the same quote/verse with different markup.
    if Region.POETRY in source_regions or Region.POETRY in target_regions:
        allowed = {Region.POETRY, Region.BLOCKQUOTE, Region.BODY_TEXT}
        if not (source_regions <= allowed and target_regions <= allowed):
            return False, "poetry block paired with incompatible content"
    return True, None


def _load_paragraphs(project: Project, chapter_ids: list[str], side: str) -> dict[str, Any]:
    chapters = load_chapters(project, side)
    result = {}
    for chapter_id in chapter_ids:
        if chapter_id not in chapters:
            continue
        for paragraph in chapters[chapter_id].paragraphs:
            result[paragraph.paragraph_id] = paragraph
    return result


def validate_task_result(
    project: Project,
    config: AppConfig,
    task_input: dict[str, Any],
    result: dict[str, Any],
    *,
    verify_locators: bool = False,
) -> AlignmentValidation:
    """Validate one external alignment result against its task window."""

    schema_validator = SchemaValidator(config)
    checks: dict[str, Any] = {
        "schema": schema_validator.validate(
            result, "semantic_alignment_result.schema.json"
        )
    }
    hard_errors: list[str] = []
    warnings: list[str] = []
    task_id = str(task_input.get("task_id"))
    chapter_id = str(task_input.get("chapter_id"))
    run_id = str(task_input.get("alignment_run_id", "UNKNOWN"))
    source_chapter_ids = list(task_input.get("source_chapter_ids", []))
    target_chapter_ids = list(task_input.get("target_chapter_ids", []))
    source_paragraphs = _load_paragraphs(project, source_chapter_ids, "source")
    target_paragraphs = _load_paragraphs(project, target_chapter_ids, "target")
    if not checks["schema"]["valid"]:
        hard_errors.extend(
            f"schema: {item['message']}" for item in checks["schema"]["errors"]
        )
        return _report(
            project,
            chapter_id,
            run_id,
            checks,
            [],
            [],
            [],
            warnings,
            hard_errors,
            task_id,
        )

    if result.get("task_id") != task_id:
        hard_errors.append("result task_id does not match task input")
    if result.get("book_id") != project.book_id:
        hard_errors.append("result book_id does not match project")
    if result.get("chapter_id") != chapter_id:
        hard_errors.append("result chapter_id does not match task")
    blocks = {
        block["block_id"]: block
        for block in [*task_input.get("source_blocks", []), *task_input.get("target_blocks", [])]
    }
    owned_source = set(task_input.get("owned_source_block_ids", []))
    owned_target = set(task_input.get("owned_target_block_ids", []))
    all_owned = owned_source | owned_target
    context_source = set(task_input.get("context_source_block_ids", []))
    context_target = set(task_input.get("context_target_block_ids", []))
    context_blocks = context_source | context_target
    source_block_ids = set(task_input.get("source_block_ids", []))
    target_block_ids = set(task_input.get("target_block_ids", []))
    block_paragraphs: dict[str, set[str]] = {
        block_id: set(block.get("ordered_paragraph_ids", []))
        for block_id, block in blocks.items()
    }
    block_regions: dict[str, str] = {
        block_id: str(block.get("region", "")) for block_id, block in blocks.items()
    }
    block_structures: dict[str, str] = {
        block_id: str(block.get("content_structure", {}).get("structure_type", "UNKNOWN"))
        for block_id, block in blocks.items()
    }

    relations_raw = list(result.get("relations", []))
    unresolved_raw = list(result.get("unresolved", []))
    relation_ids: set[str] = set()
    accepted_relations: list[AlignmentRelation] = []
    accepted_source_to_target: dict[str, set[str]] = {}
    accepted_target_to_source: dict[str, set[str]] = {}
    covered_blocks: dict[str, int] = {}
    accepted_paragraphs: set[str] = set()
    unresolved_paragraphs: set[str] = set()
    unmatched_paragraphs: set[str] = set()
    unresolved_blocks: set[str] = set()
    relation_models: list[AlignmentRelation] = []
    block_relation_status: dict[str, str] = {}

    def mark_block_covered(block_id: str, kind: str) -> None:
        covered_blocks[block_id] = covered_blocks.get(block_id, 0) + 1
        if kind == "unresolved":
            unresolved_blocks.add(block_id)

    for raw in relations_raw:
        relation_id = str(raw.get("alignment_id", ""))
        if relation_id in relation_ids:
            hard_errors.append(f"duplicate alignment_id: {relation_id}")
        relation_ids.add(relation_id)
        source_blocks = list(raw.get("source_block_ids", []))
        target_blocks = list(raw.get("target_block_ids", []))
        source_ids = list(raw.get("source_paragraph_ids", []))
        target_ids = list(raw.get("target_paragraph_ids", []))
        if any(block_id not in blocks for block_id in source_blocks + target_blocks):
            hard_errors.append(f"{relation_id}: unknown block ID")
            continue
        if any(block_id in context_blocks for block_id in source_blocks + target_blocks):
            if not raw.get("seam_relation"):
                hard_errors.append(f"{relation_id}: context block used without seam_relation")
            else:
                warnings.append(f"{relation_id}: seam relation requires refinement")
        if any(block_id not in all_owned for block_id in source_blocks + target_blocks):
            hard_errors.append(f"{relation_id}: non-owned block in relation")
        relation_type = str(raw.get("relation_type", ""))
        if relation_type not in RelationType.MATCHED | RelationType.UNMATCHED:
            hard_errors.append(f"{relation_id}: invalid relation_type {relation_type}")
        if not _relation_cardinality_ok(relation_type, len(source_blocks), len(target_blocks)):
            hard_errors.append(f"{relation_id}: block cardinality does not match {relation_type}")
        if any(block_regions.get(block_id) in EXCLUDED_TASK_REGIONS for block_id in source_blocks + target_blocks):
            hard_errors.append(f"{relation_id}: excluded non-body block included")
        if any(block_regions.get(block_id) == Region.FRONT_MATTER for block_id in source_blocks + target_blocks):
            hard_errors.append(f"{relation_id}: front matter included")
        source_regions = {block_regions.get(block_id) for block_id in source_blocks if block_regions.get(block_id)}
        target_regions = {block_regions.get(block_id) for block_id in target_blocks if block_regions.get(block_id)}
        compatible, reason = _structure_compatible(source_regions, target_regions)
        if not compatible:
            hard_errors.append(f"{relation_id}: {reason}")

        expected_source = set().union(*(block_paragraphs.get(block_id, set()) for block_id in source_blocks)) if source_blocks else set()
        expected_target = set().union(*(block_paragraphs.get(block_id, set()) for block_id in target_blocks)) if target_blocks else set()
        if set(source_ids) != expected_source:
            hard_errors.append(f"{relation_id}: source_paragraph_ids do not exactly cover source blocks")
        if set(target_ids) != expected_target:
            hard_errors.append(f"{relation_id}: target_paragraph_ids do not exactly cover target blocks")
        if len(source_ids) != len(set(source_ids)) or len(target_ids) != len(set(target_ids)):
            hard_errors.append(f"{relation_id}: duplicate paragraph IDs in relation")
        if any(pid not in source_paragraphs for pid in source_ids):
            hard_errors.append(f"{relation_id}: source paragraph not in source chapters")
        if any(pid not in target_paragraphs for pid in target_ids):
            hard_errors.append(f"{relation_id}: target paragraph not in target chapters")

        # Evidence and quote verification.
        evidence = raw.get("evidence", [])
        if relation_type in RelationType.MATCHED:
            if not evidence:
                hard_errors.append(f"{relation_id}: matched relation has no evidence")
            evidence_source_ids = set()
            evidence_target_ids = set()
            for item in evidence:
                source_id = item.get("source_paragraph_id")
                target_id = item.get("target_paragraph_id")
                if source_id:
                    evidence_source_ids.add(source_id)
                    if source_id not in source_paragraphs:
                        hard_errors.append(f"{relation_id}: evidence source paragraph unknown {source_id}")
                    elif not _quote_in(source_paragraphs[source_id].normalized_text, item.get("source_quote", "")):
                        hard_errors.append(f"{relation_id}: source evidence quote not found in {source_id}")
                if target_id:
                    evidence_target_ids.add(target_id)
                    if target_id not in target_paragraphs:
                        hard_errors.append(f"{relation_id}: evidence target paragraph unknown {target_id}")
                    elif not _quote_in(target_paragraphs[target_id].normalized_text, item.get("target_quote", "")):
                        hard_errors.append(f"{relation_id}: target evidence quote not found in {target_id}")
            if not evidence_source_ids or not evidence_target_ids:
                hard_errors.append(f"{relation_id}: matched evidence must include both sides")
        elif relation_type == RelationType.UNMATCHED_SOURCE:
            if not raw.get("checked_block_ids") or not raw.get("checked_paragraph_ids") or not raw.get("rationale"):
                hard_errors.append(f"{relation_id}: unmatched source requires checked scope and rationale")
        elif relation_type == RelationType.UNMATCHED_TARGET:
            if not raw.get("checked_block_ids") or not raw.get("checked_paragraph_ids") or not raw.get("rationale"):
                hard_errors.append(f"{relation_id}: unmatched target requires checked scope and rationale")

        groups = list(raw.get("paragraph_groups", []))
        if relation_type in RelationType.MATCHED:
            group_source: list[str] = []
            group_target: list[str] = []
            for group in groups:
                group_source.extend(group.get("source_paragraph_ids", []))
                group_target.extend(group.get("target_paragraph_ids", []))
                expected_group_type = _paragraph_group_type(
                    list(group.get("source_paragraph_ids", [])),
                    list(group.get("target_paragraph_ids", [])),
                )
                if group.get("relation_type") != expected_group_type:
                    hard_errors.append(f"{relation_id}: paragraph group relation_type mismatch")
            if set(group_source) != set(source_ids) or set(group_target) != set(target_ids):
                hard_errors.append(f"{relation_id}: paragraph_groups do not cover relation paragraphs")
            if len(group_source) != len(set(group_source)) or len(group_target) != len(set(group_target)):
                hard_errors.append(f"{relation_id}: paragraph_groups duplicate paragraph IDs")
            for source_id in source_ids:
                if source_id in accepted_paragraphs:
                    hard_errors.append(f"{relation_id}: duplicate source paragraph {source_id}")
                accepted_paragraphs.add(source_id)
            for target_id in target_ids:
                if target_id in accepted_paragraphs:
                    hard_errors.append(f"{relation_id}: target reused as accepted paragraph {target_id}")
                accepted_paragraphs.add(target_id)
        else:
            if groups:
                warnings.append(f"{relation_id}: unmatched relation contains paragraph_groups")
            unmatched_paragraphs.update(source_ids)
            unmatched_paragraphs.update(target_ids)

        for block_id in source_blocks + target_blocks:
            mark_block_covered(block_id, "relation")
            block_relation_status[block_id] = str(raw.get("relation_type", "MATCHED"))
        model_confidence = float(raw.get("model_confidence", 0.0))
        if model_confidence < 0.5 and not raw.get("requires_human_review"):
            warnings.append(f"{relation_id}: low model_confidence without human review flag")
        relation_model = AlignmentRelation(
            alignment_id=relation_id,
            source_block_ids=source_blocks,
            target_block_ids=target_blocks,
            source_paragraph_ids=source_ids,
            target_paragraph_ids=target_ids,
            relation_type=relation_type,
            model_confidence=model_confidence,
            evidence=list(evidence),
            paragraph_groups=[
                ParagraphGroup(
                    source_paragraph_ids=list(group.get("source_paragraph_ids", [])),
                    target_paragraph_ids=list(group.get("target_paragraph_ids", [])),
                    relation_type=str(group.get("relation_type", "")),
                    model_confidence=float(group.get("model_confidence", 0.0)),
                    boundary_notes=str(group.get("boundary_notes", "")),
                )
                for group in groups
            ],
            reasoning_summary=str(raw.get("reasoning_summary", "")),
            boundary_notes=str(raw.get("boundary_notes", "")),
            requires_human_review=bool(raw.get("requires_human_review", False)),
            seam_relation=bool(raw.get("seam_relation", False)),
            checked_block_ids=list(raw.get("checked_block_ids", [])),
            checked_paragraph_ids=list(raw.get("checked_paragraph_ids", [])),
            rationale=str(raw.get("rationale", "")),
            validation_status=(
                "MATCHED"
                if relation_type in RelationType.MATCHED
                else "UNMATCHED"
            ),
        )
        relation_models.append(relation_model)
        if relation_type in RelationType.MATCHED and not raw.get("requires_human_review"):
            for source_id in source_ids:
                target_set = accepted_source_to_target.setdefault(source_id, set())
                for target_id in target_ids:
                    target_set.add(target_id)
                    accepted_target_to_source.setdefault(target_id, set()).add(source_id)

    for raw in unresolved_raw:
        relation_id = str(raw.get("alignment_id", ""))
        if relation_id in relation_ids:
            hard_errors.append(f"duplicate alignment_id: {relation_id}")
        relation_ids.add(relation_id)
        source_blocks = list(raw.get("source_block_ids", []))
        target_blocks = list(raw.get("target_block_ids", []))
        source_ids = list(raw.get("source_paragraph_ids", []))
        target_ids = list(raw.get("target_paragraph_ids", []))
        if not raw.get("reason"):
            hard_errors.append(f"{relation_id}: unresolved relation has no reason")
        if not raw.get("checked_block_ids") or not raw.get("checked_paragraph_ids"):
            hard_errors.append(f"{relation_id}: unresolved relation has no checked scope")
        for block_id in source_blocks + target_blocks:
            mark_block_covered(block_id, "unresolved")
        unresolved_paragraphs.update(source_ids)
        unresolved_paragraphs.update(target_ids)
        unresolved_blocks.update(source_blocks)
        unresolved_blocks.update(target_blocks)
        relation_models.append(
            AlignmentRelation(
                alignment_id=relation_id,
                source_block_ids=source_blocks,
                target_block_ids=target_blocks,
                source_paragraph_ids=source_ids,
                target_paragraph_ids=target_ids,
                relation_type=RelationType.UNRESOLVED,
                model_confidence=float(raw.get("model_confidence", 0.0)),
                reasoning_summary=str(raw.get("reason", "")),
                boundary_notes=str(raw.get("boundary_notes", "")),
                requires_human_review=bool(raw.get("requires_human_review", True)),
                checked_block_ids=list(raw.get("checked_block_ids", [])),
                checked_paragraph_ids=list(raw.get("checked_paragraph_ids", [])),
                validation_status="UNRESOLVED",
            )
        )

    # Every owned block must be covered exactly once by a relation or unresolved.
    for block_id in all_owned:
        count = covered_blocks.get(block_id, 0)
        if count == 0:
            hard_errors.append(f"owned block not covered: {block_id}")
        elif count > 1:
            hard_errors.append(f"owned block covered more than once: {block_id}")
    # Every owned paragraph must be accounted for by an accepted relation or unresolved.
    owned_paragraphs: set[str] = set()
    for block_id in all_owned:
        owned_paragraphs.update(block_paragraphs.get(block_id, set()))
    accounted = accepted_paragraphs | unresolved_paragraphs | unmatched_paragraphs
    for paragraph_id in sorted(owned_paragraphs - accounted):
        hard_errors.append(f"owned paragraph not accounted for: {paragraph_id}")
    for paragraph_id in sorted(accepted_paragraphs & unresolved_paragraphs):
        hard_errors.append(f"paragraph both accepted and unresolved: {paragraph_id}")
    for paragraph_id in sorted(accepted_paragraphs & unmatched_paragraphs):
        hard_errors.append(f"paragraph both accepted and unmatched: {paragraph_id}")

    # Reverse map consistency.
    reverse_conflicts = 0
    for source_id, target_ids in accepted_source_to_target.items():
        for target_id in target_ids:
            if source_id not in accepted_target_to_source.get(target_id, set()):
                reverse_conflicts += 1
    if reverse_conflicts:
        hard_errors.append(f"bidirectional mapping conflicts: {reverse_conflicts}")

    # Order check for accepted relations.
    source_order = {pid: p.ordinal for pid, p in source_paragraphs.items()}
    target_order = {pid: p.ordinal for pid, p in target_paragraphs.items()}
    ordered_accepted = [
        r for r in relation_models if r.relation_type in RelationType.MATCHED
    ]
    ordered_accepted.sort(
        key=lambda r: min((source_order.get(pid, 10**9) for pid in r.source_paragraph_ids), default=10**9)
    )
    last_source = -1
    last_target = -1
    for relation in ordered_accepted:
        source_values = [source_order[pid] for pid in relation.source_paragraph_ids]
        target_values = [target_order[pid] for pid in relation.target_paragraph_ids]
        if source_values != sorted(source_values) or target_values != sorted(target_values):
            hard_errors.append(f"{relation.alignment_id}: paragraph IDs are not ordered")
        if source_values and source_values[0] <= last_source:
            hard_errors.append(f"{relation.alignment_id}: source order regression")
        if target_values and target_values[0] <= last_target:
            hard_errors.append(f"{relation.alignment_id}: target order regression")
        if source_values:
            last_source = source_values[-1]
        if target_values:
            last_target = target_values[-1]

    # Locator verification for all owned paragraphs.
    locator_checks = {}
    if verify_locators:
        for side, chapter_ids, paragraphs, epub_path in (
            ("source", source_chapter_ids, source_paragraphs, project.path.source_epub),
            ("target", target_chapter_ids, target_paragraphs, project.path.target_epub),
        ):
            book = load_book(project, side)
            selected = [source_paragraphs[pid] for pid in sorted(owned_paragraphs) if pid in source_paragraphs] if side == "source" else [target_paragraphs[pid] for pid in sorted(owned_paragraphs) if pid in target_paragraphs]
            try:
                with EpubLocator(
                    epub_path,
                    book,
                    limits=EpubLimits.from_mapping(config.get("epub.limits", {})),
                    allow_html_fallback=bool(config.get("epub.allow_xhtml_fallback", False)),
                    max_xml_bytes=int(config.get("epub.max_xml_bytes", 33_554_432)),
                ) as locator:
                    locator_checks[side] = locator.check_many(selected)
            except (OSError, RuntimeError, ValueError) as exc:
                locator_checks[side] = {"valid": False, "checked": len(selected), "passed": 0, "failed": len(selected), "errors": [{"message": str(exc)}]}
        if any(item.get("failed", 0) for item in locator_checks.values()):
            hard_errors.append("locator verification failed for task paragraphs")

    # Build paragraph states.
    states: list[ParagraphState] = []
    for paragraph_id in sorted(owned_paragraphs):
        is_source = paragraph_id.startswith("S_")
        paragraph = source_paragraphs.get(paragraph_id) if is_source else target_paragraphs.get(paragraph_id)
        if paragraph is None:
            continue
        region = next(
            (
                block_regions[block_id]
                for block_id in all_owned
                if paragraph_id in block_paragraphs.get(block_id, set())
            ),
            Region.BODY_TEXT,
        )
        state = NodeState.NEEDS_AGENT_ALIGNMENT
        if paragraph_id in unresolved_paragraphs:
            state = NodeState.NEEDS_AGENT_ALIGNMENT
        elif paragraph_id in unmatched_paragraphs:
            state = NodeState.UNMATCHED
        elif paragraph_id in accepted_paragraphs:
            relation = next(
                (
                    r
                    for r in relation_models
                    if paragraph_id in r.source_paragraph_ids or paragraph_id in r.target_paragraph_ids
                ),
                None,
            )
            if relation and relation.requires_human_review:
                state = NodeState.STRUCTURAL_REVIEW
            elif relation and region in {Region.TABLE, Region.LIST}:
                state = NodeState.STRUCTURAL_REVIEW
            else:
                state = NodeState.MATCHED
        else:
            state = NodeState.UNMATCHED
        states.append(
            ParagraphState(
                paragraph_id=paragraph_id,
                side="source" if is_source else "target",
                chapter_id=paragraph.chapter_id,
                region=region,
                state=state,
                alignment_ids=[
                    r.alignment_id
                    for r in relation_models
                    if paragraph_id in r.source_paragraph_ids or paragraph_id in r.target_paragraph_ids
                ],
                counterpart_paragraph_ids=[
                    pid
                    for r in relation_models
                    if paragraph_id in r.source_paragraph_ids
                    for pid in r.target_paragraph_ids
                ],
            )
        )

    status = "FAIL" if hard_errors else (
        "PASS_WITH_REVIEW"
        if unresolved_raw or any(r.requires_human_review for r in relation_models)
        else "PASS"
    )
    checks["task_identity"] = {
        "valid": not any("task_id" in e or "chapter" in e for e in hard_errors),
        "errors": [e for e in hard_errors if "task_id" in e or "chapter" in e],
    }
    checks["coverage"] = {
        "valid": not any("not covered" in e or "not accounted" in e for e in hard_errors),
        "owned_blocks": len(all_owned),
        "covered_blocks": len([1 for count in covered_blocks.values() if count == 1]),
    }
    checks["bidirectional"] = {
        "valid": reverse_conflicts == 0,
        "source_to_target_links": sum(len(v) for v in accepted_source_to_target.values()),
        "conflicts": reverse_conflicts,
    }
    checks["locators"] = locator_checks
    coverage = {
        "source_owned_blocks": len(owned_source),
        "target_owned_blocks": len(owned_target),
        "source_owned_paragraphs": len([pid for pid in owned_paragraphs if pid.startswith("S_")]),
        "target_owned_paragraphs": len([pid for pid in owned_paragraphs if pid.startswith("T_")]),
        "accepted_paragraphs": len(accepted_paragraphs),
        "unresolved_paragraphs": len(unresolved_paragraphs),
        "unmatched_paragraphs": len(unmatched_paragraphs),
        "unaccounted_paragraphs": len(owned_paragraphs - accounted),
        "duplicate_mappings": 0 if not any("duplicate" in e for e in hard_errors) else 1,
    }
    metrics = {
        "model_confidence_values": [r.model_confidence for r in relation_models],
        "model_confidence_not_accuracy": True,
        "relation_count": len(relation_models),
        "unresolved_count": len(unresolved_raw),
        "structural_review_paragraphs": len([s for s in states if s.state == NodeState.STRUCTURAL_REVIEW]),
        "needs_agent_paragraphs": len([s for s in states if s.state == NodeState.NEEDS_AGENT_ALIGNMENT]),
    }
    return AlignmentValidation(
        book_id=project.book_id,
        chapter_id=chapter_id,
        alignment_run_id=run_id,
        status=status,
        checks=checks,
        coverage=coverage,
        paragraph_states=states,
        relations=relation_models,
        unresolved=unresolved_raw,
        metrics=metrics,
        schema_version=config.versions["schema_version"],
        validation_schema_version="1.0.0",
        generated_at=_now(),
        warnings=warnings,
        errors=hard_errors,
        task_id=task_id,
    )


def validate_chapter_run(
    project: Project,
    config: AppConfig,
    chapter_id: str,
    run_id: str | None = None,
    *,
    persist: bool = True,
) -> AlignmentValidation:
    """Validate all v2 tasks/results for one chapter and account for exclusions."""

    task_index_path = project.path.v2_tasks_dir / "index.json"
    if not task_index_path.exists():
        raise FileNotFoundError("v2 task index missing")
    task_index = read_json(task_index_path)
    run_id = run_id or task_index["alignment_run_id"]
    chapter_tasks = [
        item for item in task_index.get("tasks", []) if item["chapter_id"] == chapter_id
    ]
    if not chapter_tasks:
        raise ValueError(f"no v2 alignment tasks for chapter {chapter_id}")
    block_set = load_block_set(project, chapter_id)
    task_reports = []
    all_states: list[ParagraphState] = []
    all_relations: list[AlignmentRelation] = []
    all_unresolved: list[dict[str, Any]] = []
    all_errors: list[str] = []
    all_warnings: list[str] = []
    covered_owned: set[str] = set()
    task_statuses = {}
    for item in chapter_tasks:
        task_dir = project.path.v2_task_dir(chapter_id, item["window_id"])
        task = read_json(task_dir / "input.json")
        result_path = Path(task["output_path"])
        if not result_path.exists():
            all_errors.append(f"missing result: {task['task_id']}")
            continue
        result = read_json(result_path)
        report = validate_task_result(project, config, task, result)
        task_reports.append(report)
        task_statuses[task["task_id"]] = report.status
        all_states.extend(report.paragraph_states)
        all_relations.extend(report.relations)
        all_unresolved.extend(report.unresolved)
        all_errors.extend(f"{task['task_id']}: {error}" for error in report.errors)
        all_warnings.extend(f"{task['task_id']}: {warning}" for warning in report.warnings)
        covered_owned.update(task.get("owned_source_block_ids", []))
        covered_owned.update(task.get("owned_target_block_ids", []))

    body_blocks = [
        block
        for block in [*block_set.source_blocks, *block_set.target_blocks]
        if not block.excluded_from_body and block.region not in EXCLUDED_TASK_REGIONS
    ]
    excluded_blocks = [
        block
        for block in [*block_set.source_blocks, *block_set.target_blocks]
        if block.excluded_from_body or block.region in EXCLUDED_TASK_REGIONS
    ]
    body_block_ids = {block.block_id for block in body_blocks}
    if body_block_ids - covered_owned:
        all_errors.append(
            "body blocks not assigned to any task: " + ", ".join(sorted(body_block_ids - covered_owned))
        )
    if covered_owned - body_block_ids:
        all_errors.append(
            "task owns blocks outside body scope: " + ", ".join(sorted(covered_owned - body_block_ids))
        )
    # Add explicit excluded states for notes/front/back/decorative blocks.
    sourced_chapters = load_chapters(project, "source")
    targeted_chapters = load_chapters(project, "target")
    paragraph_maps = {
        "source": {
            p.paragraph_id: p
            for chapter in sourced_chapters.values()
            for p in chapter.paragraphs
        },
        "target": {
            p.paragraph_id: p
            for chapter in targeted_chapters.values()
            for p in chapter.paragraphs
        },
    }
    for block in excluded_blocks:
        for pid in block.ordered_paragraph_ids:
            paragraph = paragraph_maps["source" if block.side == "source" else "target"].get(pid)
            if paragraph:
                all_states.append(
                    ParagraphState(
                        paragraph_id=pid,
                        side=block.side,
                        chapter_id=paragraph.chapter_id,
                        region=block.region,
                        state=NodeState.EXCLUDED,
                        notes=["excluded from body alignment: " + block.region],
                    )
                )
    # Deduplicate states by ID; task windows own disjoint blocks.
    state_map: dict[str, ParagraphState] = {}
    for state in all_states:
        if state.paragraph_id in state_map and state_map[state.paragraph_id].state != NodeState.EXCLUDED:
            all_errors.append(f"paragraph state duplicated across tasks: {state.paragraph_id}")
        state_map[state.paragraph_id] = state
    accepted = [s for s in state_map.values() if s.state == NodeState.MATCHED]
    unresolved = [s for s in state_map.values() if s.state == NodeState.NEEDS_AGENT_ALIGNMENT]
    unmatched = [s for s in state_map.values() if s.state == NodeState.UNMATCHED]
    structural = [s for s in state_map.values() if s.state == NodeState.STRUCTURAL_REVIEW]
    excluded = [s for s in state_map.values() if s.state == NodeState.EXCLUDED]
    all_body_paragraphs = [
        pid
        for block in body_blocks
        for pid in block.ordered_paragraph_ids
    ]
    accounted_body = {s.paragraph_id for s in state_map.values() if s.state != NodeState.EXCLUDED}
    unaccounted_body = sorted(set(all_body_paragraphs) - accounted_body)
    if unaccounted_body:
        all_errors.append("body paragraphs not accounted for: " + ", ".join(unaccounted_body[:20]))
    status = "FAIL" if all_errors or any(report.status == "FAIL" for report in task_reports) else (
        "PASS_WITH_REVIEW"
        if unresolved or structural or unmatched or any(r.requires_human_review for r in all_relations)
        else "PASS"
    )
    checks = {
        "tasks": {
            "valid": not any(report.status == "FAIL" for report in task_reports)
            and len(task_reports) == len(chapter_tasks),
            "task_statuses": task_statuses,
            "missing_results": len(chapter_tasks) - len(task_reports),
        },
        "block_scope": {
            "valid": not (body_block_ids - covered_owned) and not (covered_owned - body_block_ids),
            "body_blocks": len(body_block_ids),
            "task_owned_blocks": len(covered_owned),
            "excluded_blocks": len(excluded_blocks),
            "unassigned_body_blocks": sorted(body_block_ids - covered_owned),
        },
        "bidirectional": {
            "valid": not any("bidirectional" in error or "order" in error for error in all_errors),
            "errors": [error for error in all_errors if "bidirectional" in error or "order" in error],
        },
        "excluded_regions": {
            "valid": True,
            "excluded_block_count": len(excluded_blocks),
            "excluded_paragraph_count": len(excluded),
        },
    }
    coverage = {
        "body_paragraphs": len(all_body_paragraphs),
        "body_matched": len(accepted),
        "body_structural_review": len(structural),
        "body_unresolved": len(unresolved),
        "body_unmatched": len(unmatched),
        "body_excluded": len(excluded),
        "body_unaccounted": len(unaccounted_body),
        "duplicate_states": len(all_states) - len(state_map),
        "task_count": len(chapter_tasks),
    }
    metrics = {
        "relation_count": len(all_relations),
        "unresolved_count": len(all_unresolved),
        "model_confidence_not_accuracy": True,
        "task_count": len(chapter_tasks),
        "body_paragraphs": len(all_body_paragraphs),
    }
    report = AlignmentValidation(
        book_id=project.book_id,
        chapter_id=chapter_id,
        alignment_run_id=run_id,
        status=status,
        checks=checks,
        coverage=coverage,
        paragraph_states=list(state_map.values()),
        relations=all_relations,
        unresolved=all_unresolved,
        metrics=metrics,
        schema_version=config.versions["schema_version"],
        validation_schema_version="1.0.0",
        generated_at=_now(),
        warnings=all_warnings,
        errors=all_errors,
        task_id=f"CHAPTER_{chapter_id}",
    )
    if persist:
        ensure_dir(project.path.v2_validation_dir)
        atomic_write_json(project.path.v2_validation_file(chapter_id), report.to_dict())
        with V2State(project.path.state_db) as state:
            state.record_validation(report.to_dict())
    return report


def validate_alignment_run(
    project: Project,
    config: AppConfig,
    run_id: str | None = None,
    *,
    persist: bool = True,
) -> dict[str, Any]:
    task_index_path = project.path.v2_tasks_dir / "index.json"
    if not task_index_path.exists():
        raise FileNotFoundError("v2 task index missing")
    index = read_json(task_index_path)
    run_id = run_id or index["alignment_run_id"]
    chapter_ids = sorted({item["chapter_id"] for item in index.get("tasks", [])})
    reports = []
    for chapter_id in chapter_ids:
        reports.append(validate_chapter_run(project, config, chapter_id, run_id, persist=persist))
    status = (
        "FAIL"
        if any(report.status == "FAIL" for report in reports)
        else "PASS_WITH_REVIEW"
        if any(report.status == "PASS_WITH_REVIEW" for report in reports)
        else "PASS"
    )
    summary = {
        "schema_version": config.versions["schema_version"],
        "validation_schema_version": "1.0.0",
        "book_id": project.book_id,
        "alignment_run_id": run_id,
        "status": status,
        "chapters": {
            report.chapter_id: {
                "status": report.status,
                "coverage": report.coverage,
                "metrics": report.metrics,
                "errors": report.errors,
            }
            for report in reports
        },
        "task_count": len(index.get("tasks", [])),
    }
    if persist:
        atomic_write_json(project.path.v2_validation_dir / "index.json", summary)
        run_path = project.path.v2_runs_dir / f"{run_id}.json"
        run = None
        if run_path.exists():
            run = read_json(run_path)
            run["status"] = "VALIDATED" if status != "FAIL" else "FAILED"
            run["completed_at"] = _now()
            atomic_write_json(run_path, run)
        # Index the full run's relations and paragraph links once. Each row keeps
        # its task/chapter identity so the additive SQLite index stays traceable.
        relation_rows: list[dict[str, Any]] = []
        link_rows: list[dict[str, Any]] = []
        updated_at = _now()
        for report in reports:
            for relation in report.relations:
                row = relation.to_dict()
                window_match = re.match(
                    r"^BA_" + re.escape(report.chapter_id) + r"_(W[0-9]+)_",
                    relation.alignment_id,
                )
                row["task_id"] = (
                    f"ALIGN_{report.chapter_id}_{window_match.group(1)}"
                    if window_match
                    else (report.task_id or f"CHAPTER_{report.chapter_id}")
                )
                row["chapter_id"] = report.chapter_id
                row["updated_at"] = updated_at
                relation_rows.append(row)
                if relation.relation_type not in RelationType.MATCHED:
                    continue
                # Prefer paragraph-group pairs. A MANY_TO_MANY block relation can
                # cover a whole span; the groups carry the actual paragraph-level
                # correspondence and avoid implying a full cartesian product.
                pairs: list[tuple[str, str]] = []
                for group in relation.paragraph_groups:
                    if group.relation_type not in RelationType.MATCHED:
                        continue
                    for source_id in group.source_paragraph_ids:
                        for target_id in group.target_paragraph_ids:
                            pairs.append((source_id, target_id))
                if not pairs:
                    for source_id in relation.source_paragraph_ids:
                        for target_id in relation.target_paragraph_ids:
                            pairs.append((source_id, target_id))
                for source_id, target_id in pairs:
                    link_rows.append(
                        {
                            "source_paragraph_id": source_id,
                            "target_paragraph_id": target_id,
                            "alignment_id": relation.alignment_id,
                            "mapping_status": relation.validation_status or "MATCHED",
                        }
                    )
        with V2State(project.path.state_db) as state:
            if run is not None:
                state.upsert_run(run)
            state.replace_run_relations(run_id, relation_rows, link_rows)
    return summary


def _report(
    project: Project,
    chapter_id: str,
    run_id: str,
    checks: dict[str, Any],
    states: list[ParagraphState],
    relations: list[AlignmentRelation],
    unresolved: list[dict[str, Any]],
    warnings: list[str],
    errors: list[str],
    task_id: str,
) -> AlignmentValidation:
    return AlignmentValidation(
        book_id=project.book_id,
        chapter_id=chapter_id,
        alignment_run_id=run_id,
        status="FAIL",
        checks=checks,
        coverage={},
        paragraph_states=states,
        relations=relations,
        unresolved=unresolved,
        metrics={"task_id": task_id},
        schema_version="1.0.0",
        validation_schema_version="1.0.0",
        generated_at=_now(),
        warnings=warnings,
        errors=errors,
        task_id=task_id,
    )
