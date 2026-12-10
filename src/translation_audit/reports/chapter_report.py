"""Generate per-chapter Markdown exclusively from stored JSON."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project
from ..models.alignment import ChapterAlignment
from ..tasks.state_manager import load_status_file
from ..tasks.task_manager import TaskManager
from ..utils.paths import atomic_write_text, read_json

LOGGER = logging.getLogger(__name__)


def _md(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _truncate(value: Any, limit: int) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _load(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        value = read_json(path)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def render_chapter_markdown(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    audit: dict[str, Any],
    verification: dict[str, Any],
    status: str,
) -> str:
    limit = int(config.get("reports.max_description_chars_in_markdown", 1200))
    lines: list[str] = []
    completion = verification.get("completion_status", "UNKNOWN")
    overall = verification.get("overall_status", "UNKNOWN")
    lines.append(f"# Chapter audit: {group.chapter_id}")
    lines.append("")
    lines.append(f"- Book: `{project.book_id}`")
    lines.append(f"- Source chapters: {', '.join(group.source_chapter_ids) or '—'}")
    lines.append(f"- Target chapters: {', '.join(group.target_chapter_ids) or '—'}")
    lines.append(f"- Task status: **{status}**")
    lines.append(f"- Validation: **{overall}** / completion **{completion}**")
    lines.append("")
    if completion != "VERIFIED":
        lines.append(
            "> This chapter is not verified. Findings may be preliminary; pending reviews "
            "and unreviewed nodes are listed below."
        )
        lines.append("")
    checks = verification.get("checks", {})
    lines.append("## Validation checks")
    lines.append("")
    lines.append("| Check | Result |")
    lines.append("|---|---|")
    for key in (
        "schema",
        "semantic",
        "evidence",
        "coverage",
        "alignment",
        "locator_source",
        "locator_target",
    ):
        check = checks.get(key)
        if not isinstance(check, dict):
            lines.append(f"| {key} | NOT RUN |")
            continue
        result = "PASS" if check.get("valid") else "FAIL"
        lines.append(f"| {key} | {result} |")
    reviews = verification.get("high_severity_review", checks.get("high_severity_reviews", {}))
    lines.append(f"| high-severity review | {_md(reviews.get('status', 'NOT_RUN'))} |")
    lines.append("")
    coverage = verification.get("coverage", {})
    lines.append("## Coverage")
    lines.append("")
    lines.append("| Metric | Source | Target |")
    lines.append("|---|---:|---:|")
    for label, source_key, target_key in (
        ("Auditable nodes", "source_total_nodes", "target_total_nodes"),
        ("Body nodes", "source_body_nodes", "target_body_nodes"),
        ("Special nodes", "source_special_nodes", "target_special_nodes"),
        ("Matched nodes", "matched_source_nodes", "matched_target_nodes"),
        ("Reviewed nodes", "reviewed_source_nodes", "reviewed_target_nodes"),
        ("Unmatched nodes", "unmatched_source_nodes", "unmatched_target_nodes"),
        ("Unreviewed nodes", "unreviewed_source_nodes", "unreviewed_target_nodes"),
    ):
        lines.append(
            f"| {label} | {coverage.get(source_key, 0)} | {coverage.get(target_key, 0)} |"
        )
    lines.append("")
    issues = list(audit.get("issues", []))
    lines.append(f"## Issues ({len(issues)})")
    lines.append("")
    if issues:
        lines.append(
            "| ID | Sev | Category / subtype | Conf. | Intent | Source evidence | Target evidence | Description |"
        )
        lines.append("|---|---:|---|---:|---|---|---|---|")
        for issue in sorted(
            issues,
            key=lambda item: (-int(item.get("severity", 0)), item.get("issue_id", "")),
        ):
            source = issue.get("source_evidence", {})
            target = issue.get("target_evidence", {})
            source_text = (
                f"{source.get('paragraph_id', '')}: "
                f"{_truncate(source.get('quote', ''), 140)}"
                if source.get("status") == "PRESENT"
                else "ABSENT"
            )
            if target.get("status") == "ABSENT":
                target_text = "ABSENT (checked candidates recorded)"
            else:
                target_text = (
                    f"{target.get('paragraph_id', '')}: "
                    f"{_truncate(target.get('quote', ''), 140)}"
                )
            lines.append(
                "| {id} | {sev} | {cat} / {sub} | {conf:.2f} | {intent} | {src} | {tgt} | {desc} |".format(
                    id=_md(issue.get("issue_id")),
                    sev=issue.get("severity"),
                    cat=_md(issue.get("category")),
                    sub=_md(issue.get("subtype")),
                    conf=float(issue.get("confidence", 0.0)),
                    intent=_md(issue.get("intent_assessment", {}).get("level", "")),
                    src=_md(source_text),
                    tgt=_md(target_text),
                    desc=_md(_truncate(issue.get("description", ""), limit)),
                )
            )
        lines.append("")
        details = [issue for issue in issues if int(issue.get("severity", 0)) >= 4]
        if details:
            lines.append("## Severity 4-5 issue details")
            lines.append("")
            for issue in details:
                lines.append(f"### {issue.get('issue_id')} — {issue.get('subtype')}")
                lines.append("")
                lines.append(f"- Category: `{issue.get('category')}`")
                lines.append(f"- Severity / confidence: {issue.get('severity')} / {issue.get('confidence')}")
                lines.append(f"- Intent: `{issue.get('intent_assessment', {}).get('level')}`")
                lines.append(f"- Description: {issue.get('description')}")
                lines.append(f"- Semantic difference: {issue.get('semantic_difference')}")
                suggested = issue.get("suggested_translation")
                lines.append(
                    f"- Suggested translation: {suggested if suggested else '—'}"
                )
                lines.append("")
    else:
        lines.append("No validated issue records are present.")
        lines.append("")
    required_reviews = reviews.get("reviews", [])
    lines.append("## High-severity reviews")
    lines.append("")
    lines.append(
        f"- Status: **{_md(reviews.get('status', 'NOT_RUN'))}**  "
        f"Required: {reviews.get('required', 0)}  "
        f"Completed: {reviews.get('completed', 0)}  "
        f"Pending: {reviews.get('pending', 0)}  "
        f"Needs human: {reviews.get('needs_human', 0)}"
    )
    if required_reviews:
        lines.append("")
        lines.append("| Issue | Status | Verdict | Confirmed severity |")
        lines.append("|---|---|---|---:|")
        for review in required_reviews:
            lines.append(
                f"| {_md(review.get('issue_id'))} | {_md(review.get('status'))} | "
                f"{_md(review.get('verdict') or '')} | {review.get('confirmed_severity') or ''} |"
            )
    lines.append("")
    exceptions = audit.get("coverage_exceptions", [])
    if exceptions:
        lines.append("## Coverage exceptions")
        lines.append("")
        lines.append("| Paragraph | Side | Type | Reason |")
        lines.append("|---|---|---|---|")
        for exception in exceptions:
            lines.append(
                f"| {_md(exception.get('paragraph_id'))} | {_md(exception.get('side'))} | "
                f"{_md(exception.get('exception_type'))} | {_md(exception.get('reason'))} |"
            )
        lines.append("")
    unreviewed = coverage.get("unreviewed_nodes", [])
    if unreviewed:
        lines.append("## Unreviewed nodes")
        lines.append("")
        lines.append("| Paragraph | Side | Node type |")
        lines.append("|---|---|---|")
        for node in unreviewed:
            lines.append(
                f"| {_md(node.get('paragraph_id'))} | {_md(node.get('side'))} | "
                f"{_md(node.get('node_type'))} |"
            )
        lines.append("")
    agent_result = audit.get("agent_result", {})
    summary = agent_result.get("chapter_summary", {})
    if summary and config.get("reports.include_agent_notes", True):
        lines.append("## Agent chapter summary")
        lines.append("")
        lines.append(str(summary.get("overall_assessment", "")))
        lines.append("")
        for note in summary.get("notes", []):
            lines.append(f"- {note}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_chapter_report(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
) -> Path:
    audit = _load(project.path.task_file(group.chapter_id, "audit.json"))
    verification = _load(project.path.task_file(group.chapter_id, "verification.json"))
    if audit is None or verification is None:
        raise FileNotFoundError(
            f"validated audit data missing for {group.chapter_id}; run 'taudit validate'"
        )
    status_record = load_status_file(project, group.chapter_id)
    status = status_record.status if status_record else "UNKNOWN"
    markdown = render_chapter_markdown(
        project, config, group, audit, verification, status
    )
    path = project.path.task_file(group.chapter_id, "report.md")
    atomic_write_text(path, markdown)
    if status_record is not None:
        with TaskManager(project, config) as manager:
            manager.mark_report(
                group.chapter_id,
                "GENERATED",
                reason="chapter Markdown report generated from JSON",
            )
    return path
