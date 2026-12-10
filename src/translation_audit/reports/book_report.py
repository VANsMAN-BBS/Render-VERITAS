"""Consolidated book reports and deterministic pattern statistics."""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project, utc_now
from ..models.alignment import ChapterAlignment
from ..tasks.state_manager import load_status_file
from ..utils.paths import atomic_write_json, atomic_write_text, ensure_dir, read_json
from .chapter_report import build_chapter_report
from .statistics import compute_statistics

LOGGER = logging.getLogger(__name__)


def _md(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        value = read_json(path)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _chapter_groups(project: Project) -> list[ChapterAlignment]:
    data = _load_json(project.path.chapter_alignment_index)
    if data is None:
        raise FileNotFoundError("alignment has not been built; run 'taudit align' first")
    return [ChapterAlignment.from_dict(item) for item in data.get("groups", [])]


def _critical_markdown(
    project: Project,
    config: AppConfig,
    stats: dict[str, Any],
) -> str:
    groups = {group.chapter_id: group for group in _chapter_groups(project)}
    review_map: dict[str, dict[str, Any]] = {}
    for chapter in stats["chapters"]:
        verification = _load_json(
            project.path.task_file(chapter["chapter_id"], "verification.json")
        )
        if not verification:
            continue
        for review in verification.get("high_severity_review", {}).get("reviews", []):
            review_map[review["issue_id"]] = review
    critical = [
        issue for issue in stats["issues"] if int(issue.get("severity", 0)) in {4, 5}
    ]
    lines = ["# Critical issues (severity 4-5)", ""]
    lines.append(f"Book: `{project.book_id}`")
    lines.append(f"Book completion: **{stats['completion_status']}**")
    lines.append("")
    if not critical:
        lines.append("No severity 4-5 issues are present in validated chapter results.")
        lines.append("")
        return "\n".join(lines)
    for issue in sorted(critical, key=lambda item: (-int(item["severity"]), item["issue_id"])):
        review = review_map.get(issue["issue_id"], {})
        lines.append(f"## {issue['issue_id']} — {issue.get('chapter_id')}")
        lines.append("")
        lines.append(f"- Severity: **{issue.get('severity')}**")
        lines.append(f"- Category / subtype: `{issue.get('category')}` / `{issue.get('subtype')}`")
        lines.append(f"- Confidence: {issue.get('confidence')}")
        lines.append(
            f"- Intent: `{issue.get('intent_assessment', {}).get('level')}` — "
            f"{issue.get('intent_assessment', {}).get('rationale')}"
        )
        lines.append(
            f"- Independent review: {review.get('status', 'PENDING')}"
            + (f" / {review.get('verdict')}" if review.get("verdict") else "")
        )
        source = issue.get("source_evidence", {})
        target = issue.get("target_evidence", {})
        lines.append(
            f"- Source evidence: `{source.get('paragraph_id')}` — {source.get('quote')}"
        )
        if target.get("status") == "ABSENT":
            absence = target.get("absence", {})
            lines.append(
                f"- Target evidence: ABSENT; checked candidates: "
                f"{', '.join(absence.get('checked_paragraph_ids', []))}; "
                f"rationale: {absence.get('rationale')}"
            )
        else:
            lines.append(
                f"- Target evidence: `{target.get('paragraph_id')}` — {target.get('quote')}"
            )
        lines.append(f"- Description: {issue.get('description')}")
        lines.append(f"- Semantic difference: {issue.get('semantic_difference')}")
        lines.append(f"- Suggested translation: {issue.get('suggested_translation') or '—'}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _patterns_markdown(stats: dict[str, Any]) -> str:
    issues = stats["issues"]
    categories = Counter(issue.get("category", "UNKNOWN") for issue in issues)
    subtypes = Counter(issue.get("subtype", "UNKNOWN") for issue in issues)
    intents = Counter(
        issue.get("intent_assessment", {}).get("level", "UNKNOWN") for issue in issues
    )
    lines = ["# Systematic patterns", ""]
    lines.append(
        "This file is a deterministic aggregation of validated issue records. "
        "It does not infer motives, does not create new findings, and does not "
        "modify any chapter result."
    )
    lines.append("")
    lines.append("## Categories")
    lines.append("")
    lines.append("| Category | Count |")
    lines.append("|---|---:|")
    for name, count in categories.most_common():
        lines.append(f"| {_md(name)} | {count} |")
    lines.append("")
    lines.append("## Subtypes")
    lines.append("")
    lines.append("| Subtype | Count |")
    lines.append("|---|---:|")
    for name, count in subtypes.most_common():
        lines.append(f"| {_md(name)} | {count} |")
    lines.append("")
    lines.append("## Intent assessment levels")
    lines.append("")
    lines.append("| Level | Count |")
    lines.append("|---|---:|")
    for name, count in intents.most_common():
        lines.append(f"| {_md(name)} | {count} |")
    lines.append("")
    repeated = [
        (name, count)
        for name, count in subtypes.most_common()
        if count >= 3
    ]
    lines.append("## Repeated subtype counts (>= 3)")
    lines.append("")
    if repeated:
        for name, count in repeated:
            lines.append(f"- `{name}`: {count} records across validated chapters")
    else:
        lines.append("No subtype occurs three or more times in validated results.")
    lines.append("")
    return "\n".join(lines)


def build_book_report(
    project: Project,
    config: AppConfig,
    *,
    generate_chapter_reports: bool = True,
) -> dict[str, Path]:
    """Write all consolidated book reports from stored JSON."""

    ensure_dir(project.path.reports_dir)
    groups = _chapter_groups(project)
    chapters_written: list[str] = []
    if generate_chapter_reports:
        for group in groups:
            audit_path = project.path.task_file(group.chapter_id, "audit.json")
            if not audit_path.exists():
                continue
            try:
                build_chapter_report(project, config, group)
                chapters_written.append(group.chapter_id)
            except FileNotFoundError as exc:
                LOGGER.warning("chapter report skipped: %s", exc)
    stats = compute_statistics(project, config)
    generated_at = utc_now()
    report_paths = {
        "statistics": project.path.reports_dir / "statistics.json",
        "consolidated_json": project.path.reports_dir / "consolidated_report.json",
        "consolidated_md": project.path.reports_dir / "consolidated_report.md",
        "critical_md": project.path.reports_dir / "critical_issues.md",
        "patterns_md": project.path.reports_dir / "systematic_patterns.md",
    }
    consolidated = {
        "schema_version": config.versions["schema_version"],
        "report_version": config.versions["report_version"],
        "book_id": project.book_id,
        "generated_at": generated_at,
        "completion_status": stats["completion_status"],
        "totals": stats["totals"],
        "chapters": stats["chapters"],
        "pending_chapters": stats["pending_chapters"],
        "issues": stats["issues"],
        "chapter_reports": [
            str(project.path.task_file(chapter_id, "report.md").relative_to(project.path.book_dir)).replace("\\", "/")
            for chapter_id in chapters_written
        ],
        "limitations": [
            "Python performs deterministic structure, evidence, location and coverage checks only.",
            "Accepted issue semantics are not independently re-judged by Python.",
            "Systematic patterns are counts, not causal claims.",
        ],
    }
    atomic_write_json(report_paths["statistics"], stats)
    atomic_write_json(report_paths["consolidated_json"], consolidated)
    totals = stats["totals"]
    lines = ["# Book audit report", ""]
    lines.append(f"- Book ID: `{project.book_id}`")
    lines.append(f"- Completion: **{stats['completion_status']}**")
    lines.append(f"- Generated: {generated_at}")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---:|")
    for key, label in (
        ("chapter_groups", "Chapter groups"),
        ("matched_chapter_groups", "Matched chapter groups"),
        ("total_issues", "Validated issues"),
        ("critical_issues", "Severity 4-5 issues"),
        ("subjective_intervention_issues", "Subjective-intervention issues"),
        ("source_body_paragraphs", "Source body nodes"),
        ("target_body_paragraphs", "Target body nodes"),
        ("source_reviewed_nodes", "Reviewed source nodes"),
        ("target_reviewed_nodes", "Reviewed target nodes"),
        ("unmatched_source_nodes", "Unmatched source nodes"),
        ("unmatched_target_nodes", "Unmatched target nodes"),
        ("unreviewed_nodes", "Unreviewed nodes"),
        ("high_severity_required_reviews", "High-severity reviews required"),
        ("high_severity_completed_reviews", "High-severity reviews completed"),
        ("high_severity_review_completion_rate", "High-severity review completion rate"),
        ("needs_human_review", "High-severity items pending human resolution"),
        (
            "chapters_with_manual_review_exceptions",
            "Chapters with manual-review exceptions",
        ),
        ("chapters_verified", "Verified chapters"),
        ("chapters_pending", "Pending chapters"),
        ("chapters_failed", "Failed chapters"),
    ):
        lines.append(f"| {label} | {totals.get(key, 0)} |")
    lines.append("")
    lines.append("## Severity distribution")
    lines.append("")
    lines.append("| Severity | Count |")
    lines.append("|---|---:|")
    for level in range(1, 6):
        lines.append(f"| {level} | {totals.get(f'severity_{level}', 0)} |")
    lines.append("")
    lines.append("## Categories")
    lines.append("")
    categories = Counter(issue.get("category", "UNKNOWN") for issue in stats["issues"])
    if categories:
        lines.append("| Category | Count |")
        lines.append("|---|---:|")
        for name, count in categories.most_common():
            lines.append(f"| {_md(name)} | {count} |")
    else:
        lines.append("No validated issues are available.")
    lines.append("")
    lines.append("## Chapters")
    lines.append("")
    lines.append("| Chapter | Relation | Status | Completion | Issues | Critical | Reviews |")
    lines.append("|---|---|---|---|---:|---:|---|")
    for chapter in stats["chapters"]:
        lines.append(
            f"| {chapter['chapter_id']} | {chapter['relation']} | {chapter['status']} | "
            f"{chapter['completion_status']} | {chapter['issue_count']} | "
            f"{chapter['critical_issues']} | {chapter['review_status']} |"
        )
    lines.append("")
    if stats["pending_chapters"]:
        lines.append("## Pending chapters")
        lines.append("")
        lines.append(", ".join(stats["pending_chapters"]))
        lines.append("")
    lines.append("## Reports")
    lines.append("")
    lines.append("- [Critical issues](critical_issues.md)")
    lines.append("- [Systematic pattern counts](systematic_patterns.md)")
    lines.append("- [Statistics JSON](statistics.json)")
    lines.append("- [Consolidated JSON](consolidated_report.json)")
    lines.append("")
    lines.append(
        "> Completion is COMPLETE only when every matched chapter group is verified, "
        "all chapter alignment anomalies are resolved/absent, and no unmatched source "
        "or target chapter remains."
    )
    lines.append("")
    atomic_write_text(report_paths["consolidated_md"], "\n".join(lines))
    atomic_write_text(
        report_paths["critical_md"],
        _critical_markdown(project, config, stats),
    )
    atomic_write_text(report_paths["patterns_md"], _patterns_markdown(stats))
    project.manifest["last_report"] = {
        "generated_at": generated_at,
        "completion_status": stats["completion_status"],
        "chapters_reported": chapters_written,
    }
    project.save_manifest()
    _ = groups
    return report_paths
