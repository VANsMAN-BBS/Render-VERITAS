"""Strict model-response parsing, schema and evidence validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from ..config import AppConfig
from .impact_assessment import assess_issue_impact
from .language_check import LANGUAGE_POLICY_VERSION, check_audit_payload
from .truncation_recovery import extract_complete_issues
from .models import ModelAuditResponse, ValidationErrorItem, ValidationResult


class ResponseValidator:
    def __init__(
        self,
        app_config: AppConfig,
        schema_path: str | Path | None = None,
        *,
        max_response_chars: int = 2_000_000,
    ) -> None:
        self.app_config = app_config
        self.max_response_chars = max_response_chars
        self.schema_path = Path(schema_path) if schema_path else (
            app_config.schema_dir / "stage11_audit_response.schema.json"
        )
        if not self.schema_path.is_file():
            raise FileNotFoundError(f"Stage 11 response schema not found: {self.schema_path.name}")
        self.schema = json.loads(self.schema_path.read_text(encoding="utf-8"))
        self.validator = Draft202012Validator(self.schema)
        self.categories = set(app_config.category_rules.get("categories", {}))
        self.subtype_to_category: dict[str, str] = {}
        for category, rules in app_config.category_rules.get("categories", {}).items():
            for subtype in rules.get("subtypes", []):
                self.subtype_to_category[str(subtype)] = str(category)

    @staticmethod
    def _error(code: str, message: str, path: str = "") -> ValidationErrorItem:
        return ValidationErrorItem(code=code, path=path, message=message)

    @staticmethod
    def _extract_json(text: str) -> tuple[dict[str, Any] | None, str | None]:
        value = text.strip()
        if not value:
            return None, "empty response"
        if value.startswith("```"):
            lines = value.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            value = "\n".join(lines).strip()
        start = value.find("{")
        end = value.rfind("}")
        if start < 0 or end < start:
            return None, "response does not contain a JSON object"
        candidate = value[start : end + 1]
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError as exc:
            return None, f"invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}"
        if not isinstance(payload, dict):
            return None, "response JSON root is not an object"
        return payload, None

    @staticmethod
    def _paragraph_maps(task: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        source = {
            str(item["paragraph_id"]): item for item in task.get("source_paragraphs", [])
        }
        target = {
            str(item["paragraph_id"]): item for item in task.get("target_paragraphs", [])
        }
        return source, target

    @staticmethod
    def _check_quote(
        evidence: dict[str, Any],
        paragraphs: dict[str, dict[str, Any]],
        allowed: set[str],
        side: str,
    ) -> tuple[str | None, str | None]:
        paragraph_id = evidence.get("paragraph_id")
        if not isinstance(paragraph_id, str) or paragraph_id not in allowed:
            return None, f"{side} evidence paragraph is outside review scope"
        paragraph = paragraphs.get(paragraph_id)
        if paragraph is None:
            return None, f"{side} evidence paragraph does not exist in the task"
        quote = evidence.get("quote")
        if not isinstance(quote, str) or not quote:
            return None, f"{side} evidence quote is empty"
        text = str(paragraph.get("text", ""))
        if quote not in text:
            return None, f"{side} evidence quote is not an exact substring"
        return paragraph_id, None

    def validate(self, response_text: str, task: dict[str, Any]) -> ValidationResult:
        errors: list[ValidationErrorItem] = []
        if len(response_text) > self.max_response_chars:
            return ValidationResult(
                valid=False,
                errors=[self._error("RESPONSE_TOO_LARGE", "model response exceeds size limit")],
            )
        payload, parse_error = self._extract_json(response_text)
        if parse_error or payload is None:
            return ValidationResult(
                valid=False,
                errors=[self._error("INVALID_JSON", parse_error or "invalid JSON")],
            )
        schema_errors = sorted(self.validator.iter_errors(payload), key=lambda item: list(item.path))
        if schema_errors:
            for item in schema_errors[:50]:
                errors.append(
                    self._error(
                        "SCHEMA_ERROR",
                        item.message,
                        "/".join(str(part) for part in item.path),
                    )
                )
            return ValidationResult(valid=False, errors=errors)
        try:
            model_response = ModelAuditResponse.model_validate(payload)
        except Exception as exc:
            return ValidationResult(
                valid=False,
                errors=[self._error("MODEL_SHAPE_ERROR", str(exc)[:500])],
            )

        language_issues = check_audit_payload(payload)
        if language_issues:
            return ValidationResult(
                valid=False,
                errors=[
                    self._error(
                        "OUTPUT_LANGUAGE_MISMATCH",
                        f"{item.field}: {item.message}",
                        item.path,
                    )
                    for item in language_issues[:50]
                ],
            )

        source_paragraphs, target_paragraphs = self._paragraph_maps(task)
        allowed_source = set(task.get("review_scope", {}).get("source_paragraph_ids", []))
        allowed_target = set(task.get("review_scope", {}).get("target_paragraph_ids", []))
        alignment_refs = list(task.get("alignment_groups", []))
        seen_ids: set[str] = set()
        seen_signatures: set[str] = set()
        normalized_issues: list[dict[str, Any]] = []

        for index, issue in enumerate(model_response.issues):
            path = f"issues/{index}"
            if issue.issue_id in seen_ids:
                errors.append(self._error("DUPLICATE_ISSUE_ID", "duplicate issue_id", path))
                continue
            seen_ids.add(issue.issue_id)
            if issue.category not in self.categories:
                errors.append(self._error("INVALID_CATEGORY", issue.category, f"{path}/category"))
                continue
            expected_category = self.subtype_to_category.get(issue.subtype)
            if expected_category is None:
                errors.append(self._error("INVALID_SUBTYPE", issue.subtype, f"{path}/subtype"))
                continue
            if expected_category != issue.category:
                errors.append(
                    self._error(
                        "CATEGORY_SUBTYPE_MISMATCH",
                        f"{issue.subtype} belongs to {expected_category}",
                        f"{path}/category",
                    )
                )
                continue

            source_pid, source_error = self._check_quote(
                issue.source_evidence, source_paragraphs, allowed_source, "source"
            )
            if source_error:
                errors.append(self._error("SOURCE_EVIDENCE_ERROR", source_error, f"{path}/source_evidence"))
                continue
            target_evidence = issue.target_evidence
            target_pid: str | None = None
            checked_targets: list[dict[str, Any]] = []
            if target_evidence.get("status") == "PRESENT":
                target_pid, target_error = self._check_quote(
                    target_evidence, target_paragraphs, allowed_target, "target"
                )
                if target_error:
                    errors.append(
                        self._error("TARGET_EVIDENCE_ERROR", target_error, f"{path}/target_evidence")
                    )
                    continue
            elif target_evidence.get("status") == "ABSENT":
                absence = target_evidence.get("absence") or {}
                checked = absence.get("checked_paragraph_ids") or []
                if not checked:
                    errors.append(
                        self._error(
                            "ABSENT_SCOPE_ERROR",
                            "ABSENT evidence requires checked target paragraphs",
                            f"{path}/target_evidence",
                        )
                    )
                    continue
                unknown = [pid for pid in checked if pid not in allowed_target]
                if unknown:
                    errors.append(
                        self._error(
                            "ABSENT_SCOPE_ERROR",
                            "ABSENT checked paragraph is outside review scope",
                            f"{path}/target_evidence",
                        )
                    )
                    continue
                checked_targets = [
                    {
                        "paragraph_id": pid,
                        "text": target_paragraphs[pid].get("text", ""),
                    }
                    for pid in checked
                ]
            else:
                errors.append(
                    self._error(
                        "TARGET_EVIDENCE_ERROR",
                        "target evidence must be PRESENT or ABSENT",
                        f"{path}/target_evidence",
                    )
                )
                continue

            signature = json.dumps(
                {
                    "category": issue.category,
                    "subtype": issue.subtype,
                    "source": issue.source_evidence,
                    "target": issue.target_evidence,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            if signature in seen_signatures:
                errors.append(self._error("DUPLICATE_ISSUE", "duplicate issue evidence", path))
                continue
            seen_signatures.add(signature)

            source_card = source_paragraphs[source_pid or ""]
            target_card = target_paragraphs.get(target_pid or "", {})
            location = dict(source_card.get("locator") or {})
            location.setdefault("paragraph_id", source_pid)
            tags = list(dict.fromkeys(issue.tags))
            if (
                issue.severity >= 4
                or issue.category == "SUBJECTIVE_INTERVENTION"
                or issue.subtype
                in {
                    "MISSED_TRANSLATION",
                    "PARTIAL_OMISSION",
                    "UNJUSTIFIED_ADDITION",
                    "CONTENT_REORDERING",
                }
                or issue.confidence < 0.6
            ) and "HUMAN_REVIEW_REQUIRED" not in tags:
                tags.append("HUMAN_REVIEW_REQUIRED")

            target_evidence_list = []
            if target_pid:
                target_evidence_list.append(
                    {
                        "evidence_id": f"{issue.issue_id}_T",
                        "issue_id": issue.issue_id,
                        "side": "target",
                        "status": "PRESENT",
                        "paragraph_id": target_pid,
                        "text": target_card.get("text", ""),
                        "quote": target_evidence.get("quote"),
                        "locator": target_card.get("locator") or {},
                    }
                )
            else:
                target_evidence_list.append(
                    {
                        "evidence_id": f"{issue.issue_id}_T",
                        "issue_id": issue.issue_id,
                        "side": "target",
                        "status": "ABSENT",
                        "paragraph_id": None,
                        "text": None,
                        "quote": None,
                        "absence": target_evidence.get("absence") or {},
                        "checked_target_paragraphs": checked_targets,
                    }
                )
            issue_payload = (
                {
                    "issue_id": issue.issue_id,
                    "task_id": task.get("task_id"),
                    "run_id": task.get("run_id"),
                    "chapter_id": task.get("chapter_id"),
                    "source_chapter_id": task.get("source_chapter_id"),
                    "target_chapter_id": task.get("target_chapter_id"),
                    "original_category": issue.category,
                    "original_subtype": issue.subtype,
                    "normalized_category": issue.category,
                    "normalized_subtype": issue.subtype,
                    "mapping_basis": "MODEL_OUTPUT",
                    "mapping_confidence": issue.confidence,
                    "severity": issue.severity,
                    "confidence": issue.confidence,
                    "description": issue.description,
                    "semantic_difference": issue.semantic_difference,
                    "explanation": issue.description,
                    "reference_revision": None,
                    "suggested_revision": issue.suggested_revision,
                    "source_evidence": [
                        {
                            "evidence_id": f"{issue.issue_id}_S",
                            "issue_id": issue.issue_id,
                            "side": "source",
                            "status": "PRESENT",
                            "paragraph_id": source_pid,
                            "text": source_card.get("text", ""),
                            "quote": issue.source_evidence.get("quote"),
                            "locator": source_card.get("locator") or {},
                        }
                    ],
                    "target_evidence": target_evidence_list,
                    "context_evidence": {},
                    "alignment_refs": alignment_refs,
                    "intent_assessment": issue.intent_assessment,
                    "tags": tags,
                    "ai_verification_status": "MODEL_SELF_CHECK",
                    "ai_verification": issue.verification,
                    "language_status": "ZH_CN",
                    "language_policy_version": LANGUAGE_POLICY_VERSION,
                    "human_verification_status": "NOT_REVIEWED",
                    "human_verdict": None,
                    "human_severity": None,
                    "human_correction_verdict": None,
                    "human_verification_note": "Human verification: Not performed",
                    "completeness_flags": [],
                    "text_intervention_candidate": False,
                    "text_intervention_evidence_level": None,
                    "text_intervention_caveat": None,
                    "related_issue_ids": [],
                    "pattern_ids": [],
                    "terminology_refs": [],
                    "location": location,
                    "checked_target_paragraphs": checked_targets,
                    "verification": issue.verification,
                    "suggested_translation": issue.suggested_revision,
                }
            )
            assessment = assess_issue_impact(issue_payload)
            issue_payload["severity"] = assessment.calibrated_severity
            issue_payload["model_severity"] = assessment.model_severity
            issue_payload["calibrated_severity"] = assessment.calibrated_severity
            issue_payload["severity_basis"] = assessment.severity_basis
            issue_payload["impact_dimensions"] = assessment.impact_dimensions
            issue_payload["risk_flags"] = assessment.risk_flags
            issue_payload["review_status"] = assessment.review_status
            issue_payload["severity_calibration_version"] = (
                assessment.calibration_version
            )
            issue_payload["actor_analysis"] = assessment.actor_analysis
            issue_payload["political_integrity"] = assessment.political_integrity
            issue_payload["enrichment_status"] = (
                "ENRICHED"
                if issue_payload.get("description")
                and issue_payload.get("semantic_difference")
                else "DETECTED"
            )
            merged_tags = list(issue_payload.get("tags") or [])
            for flag in assessment.risk_flags:
                if flag not in merged_tags:
                    merged_tags.append(flag)
            if (
                assessment.calibrated_severity >= 4
                and "HUMAN_REVIEW_REQUIRED" not in merged_tags
            ):
                merged_tags.append("HUMAN_REVIEW_REQUIRED")
            issue_payload["tags"] = merged_tags
            normalized_issues.append(issue_payload)

        if errors:
            return ValidationResult(valid=False, errors=errors)
        return ValidationResult(
            valid=True,
            errors=[],
            issues=normalized_issues,
            chapter_summary=model_response.chapter_summary,
            notes=model_response.notes,
        )

    def validate_truncated(
        self, response_text: str, task: dict[str, Any]
    ) -> ValidationResult:
        """Validate complete Issue objects found in a truncated response.

        Only balanced objects that decode independently are considered.  The
        incomplete trailing object, if any, is ignored and never repaired.
        """

        extracted = extract_complete_issues(response_text)
        raw_issues = extracted.get("issues") or []
        if not raw_issues:
            return ValidationResult(
                valid=False,
                partial=True,
                errors=[
                    self._error(
                        "INVALID_JSON",
                        "truncated response contains no complete issue object",
                    )
                ],
                warnings=[
                    {
                        "code": "OUTPUT_TRUNCATED_NO_COMPLETE_OBJECT",
                        "complete_object_count": 0,
                        "trailing_partial_object": bool(
                            extracted.get("trailing_partial_object")
                        ),
                        "remaining_work": "RERUN_MINIMAL_SAFE_WINDOW",
                    }
                ],
            )

        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = [
            {
                "code": "OUTPUT_TRUNCATED_COMPLETE_OBJECTS",
                "complete_object_count": len(raw_issues),
                "trailing_partial_object": bool(
                    extracted.get("trailing_partial_object")
                ),
                "remaining_work": "INCOMPLETE_REQUIRES_RECOVERY",
            }
        ]
        seen_ids: set[str] = set()
        seen_signatures: set[str] = set()
        empty_summary = {
            "overall_assessment": "截断响应仅校验完整的问题对象。",
            "notes": [],
        }
        for index, raw_issue in enumerate(raw_issues):
            if not isinstance(raw_issue, dict):
                continue
            normalized_issue = dict(raw_issue)
            subtype = normalized_issue.get("subtype")
            expected_category = self.subtype_to_category.get(str(subtype))
            if expected_category is None:
                rejected.append(
                    {
                        "index": index,
                        "issue_id": raw_issue.get("issue_id"),
                        "errors": [
                            self._error(
                                "INVALID_SUBTYPE",
                                f"unknown subtype: {subtype}",
                                f"issues/{index}/subtype",
                            ).model_dump()
                        ],
                    }
                )
                continue
            if normalized_issue.get("category") != expected_category:
                warnings.append(
                    {
                        "code": "CATEGORY_NORMALIZED",
                        "path": f"issues/{index}/category",
                        "message": (
                            f"category normalized from "
                            f"{normalized_issue.get('category')!r} to {expected_category!r}"
                        ),
                    }
                )
                normalized_issue["category"] = expected_category
            payload = {
                "issues": [normalized_issue],
                "chapter_summary": empty_summary,
                "notes": [],
            }
            single = self.validate(json.dumps(payload, ensure_ascii=False), task)
            if not single.valid or not single.issues:
                rejected.append(
                    {
                        "index": index,
                        "issue_id": raw_issue.get("issue_id"),
                        "errors": [item.model_dump() for item in single.errors],
                    }
                )
                continue
            item = single.issues[0]
            issue_id = str(item.get("issue_id"))
            signature = json.dumps(
                {
                    "category": item.get("normalized_category"),
                    "subtype": item.get("normalized_subtype"),
                    "source": item.get("source_evidence"),
                    "target": item.get("target_evidence"),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            if issue_id in seen_ids or signature in seen_signatures:
                rejected.append(
                    {
                        "index": index,
                        "issue_id": issue_id,
                        "errors": [
                            self._error(
                                "DUPLICATE_ISSUE", "duplicate salvaged issue", f"issues/{index}"
                            ).model_dump()
                        ],
                    }
                )
                continue
            seen_ids.add(issue_id)
            seen_signatures.add(signature)
            accepted.append(item)

        valid = bool(accepted)
        errors: list[ValidationErrorItem] = []
        if not valid:
            for item in rejected:
                for error in item.get("errors", []):
                    errors.append(
                        self._error(
                            str(error.get("code") or "ISSUE_REJECTED"),
                            str(error.get("message") or "issue rejected"),
                            f"issues/{item.get('index')}",
                        )
                    )
        return ValidationResult(
            valid=valid,
            partial=True,
            errors=errors,
            warnings=warnings,
            rejected_issues=rejected,
            issues=accepted,
            chapter_summary={},
            notes=[],
        )

    def validate_partial(
        self, response_text: str, task: dict[str, Any]
    ) -> ValidationResult:
        """Validate issues independently and preserve every valid item.

        A taxonomy label mismatch is normalized from the authoritative
        subtype→category map. An issue that still fails is recorded in
        ``rejected_issues`` without discarding other valid issues.
        """

        payload, parse_error = self._extract_json(response_text)
        if parse_error or payload is None:
            return ValidationResult(
                valid=False,
                errors=[self._error("INVALID_JSON", parse_error or "invalid JSON")],
            )
        raw_issues = payload.get("issues")
        if not isinstance(raw_issues, list):
            return ValidationResult(
                valid=False,
                errors=[self._error("SCHEMA_ERROR", "issues must be a list", "issues")],
            )
        chapter_summary = payload.get("chapter_summary")
        chapter_summary = chapter_summary if isinstance(chapter_summary, dict) else {}
        raw_notes = payload.get("notes")
        notes = [str(item) for item in raw_notes] if isinstance(raw_notes, list) else []

        # The response envelope (chapter_summary, notes) must still satisfy the
        # schema. Structural problems remain whole-response failures and are
        # repairable, while per-issue problems are handled independently below.
        envelope = {
            "issues": [],
            "chapter_summary": payload.get("chapter_summary"),
            "notes": payload.get("notes"),
        }
        envelope_errors = sorted(
            self.validator.iter_errors(envelope), key=lambda item: list(item.path)
        )
        if envelope_errors:
            return ValidationResult(
                valid=False,
                errors=[
                    self._error(
                        "SCHEMA_ERROR",
                        item.message,
                        "/".join(str(part) for part in item.path),
                    )
                    for item in envelope_errors[:50]
                ],
            )

        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_signatures: set[str] = set()

        for index, raw_issue in enumerate(raw_issues):
            if not isinstance(raw_issue, dict):
                rejected.append(
                    {
                        "index": index,
                        "issue_id": None,
                        "errors": [
                            self._error(
                                "SCHEMA_ERROR",
                                "issue is not an object",
                                f"issues/{index}",
                            ).model_dump()
                        ],
                    }
                )
                continue
            subtype = raw_issue.get("subtype")
            expected_category = self.subtype_to_category.get(str(subtype))
            original_category = raw_issue.get("category")
            normalized_issue = dict(raw_issue)
            category_normalized = False
            if expected_category is None:
                rejected.append(
                    {
                        "index": index,
                        "issue_id": raw_issue.get("issue_id"),
                        "errors": [
                            self._error(
                                "INVALID_SUBTYPE",
                                f"unknown subtype: {subtype}",
                                f"issues/{index}/subtype",
                            ).model_dump()
                        ],
                    }
                )
                continue
            if original_category != expected_category:
                normalized_issue["category"] = expected_category
                category_normalized = True
                warnings.append(
                    {
                        "code": "CATEGORY_NORMALIZED",
                        "path": f"issues/{index}/category",
                        "message": (
                            f"category normalized from {original_category!r} to "
                            f"{expected_category!r} using the authoritative subtype map"
                        ),
                        "original_category": original_category,
                        "normalized_category": expected_category,
                    }
                )

            single_payload = {
                "issues": [normalized_issue],
                "chapter_summary": chapter_summary,
                "notes": notes,
            }
            single = self.validate(
                json.dumps(single_payload, ensure_ascii=False), task
            )
            if not single.valid or not single.issues:
                rejected.append(
                    {
                        "index": index,
                        "issue_id": raw_issue.get("issue_id"),
                        "original_category": original_category,
                        "subtype": subtype,
                        "category_normalized": category_normalized,
                        "errors": [
                            item.model_dump() for item in single.errors
                        ],
                    }
                )
                continue

            issue = single.issues[0]
            issue_id = str(issue.get("issue_id"))
            signature = json.dumps(
                {
                    "category": issue.get("normalized_category"),
                    "subtype": issue.get("normalized_subtype"),
                    "source": issue.get("source_evidence"),
                    "target": issue.get("target_evidence"),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            if issue_id in seen_ids:
                rejected.append(
                    {
                        "index": index,
                        "issue_id": issue_id,
                        "errors": [
                            self._error(
                                "DUPLICATE_ISSUE_ID",
                                "duplicate issue_id",
                                f"issues/{index}",
                            ).model_dump()
                        ],
                    }
                )
                continue
            if signature in seen_signatures:
                rejected.append(
                    {
                        "index": index,
                        "issue_id": issue_id,
                        "errors": [
                            self._error(
                                "DUPLICATE_ISSUE",
                                "duplicate issue evidence",
                                f"issues/{index}",
                            ).model_dump()
                        ],
                    }
                )
                continue
            seen_ids.add(issue_id)
            seen_signatures.add(signature)
            issue["original_category"] = original_category
            issue["normalized_category"] = expected_category
            issue["category_normalized"] = category_normalized
            if category_normalized:
                issue["category_normalization_warning"] = (
                    f"{original_category} -> {expected_category} by subtype mapping"
                )
            accepted.append(issue)

        valid = bool(accepted) or (not raw_issues and not rejected)
        partial = bool(accepted and rejected)
        errors = []
        if not valid:
            for item in rejected:
                for error in item.get("errors", []):
                    errors.append(
                        self._error(
                            str(error.get("code") or "ISSUE_REJECTED"),
                            str(error.get("message") or "issue rejected"),
                            f"issues/{item.get('index')}",
                        )
                    )
        return ValidationResult(
            valid=valid,
            partial=partial,
            errors=errors,
            warnings=warnings,
            rejected_issues=rejected,
            issues=accepted,
            chapter_summary=chapter_summary,
            notes=notes,
        )


__all__ = ["ResponseValidator"]
