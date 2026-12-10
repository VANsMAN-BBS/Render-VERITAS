"""Chapter model produced by EPUB extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .paragraph import Paragraph


@dataclass
class Chapter:
    chapter_id: str
    side: str
    book_id: str
    ordinal: int
    title: str
    nav_label: str | None
    source_files: list[str]
    spine_indices: list[int]
    paragraphs: list[Paragraph] = field(default_factory=list)
    footnote_links: list[dict[str, Any]] = field(default_factory=list)
    extraction_warnings: list[str] = field(default_factory=list)
    is_front_matter: bool = False
    structure_type: str = "CHAPTER"
    structure_confidence: float = 0.5
    structure_evidence: list[str] = field(default_factory=list)
    is_formal_chapter: bool = True
    part_label: str | None = None
    toc_node_id: str | None = None
    toc_label: str | None = None

    def node_type_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for paragraph in self.paragraphs:
            counts[paragraph.node_type] = counts.get(paragraph.node_type, 0) + 1
        return dict(sorted(counts.items()))

    def paragraph_map(self) -> dict[str, Paragraph]:
        return {paragraph.paragraph_id: paragraph for paragraph in self.paragraphs}

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id,
            "side": self.side,
            "book_id": self.book_id,
            "ordinal": self.ordinal,
            "title": self.title,
            "nav_label": self.nav_label,
            "source_files": list(self.source_files),
            "spine_indices": list(self.spine_indices),
            "is_front_matter": self.is_front_matter,
            "structure_type": self.structure_type,
            "structure_confidence": self.structure_confidence,
            "structure_evidence": list(self.structure_evidence),
            "is_formal_chapter": self.is_formal_chapter,
            "part_label": self.part_label,
            "toc_node_id": self.toc_node_id,
            "toc_label": self.toc_label,
            "paragraph_count": len(self.paragraphs),
            "node_type_counts": self.node_type_counts(),
            "paragraphs": [paragraph.to_dict() for paragraph in self.paragraphs],
            "footnote_links": list(self.footnote_links),
            "extraction_warnings": list(self.extraction_warnings),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Chapter":
        return cls(
            chapter_id=str(data["chapter_id"]),
            side=str(data["side"]),
            book_id=str(data["book_id"]),
            ordinal=int(data["ordinal"]),
            title=str(data.get("title", "")),
            nav_label=data.get("nav_label"),
            source_files=list(data.get("source_files", [])),
            spine_indices=[int(value) for value in data.get("spine_indices", [])],
            paragraphs=[Paragraph.from_dict(item) for item in data.get("paragraphs", [])],
            footnote_links=list(data.get("footnote_links", [])),
            extraction_warnings=list(data.get("extraction_warnings", [])),
            is_front_matter=bool(data.get("is_front_matter", False)),
            structure_type=str(data.get("structure_type", "CHAPTER")),
            structure_confidence=float(data.get("structure_confidence", 0.5)),
            structure_evidence=list(data.get("structure_evidence", [])),
            is_formal_chapter=bool(data.get("is_formal_chapter", True)),
            part_label=data.get("part_label"),
            toc_node_id=data.get("toc_node_id"),
            toc_label=data.get("toc_label"),
        )
