"""Issue and independent-review models.

The models do not decide whether an issue is correct. They preserve the
agent's assertion for deterministic schema, evidence and coverage checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Issue:
    issue_id: str
    chapter_id: str
    category: str
    subtype: str
    severity: int
    confidence: float
    source_evidence: dict[str, Any]
    target_evidence: dict[str, Any]
    description: str
    semantic_difference: str
    suggested_translation: str | None
    intent_assessment: dict[str, Any]
    verification: dict[str, Any]
    tags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Issue":
        return cls(
            issue_id=str(data["issue_id"]),
            chapter_id=str(data["chapter_id"]),
            category=str(data["category"]),
            subtype=str(data["subtype"]),
            severity=int(data["severity"]),
            confidence=float(data["confidence"]),
            source_evidence=dict(data["source_evidence"]),
            target_evidence=dict(data["target_evidence"]),
            description=str(data.get("description", "")),
            semantic_difference=str(data.get("semantic_difference", "")),
            suggested_translation=data.get("suggested_translation"),
            intent_assessment=dict(data.get("intent_assessment", {})),
            verification=dict(data.get("verification", {})),
            tags=list(data.get("tags", [])),
            raw=dict(data),
        )

    def to_dict(self) -> dict[str, Any]:
        if self.raw:
            return dict(self.raw)
        return {
            "issue_id": self.issue_id,
            "chapter_id": self.chapter_id,
            "category": self.category,
            "subtype": self.subtype,
            "severity": self.severity,
            "confidence": self.confidence,
            "source_evidence": dict(self.source_evidence),
            "target_evidence": dict(self.target_evidence),
            "description": self.description,
            "semantic_difference": self.semantic_difference,
            "suggested_translation": self.suggested_translation,
            "intent_assessment": dict(self.intent_assessment),
            "verification": dict(self.verification),
            "tags": list(self.tags),
        }


@dataclass
class IssueReview:
    review_id: str
    chapter_id: str
    issue_id: str
    original_severity: int
    verdict: str
    confirmed_severity: int
    rationale: str
    reviewer: dict[str, Any]
    reviewed_at: str
    notes: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IssueReview":
        return cls(
            review_id=str(data["review_id"]),
            chapter_id=str(data["chapter_id"]),
            issue_id=str(data["issue_id"]),
            original_severity=int(data["original_severity"]),
            verdict=str(data["verdict"]),
            confirmed_severity=int(data["confirmed_severity"]),
            rationale=str(data.get("rationale", "")),
            reviewer=dict(data.get("reviewer", {})),
            reviewed_at=str(data.get("reviewed_at", "")),
            notes=list(data.get("notes", [])),
            raw=dict(data),
        )

    def to_dict(self) -> dict[str, Any]:
        if self.raw:
            return dict(self.raw)
        return {
            "review_id": self.review_id,
            "chapter_id": self.chapter_id,
            "issue_id": self.issue_id,
            "original_severity": self.original_severity,
            "verdict": self.verdict,
            "confirmed_severity": self.confirmed_severity,
            "rationale": self.rationale,
            "reviewer": dict(self.reviewer),
            "reviewed_at": self.reviewed_at,
            "notes": list(self.notes),
        }
