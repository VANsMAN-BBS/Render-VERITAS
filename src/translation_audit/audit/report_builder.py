"""Run-level report generation using the unified ReportDataset model."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..services.report_dataset_service import ReportDataset
from ..utils.paths import atomic_write_json, ensure_dir
from ..audit.impact_assessment import summarize_impacts


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_report_dataset(
    run: dict[str, Any],
    issues: list[dict[str, Any]],
    *,
    context_resolver: Any | None = None,
) -> dict[str, Any]:
    manifest = run.get("manifest") or {}
    if context_resolver is not None:
        issues = [context_resolver.enrich(issue) for issue in issues]
    payload = {
        "schema_version": "1.0.0",
        "generated_at": _now(),
        "source_run_id": run["run_id"],
        "human_verification": "Not performed",
        "issues": issues,
        "patterns": [],
        "terminology": {},
        "completeness": {
            "status": "NOT_EVALUATED_STAGE11",
            "counts": {"issues": len(issues)},
        },
        "intervention": {
            "status": "NOT_EVALUATED_STAGE11",
            "case_count": sum(1 for issue in issues if issue.get("text_intervention_candidate")),
        },
        "impact_summary": summarize_impacts(issues),
        "alignments": [
            ref
            for task in manifest.get("tasks", [])
            for ref in task.get("alignment_refs", [])
        ],
        "metadata": {
            "dataset_name": "Stage 11 local worker run",
            "project_id": run["project_id"],
            "run_id": run["run_id"],
            "chapter_id": run["chapter_id"],
            "source_chapter_id": run["source_chapter_id"],
            "target_chapter_id": run["target_chapter_id"],
            "provider_id": run["provider_id"],
            "provider_name": run["provider_name"],
            "provider_type": run["provider_type"],
            "model": run["model"],
            "prompt_id": run["prompt_id"],
            "prompt_version": run["prompt_version"],
            "prompt_sha256": run["prompt_sha256"],
            "task_count": run["task_count"],
            "succeeded_tasks": run["succeeded_tasks"],
            "failed_tasks": run["failed_tasks"],
            "validation_failures": run["validation_failures"],
            "issue_count": len(issues),
            "input_tokens": run["input_tokens"],
            "output_tokens": run["output_tokens"],
            "cost_estimate": run.get("cost_estimate", {}),
            "human_verification_performed": False,
            "language_policy_version": "zh-CN-v1",
            "alignment_coverage": manifest.get("alignment_coverage", {}),
            "generated_by": "Stage 11 LocalWorker",
        },
    }
    # Validate through the same model used by Stage 10.
    dataset = ReportDataset.model_validate(payload)
    return dataset.model_dump()


def render_markdown(dataset: dict[str, Any]) -> str:
    lines = [
        "# Stage 11 Chapter Audit Report",
        "",
        f"- Run: `{dataset['metadata']['run_id']}`",
        f"- Chapter: `{dataset['metadata']['chapter_id']}`",
        f"- Source chapter: `{dataset['metadata']['source_chapter_id']}`",
        f"- Target chapter: `{dataset['metadata']['target_chapter_id']}`",
        f"- Provider: `{dataset['metadata']['provider_name']}` (`{dataset['metadata']['provider_type']}`)",
        f"- Model: `{dataset['metadata']['model']}`",
        f"- Prompt: `{dataset['metadata']['prompt_id']}` v`{dataset['metadata']['prompt_version']}`",
        f"- Tasks: {dataset['metadata']['succeeded_tasks']} succeeded / {dataset['metadata']['failed_tasks']} failed",
        f"- Issues: {len(dataset['issues'])}",
        f"- Severity 4-5: {(dataset.get('impact_summary') or {}).get('critical_issues', 0)}",
        f"- Risk flags: {(dataset.get('impact_summary') or {}).get('risk_flag_counts', {})}",
        f"- Usage: input={dataset['metadata']['input_tokens']}, output={dataset['metadata']['output_tokens']}",
        "",
        "## Issues",
        "",
    ]
    if not dataset["issues"]:
        lines.append("No validated issues were produced for this task scope.")
    for issue in dataset["issues"]:
        lines.extend(
            [
                f"### {issue['issue_id']} — {issue['normalized_category']} / {issue['normalized_subtype']}",
                "",
                f"- Severity: {issue['severity']}",
                f"- Confidence: {issue['confidence']}",
                (
                    f"- Model severity / calibrated severity: "
                    f"{issue.get('model_severity', issue['severity'])} / "
                    f"{issue.get('calibrated_severity', issue['severity'])}"
                ),
                (
                    f"- Risk flags: {', '.join(issue.get('risk_flags') or [])}"
                    if issue.get("risk_flags")
                    else "- Risk flags: (none)"
                ),
                f"- Review status: {issue.get('review_status', 'STANDARD')}",
                f"- Description: {issue['description']}",
                f"- Semantic difference: {issue['semantic_difference']}",
                f"- Suggested revision: {issue.get('suggested_revision') or '(none)'}",
                "",
            ]
        )
        for evidence in issue.get("source_evidence", []):
            lines.append(
                f"- Source `{evidence.get('paragraph_id')}`: {evidence.get('quote') or ''}"
            )
        for evidence in issue.get("target_evidence", []):
            lines.append(
                f"- Target `{evidence.get('paragraph_id')}`: {evidence.get('quote') or evidence.get('status')}"
            )
        context = issue.get("context_evidence") or {}
        if context:
            lines.append("")
            lines.append("#### 原文与译文上下文")
            for side_key, side_label in (("source", "原文"), ("target", "译文")):
                side = context.get(side_key) or {}
                lines.append(
                    f"- {side_label}状态: {side.get('status', 'UNAVAILABLE')} — {side.get('note', '')}"
                )
                for paragraph in side.get("paragraphs") or []:
                    lines.append(
                        f"  - [{paragraph.get('role', '')}] `{paragraph.get('paragraph_id')}`: "
                        f"{paragraph.get('text', '')}"
                    )
        lines.append("")
    lines.extend(
        [
            "## 说明",
            "",
            "本报告由 AI 生成，保留原文/译文证据、置信度和机器校验结果。",
            "对齐警告和未解决覆盖范围保留在 Run manifest 中。",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(
    run_dir: Path,
    run: dict[str, Any],
    issues: list[dict[str, Any]],
    *,
    context_resolver: Any | None = None,
) -> dict[str, str]:
    report_dir = ensure_dir(run_dir / "report")
    dataset = build_report_dataset(run, issues, context_resolver=context_resolver)
    dataset_path = report_dir / "report_dataset.json"
    atomic_write_json(dataset_path, dataset)
    markdown_path = report_dir / "stage11_chapter_report.md"
    markdown_path.write_text(render_markdown(dataset), encoding="utf-8")
    manifest_path = report_dir / "report_manifest.json"
    atomic_write_json(
        manifest_path,
        {
            "schema_version": "1.0.0",
            "run_id": run["run_id"],
            "dataset_path": "report/report_dataset.json",
            "markdown_path": "report/stage11_chapter_report.md",
            "issue_count": len(issues),
            "human_verification": "Not performed",
        },
    )
    return {
        "dataset_path": "report/report_dataset.json",
        "markdown_path": "report/stage11_chapter_report.md",
        "manifest_path": "report/report_manifest.json",
    }


__all__ = ["build_report_dataset", "render_markdown", "write_report"]
