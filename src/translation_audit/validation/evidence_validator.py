"""Two-sided evidence validation without fabricating missing target text."""

from __future__ import annotations

from typing import Any

from ..models.alignment import ParagraphAlignment
from ..models.chapter import Chapter
from ..models.issue import Issue
from ..utils.text import normalize_for_evidence


def _issue_errors(issue: Issue, message: str) -> None:
    issue.raw.setdefault("_validation", {"errors": [], "warnings": []})
    issue.raw["_validation"]["errors"].append(message)


def _issue_warnings(issue: Issue, message: str) -> None:
    issue.raw.setdefault("_validation", {"errors": [], "warnings": []})
    issue.raw["_validation"]["warnings"].append(message)


def _find_quote(text: str, quote: str) -> tuple[bool, int, int]:
    haystack = normalize_for_evidence(text)
    needle = normalize_for_evidence(quote)
    position = haystack.find(needle)
    if position < 0:
        return False, -1, -1
    return True, position, position + len(needle)


def validate_evidence(
    result: dict[str, Any],
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    alignment: ParagraphAlignment,
) -> dict[str, Any]:
    """Validate issue evidence against extracted text and alignment groups."""

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    source_paragraphs = {
        paragraph.paragraph_id: paragraph
        for chapter in source_chapters
        for paragraph in chapter.paragraphs
    }
    target_paragraphs = {
        paragraph.paragraph_id: paragraph
        for chapter in target_chapters
        for paragraph in chapter.paragraphs
    }
    group_map = {
        paragraph_id: group
        for group in alignment.groups
        for paragraph_id in [*group.source_paragraph_ids, *group.target_paragraph_ids]
    }
    issues = [Issue.from_dict(item) for item in result.get("issues", [])]
    seen_issue_ids: set[str] = set()
    checked = 0
    for issue in issues:
        issue.raw["_validation"] = {"errors": [], "warnings": []}
        checked += 1
        if issue.issue_id in seen_issue_ids:
            _issue_errors(issue, f"duplicate issue_id: {issue.issue_id}")
        seen_issue_ids.add(issue.issue_id)
        source = issue.source_evidence
        target = issue.target_evidence
        source_id = source.get("paragraph_id")
        source_status = source.get("status")
        if source_status != "PRESENT":
            _issue_errors(issue, "source_evidence must use status PRESENT")
            continue
        if source_id not in source_paragraphs:
            _issue_errors(issue, f"source evidence paragraph not found: {source_id}")
        else:
            paragraph = source_paragraphs[source_id]
            quote = str(source.get("quote", ""))
            found, start, end = _find_quote(paragraph.normalized_text, quote)
            if not found:
                _issue_errors(
                    issue,
                    f"source quote not found in {source_id}: {quote[:80]!r}",
                )
            else:
                if len(normalize_for_evidence(quote)) < 4:
                    _issue_warnings(issue, "source quote is very short")
                if "start_offset" in source or "end_offset" in source:
                    expected_start = source.get("start_offset")
                    expected_end = source.get("end_offset")
                    if expected_start != start or expected_end != end:
                        _issue_errors(
                            issue,
                            "source evidence offsets do not match normalized quote occurrence",
                        )
        target_status = target.get("status")
        target_id = target.get("paragraph_id")
        source_group = group_map.get(str(source_id)) if source_id else None
        if target_status == "PRESENT":
            if target_id not in target_paragraphs:
                _issue_errors(issue, f"target evidence paragraph not found: {target_id}")
            else:
                paragraph = target_paragraphs[target_id]
                quote = str(target.get("quote", ""))
                found, start, end = _find_quote(paragraph.normalized_text, quote)
                if not found:
                    _issue_errors(
                        issue,
                        f"target quote not found in {target_id}: {quote[:80]!r}",
                    )
                else:
                    if len(normalize_for_evidence(quote)) < 4:
                        _issue_warnings(issue, "target quote is very short")
                    if "start_offset" in target or "end_offset" in target:
                        expected_start = target.get("start_offset")
                        expected_end = target.get("end_offset")
                        if expected_start != start or expected_end != end:
                            _issue_errors(
                                issue,
                                "target evidence offsets do not match normalized quote occurrence",
                            )
                if source_group is None:
                    _issue_warnings(issue, "source evidence has no alignment group")
                elif target_id not in source_group.target_paragraph_ids:
                    _issue_errors(
                        issue,
                        "source and target evidence are not in the same alignment group",
                    )
        elif target_status == "ABSENT":
            absence = target.get("absence") or {}
            checked_ids = list(absence.get("checked_paragraph_ids", []))
            if not checked_ids:
                _issue_errors(issue, "ABSENT target evidence has no checked_paragraph_ids")
            for checked_id in checked_ids:
                if checked_id not in target_paragraphs:
                    _issue_errors(
                        issue,
                        f"ABSENT target evidence references unknown paragraph: {checked_id}",
                    )
            alignment_id = absence.get("alignment_id")
            if source_group is None:
                _issue_errors(issue, "ABSENT verdict cannot be linked to an alignment group")
            elif alignment_id and alignment_id != source_group.alignment_id:
                _issue_errors(
                    issue,
                    "ABSENT target evidence alignment_id does not contain the source evidence",
                )
            elif source_group is not None:
                allowed = set(source_group.target_paragraph_ids)
                if allowed and not set(checked_ids) & allowed:
                    _issue_errors(
                        issue,
                        "ABSENT checked_paragraph_ids do not include any candidate from the source alignment group",
                    )
            if not str(absence.get("rationale", "")).strip():
                _issue_errors(issue, "ABSENT target evidence requires a rationale")
        else:
            _issue_errors(issue, f"unsupported target evidence status: {target_status!r}")
        for error in issue.raw["_validation"]["errors"]:
            errors.append({"issue_id": issue.issue_id, "message": error})
        for warning in issue.raw["_validation"]["warnings"]:
            warnings.append({"issue_id": issue.issue_id, "message": warning})
    clean_issues = []
    for issue in issues:
        issue.raw.pop("_validation", None)
        clean_issues.append(issue.to_dict())
    return {
        "valid": not errors,
        "issue_count": len(issues),
        "errors": errors,
        "warnings": warnings,
        "issues": clean_issues,
    }
