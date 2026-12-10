"""High-level EPUB extraction and deterministic chapter segmentation."""

from __future__ import annotations

import logging
import posixpath
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from lxml import etree

from ..config import AppConfig
from ..models.book import Book, BookMetadata, NavigationEntry, SpineItem
from ..models.chapter import Chapter
from ..models.paragraph import Paragraph, ParagraphLocation
from ..utils.hashing import sha256_file, sha256_text
from ..utils.ids import make_chapter_id, make_paragraph_id
from ..utils.paths import PathSafetyError
from ..utils.text import normalize_text
from .container import (
    EpubArchive,
    EpubLimits,
    EpubParseError,
    EpubSecurityError,
    read_container,
)
from .locator import EpubLocator  # re-exported for convenience in tests
from .navigation import NavigationData, parse_navigation
from .opf_parser import OpfPackage, parse_opf
from .structure import StructureUnit, assess_navigation, deduplicate_units
from .xhtml_parser import ParsedDocument, RawNode, parse_xhtml_document

LOGGER = logging.getLogger(__name__)

XHTML_MEDIA_TYPES = {
    "application/xhtml+xml",
    "text/html",
    "application/xml",
    "text/xml",
}


@dataclass
class ExtractionResult:
    book: Book
    chapters: list[Chapter]
    source_path: Path
    warnings: list[str] = field(default_factory=list)


@dataclass
class _ChapterStart:
    label: str
    entry: NavigationEntry | None
    spine_index: int
    order: int
    document: ParsedDocument


def extract_epub(
    epub_path: str | Path,
    book_id: str,
    side: str,
    config: AppConfig,
    *,
    ebooklib_info: dict[str, Any] | None = None,
) -> ExtractionResult:
    """Parse an EPUB and return metadata, chapters and stable paragraph IDs."""

    if side not in {"source", "target"}:
        raise ValueError("side must be 'source' or 'target'")
    limits = EpubLimits.from_mapping(config.get("epub.limits", {}))
    max_xml = int(config.get("epub.max_xml_bytes", 33_554_432))
    allow_fallback = bool(config.get("epub.allow_xhtml_fallback", False))
    path = Path(epub_path)
    source_hash = sha256_file(path)
    warnings: list[str] = []

    with EpubArchive(path, limits) as archive:
        container = read_container(archive)
        warnings.extend(container.warnings)
        package = parse_opf(archive, container.opf_path)
        warnings.extend(package.warnings)
        navigation = parse_navigation(archive, package)
        warnings.extend(navigation.warnings)

        documents: dict[str, ParsedDocument] = {}
        non_xhtml: list[dict[str, Any]] = []
        non_linear: list[dict[str, Any]] = []
        unreadable: list[dict[str, Any]] = []
        for spine_item in package.spine:
            if not spine_item.linear:
                non_linear.append(
                    {"index": spine_item.index, "href": spine_item.href, "idref": spine_item.idref}
                )
                continue
            if spine_item.media_type.lower() not in XHTML_MEDIA_TYPES:
                non_xhtml.append(
                    {
                        "index": spine_item.index,
                        "href": spine_item.href,
                        "media_type": spine_item.media_type,
                    }
                )
                continue
            try:
                data = archive.read_bytes(spine_item.href, max_bytes=max_xml)
                parsed = parse_xhtml_document(
                    data,
                    spine_item.href,
                    spine_item.index,
                    allow_html_fallback=allow_fallback,
                    max_bytes=max_xml,
                )
                documents[spine_item.href] = parsed
                warnings.extend(f"{spine_item.href}: {warning}" for warning in parsed.warnings)
            except (EpubParseError, EpubSecurityError, OSError) as exc:
                unreadable.append({"index": spine_item.index, "href": spine_item.href, "error": str(exc)})
                warnings.append(f"spine document could not be parsed: {spine_item.href}: {exc}")
        if unreadable:
            raise EpubParseError(
                "one or more spine XHTML documents could not be parsed; refusing to skip them: "
                f"{[item['href'] for item in unreadable]}"
            )

        chapter_specs, segmentation = _segment_chapters(
            package=package,
            navigation=navigation,
            documents=documents,
            config=config,
        )
        chapters = _build_chapters(
            side=side,
            book_id=book_id,
            chapter_specs=chapter_specs,
            documents=documents,
        )
        if not chapters:
            raise EpubParseError("no text-bearing chapters were found in the EPUB spine")

        _resolve_footnote_links(chapters, documents)

        book = Book(
            book_id=book_id,
            side=side,
            metadata=package.metadata,
            epub_version=package.epub_version,
            opf_path=package.opf_path,
            nav_path=package.nav_path,
            ncx_path=package.ncx_path,
            spine=package.spine,
            navigation=navigation.entries,
            source_sha256=source_hash,
            parser_version=config.versions["parser_version"],
            schema_version=config.versions["schema_version"],
        )
        book.chapters = [
            {
                "chapter_id": chapter.chapter_id,
                "ordinal": chapter.ordinal,
                "title": chapter.title,
                "source_files": chapter.source_files,
                "spine_indices": chapter.spine_indices,
                "paragraph_count": len(chapter.paragraphs),
                "node_type_counts": chapter.node_type_counts(),
                "is_front_matter": chapter.is_front_matter,
                "structure_type": chapter.structure_type,
                "structure_confidence": chapter.structure_confidence,
                "structure_evidence": chapter.structure_evidence,
                "is_formal_chapter": chapter.is_formal_chapter,
                "part_label": chapter.part_label,
                "toc_node_id": chapter.toc_node_id,
                "toc_label": chapter.toc_label,
            }
            for chapter in chapters
        ]
        book.parse_report = {
            "nav_source": navigation.source,
            "nav_path": package.nav_path,
            "ncx_path": package.ncx_path,
            "segmentation_method": segmentation["method"],
            "selected_nav_level": segmentation.get("selected_level"),
            "structure": segmentation.get("structure", {}),
            "formal_chapter_count": sum(
                1 for chapter in chapters if chapter.is_formal_chapter
            ),
            "non_formal_chapter_count": sum(
                1 for chapter in chapters if not chapter.is_formal_chapter
            ),
            "xhtml_documents_parsed": len(documents),
            "non_xhtml_spine_items": non_xhtml,
            "non_linear_spine_items_skipped": non_linear,
            "docs_without_text_nodes": segmentation["docs_without_nodes"],
            "chapter_count": len(chapters),
            "paragraph_count": sum(len(chapter.paragraphs) for chapter in chapters),
            "unclassified_node_count": sum(
                1
                for chapter in chapters
                for paragraph in chapter.paragraphs
                if paragraph.node_type == "UNCLASSIFIED_CONTENT"
            ),
            "warnings": _deduplicate(warnings),
            "ebooklib_cross_check": ebooklib_info or {"available": False},
        }
        return ExtractionResult(
            book=book,
            chapters=chapters,
            source_path=path,
            warnings=_deduplicate(warnings),
        )


