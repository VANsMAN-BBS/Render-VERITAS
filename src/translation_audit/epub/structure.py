"""Deterministic EPUB structure classification for TOC/Spine/chapter boundaries.

The model here deliberately separates three questions:

* reading order (Spine),
* navigation hierarchy (EPUB 3 nav / EPUB 2 NCX),
* whether a document is a formal body chapter.

A navigation parent is never treated as a chapter merely because it exists.
Part pages and title-only transition pages are classified and excluded from the
formal chapter sequence, while a part page that contains real body text is kept
as a non-formal structural chapter so its text is not lost.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..models.book import NavigationEntry
from ..utils.text import normalize_text, strip_decorative_wrappers
from .xhtml_parser import ParsedDocument

PART_LABEL_RE = re.compile(
    r"^(?:book|part|volume|division)\b|^第[〇零一二三四五六七八九十百千两]+[部卷篇]"
    r"|^(?:上|中|下)[篇部]",
    re.IGNORECASE,
)
TITLE_PAGE_LABEL_RE = re.compile(
    r"^(?:title\s*page|half\s*title|扉页|书名页)$", re.IGNORECASE
)
FRONT_LABEL_RE = re.compile(
    r"^(?:cover|praise|books\s+by|copyright|dedication|contents|table\s+of\s+contents"
    r"|toc|foreword|preface|introduction|acknowledg(?:e)?ments?|about\s+the\s+author"
    r"|版权|目录|前言|序言|引言|致谢|作者简介|献词)",
    re.IGNORECASE,
)
BACK_LABEL_RE = re.compile(
    r"^(?:appendix|appendices|notes?|endnotes?|glossary|index|afterword|next\s+reads?"
    r"|附录|注释|后记|索引|延伸阅读)",
    re.IGNORECASE,
)

CHAPTER_LABEL_RE = re.compile(
    r"^(?:chapter\s*)?(?:\d{1,3}|[ivxlcdm]{1,8}"
    r"|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen"
    r"|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty(?:[-\s]?(?:one|two|three|four|five|six|seven|eight|nine))?"
    r"|thirty(?:[-\s]?one)?"
    r"|第[〇零一二三四五六七八九十百千两]+章)$",
    re.IGNORECASE,
)

BODY_NODE_TYPES = {
    "BODY_PARAGRAPH",
    "LIST_ITEM",
    "DEFINITION_ITEM",
    "BLOCKQUOTE",
    "PREFORMATTED",
    "TABLE_CONTENT",
    "ASIDE_CONTENT",
    "UNCLASSIFIED_CONTENT",
    "FOOTNOTE",
    "ENDNOTE",
}
HEADING_NODE_TYPES = {"CHAPTER_TITLE", "SECTION_HEADING"}


@dataclass
class DocumentMetrics:
    path: str
    exists: bool
    text_nodes: int = 0
    body_nodes: int = 0
    body_characters: int = 0
    heading_nodes: int = 0
    headings: list[dict[str, Any]] = field(default_factory=list)
    image_only: bool = False
    substantive: bool = False
    sparse: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "exists": self.exists,
            "text_nodes": self.text_nodes,
            "body_nodes": self.body_nodes,
            "body_characters": self.body_characters,
            "heading_nodes": self.heading_nodes,
            "headings": list(self.headings),
            "image_only": self.image_only,
            "substantive": self.substantive,
            "sparse": self.sparse,
        }


@dataclass
class StructureUnit:
    entry: NavigationEntry
    metrics: DocumentMetrics
    spine_index: int | None
    order: int
    classification: str
    confidence: float
    evidence: list[str]
    is_formal: bool
    keep: bool
    part_label: str | None = None
    review_required: bool = False
    invalid_fragment: bool = False

    @property
    def start_key(self) -> tuple[int, int]:
        return (self.spine_index if self.spine_index is not None else 10**9, self.order)

    def to_dict(self) -> dict[str, Any]:
        return {
            "toc_node_id": self.entry.toc_node_id,
            "parent_node_id": self.entry.parent_node_id,
            "level": self.entry.level,
            "label": self.entry.label,
            "href": self.entry.href,
            "path": self.entry.path,
            "fragment": self.entry.fragment,
            "spine_index": self.spine_index,
            "order": self.order,
            "classification": self.classification,
            "confidence": self.confidence,
            "evidence": list(self.evidence),
            "is_formal_chapter": self.is_formal,
            "keep_as_chapter": self.keep,
            "part_label": self.part_label,
            "review_required": self.review_required,
            "invalid_fragment": self.invalid_fragment,
            "metrics": self.metrics.to_dict(),
        }


def document_metrics(path: str, document: ParsedDocument | None) -> DocumentMetrics:
    if document is None:
        return DocumentMetrics(path=path, exists=False, sparse=True)
    body_nodes = [
        node for node in document.nodes if node.node_type in BODY_NODE_TYPES
    ]
    headings = [
        {
            "order": node.element_order,
            "tag": node.element.tag,
            "type": node.node_type,
            "text": normalize_text(node.raw_text)[:200],
            "id": node.element_id,
        }
        for node in document.nodes
        if node.node_type in HEADING_NODE_TYPES
    ]
    body_characters = sum(
        len(normalize_text(node.raw_text)) for node in body_nodes
    )
    text_nodes = len(document.nodes)
    image_only = bool(document.nodes) and all(
        node.node_type == "IMAGE" for node in document.nodes
    )
    # Any real body block is treated as potentially substantive. A short
    # paragraph must not be discarded merely because it is short; title-only
    # pages are identified by having no body blocks at all.
    substantive = bool(body_nodes) and body_characters > 0
    sparse = not body_nodes
    return DocumentMetrics(
        path=path,
        exists=True,
        text_nodes=text_nodes,
        body_nodes=len(body_nodes),
        body_characters=body_characters,
        heading_nodes=len(headings),
        headings=headings,
        image_only=image_only,
        substantive=substantive,
        sparse=sparse,
    )


def _label_kind(label: str) -> str | None:
    # Classification may ignore symmetric decorative wrappers such as
    # ``[Part One]`` / ``【目录】``; the original label stays untouched in reports.
    value = strip_decorative_wrappers(normalize_text(label))
    if not value:
        return None
    if PART_LABEL_RE.search(value):
        return "part"
    if TITLE_PAGE_LABEL_RE.match(value):
        return "title_page"
    if FRONT_LABEL_RE.match(value):
        return "front"
    if BACK_LABEL_RE.match(value):
        return "back"
    return None


def _assign_identity(
    entries: list[NavigationEntry],
    source_type: str,
    parent_id: str | None = None,
) -> None:
    for index, entry in enumerate(entries):
        entry.toc_node_id = f"TOC{entry.order:04d}"
        entry.parent_node_id = parent_id
        entry.sibling_index = index
        entry.source_type = source_type
        _assign_identity(entry.children, source_type, entry.toc_node_id)


def _resolve_start(
    entry: NavigationEntry, documents: dict[str, ParsedDocument]
) -> tuple[int | None, int, bool]:
    document = documents.get(entry.path)
    if document is None:
        return None, 10**9, False
    if not entry.fragment:
        return document.spine_index, -1, False
    element = document.id_to_element.get(entry.fragment)
    if element is None:
        return document.spine_index, 10**9, True
    return (
        document.spine_index,
        document.first_node_order_after_element(element),
        False,
    )


def assess_navigation(
    entries: list[NavigationEntry],
    documents: dict[str, ParsedDocument],
    source_type: str,
) -> tuple[list[StructureUnit], list[dict[str, Any]], list[tuple[int, int]]]:
    """Classify every TOC node and return chapter units, audit report and starts.

    ``starts`` includes excluded title/transition pages so a formal chapter
    cannot absorb a Part heading that was deliberately excluded.
    """

    _assign_identity(entries, source_type)
    units: list[StructureUnit] = []
    report: list[dict[str, Any]] = []
    starts: set[tuple[int, int]] = set()

    def walk(
        nodes: list[NavigationEntry],
        ancestor_part: str | None,
    ) -> None:
        for node in nodes:
            metrics = document_metrics(node.path, documents.get(node.path))
            reconstructed_part = (
                node.label if _label_kind(node.label) == "part" else ancestor_part
            )
            label_kind = _label_kind(node.label)
            has_children = bool(node.children)
            same_path_child = next(
                (
                    child
                    for child in node.children
                    if child.path == node.path
                    and (
                        child.fragment is None
                        or node.fragment is None
                        or child.fragment == node.fragment
                    )
                ),
                None,
            )
            evidence: list[str] = [
                f"nav_level={node.level}",
                f"has_children={has_children}",
                f"body_characters={metrics.body_characters}",
                f"body_nodes={metrics.body_nodes}",
                f"heading_nodes={metrics.heading_nodes}",
            ]
            if same_path_child is not None:
                evidence.append(
                    f"child_points_to_same_document={same_path_child.label!r}"
                )
            if label_kind:
                evidence.append(f"label_kind={label_kind}")
            if not metrics.exists:
                evidence.append("document_missing_from_spine")

            classification = "UNKNOWN"
            confidence = 0.2
            is_formal = False
            keep = False
            review_required = False
            if not metrics.exists:
                classification = "UNKNOWN"
                confidence = 0.1
            elif same_path_child is not None:
                # EPUB 2 NCX sometimes repeats a chapter as a fake part parent
                # and as its own first child. The child owns the text.
                classification = "NAV_ALIAS"
                confidence = 0.95
            elif has_children:
                if metrics.sparse:
                    if label_kind == "part":
                        classification = "PART_TITLE_PAGE"
                        confidence = 0.9
                    elif label_kind == "title_page":
                        classification = "TITLE_PAGE"
                        confidence = 0.9
                    else:
                        classification = "TRANSITION_PAGE"
                        confidence = 0.7
                elif metrics.substantive:
                    classification = (
                        "PART_WITH_CONTENT"
                        if label_kind == "part"
                        else "CONTENT_DOCUMENT"
                    )
                    confidence = 0.75
                    keep = True
                    review_required = label_kind != "part"
                else:
                    classification = "PART" if label_kind == "part" else "UNKNOWN"
                    confidence = 0.45
                    keep = True
                    review_required = True
            else:
                if label_kind == "front":
                    classification = "FRONT_MATTER"
                    confidence = 0.85
                    keep = True
                elif label_kind == "back":
                    classification = "BACK_MATTER"
                    confidence = 0.85
                    keep = True
                elif label_kind == "title_page":
                    classification = "TITLE_PAGE"
                    confidence = 0.9
                elif label_kind == "part" and metrics.sparse:
                    classification = "PART_TITLE_PAGE"
                    confidence = 0.85
                elif metrics.substantive:
                    classification = "CHAPTER"
                    confidence = (
                        0.92
                        if metrics.body_characters >= 1000 and metrics.body_nodes >= 3
                        else 0.78
                    )
                    is_formal = True
                    keep = True
                elif metrics.sparse:
                    classification = (
                        "TITLE_PAGE"
                        if not metrics.body_characters and metrics.heading_nodes
                        else "TRANSITION_PAGE"
                    )
                    confidence = 0.65
                else:
                    classification = "CONTENT_DOCUMENT"
                    confidence = 0.4
                    keep = True
                    review_required = True

            spine_index, order, invalid_fragment = _resolve_start(node, documents)
            if invalid_fragment:
                review_required = True
                evidence.append(f"fragment_not_found={node.fragment!r}")
                keep = False
                is_formal = False
                confidence = min(confidence, 0.3)
            if keep and spine_index is None:
                keep = False
                evidence.append("no_resolvable_start")
            if spine_index is not None and order == 10**9:
                keep = False
                evidence.append("no_text_after_anchor")

            node.classification = classification
            node.classification_confidence = confidence
            node.classification_evidence = list(evidence)
            node.is_formal_chapter = is_formal
            unit = StructureUnit(
                entry=node,
                metrics=metrics,
                spine_index=spine_index,
                order=order,
                classification=classification,
                confidence=confidence,
                evidence=evidence,
                is_formal=is_formal,
                keep=keep,
                part_label=reconstructed_part,
                review_required=review_required,
                invalid_fragment=invalid_fragment,
            )
            if keep:
                units.append(unit)
            if (
                spine_index is not None
                and order != 10**9
                and order != 10**12
            ):
                starts.add(unit.start_key)
            report.append(unit.to_dict())
            walk(node.children, reconstructed_part)

    walk(entries, None)

    # A substantive document before the first Part and without a chapter-like
    # label is usually an introductory essay/front-matter page. Keep its text
    # but do not let it enter the formal chapter sequence.
    first_part_index = next(
        (index for index, unit in enumerate(units) if unit.part_label),
        None,
    )
    if first_part_index is not None:
        for unit in units[:first_part_index]:
            if (
                unit.is_formal
                and not CHAPTER_LABEL_RE.match(
                    strip_decorative_wrappers(normalize_text(unit.entry.label))
                )
            ):
                unit.is_formal = False
                unit.classification = "FRONT_MATTER"
                unit.confidence = min(unit.confidence, 0.6)
                unit.evidence.append("before_first_part_without_chapter_label")
                unit.entry.classification = unit.classification
                unit.entry.is_formal_chapter = False
                for item in report:
                    if item.get("toc_node_id") == unit.entry.toc_node_id:
                        item.update(unit.to_dict())
                        break
    return units, report, sorted(starts)


def deduplicate_units(units: list[StructureUnit]) -> list[StructureUnit]:
    """Keep one start per exact reading position, preferring formal chapters."""

    chosen: dict[tuple[int, int], StructureUnit] = {}
    for unit in units:
        key = unit.start_key
        existing = chosen.get(key)
        if existing is None:
            chosen[key] = unit
            continue
        if unit.is_formal and not existing.is_formal:
            chosen[key] = unit
    return sorted(chosen.values(), key=lambda item: item.start_key)


__all__ = [
    "DocumentMetrics",
    "StructureUnit",
    "assess_navigation",
    "deduplicate_units",
    "document_metrics",
]
