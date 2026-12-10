"""Paragraph and special-content coverage checks."""

from __future__ import annotations

from typing import Any

from ..config import AppConfig
from ..models.alignment import MatchStatus, ParagraphAlignment
from ..models.chapter import Chapter


def _node_index(chapters: list[Chapter]) -> dict[str, Any]:
    return {
        paragraph.paragraph_id: paragraph
        for chapter in chapters
        for paragraph in chapter.paragraphs
    }


def validate_coverage(
    result: dict[str, Any],
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    alignment: ParagraphAlignment,
    config: AppConfig,
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    audit_types = config.audit_node_types
    special_types = config.special_node_types
    source_nodes = _node_index(source_chapters)
    target_nodes = _node_index(target_chapters)
    audit_source = {
        paragraph_id
        for paragraph_id, paragraph in source_nodes.items()
        if paragraph.node_type in audit_types
    }
    audit_target = {
        paragraph_id
        for paragraph_id, paragraph in target_nodes.items()
        if paragraph.node_type in audit_types
    }
    special_source = {
        paragraph_id
        for paragraph_id, paragraph in source_nodes.items()
        if paragraph.node_type in special_types
    }
    special_target = {
        paragraph_id
        for paragraph_id, paragraph in target_nodes.items()
        if paragraph.node_type in special_types
    }
    scope = result.get("review_scope", {})
    scope_source = list(scope.get("source_paragraph_ids", []))
    scope_target = list(scope.get("target_paragraph_ids", []))
    reviewed_source = list(result.get("reviewed_source_paragraph_ids", []))
    reviewed_target = list(result.get("reviewed_target_paragraph_ids", []))
    exceptions_raw = list(result.get("coverage_exceptions", []))

    for side, scope_ids, nodes in (
        ("source", scope_source, source_nodes),
        ("target", scope_target, target_nodes),
    ):
        for paragraph_id in scope_ids:
            if paragraph_id not in nodes:
                errors.append(
                    {
                        "side": side,
                        "paragraph_id": paragraph_id,
                        "message": "review_scope references a paragraph outside this chapter group",
                    }
                )
            elif nodes[paragraph_id].node_type not in audit_types:
                warnings.append(
                    {
                        "side": side,
                        "paragraph_id": paragraph_id,
                        "message": f"non-audit node type included in scope: {nodes[paragraph_id].node_type}",
                    }
                )
    scope_source_set = set(scope_source)
    scope_target_set = set(scope_target)
    missing_scope_source = sorted(audit_source - scope_source_set)
    missing_scope_target = sorted(audit_target - scope_target_set)
    if missing_scope_source:
        errors.append(
            {
                "side": "source",
                "message": "review_scope omits auditable source nodes",
                "paragraph_ids": missing_scope_source,
            }
        )
    if missing_scope_target:
        errors.append(
            {
                "side": "target",
                "message": "review_scope omits auditable target nodes",
                "paragraph_ids": missing_scope_target,
            }
        )

    exception_map: dict[str, dict[str, Any]] = {}
    for exception in exceptions_raw:
        paragraph_id = str(exception.get("paragraph_id", ""))
        side = str(exception.get("side", ""))
        nodes = source_nodes if side == "source" else target_nodes if side == "target" else None
        if nodes is None:
            errors.append({"message": f"coverage exception has invalid side: {side!r}"})
            continue
        if paragraph_id not in nodes:
            errors.append(
                {
                    "side": side,
                    "paragraph_id": paragraph_id,
                    "message": "coverage exception references unknown paragraph",
                }
            )
            continue
        if paragraph_id in exception_map:
            errors.append(
                {
                    "side": side,
                    "paragraph_id": paragraph_id,
                    "message": "duplicate coverage exception",
                }
            )
        exception_map[paragraph_id] = exception
        if nodes[paragraph_id].node_type not in audit_types:
            warnings.append(
                {
                    "side": side,
                    "paragraph_id": paragraph_id,
                    "message": "coverage exception references non-audit node type",
                }
            )
    reviewed_source_set = set(reviewed_source)
    reviewed_target_set = set(reviewed_target)
    for side, reviewed, nodes, scope_ids in (
        ("source", reviewed_source, source_nodes, scope_source_set),
        ("target", reviewed_target, target_nodes, scope_target_set),
    ):
        for paragraph_id in reviewed:
            if paragraph_id not in nodes:
                errors.append(
                    {
                        "side": side,
                        "paragraph_id": paragraph_id,
                        "message": "reviewed paragraph is outside this chapter group",
                    }
                )
            elif paragraph_id not in scope_ids:
                errors.append(
                    {
                        "side": side,
                        "paragraph_id": paragraph_id,
                        "message": "reviewed paragraph is not in review_scope",
                    }
                )
    overlap_source = reviewed_source_set & set(exception_map)
    overlap_target = reviewed_target_set & set(exception_map)
    if overlap_source:
        errors.append(
            {
                "side": "source",
                "message": "paragraphs marked both reviewed and exception",
                "paragraph_ids": sorted(overlap_source),
            }
        )
    if overlap_target:
        errors.append(
            {
                "side": "target",
                "message": "paragraphs marked both reviewed and exception",
                "paragraph_ids": sorted(overlap_target),
            }
        )

    covered_source = reviewed_source_set | set(exception_map)
    covered_target = reviewed_target_set | set(exception_map)
    unreviewed_source_set = audit_source - covered_source
    unreviewed_target_set = audit_target - covered_target
    unreviewed_source = sorted(unreviewed_source_set)
    unreviewed_target = sorted(unreviewed_target_set)

    # An issue's present evidence must be declared reviewed; otherwise the
    # coverage claim contradicts the issue list.
    for issue in result.get("issues", []):
        issue_id = issue.get("issue_id")
        source = issue.get("source_evidence", {})
        source_id = source.get("paragraph_id")
        if source_id and source_id in source_nodes and source_id not in reviewed_source_set:
            errors.append(
                {
                    "issue_id": issue_id,
                    "paragraph_id": source_id,
                    "message": "source evidence node is not listed as reviewed",
                }
            )
        target = issue.get("target_evidence", {})
        target_id = target.get("paragraph_id")
        if target.get("status") == "PRESENT" and target_id in target_nodes:
            if target_id not in reviewed_target_set:
                errors.append(
                    {
                        "issue_id": issue_id,
                        "paragraph_id": target_id,
                        "message": "target evidence node is not listed as reviewed",
                    }
                )

    status_map: dict[str, str] = {}
    for group in alignment.groups:
        for paragraph_id in [*group.source_paragraph_ids, *group.target_paragraph_ids]:
            status_map[paragraph_id] = group.status
    matched_source = {
        paragraph_id
        for paragraph_id in audit_source
        if status_map.get(paragraph_id) not in {None, MatchStatus.UNMATCHED_SOURCE}
    }
    matched_target = {
        paragraph_id
        for paragraph_id in audit_target
        if status_map.get(paragraph_id) not in {None, MatchStatus.UNMATCHED_TARGET}
    }
    unreviewed_source_special = sorted(unreviewed_source_set & special_source)
    unreviewed_target_special = sorted(unreviewed_target_set & special_target)
    unreviewed_body_source = sorted(unreviewed_source_set - special_source)
    unreviewed_body_target = sorted(unreviewed_target_set - special_target)
    manual_exceptions = [
        exception
        for exception in exceptions_raw
        if exception.get("exception_type") in {"DEFERRED", "AMBIGUOUS_ALIGNMENT", "OTHER"}
    ]
    coverage_complete = not errors and not unreviewed_source and not unreviewed_target
    manual_review_required = bool(manual_exceptions)
    if unreviewed_source or unreviewed_target:
        errors.append(
            {
                "message": "auditable nodes are neither reviewed nor listed as exceptions",
                "source": unreviewed_source,
                "target": unreviewed_target,
            }
        )
        coverage_complete = False

    def detailed(ids: list[str], nodes: dict[str, Any], side: str) -> list[dict[str, Any]]:
        return [
            {
                "paragraph_id": paragraph_id,
                "side": side,
                "node_type": nodes[paragraph_id].node_type,
                "special": paragraph_id in special_source | special_target,
            }
            for paragraph_id in ids
            if paragraph_id in nodes
        ]

    return {
        "valid": coverage_complete,
        "coverage_complete": coverage_complete,
        "manual_review_required": manual_review_required,
        "has_exceptions": bool(exceptions_raw),
        "errors": errors,
        "warnings": warnings,
        "coverage": {
            "source_total_nodes": len(audit_source),
            "target_total_nodes": len(audit_target),
            "source_body_nodes": len(audit_source - special_source),
            "target_body_nodes": len(audit_target - special_target),
            "source_special_nodes": len(special_source),
            "target_special_nodes": len(special_target),
            "matched_source_nodes": len(matched_source),
            "matched_target_nodes": len(matched_target),
            "reviewed_source_nodes": len(reviewed_source_set & audit_source),
            "reviewed_target_nodes": len(reviewed_target_set & audit_target),
            "unmatched_source_nodes": len(audit_source - matched_source),
            "unmatched_target_nodes": len(audit_target - matched_target),
            "unreviewed_source_nodes": len(unreviewed_source),
            "unreviewed_target_nodes": len(unreviewed_target),
            "unreviewed_body_source_nodes": len(unreviewed_body_source),
            "unreviewed_body_target_nodes": len(unreviewed_body_target),
            "unreviewed_special_source_nodes": len(unreviewed_source_special),
            "unreviewed_special_target_nodes": len(unreviewed_target_special),
            "coverage_exception_nodes": len(exception_map),
            "scope_source_nodes": len(scope_source_set),
            "scope_target_nodes": len(scope_target_set),
            "reviewed_source_special_nodes": len(reviewed_source_set & special_source),
            "reviewed_target_special_nodes": len(reviewed_target_set & special_target),
            "unreviewed_nodes": (
                detailed(unreviewed_source, source_nodes, "source")
                + detailed(unreviewed_target, target_nodes, "target")
            ),
            "unreviewed_source_ids": unreviewed_source,
            "unreviewed_target_ids": unreviewed_target,
        },
    }
