"""Severity 4-5 independent review task generation and status tracking."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project, utc_now
from ..models.alignment import ChapterAlignment
from ..utils.ids import make_review_id
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from ..validation.schema_validator import SchemaValidator
from .task_manager import TaskManager

_SAFE_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe(value: str) -> str:
    return _SAFE_RE.sub("_", value).strip("._") or "item"


def _review_paths(project: Project, group: ChapterAlignment, review_id: str) -> tuple[Path, Path]:
    safe = _safe(review_id)
    task = project.path.verification_task_dir(group.chapter_id) / f"TASK_{safe}.json"
    result = project.path.verification_result_dir(group.chapter_id) / f"{safe}.json"
    return task, result


def _expected_reviews(audit_result: dict[str, Any], config: AppConfig) -> list[dict[str, Any]]:
    levels = config.high_severity_levels
    return [
        issue
        for issue in audit_result.get("issues", [])
        if int(issue.get("severity", 0)) in levels
    ]


def _validate_review_payload(
    payload: dict[str, Any],
    issue: dict[str, Any],
    group: ChapterAlignment,
    validator: SchemaValidator,
) -> dict[str, Any]:
    schema_result = validator.validate(payload, "verification.schema.json")
    errors = list(schema_result["errors"])
    if not schema_result["valid"]:
        return {"valid": False, "errors": errors}
    expected_review_id = make_review_id(str(issue["issue_id"]))
    if payload.get("review_id") != expected_review_id:
        errors.append({"message": f"review_id mismatch; expected {expected_review_id}"})
    if payload.get("issue_id") != issue.get("issue_id"):
        errors.append({"message": "issue_id mismatch"})
    if payload.get("chapter_id") != group.chapter_id:
        errors.append({"message": "chapter_id mismatch"})
    if int(payload.get("original_severity", 0)) != int(issue.get("severity", 0)):
        errors.append({"message": "original_severity does not match audit issue"})
    verdict = payload.get("verdict")
    original = int(payload.get("original_severity", 0))
    confirmed = int(payload.get("confirmed_severity", 0))
    if verdict == "CONFIRMED" and confirmed != original:
        errors.append({"message": "CONFIRMED requires confirmed_severity == original_severity"})
    if verdict == "CONFIRMED_DOWNGRADED" and confirmed >= original:
        errors.append({"message": "CONFIRMED_DOWNGRADED requires a lower confirmed_severity"})
    if verdict == "CONFIRMED_UPGRADED" and confirmed <= original:
        errors.append({"message": "CONFIRMED_UPGRADED requires a higher confirmed_severity"})
    return {"valid": not errors, "errors": errors, "schema": schema_result}


def _load_review_result(
    path: Path,
    issue: dict[str, Any],
    group: ChapterAlignment,
    validator: SchemaValidator,
) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = read_json(path)
    except (OSError, ValueError) as exc:
        return {"valid": False, "payload": None, "errors": [{"message": f"invalid review JSON: {exc}"}]}
    if not isinstance(payload, dict):
        return {"valid": False, "payload": None, "errors": [{"message": "review root is not an object"}]}
    result = _validate_review_payload(payload, issue, group, validator)
    result["payload"] = payload
    return result


def build_review_index(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    audit_result: dict[str, Any],
) -> dict[str, Any]:
    """Create review tasks for current 4-5 star issues and summarize status."""

    ensure_dir(project.path.verification_task_dir(group.chapter_id))
    ensure_dir(project.path.verification_result_dir(group.chapter_id))
    validator = SchemaValidator(config)
    high_issues = _expected_reviews(audit_result, config)
    required: list[dict[str, Any]] = []
    for issue in high_issues:
        issue_id = str(issue["issue_id"])
        review_id = make_review_id(issue_id)
        task_path, result_path = _review_paths(project, group, review_id)
        task_payload = {
            "schema_version": config.versions["schema_version"],
            "review_task_version": config.versions["task_package_version"],
            "task_id": f"TASK_{_safe(review_id)}",
            "review_id": review_id,
            "book_id": project.book_id,
            "chapter_id": group.chapter_id,
            "source_chapter_ids": list(group.source_chapter_ids),
            "target_chapter_ids": list(group.target_chapter_ids),
            "issue_id": issue_id,
            "original_severity": int(issue["severity"]),
            "issue": issue,
            "source_evidence": issue.get("source_evidence"),
            "target_evidence": issue.get("target_evidence"),
            "required_schema": "schemas/verification.schema.json",
            "required_schema_absolute": str(config.schema_dir / "verification.schema.json"),
            "output_path": str(result_path.relative_to(project.path.book_dir)).replace("\\", "/"),
            "output_path_absolute": str(result_path),
            "independent_review_required": True,
            "instructions": (
                "Independently re-check the issue. Do not modify the original audit. "
                "Write only the review result schema to output_path."
            ),
            "status": "PENDING",
            "created_at": utc_now(),
        }
        # Never replace an existing result. Task snapshots are rewritten only
        # when the underlying issue changes.
        existing_task: dict[str, Any] | None = None
        if task_path.exists():
            try:
                value = read_json(task_path)
                existing_task = value if isinstance(value, dict) else None
            except (OSError, ValueError):
                existing_task = None
        if existing_task is None or existing_task.get("issue") != issue:
            atomic_write_json(task_path, task_payload)
        loaded = _load_review_result(result_path, issue, group, validator)
        if loaded is None:
            status = "PENDING"
            verdict = None
            review_errors: list[Any] = []
        elif loaded.get("valid"):
            status = "COMPLETED"
            verdict = loaded["payload"].get("verdict")
            review_errors = []
        else:
            status = "INVALID_REVIEW"
            verdict = None
            review_errors = loaded.get("errors", [])
        required.append(
            {
                "issue_id": issue_id,
                "review_id": review_id,
                "severity": int(issue["severity"]),
                "task_path": str(task_path.relative_to(project.path.book_dir)).replace("\\", "/"),
                "result_path": str(result_path.relative_to(project.path.book_dir)).replace("\\", "/"),
                "output_path": str(result_path.relative_to(project.path.book_dir)).replace("\\", "/"),
                "status": status,
                "verdict": verdict,
                "confirmed_severity": (
                    loaded["payload"].get("confirmed_severity")
                    if loaded and loaded.get("valid")
                    else None
                ),
                "errors": review_errors,
            }
        )
    completed = [item for item in required if item["status"] == "COMPLETED"]
    invalid = [item for item in required if item["status"] == "INVALID_REVIEW"]
    needs_human = [
        item
        for item in completed
        if item.get("verdict") == "NEEDS_HUMAN_REVIEW"
    ]
    completion_rate = (len(completed) / len(required)) if required else 1.0
    all_resolved = all(item["status"] == "COMPLETED" for item in required) and not needs_human
    if not required:
        verification_status = "NOT_REQUIRED"
    elif any(item["status"] == "PENDING" for item in required):
        verification_status = "PENDING"
    elif invalid:
        verification_status = "INVALID"
    elif needs_human:
        verification_status = "NEEDS_HUMAN_REVIEW"
    else:
        verification_status = "COMPLETE"
    index = {
        "schema_version": config.versions["schema_version"],
        "book_id": project.book_id,
        "chapter_id": group.chapter_id,
        "generated_at": utc_now(),
        "required_count": len(required),
        "completed_count": len(completed),
        "pending_count": sum(1 for item in required if item["status"] == "PENDING"),
        "invalid_count": len(invalid),
        "needs_human_count": len(needs_human),
        "completion_rate": round(completion_rate, 6),
        "all_resolved": all_resolved,
        "verification_status": verification_status,
        "reviews": required,
    }
    atomic_write_json(project.path.verification_index(group.chapter_id), index)
    return index


def ingest_review(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    audit_result: dict[str, Any],
    review_payload: dict[str, Any],
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Validate and store an independent review without changing the audit."""

    issue_id = str(review_payload.get("issue_id", ""))
    matching = [
        issue
        for issue in _expected_reviews(audit_result, config)
        if str(issue.get("issue_id")) == issue_id
    ]
    if not matching:
        raise ValueError(f"no severity 4-5 issue found with issue_id {issue_id!r}")
    issue = matching[0]
    validator = SchemaValidator(config)
    validation = _validate_review_payload(review_payload, issue, group, validator)
    if not validation["valid"]:
        raise ValueError(
            "review result failed validation: " + "; ".join(
                str(error.get("message", error)) for error in validation["errors"]
            )
        )
    review_id = str(review_payload["review_id"])
    _, result_path = _review_paths(project, group, review_id)
    if result_path.exists() and not force:
        raise FileExistsError(
            f"review result already exists; use --force to replace: {result_path}"
        )
    atomic_write_json(result_path, review_payload)
    index = build_review_index(project, config, group, audit_result)
    return {
        "review_id": review_id,
        "result_path": str(result_path),
        "index": index,
    }


