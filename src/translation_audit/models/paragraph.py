"""Paragraph-level extraction models and original-location records."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..utils.hashing import sha256_text
from ..utils.text import normalize_text


@dataclass
class ParagraphLocation:
    """A location that can be re-resolved against the original EPUB."""

    epub_path: str
    spine_index: int
    dom_xpath: str
    text_sha256: str
    text_mode: str = "full"
    cfi: str | None = None
    parent_tag: str | None = None
    ancestor_tags: list[str] = field(default_factory=list)
    element_id: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "epub_path": self.epub_path,
            "spine_index": self.spine_index,
            "dom_xpath": self.dom_xpath,
            "text_sha256": self.text_sha256,
            "text_mode": self.text_mode,
            "cfi": self.cfi,
            "parent_tag": self.parent_tag,
            "ancestor_tags": list(self.ancestor_tags),
            "element_id": self.element_id,
            "attributes": dict(self.attributes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParagraphLocation":
        return cls(
            epub_path=str(data["epub_path"]),
            spine_index=int(data["spine_index"]),
            dom_xpath=str(data["dom_xpath"]),
            text_sha256=str(data["text_sha256"]),
            text_mode=str(data.get("text_mode", "full")),
            cfi=data.get("cfi"),
            parent_tag=data.get("parent_tag"),
            ancestor_tags=list(data.get("ancestor_tags", [])),
            element_id=data.get("element_id"),
            attributes=dict(data.get("attributes", {})),
        )


@dataclass
class Paragraph:
    """One text-bearing node extracted from a chapter."""

    paragraph_id: str
    chapter_id: str
    node_type: str
    raw_text: str
    normalized_text: str
    source_location: ParagraphLocation
    ordinal: int
    footnote_refs: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def create(
        cls,
        *,
        paragraph_id: str,
        chapter_id: str,
        node_type: str,
        raw_text: str,
        source_location: ParagraphLocation,
        ordinal: int,
        footnote_refs: list[dict[str, Any]] | None = None,
    ) -> "Paragraph":
        return cls(
            paragraph_id=paragraph_id,
            chapter_id=chapter_id,
            node_type=node_type,
            raw_text=raw_text,
            normalized_text=normalize_text(raw_text),
            source_location=source_location,
            ordinal=ordinal,
            footnote_refs=list(footnote_refs or []),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "paragraph_id": self.paragraph_id,
            "chapter_id": self.chapter_id,
            "node_type": self.node_type,
            "ordinal": self.ordinal,
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "source_location": self.source_location.to_dict(),
            "footnote_refs": list(self.footnote_refs),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Paragraph":
        return cls(
            paragraph_id=str(data["paragraph_id"]),
            chapter_id=str(data["chapter_id"]),
            node_type=str(data["node_type"]),
            raw_text=str(data["raw_text"]),
            normalized_text=str(data["normalized_text"]),
            source_location=ParagraphLocation.from_dict(data["source_location"]),
            ordinal=int(data.get("ordinal", 0)),
            footnote_refs=list(data.get("footnote_refs", [])),
        )

    def recompute_hashes(self) -> None:
        self.normalized_text = normalize_text(self.raw_text)
        self.source_location.text_sha256 = sha256_text(self.raw_text)
