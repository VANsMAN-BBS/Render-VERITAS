"""Serializable v2 region, structure, block and alignment models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class Region:
    FRONT_MATTER = "FRONT_MATTER"
    BODY_TEXT = "BODY_TEXT"
    FOOTNOTE = "FOOTNOTE"
    ENDNOTE = "ENDNOTE"
    TABLE = "TABLE"
    LIST = "LIST"
    POETRY = "POETRY"
    BLOCKQUOTE = "BLOCKQUOTE"
    IMAGE_CAPTION = "IMAGE_CAPTION"
    APPENDIX = "APPENDIX"
    BACK_MATTER = "BACK_MATTER"
    UNCLASSIFIED_CONTENT = "UNCLASSIFIED_CONTENT"
    DECORATIVE = "DECORATIVE"
    HEADER_FOOTER = "HEADER_FOOTER"

    ALL = {
        FRONT_MATTER,
        BODY_TEXT,
        FOOTNOTE,
        ENDNOTE,
        TABLE,
        LIST,
        POETRY,
        BLOCKQUOTE,
        IMAGE_CAPTION,
        APPENDIX,
        BACK_MATTER,
        UNCLASSIFIED_CONTENT,
        DECORATIVE,
        HEADER_FOOTER,
    }


class StructureType:
    PROSE = "PROSE"
    TABLE = "TABLE"
    LIST = "LIST"
    POETRY = "POETRY"
    POETRY_CANDIDATE = "POETRY_CANDIDATE"
    BLOCKQUOTE = "BLOCKQUOTE"
    NOTE_GROUP = "NOTE_GROUP"
    IMAGE_CAPTION = "IMAGE_CAPTION"
    PREFORMATTED = "PREFORMATTED"
    MIXED = "MIXED"
    UNKNOWN = "UNKNOWN"

    ALL = {
        PROSE,
        TABLE,
        LIST,
        POETRY,
        POETRY_CANDIDATE,
        BLOCKQUOTE,
        NOTE_GROUP,
        IMAGE_CAPTION,
        PREFORMATTED,
        MIXED,
        UNKNOWN,
    }


class RelationType:
    ONE_TO_ONE = "ONE_TO_ONE"
    ONE_TO_MANY = "ONE_TO_MANY"
    MANY_TO_ONE = "MANY_TO_ONE"
    MANY_TO_MANY = "MANY_TO_MANY"
    UNMATCHED_SOURCE = "UNMATCHED_SOURCE"
    UNMATCHED_TARGET = "UNMATCHED_TARGET"
    UNRESOLVED = "UNRESOLVED"

    MATCHED = {ONE_TO_ONE, ONE_TO_MANY, MANY_TO_ONE, MANY_TO_MANY}
    UNMATCHED = {UNMATCHED_SOURCE, UNMATCHED_TARGET}
    ALL = MATCHED | UNMATCHED | {UNRESOLVED}


class NodeState:
    MATCHED = "MATCHED"
    PARTIALLY_MATCHED = "PARTIALLY_MATCHED"
    UNMATCHED = "UNMATCHED"
    NEEDS_AGENT_ALIGNMENT = "NEEDS_AGENT_ALIGNMENT"
    EXCLUDED = "EXCLUDED"
    STRUCTURAL_REVIEW = "STRUCTURAL_REVIEW"

    ALL = {
        MATCHED,
        PARTIALLY_MATCHED,
        UNMATCHED,
        NEEDS_AGENT_ALIGNMENT,
        EXCLUDED,
        STRUCTURAL_REVIEW,
    }


@dataclass
class ChapterRegion:
    chapter_id: str
    side: str
    primary_region: str
    body_eligible: bool
    numbered_body: bool
    confidence: float
    reason: str
    title: str
    notes_present: bool = False
    structural_review: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id,
            "side": self.side,
            "primary_region": self.primary_region,
            "body_eligible": self.body_eligible,
            "numbered_body": self.numbered_body,
            "confidence": round(float(self.confidence), 6),
            "reason": self.reason,
            "title": self.title,
            "notes_present": self.notes_present,
            "structural_review": self.structural_review,
        }


@dataclass
class RegionAssignment:
    paragraph_id: str
    chapter_id: str
    side: str
    region: str
    region_confidence: float
    region_reason: str
    structure_id: str | None = None
    structure_type: str = StructureType.PROSE
    structure_role: str | None = None
    order_in_structure: int | None = None
    body_eligible: bool = False
    structural_review: bool = False
    hints: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "paragraph_id": self.paragraph_id,
            "chapter_id": self.chapter_id,
            "side": self.side,
            "region": self.region,
            "region_confidence": round(float(self.region_confidence), 6),
            "region_reason": self.region_reason,
            "structure_id": self.structure_id,
            "structure_type": self.structure_type,
            "structure_role": self.structure_role,
            "order_in_structure": self.order_in_structure,
            "body_eligible": self.body_eligible,
            "structural_review": self.structural_review,
            "hints": list(self.hints),
        }


@dataclass
class StructuralUnit:
    structure_id: str
    chapter_id: str
    side: str
    region: str
    structure_type: str
    confidence: float
    detection_method: str
    heading_paragraph_ids: list[str] = field(default_factory=list)
    ordered_paragraph_ids: list[str] = field(default_factory=list)
    container: dict[str, Any] = field(default_factory=dict)
    structural_warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "structure_id": self.structure_id,
            "chapter_id": self.chapter_id,
            "side": self.side,
            "region": self.region,
            "structure_type": self.structure_type,
            "confidence": round(float(self.confidence), 6),
            "detection_method": self.detection_method,
            "heading_paragraph_ids": list(self.heading_paragraph_ids),
            "ordered_paragraph_ids": list(self.ordered_paragraph_ids),
            "container": dict(self.container),
            "structural_warnings": list(self.structural_warnings),
        }


@dataclass
class RegionMap:
    book_id: str
    side: str
    chapter_id: str
    chapter: ChapterRegion
    assignments: dict[str, RegionAssignment]
    structures: list[StructuralUnit]
    schema_version: str
    region_schema_version: str
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "region_schema_version": self.region_schema_version,
            "book_id": self.book_id,
            "side": self.side,
            "chapter_id": self.chapter_id,
            "chapter": self.chapter.to_dict(),
            "assignments": {
                key: value.to_dict() for key, value in self.assignments.items()
            },
            "structures": [unit.to_dict() for unit in self.structures],
            "warnings": list(self.warnings),
        }


@dataclass
class SemanticBlock:
    block_id: str
    book_id: str
    chapter_id: str
    side: str
    language: str
    region: str
    block_ordinal: int
    ordered_paragraph_ids: list[str]
    node_types: list[str]
    raw_text: str
    normalized_text: str
    source_start: dict[str, Any]
    source_end: dict[str, Any]
    char_count: int
    word_equivalents: int
    token_estimate: int
    original_epub_locations: list[dict[str, Any]]
    content_structure: dict[str, Any]
    boundary_metadata: dict[str, Any]
    excluded_from_body: bool = False
    structural_review: bool = False
    warnings: list[str] = field(default_factory=list)
    schema_version: str = "1.0.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "block_id": self.block_id,
            "book_id": self.book_id,
            "chapter_id": self.chapter_id,
            "side": self.side,
            "language": self.language,
            "region": self.region,
            "block_ordinal": self.block_ordinal,
            "ordered_paragraph_ids": list(self.ordered_paragraph_ids),
            "node_types": list(self.node_types),
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "source_start": dict(self.source_start),
            "source_end": dict(self.source_end),
            "char_count": self.char_count,
            "word_equivalents": self.word_equivalents,
            "token_estimate": self.token_estimate,
            "original_epub_locations": list(self.original_epub_locations),
            "content_structure": dict(self.content_structure),
            "boundary_metadata": dict(self.boundary_metadata),
            "excluded_from_body": bool(self.excluded_from_body),
            "structural_review": bool(self.structural_review),
            "warnings": list(self.warnings),
        }


@dataclass
class BlockSet:
    book_id: str
    chapter_id: str
    source_chapter_ids: list[str]
    target_chapter_ids: list[str]
    source_blocks: list[SemanticBlock]
    target_blocks: list[SemanticBlock]
    body_eligible: bool
    excluded_reason: str | None
    schema_version: str
    block_schema_version: str
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "block_schema_version": self.block_schema_version,
            "book_id": self.book_id,
            "chapter_id": self.chapter_id,
            "source_chapter_ids": list(self.source_chapter_ids),
            "target_chapter_ids": list(self.target_chapter_ids),
            "body_eligible": bool(self.body_eligible),
            "excluded_reason": self.excluded_reason,
            "source_block_count": len(self.source_blocks),
            "target_block_count": len(self.target_blocks),
            "source_blocks": [block.to_dict() for block in self.source_blocks],
            "target_blocks": [block.to_dict() for block in self.target_blocks],
            "warnings": list(self.warnings),
        }

    def block_map(self) -> dict[str, SemanticBlock]:
        return {
            block.block_id: block
            for block in [*self.source_blocks, *self.target_blocks]
        }


@dataclass
class ParagraphGroup:
    source_paragraph_ids: list[str]
    target_paragraph_ids: list[str]
    relation_type: str
    model_confidence: float
    boundary_notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_paragraph_ids": list(self.source_paragraph_ids),
            "target_paragraph_ids": list(self.target_paragraph_ids),
            "relation_type": self.relation_type,
            "model_confidence": round(float(self.model_confidence), 6),
            "boundary_notes": self.boundary_notes,
        }


@dataclass
class AlignmentRelation:
    alignment_id: str
    source_block_ids: list[str]
    target_block_ids: list[str]
    source_paragraph_ids: list[str]
    target_paragraph_ids: list[str]
    relation_type: str
    model_confidence: float
    evidence: list[dict[str, Any]] = field(default_factory=list)
    paragraph_groups: list[ParagraphGroup] = field(default_factory=list)
    reasoning_summary: str = ""
    boundary_notes: str = ""
    requires_human_review: bool = False
    seam_relation: bool = False
    checked_block_ids: list[str] = field(default_factory=list)
    checked_paragraph_ids: list[str] = field(default_factory=list)
    rationale: str = ""
    validation_status: str | None = None
    validation_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "alignment_id": self.alignment_id,
            "source_block_ids": list(self.source_block_ids),
            "target_block_ids": list(self.target_block_ids),
            "source_paragraph_ids": list(self.source_paragraph_ids),
            "target_paragraph_ids": list(self.target_paragraph_ids),
            "relation_type": self.relation_type,
            "model_confidence": round(float(self.model_confidence), 6),
            "evidence": list(self.evidence),
            "paragraph_groups": [group.to_dict() for group in self.paragraph_groups],
            "reasoning_summary": self.reasoning_summary,
            "boundary_notes": self.boundary_notes,
            "requires_human_review": bool(self.requires_human_review),
            "seam_relation": bool(self.seam_relation),
            "checked_block_ids": list(self.checked_block_ids),
            "checked_paragraph_ids": list(self.checked_paragraph_ids),
            "rationale": self.rationale,
            "validation_status": self.validation_status,
            "validation_errors": list(self.validation_errors),
        }


@dataclass
class ParagraphState:
    paragraph_id: str
    side: str
    chapter_id: str
    region: str
    state: str
    alignment_ids: list[str] = field(default_factory=list)
    counterpart_paragraph_ids: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "paragraph_id": self.paragraph_id,
            "side": self.side,
            "chapter_id": self.chapter_id,
            "region": self.region,
            "state": self.state,
            "alignment_ids": list(self.alignment_ids),
            "counterpart_paragraph_ids": list(self.counterpart_paragraph_ids),
            "notes": list(self.notes),
        }


@dataclass
class AlignmentValidation:
    book_id: str
    chapter_id: str
    alignment_run_id: str
    status: str
    checks: dict[str, Any]
    coverage: dict[str, Any]
    paragraph_states: list[ParagraphState]
    relations: list[AlignmentRelation]
    unresolved: list[dict[str, Any]]
    metrics: dict[str, Any]
    schema_version: str
    validation_schema_version: str
    generated_at: str
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    task_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema_version": self.schema_version,
            "validation_schema_version": self.validation_schema_version,
            "book_id": self.book_id,
            "chapter_id": self.chapter_id,
            "alignment_run_id": self.alignment_run_id,
            "generated_at": self.generated_at,
            "status": self.status,
            "checks": dict(self.checks),
            "coverage": dict(self.coverage),
            "paragraph_states": [state.to_dict() for state in self.paragraph_states],
            "relations": [relation.to_dict() for relation in self.relations],
            "unresolved": list(self.unresolved),
            "metrics": dict(self.metrics),
            "warnings": list(self.warnings),
        }
        if self.task_id:
            payload["task_id"] = self.task_id
        if self.errors:
            payload["errors"] = list(self.errors)
        return payload