def _deduplicate(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(str(value) for value in values if value))


def _select_nav_level(
    navigation: NavigationData,
    documents: dict[str, ParsedDocument],
    configured: Any,
) -> tuple[list[NavigationEntry], int | None, list[str]]:
    warnings: list[str] = []
    flat = navigation.flatten()
    if not flat:
        return [], None, ["navigation contains no entries"]
    if isinstance(configured, int) and configured >= 1:
        target_level = configured - 1
    elif isinstance(configured, str) and configured.isdigit():
        target_level = int(configured) - 1
    else:
        by_level: dict[int, list[NavigationEntry]] = {}
        for entry in flat:
            by_level.setdefault(entry.level, []).append(entry)
        target_level = None
        for level in sorted(by_level):
            usable = [entry for entry in by_level[level] if entry.path in documents]
            if len(usable) >= 2:
                target_level = level
                break
        if target_level is None:
            # A single top-level entry often wraps a book-wide list.
            for level in sorted(by_level):
                usable = [entry for entry in by_level[level] if entry.path in documents]
                if usable:
                    target_level = level
                    break
        if target_level is None:
            return [], None, ["navigation has no targets in parsed spine documents"]
        chosen_usable = [entry for entry in by_level.get(target_level, []) if entry.path in documents]
        deeper = [entry for entry in flat if entry.level > target_level and entry.path in documents]
        if len(chosen_usable) <= 3 and len(deeper) >= max(6, len(chosen_usable) * 4):
            deeper_levels = sorted(
                {
                    entry.level
                    for entry in deeper
                    if len([item for item in deeper if item.level == entry.level]) >= 2
                }
            )
            if deeper_levels:
                warnings.append(
                    f"navigation level {target_level} appears to be a part-level wrapper; "
                    f"using level {deeper_levels[0]}"
                )
                target_level = deeper_levels[0]
    selected = [
        entry
        for entry in flat
        if entry.level == target_level and entry.path in documents
    ]
    return selected, target_level, warnings


