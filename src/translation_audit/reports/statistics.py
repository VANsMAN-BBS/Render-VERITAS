"""Book-level deterministic statistics derived only from stored JSON."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import AppConfig, Project
from ..epub.reader import load_chapters
from ..models.alignment import ChapterAlignment, ChapterRelation
from ..tasks.state_manager import load_status_file
from ..utils.paths import read_json


def _json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        value = read_json(path)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def compute_statistics(project: Project, config: AppConfig) -> dict[str, Any]:
    if not project.path.chapter_alignment_index.exists():
        raise FileNotFoundError("alignment has not been built; run 'taudit align' first")
    index = read_json(project.path.chapter_alignment_index)
    groups = [ChapterAlignment.from_dict(item) for item in index.get("groups", [])]
    source_chapters = load_chapters(project, "source")
    target_chapters = load_chapters(project, "target")
    chapter_states: list[dict[str, Any]] = []
    all_issues: list[dict[str, Any]] = []
    audit_types = config.audit_node_types
    special_types = config.special_node_types
    extracted_source_body = sum(
        1
        for chapter in source_chapters.values()
        for paragraph in chapter.paragraphs
        if paragraph.node_type in audit_types and paragraph.node_type not in special_types
    )
    extracted_target_body = sum(
        1
        for chapter in target_chapters.values()
        for paragraph in chapter.paragraphs
        if paragraph.node_type in audit_types and paragraph.node_type not in special_types
    )
    extracted_source_special = sum(
        1
        for chapter in source_chapters.values()
        for paragraph in chapter.paragraphs
        if paragraph.node_type in special_types
    )
    extracted_target_special = sum(
        1
        for chapter in target_chapters.values()
        for paragraph in chapter.paragraphs
        if paragraph.node_type in special_types
    )
    totals = {
        "chapter_groups": len(groups),
        "matched_chapter_groups": 0,
        "unmatched_source_chapters": 0,
        "unmatched_target_chapters": 0,
        "source_chapters": len(source_chapters),
        "target_chapters": len(target_chapters),
        "source_body_paragraphs": extracted_source_body,
        "target_body_paragraphs": extracted_target_body,
        "source_special_nodes": extracted_source_special,
        "target_special_nodes": extracted_target_special,
        "source_reviewed_nodes": 0,
        "target_reviewed_nodes": 0,
        "unmatched_source_nodes": 0,
        "unmatched_target_nodes": 0,
        "unreviewed_nodes": 0,
        "total_issues": 0,
        "severity_1": 0,
        "severity_2": 0,
        "severity_3": 0,
        "severity_4": 0,
        "severity_5": 0,
        "critical_issues": 0,
        "subjective_intervention_issues": 0,
        "high_severity_required_reviews": 0,
        "high_severity_completed_reviews": 0,
        "pending_high_severity_reviews": 0,
        "needs_human_review": 0,
        "chapters_with_manual_review_exceptions": 0,
        "chapters_verified": 0,
        "chapters_pending": 0,
        "chapters_failed": 0,
    }
    for group in groups:
        status_record = load_status_file(project, group.chapter_id)
        status = status_record.status if status_record else "PENDING"
        audit = _json_if_exists(project.path.task_file(group.chapter_id, "audit.json"))
        verification = _json_if_exists(
            project.path.task_file(group.chapter_id, "verification.json")
        )
        state: dict[str, Any] = {
            "chapter_id": group.chapter_id,
            "relation": group.relation,
            "status": status,
            "source_chapter_ids": group.source_chapter_ids,
            "target_chapter_ids": group.target_chapter_ids,
            "validated": verification is not None,
            "completion_status": (
                verification.get("completion_status") if verification else "NOT_VALIDATED"
            ),
            "coverage": (verification or {}).get("coverage", {}),
            "issue_count": 0,
            "critical_issues": 0,
            "review_status": "NOT_RUN",
            "review_required": 0,
            "review_completed": 0,
            "manual_review_required": False,
        }
        if group.relation in {
            ChapterRelation.UNMATCHED_SOURCE,
            ChapterRelation.UNMATCHED_TARGET,
        }:
            state["status"] = "UNMATCHED_ALIGNMENT"
        if group.source_chapter_ids and group.target_chapter_ids:
            totals["matched_chapter_groups"] += 1
        totals["unmatched_source_chapters"] += 0 if group.source_chapter_ids else 1
        totals["unmatched_target_chapters"] += 0 if group.target_chapter_ids else 1
        if status == "VERIFIED":
            totals["chapters_verified"] += 1
        elif status in {"FAILED"}:
            totals["chapters_failed"] += 1
        else:
            totals["chapters_pending"] += 1
        coverage = state.get("coverage") or {}
        totals["source_reviewed_nodes"] += int(coverage.get("reviewed_source_nodes", 0))
        totals["target_reviewed_nodes"] += int(coverage.get("reviewed_target_nodes", 0))
        totals["unmatched_source_nodes"] += int(coverage.get("unmatched_source_nodes", 0))
        totals["unmatched_target_nodes"] += int(coverage.get("unmatched_target_nodes", 0))
        totals["unreviewed_nodes"] += int(coverage.get("unreviewed_source_nodes", 0)) + int(
            coverage.get("unreviewed_target_nodes", 0)
        )
        if verification:
            summary = verification.get("issue_summary", {})
            reviews = verification.get("high_severity_review", {})
            state["issue_count"] = int(summary.get("total_issues", 0))
            state["critical_issues"] = int(summary.get("critical_issues", 0))
            state["review_status"] = reviews.get("status", "NOT_RUN")
            state["review_required"] = int(reviews.get("required", 0))
            state["review_completed"] = int(reviews.get("completed", 0))
            state["manual_review_required"] = bool(
                (verification.get("checks", {}).get("coverage") or {}).get(
                    "manual_review_required", False
                )
            )
            if state["manual_review_required"]:
                totals["chapters_with_manual_review_exceptions"] += 1
            totals["total_issues"] += state["issue_count"]
            for level in range(1, 6):
                totals[f"severity_{level}"] += int(summary.get("by_severity", {}).get(str(level), 0))
            totals["critical_issues"] += state["critical_issues"]
            totals["subjective_intervention_issues"] += int(
                summary.get("subjective_intervention_issues", 0)
            )
            totals["high_severity_required_reviews"] += state["review_required"]
            totals["high_severity_completed_reviews"] += state["review_completed"]
            totals["pending_high_severity_reviews"] += max(
                0, state["review_required"] - state["review_completed"]
            )
            totals["needs_human_review"] += int(reviews.get("needs_human", 0))
            if state["review_status"] in {"INVALID", "PENDING"}:
                totals["needs_human_review"] += max(
                    0, state["review_required"] - state["review_completed"]
                )
        if audit:
            for issue in audit.get("issues", []):
                enriched = dict(issue)
                enriched["chapter_id"] = group.chapter_id
                all_issues.append(enriched)
        chapter_states.append(state)
    totals["high_severity_review_completion_rate"] = round(
        (
            totals["high_severity_completed_reviews"]
            / totals["high_severity_required_reviews"]
        )
        if totals["high_severity_required_reviews"]
        else 1.0,
        6,
    )
    all_verified = (
        totals["chapter_groups"] > 0
        and totals["chapters_verified"] == totals["matched_chapter_groups"]
        and totals["unmatched_source_chapters"] == 0
        and totals["unmatched_target_chapters"] == 0
    )
    completion_status = "COMPLETE" if all_verified else "INCOMPLETE"
    pending_chapters = [
        state["chapter_id"]
        for state in chapter_states
        if state["status"] != "VERIFIED" or state["completion_status"] != "VERIFIED"
    ]
    return {
        "schema_version": config.versions["schema_version"],
        "book_id": project.book_id,
        "completion_status": completion_status,
        "totals": totals,
        "chapters": chapter_states,
        "pending_chapters": pending_chapters,
        "issues": all_issues,
    }
