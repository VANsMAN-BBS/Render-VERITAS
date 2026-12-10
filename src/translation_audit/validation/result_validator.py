"""Top-level deterministic validator and validation report writer."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project, utc_now
from ..models.alignment import ChapterAlignment, ParagraphAlignment
from ..models.chapter import Chapter
from ..models.task import ChapterStatus
from ..tasks.review_manager import review_summary
from ..tasks.task_manager import TaskManager
from ..utils.hashing import sha256_json, sha256_text
from ..utils.paths import atomic_write_json, read_json
from .alignment_check import validate_alignment_files
from .coverage_validator import validate_coverage
from .evidence_validator import validate_evidence
from .locator_validator import validate_locations
from .schema_validator import SchemaValidator

LOGGER = logging.getLogger(__name__)


def _semantic_checks(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    result: dict[str, Any],
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if result.get("book_id") != project.book_id:
        errors.append({"message": "book_id does not match project"})
    if result.get("chapter_id") != group.chapter_id:
        errors.append({"message": "chapter_id does not match task package"})
    if result.get("source_chapter_id") not in group.source_chapter_ids:
        errors.append({"message": "source_chapter_id is not part of the chapter group"})
    if result.get("target_chapter_id") not in group.target_chapter_ids:
        errors.append({"message": "target_chapter_id is not part of the chapter group"})
    subtype_map = config.category_subtypes
    intent_levels = set(config.category_rules.get("intent_levels", []))
    issue_ids: set[str] = set()
    for issue in result.get("issues", []):
        issue_id = issue.get("issue_id")
        if issue_id in issue_ids:
            errors.append({"issue_id": issue_id, "message": "duplicate issue_id"})
        issue_ids.add(issue_id)
        if issue.get("chapter_id") != group.chapter_id:
            errors.append({"issue_id": issue_id, "message": "issue chapter_id mismatch"})
        subtype = str(issue.get("subtype", ""))
        expected_category = subtype_map.get(subtype)
        if expected_category is None:
            errors.append({"issue_id": issue_id, "message": f"unknown subtype: {subtype}"})
        elif issue.get("category") != expected_category:
            errors.append(
                {
                    "issue_id": issue_id,
                    "message": (
                        f"category {issue.get('category')} does not match subtype "
                        f"{subtype} ({expected_category})"
                    ),
                }
            )
        intent = issue.get("intent_assessment", {})
        level = intent.get("level")
        if level not in intent_levels:
            errors.append({"issue_id": issue_id, "message": f"invalid intent level: {level}"})
        if level in {"SUSPICIOUS", "DIRECT_EVIDENCE"} and not str(
            intent.get("rationale", "")
        ).strip():
            errors.append(
                {
                    "issue_id": issue_id,
                    "message": "intent beyond POSSIBLE requires an explicit rationale",
                }
            )
        if int(issue.get("severity", 0)) >= 4 and issue.get("verification", {}).get(
            "evidence_complete"
        ) is not True:
            warnings.append(
                {
                    "issue_id": issue_id,
                    "message": "severity 4-5 issue does not self-report complete evidence",
                }
            )
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def _issue_summary(result: dict[str, Any]) -> dict[str, Any]:
    issues = list(result.get("issues", []))
    by_severity = {str(level): 0 for level in range(1, 6)}
    by_category: dict[str, int] = {}
    by_subtype: dict[str, int] = {}
    by_intent: dict[str, int] = {}
    for issue in issues:
        severity = int(issue.get("severity", 0))
        by_severity[str(severity)] = by_severity.get(str(severity), 0) + 1
        category = str(issue.get("category", "UNKNOWN"))
        by_category[category] = by_category.get(category, 0) + 1
        subtype = str(issue.get("subtype", "UNKNOWN"))
        by_subtype[subtype] = by_subtype.get(subtype, 0) + 1
        intent = str(issue.get("intent_assessment", {}).get("level", "UNKNOWN"))
        by_intent[intent] = by_intent.get(intent, 0) + 1
    return {
        "total_issues": len(issues),
        "by_severity": by_severity,
        "by_category": dict(sorted(by_category.items())),
        "by_subtype": dict(sorted(by_subtype.items())),
        "by_intent": dict(sorted(by_intent.items())),
        "critical_issues": sum(
            1 for issue in issues if int(issue.get("severity", 0)) in {4, 5}
        ),
        "subjective_intervention_issues": by_category.get("SUBJECTIVE_INTERVENTION", 0),
        "high_confidence_issues": sum(
            1 for issue in issues if float(issue.get("confidence", 0.0)) >= 0.8
        ),
    }


def validate_result(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    alignment: ParagraphAlignment,
    result: dict[str, Any],
) -> dict[str, Any]:
    """Run every deterministic check and return a verification report."""

    LOGGER.info(
        "task=TASK_%s chapter=%s validating agent result",
        group.chapter_id,
        group.chapter_id,
    )
    validator = SchemaValidator(config)
    schema = validator.validate(result, "audit_result.schema.json")
    checks: dict[str, Any] = {"schema": schema}
    if not schema["valid"]:
        report = _build_report(
            project,
            config,
            group,
            source_chapters,
            target_chapters,
            result,
            checks,
            None,
            None,
            None,
            None,
            completion_status="FAILED",
            overall_status="FAIL",
        )
        return report

    semantic = _semantic_checks(project, config, group, result)
    checks["semantic"] = semantic
    evidence = validate_evidence(result, source_chapters, target_chapters, alignment)
    checks["evidence"] = {key: value for key, value in evidence.items() if key != "issues"}
    coverage = validate_coverage(
        result, source_chapters, target_chapters, alignment, config
    )
    checks["coverage"] = coverage
    alignment_check = validate_alignment_files(
        alignment, source_chapters, target_chapters, config
    )
    checks["alignment"] = alignment_check
    locator_source = validate_locations(project, config, "source", source_chapters)
    locator_target = validate_locations(project, config, "target", target_chapters)
    checks["locator_source"] = locator_source
    checks["locator_target"] = locator_target
    reviews = review_summary(project, config, group, result)
    checks["high_severity_reviews"] = reviews

    critical_failure = (
        not semantic["valid"]
        or not evidence["valid"]
        or not alignment_check["valid"]
        or not locator_source["valid"]
        or not locator_target["valid"]
    )
    coverage_complete = coverage["valid"]
    reviews_resolved = reviews["all_resolved"]
    manual_review = coverage.get("manual_review_required", False) or reviews["status"] in {
        "PENDING",
        "INVALID",
        "NEEDS_HUMAN_REVIEW",
    }
    if critical_failure:
        completion_status = "FAILED"
        overall_status = "FAIL"
    elif not coverage_complete:
        completion_status = "INCOMPLETE"
        overall_status = "PARTIAL"
    elif manual_review:
        completion_status = "NEEDS_REVIEW"
        overall_status = "PASS"
    else:
        completion_status = "VERIFIED"
        overall_status = "PASS"
    return _build_report(
        project,
        config,
        group,
        source_chapters,
        target_chapters,
        result,
        checks,
        coverage,
        reviews,
        locator_source,
        locator_target,
        completion_status=completion_status,
        overall_status=overall_status,
    )


def _build_report(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    result: dict[str, Any],
    checks: dict[str, Any],
    coverage: dict[str, Any] | None,
    reviews: dict[str, Any] | None,
    locator_source: dict[str, Any] | None,
    locator_target: dict[str, Any] | None,
    *,
    completion_status: str,
    overall_status: str,
) -> dict[str, Any]:
    return {
        "schema_version": config.versions["schema_version"],
        "validator_version": config.versions["validator_version"],
        "book_id": project.book_id,
        "chapter_id": group.chapter_id,
        "source_chapter_ids": list(group.source_chapter_ids),
        "target_chapter_ids": list(group.target_chapter_ids),
        "validated_at": utc_now(),
        "overall_status": overall_status,
        "completion_status": completion_status,
        "checks": checks,
        "coverage": (coverage or {}).get("coverage", {}),
        "issue_summary": _issue_summary(result),
        "high_severity_review": reviews or {
            "status": "NOT_RUN",
            "required": 0,
            "completed": 0,
            "pending": 0,
            "completion_rate": 0.0,
            "all_resolved": False,
            "reviews": [],
        },
        "result_sha256": sha256_json(result),
        "agent": result.get("agent", {}),
        "notes": [
            "Deterministic validation only; semantic correctness of accepted issues "
            "remains the responsibility of the reviewing agent and human reviewers."
        ],
    }


def load_result(path: Path) -> dict[str, Any]:
    try:
        value = read_json(path)
    except json.JSONDecodeError as exc:
        raise ValueError(f"agent result is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("agent result root must be a JSON object")
    return value


def write_validation_outputs(
    project: Project,
    group: ChapterAlignment,
    result: dict[str, Any],
    report: dict[str, Any],
) -> tuple[Path, Path]:
    task_dir = project.path.task_dir(group.chapter_id)
    issues = result.get("issues", []) if report.get("overall_status") != "FAIL" else []
    audit = {
        "schema_version": report["schema_version"],
        "book_id": project.book_id,
        "chapter_id": group.chapter_id,
        "source_chapter_ids": list(group.source_chapter_ids),
        "target_chapter_ids": list(group.target_chapter_ids),
        "validated_at": report["validated_at"],
        "validation_status": report["completion_status"],
        "coverage": report.get("coverage", {}),
        "issue_summary": report.get("issue_summary", {}),
        "coverage_exceptions": result.get("coverage_exceptions", []),
        "unreviewed_nodes": report.get("coverage", {}).get("unreviewed_nodes", []),
        "high_severity_review": report.get("high_severity_review", {}),
        "issues": issues,
        "agent_result": result,
    }
    audit_path = task_dir / "audit.json"
    verification_path = task_dir / "verification.json"
    atomic_write_json(audit_path, audit)
    atomic_write_json(verification_path, report)
    return audit_path, verification_path


def validate_and_store(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    alignment: ParagraphAlignment,
    result: dict[str, Any],
    task_manager: TaskManager,
) -> dict[str, Any]:
    report = validate_result(
        project,
        config,
        group,
        source_chapters,
        target_chapters,
        alignment,
        result,
    )
    write_validation_outputs(project, group, result, report)
    mapping = {
        "VERIFIED": ChapterStatus.VERIFIED,
        "NEEDS_REVIEW": ChapterStatus.NEEDS_REVIEW,
        "INCOMPLETE": ChapterStatus.PARTIAL,
        "FAILED": ChapterStatus.FAILED,
    }
    status = mapping[report["completion_status"]]
    validation_status = {
        "VERIFIED": "PASS",
        "NEEDS_REVIEW": "PASS_WITH_PENDING_REVIEW",
        "INCOMPLETE": "INCOMPLETE",
        "FAILED": "FAILED",
    }[report["completion_status"]]
    reviews = report.get("high_severity_review", {})
    review_status = str(reviews.get("status", "NOT_RUN"))
    task_manager.mark_validation(
        group.chapter_id,
        validation_status,
        status=status,
        reason=f"validation completed: {report['completion_status']}",
    )
    task_manager.mark_verification(
        group.chapter_id,
        review_status,
        reason="high-severity review status refreshed",
    )
    return report