def _segment_chapters(
    package: OpfPackage,
    navigation: NavigationData,
    documents: dict[str, ParsedDocument],
    config: AppConfig,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    warnings: list[str] = []
    docs_without_nodes = [
        path for path, document in documents.items() if not document.nodes
    ]
    units, structure_report, boundaries = assess_navigation(
        navigation.entries, documents, navigation.source
    )
    units = deduplicate_units(units)
    formal_units = [unit for unit in units if unit.is_formal]
    specs: list[dict[str, Any]] = []
    method = "SPINE_HEADING_FALLBACK"
    structured_units = len(units) >= 2 and any(
        not unit.is_formal for unit in units
    )
    if len(formal_units) >= 2 or structured_units:
        specs = _specs_from_units(units, boundaries, documents, warnings)
        method = "NAVIGATION_STRUCTURE"
    else:
        warnings.append(
            "navigation produced no reliable formal chapter units; using spine/heading fallback"
        )
        specs = _specs_from_spine(package, documents, warnings)

    excluded = [
        item
        for item in structure_report
        if not item.get("keep_as_chapter")
        and item.get("classification") not in {"NAV_ALIAS", "UNKNOWN"}
    ]
    structure = {
        "model": "STRUCTURE_V1",
        "nav_source": navigation.source,
        "node_count": len(structure_report),
        "formal_unit_count": sum(1 for unit in units if unit.is_formal),
        "kept_unit_count": len(units),
        "excluded_node_count": len(excluded),
        "excluded_nodes": excluded,
        "nodes": structure_report,
    }
    if not specs:
        raise EpubParseError("chapter segmentation produced no non-empty chapters")
    return specs, {
        "method": method,
        "selected_level": None,
        "docs_without_nodes": docs_without_nodes,
        "warnings": warnings,
        "structure": structure,
    }


def _specs_from_units(
    units: list[StructureUnit],
    boundaries: list[tuple[int, int]],
    documents: dict[str, ParsedDocument],
    warnings: list[str],
) -> list[dict[str, Any]]:
    all_docs = sorted(documents.values(), key=lambda item: item.spine_index)
    if not all_docs:
        return []
    first_key = (all_docs[0].spine_index, -1)
    specs: list[dict[str, Any]] = []
    first_start_key = min(units[0].start_key, boundaries[0] if boundaries else units[0].start_key)
    if first_start_key > first_key:
        front_nodes = _nodes_between(documents, first_key, first_start_key)
        substantive_front = [
            node
            for _document, node in front_nodes
            if node.node_type
            not in {
                "CHAPTER_TITLE",
                "SECTION_HEADING",
                "IMAGE",
                "DECORATIVE_TEXT",
                "HEADER_FOOTER",
            }
        ]
        if substantive_front:
            specs.append(
                {
                    "title": _title_for_nodes(front_nodes, "Front Matter"),
                    "nav_label": None,
                    "is_front_matter": True,
                    "structure_type": "FRONT_MATTER",
                    "structure_confidence": 0.5,
                    "structure_evidence": ["nodes_before_first_navigation_unit"],
                    "is_formal_chapter": False,
                    "part_label": None,
                    "toc_node_id": None,
                    "toc_label": None,
                    "nodes": front_nodes,
                }
            )
    for unit in units:
        end_key = next(
            (key for key in boundaries if key > unit.start_key),
            None,
        )
        nodes = _nodes_between(documents, unit.start_key, end_key)
        if not nodes:
            warnings.append(
                f"structure unit has no text nodes: {unit.entry.label!r} ({unit.entry.path})"
            )
            continue
        is_front = unit.classification in {"FRONT_MATTER", "BACK_MATTER"}
        specs.append(
            {
                "title": unit.entry.label
                or _title_for_nodes(nodes, f"Chapter {len(specs) + 1}"),
                "nav_label": unit.entry.label or None,
                "is_front_matter": is_front,
                "structure_type": unit.classification,
                "structure_confidence": unit.confidence,
                "structure_evidence": list(unit.evidence),
                "is_formal_chapter": unit.is_formal,
                "part_label": unit.part_label,
                "toc_node_id": unit.entry.toc_node_id,
                "toc_label": unit.entry.label,
                "nodes": nodes,
            }
        )
    return specs


def _specs_from_spine(
    package: OpfPackage,
    documents: dict[str, ParsedDocument],
    warnings: list[str],
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for document in sorted(documents.values(), key=lambda item: item.spine_index):
        if not document.nodes:
            continue
        h1_nodes = [
            node
            for node in document.nodes
            if node.node_type == "CHAPTER_TITLE" and node.element.tag == "h1"
        ]
        if len(h1_nodes) >= 2:
            for index, heading in enumerate(h1_nodes):
                start_order = heading.element_order
                if index == 0:
                    start_order = -1
                end_order = (
                    h1_nodes[index + 1].element_order if index + 1 < len(h1_nodes) else None
                )
                nodes = [
                    (document, node)
                    for node in document.nodes
                    if node.element_order >= start_order
                    and (end_order is None or node.element_order < end_order)
                ]
                if nodes:
                    title = normalize_text(heading.raw_text) or f"Chapter {len(specs) + 1}"
                    specs.append(
                        {
                            "title": title,
                            "nav_label": None,
                            "is_front_matter": False,
                            "structure_type": "CHAPTER",
                            "structure_confidence": 0.55,
                            "structure_evidence": ["spine_multiple_h1_fallback"],
                            "is_formal_chapter": True,
                            "part_label": None,
                            "toc_node_id": None,
                            "toc_label": None,
                            "nodes": nodes,
                        }
                    )
            continue
        node_pairs = [(document, node) for node in document.nodes]
        title = _title_for_nodes(node_pairs, posixpath.basename(document.path))
        front_matter = bool(
            not h1_nodes
            and any(
                token in title.casefold()
                for token in ("cover", "title page", "copyright", "contents")
            )
        )
        specs.append(
            {
                "title": title,
                "nav_label": None,
                "is_front_matter": front_matter,
                "structure_type": "FRONT_MATTER" if front_matter else "CHAPTER",
                "structure_confidence": 0.45,
                "structure_evidence": ["spine_document_fallback"],
                "is_formal_chapter": not front_matter,
                "part_label": None,
                "toc_node_id": None,
                "toc_label": None,
                "nodes": node_pairs,
            }
        )
    return specs


def _nodes_between(
    documents: dict[str, ParsedDocument],
    start: tuple[int, int],
    end: tuple[int, int] | None,
) -> list[tuple[ParsedDocument, RawNode]]:
    result: list[tuple[ParsedDocument, RawNode]] = []
    for document in sorted(documents.values(), key=lambda item: item.spine_index):
        for node in document.nodes:
            key = (document.spine_index, node.element_order)
            if key < start:
                continue
            if end is not None and key >= end:
                return result
            result.append((document, node))
    return result


def _title_for_nodes(nodes: list[Any], fallback: str) -> str:
    def raw_node(item: Any) -> RawNode:
        return item[1] if isinstance(item, tuple) else item

    for item in nodes:
        node = raw_node(item)
        if node.node_type in {"CHAPTER_TITLE", "SECTION_HEADING"}:
            title = normalize_text(node.raw_text)
            if title:
                return title[:300]
    for item in nodes:
        node = raw_node(item)
        title = normalize_text(node.raw_text)
        if title:
            return title[:120]
    return fallback


def _build_chapters(
    side: str,
    book_id: str,
    chapter_specs: list[dict[str, Any]],
    documents: dict[str, ParsedDocument],
) -> list[Chapter]:
    chapters: list[Chapter] = []
    for ordinal, spec in enumerate(chapter_specs, start=1):
        chapter_id = make_chapter_id(side, ordinal)  # side is Literal at runtime
        paragraphs: list[Paragraph] = []
        for node_index, (document, raw_node) in enumerate(spec["nodes"], start=1):
            paragraph_id = make_paragraph_id(chapter_id, node_index)
            xpath = document.xpath_for(raw_node.element)
            parent = raw_node.element.getparent()
            ancestors = []
            current = parent
            while current is not None:
                if isinstance(current.tag, str):
                    ancestors.append(str(current.tag))
                current = current.getparent()
            ancestors.reverse()
            location = ParagraphLocation(
                epub_path=document.path,
                spine_index=document.spine_index,
                dom_xpath=xpath,
                text_sha256=sha256_text(raw_node.raw_text),
                text_mode=raw_node.text_mode,
                cfi=None,
                parent_tag=str(parent.tag) if parent is not None and isinstance(parent.tag, str) else None,
                ancestor_tags=ancestors,
                element_id=raw_node.element_id,
                attributes=dict(raw_node.attributes),
            )
            paragraphs.append(
                Paragraph(
                    paragraph_id=paragraph_id,
                    chapter_id=chapter_id,
                    node_type=raw_node.node_type,
                    raw_text=raw_node.raw_text,
                    normalized_text=normalize_text(raw_node.raw_text),
                    source_location=location,
                    ordinal=node_index,
                    footnote_refs=list(raw_node.footnote_refs),
                )
            )
        if not paragraphs:
            continue
        source_files = list(dict.fromkeys(item[0].path for item in spec["nodes"]))
        spine_indices = list(
            dict.fromkeys(item[0].spine_index for item in spec["nodes"])
        )
        chapters.append(
            Chapter(
                chapter_id=chapter_id,
                side=side,
                book_id=book_id,
                ordinal=ordinal,
                title=normalize_text(spec["title"]) or f"Chapter {ordinal}",
                nav_label=spec.get("nav_label"),
                source_files=source_files,
                spine_indices=spine_indices,
                paragraphs=paragraphs,
                footnote_links=[],
                extraction_warnings=[],
                is_front_matter=bool(spec.get("is_front_matter", False)),
                structure_type=str(spec.get("structure_type", "CHAPTER")),
                structure_confidence=float(spec.get("structure_confidence", 0.5)),
                structure_evidence=list(spec.get("structure_evidence", [])),
                is_formal_chapter=bool(spec.get("is_formal_chapter", True)),
                part_label=spec.get("part_label"),
                toc_node_id=spec.get("toc_node_id"),
                toc_label=spec.get("toc_label"),
            )
        )
    # Renumber after any unexpected empty spec so IDs remain contiguous and
    # chapter IDs still match the physical ordinal.
    for index, chapter in enumerate(chapters, start=1):
        if chapter.ordinal == index:
            continue
        old_chapter_id = chapter.chapter_id
        new_chapter_id = make_chapter_id(side, index)  # type: ignore[arg-type]
        chapter.chapter_id = new_chapter_id
        chapter.ordinal = index
        for paragraph_index, paragraph in enumerate(chapter.paragraphs, start=1):
            paragraph.chapter_id = new_chapter_id
            paragraph.paragraph_id = make_paragraph_id(new_chapter_id, paragraph_index)
        LOGGER.warning("renumbered chapter %s to %s", old_chapter_id, new_chapter_id)
    return chapters


def _is_descendant(element: Any, ancestor: Any) -> bool:
    current = element
    while current is not None:
        if current is ancestor:
            return True
        current = current.getparent()
    return False


def _resolve_footnote_links(
    chapters: list[Chapter],
    documents: dict[str, ParsedDocument],
) -> None:
    """Resolve same-archive footnote targets without changing paragraph text."""

    entries_by_path: dict[str, list[tuple[int, str, Any]]] = {}
    element_to_paragraph: dict[tuple[str, int], str] = {}
    for chapter in chapters:
        for paragraph in chapter.paragraphs:
            path = paragraph.source_location.epub_path
            document = documents.get(path)
            if document is None:
                continue
            try:
                matches = document.element_tree.xpath(paragraph.source_location.dom_xpath)
            except etree.XPathError:
                matches = []
            if len(matches) != 1:
                continue
            element = matches[0]
            order = document.element_order.get(element, 0)
            entries_by_path.setdefault(path, []).append(
                (order, paragraph.paragraph_id, element)
            )
            element_to_paragraph.setdefault((path, id(element)), paragraph.paragraph_id)

    chapter_by_id = {chapter.chapter_id: chapter for chapter in chapters}
    for chapter in chapters:
        for paragraph in chapter.paragraphs:
            for ref in paragraph.footnote_refs:
                target_path = ref.get("target_path")
                fragment = ref.get("target_fragment")
                target_paragraph_id = None
                status = "UNRESOLVED"
                if target_path in documents and fragment:
                    target_document = documents[target_path]
                    target_element = target_document.id_to_element.get(fragment)
                    if target_element is not None:
                        target_paragraph_id = element_to_paragraph.get(
                            (target_path, id(target_element))
                        )
                        if target_paragraph_id is None:
                            candidates = [
                                (order, paragraph_id)
                                for order, paragraph_id, element in entries_by_path.get(
                                    target_path, []
                                )
                                if _is_descendant(element, target_element)
                                or _is_descendant(target_element, element)
                            ]
                            if candidates:
                                candidates.sort(key=lambda item: item[0])
                                target_paragraph_id = candidates[0][1]
                        if target_paragraph_id:
                            status = "RESOLVED"
                link = {
                    "ref_paragraph_id": paragraph.paragraph_id,
                    "href": ref.get("href"),
                    "target_path": target_path,
                    "target_fragment": fragment,
                    "target_paragraph_id": target_paragraph_id,
                    "status": status,
                }
                destination = chapter_by_id[paragraph.chapter_id]
                destination.footnote_links.append(link)
                if status != "RESOLVED":
                    destination.extraction_warnings.append(
                        f"unresolved footnote reference in {paragraph.paragraph_id}: "
                        f"{ref.get('href')}"
                    )