def review_summary(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    audit_result: dict[str, Any],
) -> dict[str, Any]:
    """Read current review status without generating or pretending results."""

    expected = _expected_reviews(audit_result, config)
    validator = SchemaValidator(config)
    reviews: list[dict[str, Any]] = []
    completed = 0
    pending = 0
    invalid = 0
    needs_human = 0
    for issue in expected:
        issue_id = str(issue["issue_id"])
        review_id = make_review_id(issue_id)
        _, result_path = _review_paths(project, group, review_id)
        loaded = _load_review_result(result_path, issue, group, validator)
        if loaded is None:
            pending += 1
            reviews.append(
                {
                    "issue_id": issue_id,
                    "review_id": review_id,
                    "status": "PENDING",
                    "verdict": None,
                }
            )
            continue
        if not loaded.get("valid"):
            invalid += 1
            reviews.append(
                {
                    "issue_id": issue_id,
                    "review_id": review_id,
                    "status": "INVALID_REVIEW",
                    "errors": loaded.get("errors", []),
                }
            )
            continue
        completed += 1
        verdict = loaded["payload"].get("verdict")
        if verdict == "NEEDS_HUMAN_REVIEW":
            needs_human += 1
        reviews.append(
            {
                "issue_id": issue_id,
                "review_id": review_id,
                "status": "COMPLETED",
                "verdict": verdict,
                "confirmed_severity": loaded["payload"].get("confirmed_severity"),
            }
        )
    required = len(expected)
    all_resolved = required == 0 or (completed == required and needs_human == 0)
    if required == 0:
        status = "NOT_REQUIRED"
    elif pending:
        status = "PENDING"
    elif invalid:
        status = "INVALID"
    elif needs_human:
        status = "NEEDS_HUMAN_REVIEW"
    else:
        status = "COMPLETE"
    return {
        "required": required,
        "completed": completed,
        "pending": pending,
        "invalid": invalid,
        "needs_human": needs_human,
        "completion_rate": round((completed / required) if required else 1.0, 6),
        "all_resolved": all_resolved,
        "status": status,
        "reviews": reviews,
    }
