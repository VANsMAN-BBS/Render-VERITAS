"""Deterministic language checks for user-facing AI analysis fields.

The check is deliberately conservative: it flags obvious English sentences and
English-dominant mixed text, while allowing exact source/target quotes, proper
nouns, IDs, hashes, URLs and technical identifiers.  It is not a translator and
must never rewrite evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

LANGUAGE_POLICY_VERSION = "zh-CN-v1"

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]{1,}")
_QUOTED_RE = re.compile(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|\'[^\'\n]*\'')
_CODE_RE = re.compile(
    r"\b(?:S|T)_CH\d+_P\d+\b|\bISS_[A-Za-z0-9_]+\b|\bTASK_[A-Za-z0-9_]+\b"
    r"|\b(?:sha256|sha1|md5)[:=]?[A-Za-z0-9]+\b|https?://\S+"
)
_ENUM_RE = re.compile(r"\b[A-Z][A-Z0-9_]{3,}\b")
_FUNCTION_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "this", "that", "these", "those", "and", "or", "but", "if", "then",
    "with", "without", "for", "from", "to", "in", "on", "at", "by", "of",
    "as", "it", "its", "they", "their", "we", "our", "you", "your", "not",
    "no", "can", "could", "should", "would", "will", "may", "might", "has",
    "have", "had", "does", "do", "did", "which", "who", "when", "where",
}


@dataclass(frozen=True)
class LanguageIssue:
    path: str
    field: str
    message: str
    excerpt: str

    def to_error(self) -> dict[str, str]:
        return {
            "code": "OUTPUT_LANGUAGE_MISMATCH",
            "path": self.path,
            "message": self.message,
            "field": self.field,
            "excerpt": self.excerpt,
        }


def _strip_allowed(text: str) -> str:
    value = _QUOTED_RE.sub(" ", text)
    value = _CODE_RE.sub(" ", value)
    value = _ENUM_RE.sub(" ", value)
    return value


def _is_english_segment(segment: str) -> bool:
    cjk = len(_CJK_RE.findall(segment))
    words = _LATIN_WORD_RE.findall(segment)
    if not words:
        return False
    lower_words = [word for word in words if word.lower() in _FUNCTION_WORDS]
    if cjk == 0 and (len(words) >= 4 or len(lower_words) >= 2):
        return True
    if cjk < 4 and len(words) >= 8:
        return True
    return False


def check_text(text: str | None, *, path: str, field: str) -> list[LanguageIssue]:
    if not isinstance(text, str) or not text.strip():
        return []
    cleaned = _strip_allowed(text)
    issues: list[LanguageIssue] = []
    for segment in re.split(r"(?<=[.!?。！？])\s+|\n+", cleaned):
        segment = segment.strip()
        if not segment or not _is_english_segment(segment):
            continue
        issues.append(
            LanguageIssue(
                path=path,
                field=field,
                message=(
                    "面向用户的解释性文字必须使用简体中文；请改写为中文分析，"
                    "并保留原文/译文引用不变。"
                ),
                excerpt=text.strip()[:180],
            )
        )
    return issues


def _check_strings(value: Any, *, path: str, field: str) -> list[LanguageIssue]:
    if isinstance(value, str):
        return check_text(value, path=path, field=field)
    if isinstance(value, list):
        issues: list[LanguageIssue] = []
        for index, item in enumerate(value):
            issues.extend(_check_strings(item, path=f"{path}/{index}", field=field))
        return issues
    if isinstance(value, dict):
        issues = []
        for key, item in value.items():
            issues.extend(
                _check_strings(item, path=f"{path}/{key}", field=f"{field}.{key}")
            )
        return issues
    return []


def check_audit_payload(payload: dict[str, Any]) -> list[LanguageIssue]:
    """Return language violations in user-facing analysis fields."""

    issues: list[LanguageIssue] = []
    if not isinstance(payload, dict):
        return issues
    for index, issue in enumerate(payload.get("issues") or []):
        if not isinstance(issue, dict):
            continue
        base = f"issues/{index}"
        issues.extend(
            check_text(issue.get("description"), path=f"{base}/description", field="description")
        )
        issues.extend(
            check_text(
                issue.get("semantic_difference"),
                path=f"{base}/semantic_difference",
                field="semantic_difference",
            )
        )
        issues.extend(
            check_text(
                issue.get("suggested_revision"),
                path=f"{base}/suggested_revision",
                field="suggested_revision",
            )
        )
        intent = issue.get("intent_assessment")
        if isinstance(intent, dict):
            issues.extend(
                check_text(
                    intent.get("rationale"),
                    path=f"{base}/intent_assessment/rationale",
                    field="intent_assessment.rationale",
                )
            )
        verification = issue.get("verification")
        if isinstance(verification, dict):
            issues.extend(
                check_text(
                    verification.get("self_check"),
                    path=f"{base}/verification/self_check",
                    field="verification.self_check",
                )
            )
            issues.extend(
                _check_strings(
                    verification.get("notes"),
                    path=f"{base}/verification/notes",
                    field="verification.notes",
                )
            )
        target_evidence = issue.get("target_evidence")
        if isinstance(target_evidence, dict):
            absence = target_evidence.get("absence")
            if isinstance(absence, dict):
                issues.extend(
                    check_text(
                        absence.get("rationale"),
                        path=f"{base}/target_evidence/absence/rationale",
                        field="target_evidence.absence.rationale",
                    )
                )
    chapter_summary = payload.get("chapter_summary")
    if isinstance(chapter_summary, dict):
        issues.extend(
            _check_strings(
                chapter_summary,
                path="chapter_summary",
                field="chapter_summary",
            )
        )
    issues.extend(_check_strings(payload.get("notes"), path="notes", field="notes"))
    return issues


__all__ = [
    "LANGUAGE_POLICY_VERSION",
    "LanguageIssue",
    "check_audit_payload",
    "check_text",
]
