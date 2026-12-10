"""Book, manifest, spine and navigation models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BookMetadata:
    title: str = ""
    creators: list[str] = field(default_factory=list)
    language: str = ""
    publisher: str = ""
    isbn: str | None = None
    identifiers: list[str] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    description: str = ""
    rights: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "creators": list(self.creators),
            "language": self.language,
            "publisher": self.publisher,
            "isbn": self.isbn,
            "identifiers": list(self.identifiers),
            "dates": list(self.dates),
            "subjects": list(self.subjects),
            "description": self.description,
            "rights": self.rights,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BookMetadata":
        return cls(
            title=str(data.get("title", "")),
            creators=list(data.get("creators", [])),
            language=str(data.get("language", "")),
            publisher=str(data.get("publisher", "")),
            isbn=data.get("isbn"),
            identifiers=list(data.get("identifiers", [])),
            dates=list(data.get("dates", [])),
            subjects=list(data.get("subjects", [])),
            description=str(data.get("description", "")),
            rights=str(data.get("rights", "")),
        )


@dataclass
class SpineItem:
    index: int
    idref: str
    href: str
    media_type: str
    linear: bool = True
    properties: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "idref": self.idref,
            "href": self.href,
            "media_type": self.media_type,
            "linear": self.linear,
            "properties": list(self.properties),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SpineItem":
        return cls(
            index=int(data["index"]),
            idref=str(data["idref"]),
            href=str(data["href"]),
            media_type=str(data.get("media_type", "")),
            linear=bool(data.get("linear", True)),
            properties=list(data.get("properties", [])),
        )


@dataclass
class NavigationEntry:
    label: str
    href: str
    path: str
    fragment: str | None
    level: int
    order: int
    children: list["NavigationEntry"] = field(default_factory=list)
    toc_node_id: str | None = None
    parent_node_id: str | None = None
    sibling_index: int | None = None
    source_type: str | None = None
    classification: str | None = None
    classification_confidence: float | None = None
    classification_evidence: list[str] = field(default_factory=list)
    is_formal_chapter: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "href": self.href,
            "path": self.path,
            "fragment": self.fragment,
            "level": self.level,
            "order": self.order,
            "toc_node_id": self.toc_node_id,
            "parent_node_id": self.parent_node_id,
            "sibling_index": self.sibling_index,
            "source_type": self.source_type,
            "classification": self.classification,
            "classification_confidence": self.classification_confidence,
            "classification_evidence": list(self.classification_evidence),
            "is_formal_chapter": self.is_formal_chapter,
            "children": [child.to_dict() for child in self.children],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NavigationEntry":
        return cls(
            label=str(data.get("label", "")),
            href=str(data.get("href", "")),
            path=str(data.get("path", "")),
            fragment=data.get("fragment"),
            level=int(data.get("level", 0)),
            order=int(data.get("order", 0)),
            children=[cls.from_dict(item) for item in data.get("children", [])],
            toc_node_id=data.get("toc_node_id"),
            parent_node_id=data.get("parent_node_id"),
            sibling_index=data.get("sibling_index"),
            source_type=data.get("source_type"),
            classification=data.get("classification"),
            classification_confidence=data.get("classification_confidence"),
            classification_evidence=list(data.get("classification_evidence", [])),
            is_formal_chapter=data.get("is_formal_chapter"),
        )

    def flatten(self) -> list["NavigationEntry"]:
        result = [self]
        for child in self.children:
            result.extend(child.flatten())
        return result


@dataclass
class Book:
    book_id: str
    side: str
    metadata: BookMetadata
    epub_version: str
    opf_path: str
    nav_path: str | None
    ncx_path: str | None
    spine: list[SpineItem]
    navigation: list[NavigationEntry]
    source_sha256: str
    parser_version: str
    schema_version: str
    chapters: list[dict[str, Any]] = field(default_factory=list)
    parse_report: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "book_id": self.book_id,
            "side": self.side,
            "metadata": self.metadata.to_dict(),
            "epub_version": self.epub_version,
            "opf_path": self.opf_path,
            "nav_path": self.nav_path,
            "ncx_path": self.ncx_path,
            "spine": [item.to_dict() for item in self.spine],
            "navigation": [entry.to_dict() for entry in self.navigation],
            "source_sha256": self.source_sha256,
            "parser_version": self.parser_version,
            "chapters": list(self.chapters),
            "parse_report": dict(self.parse_report),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Book":
        return cls(
            book_id=str(data["book_id"]),
            side=str(data["side"]),
            metadata=BookMetadata.from_dict(data.get("metadata", {})),
            epub_version=str(data.get("epub_version", "")),
            opf_path=str(data.get("opf_path", "")),
            nav_path=data.get("nav_path"),
            ncx_path=data.get("ncx_path"),
            spine=[SpineItem.from_dict(item) for item in data.get("spine", [])],
            navigation=[NavigationEntry.from_dict(item) for item in data.get("navigation", [])],
            source_sha256=str(data.get("source_sha256", "")),
            parser_version=str(data.get("parser_version", "")),
            schema_version=str(data.get("schema_version", "")),
            chapters=list(data.get("chapters", [])),
            parse_report=dict(data.get("parse_report", {})),
        )
