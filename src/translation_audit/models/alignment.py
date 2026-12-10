"""Chapter and paragraph alignment models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class MatchStatus:
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNMATCHED_SOURCE = "UNMATCHED_SOURCE"
    UNMATCHED_TARGET = "UNMATCHED_TARGET"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    NEEDS_AGENT_ALIGNMENT = "NEEDS_AGENT_ALIGNMENT"

    ALL = {
        HIGH,
        MEDIUM,
        LOW,
        UNMATCHED_SOURCE,
        UNMATCHED_TARGET,
        OUT_OF_ORDER,
        NEEDS_AGENT_ALIGNMENT,
    }


class ChapterRelation:
    ONE_TO_ONE = "ONE_TO_ONE"
    ONE_TO_MANY = "ONE_TO_MANY"
    MANY_TO_ONE = "MANY_TO_ONE"
    UNMATCHED_SOURCE = "UNMATCHED_SOURCE"
    UNMATCHED_TARGET = "UNMATCHED_TARGET"
    UNCERTAIN = "UNCERTAIN"

    ALL = {
        ONE_TO_ONE,
        ONE_TO_MANY,
        MANY_TO_ONE,
        UNMATCHED_SOURCE,
        UNMATCHED_TARGET,
        UNCERTAIN,
    }


@dataclass
class AlignmentGroup:
    alignment_id: str
    source_paragraph_ids: list[str]
    target_paragraph_ids: list[str]
    status: str
    method: str
    confidence: float
    evidence: list[str] = field(default_factory=list)
    needs_agent_alignment: bool = False
    quality: str = "UNCALIBRATED"
    score_components: dict[str, float] = field(default_factory=dict)
    anomalies: list[dict[str, Any]] = field(default_factory=list)

    @property
    def is_matched(self) -> bool:
        return bool(self.source_paragraph_ids) and bool(self.target_paragraph_ids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "alignment_id": self.alignment_id,
            "source_paragraph_ids": list(self.source_paragraph_ids),
            "target_paragraph_ids": list(self.target_paragraph_ids),
            "status": self.status,
            "method": self.method,
            "confidence": round(float(self.confidence), 6),
            "evidence": list(self.evidence),
            "needs_agent_alignment": bool(self.needs_agent_alignment),
            "quality": self.quality,
            "score_components": {
                key: round(float(value), 6)
                for key, value in self.score_components.items()
            },
            "anomalies": list(self.anomalies),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AlignmentGroup":
        return cls(
            alignment_id=str(data["alignment_id"]),
            source_paragraph_ids=list(data.get("source_paragraph_ids", [])),
            target_paragraph_ids=list(data.get("target_paragraph_ids", [])),
            status=str(data.get("status", MatchStatus.LOW)),
            method=str(data.get("method", "UNKNOWN")),
            confidence=float(data.get("confidence", 0.0)),
            evidence=list(data.get("evidence", [])),
            needs_agent_alignment=bool(data.get("needs_agent_alignment", False)),
            quality=str(data.get("quality", "UNCALIBRATED")),
            score_components=dict(data.get("score_components", {})),
            anomalies=list(data.get("anomalies", [])),
        )


@dataclass
class ChapterAlignment:
    chapter_id: str
    source_chapter_ids: list[str]
    target_chapter_ids: list[str]
    relation: str
    status: str
    confidence: float
    method: str
    evidence: list[str] = field(default_factory=list)
    needs_agent_alignment: bool = False
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id,
            "source_chapter_ids": list(self.source_chapter_ids),
            "target_chapter_ids": list(self.target_chapter_ids),
            "relation": self.relation,
            "status": self.status,
            "confidence": round(float(self.confidence), 6),
            "method": self.method,
            "evidence": list(self.evidence),
            "needs_agent_alignment": bool(self.needs_agent_alignment),
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChapterAlignment":
        return cls(
            chapter_id=str(data["chapter_id"]),
            source_chapter_ids=list(data.get("source_chapter_ids", [])),
            target_chapter_ids=list(data.get("target_chapter_ids", [])),
            relation=str(data.get("relation", ChapterRelation.UNCERTAIN)),
            status=str(data.get("status", MatchStatus.LOW)),
            confidence=float(data.get("confidence", 0.0)),
            method=str(data.get("method", "UNKNOWN")),
            evidence=list(data.get("evidence", [])),
            needs_agent_alignment=bool(data.get("needs_agent_alignment", False)),
            warnings=list(data.get("warnings", [])),
        )


@dataclass
class ChapterAlignmentIndex:
    book_id: str
    groups: list[ChapterAlignment]
    unmatched_source: list[str] = field(default_factory=list)
    unmatched_target: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    schema_version: str = "1.0.0"
    alignment_version: str = "1.0.0"
    source_sha256: str = ""
    target_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "alignment_version": self.alignment_version,
            "book_id": self.book_id,
            "source_sha256": self.source_sha256,
            "target_sha256": self.target_sha256,
            "chapter_count": len(self.groups),
            "groups": [group.to_dict() for group in self.groups],
            "unmatched_source": list(self.unmatched_source),
            "unmatched_target": list(self.unmatched_target),
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChapterAlignmentIndex":
        return cls(
            book_id=str(data["book_id"]),
            groups=[ChapterAlignment.from_dict(item) for item in data.get("groups", [])],
            unmatched_source=list(data.get("unmatched_source", [])),
            unmatched_target=list(data.get("unmatched_target", [])),
            warnings=list(data.get("warnings", [])),
            schema_version=str(data.get("schema_version", "1.0.0")),
            alignment_version=str(data.get("alignment_version", "1.0.0")),
            source_sha256=str(data.get("source_sha256", "")),
            target_sha256=str(data.get("target_sha256", "")),
        )


@dataclass
class ParagraphAlignment:
    chapter_id: str
    source_chapter_ids: list[str]
    target_chapter_ids: list[str]
    groups: list[AlignmentGroup]
    source_paragraph_ids: list[str]
    target_paragraph_ids: list[str]
    warnings: list[str] = field(default_factory=list)
    schema_version: str = "1.0.0"
    alignment_version: str = "1.0.0"
    method: str = "STRUCTURE_SEQUENCE_DP"
    engine: str = "STRUCTURE_SEQUENCE_DP"
    quality_report: dict[str, Any] = field(default_factory=dict)
    anomalies: list[dict[str, Any]] = field(default_factory=list)
    semantic_blocks: dict[str, Any] = field(default_factory=dict)
    feature_report: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        matched = [group for group in self.groups if group.is_matched]
        unmatched_source = [
            group for group in self.groups if group.status == MatchStatus.UNMATCHED_SOURCE
        ]
        unmatched_target = [
            group for group in self.groups if group.status == MatchStatus.UNMATCHED_TARGET
        ]
        return {
            "schema_version": self.schema_version,
            "alignment_version": self.alignment_version,
            "chapter_id": self.chapter_id,
            "source_chapter_ids": list(self.source_chapter_ids),
            "target_chapter_ids": list(self.target_chapter_ids),
            "method": self.method,
            "source_paragraph_count": len(self.source_paragraph_ids),
            "target_paragraph_count": len(self.target_paragraph_ids),
            "matched_group_count": len(matched),
            "matched_source_count": sum(
                len(group.source_paragraph_ids) for group in matched
            ),
            "matched_target_count": sum(
                len(group.target_paragraph_ids) for group in matched
            ),
            "source_paragraph_ids": list(self.source_paragraph_ids),
            "target_paragraph_ids": list(self.target_paragraph_ids),
            "groups": [group.to_dict() for group in self.groups],
            "unmatched_source": [group.to_dict() for group in unmatched_source],
            "unmatched_target": [group.to_dict() for group in unmatched_target],
            "warnings": list(self.warnings),
            "engine": self.engine,
            "quality_report": dict(self.quality_report),
            "anomalies": list(self.anomalies),
            "semantic_blocks": dict(self.semantic_blocks),
            "feature_report": dict(self.feature_report),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParagraphAlignment":
        return cls(
            chapter_id=str(data["chapter_id"]),
            source_chapter_ids=list(data.get("source_chapter_ids", [])),
            target_chapter_ids=list(data.get("target_chapter_ids", [])),
            groups=[AlignmentGroup.from_dict(item) for item in data.get("groups", [])],
            source_paragraph_ids=list(data.get("source_paragraph_ids", [])),
            target_paragraph_ids=list(data.get("target_paragraph_ids", [])),
            warnings=list(data.get("warnings", [])),
            schema_version=str(data.get("schema_version", "1.0.0")),
            alignment_version=str(data.get("alignment_version", "1.0.0")),
            method=str(data.get("method", "STRUCTURE_SEQUENCE_DP")),
            engine=str(data.get("engine", data.get("method", "STRUCTURE_SEQUENCE_DP"))),
            quality_report=dict(data.get("quality_report", {})),
            anomalies=list(data.get("anomalies", [])),
            semantic_blocks=dict(data.get("semantic_blocks", {})),
            feature_report=dict(data.get("feature_report", {})),
        )
