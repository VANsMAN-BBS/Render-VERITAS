"""Content-region and structural-unit analysis for the v2 shadow pipeline.

This module is additive. It reads the imported EPUB copies and existing extracted
paragraph records, then writes only under ``alignment/v2``. Legacy alignment files
and extracted chapter JSON are never modified.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, OrderedDict
from dataclasses import field
from pathlib import Path
from typing import Any, Iterable

from ..config import AppConfig, Project
from ..epub.container import EpubArchive, EpubLimits
from ..epub.reader import load_book, load_chapters
from ..epub.xhtml_parser import ParsedDocument, parse_xhtml_document
from ..models.book import Book
from ..models.chapter import Chapter
from ..models.paragraph import Paragraph
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from ..utils.text import normalize_text
from .models import (
    ChapterRegion,
    Region,
    RegionAssignment,
    RegionMap,
    StructuralUnit,
    StructureType,
)

LOGGER = logging.getLogger(__name__)

_NUMBERED_EN_RE = re.compile(r"\bchapter\s+([0-9]{1,4})\b", re.IGNORECASE)
_NUMBERED_ZH_RE = re.compile(r"^\s*第\s*([0-9]{1,4})\s*[章节回]?\s*$")
_NUMBER_ONLY_RE = re.compile(r"^\s*([0-9]{1,4})\s*[.、]?\s*$")
_FRONT_MARKERS = (
    "cover",
    "title page",
    "copyright",
    "contents",
    "cip",
    "recommend",
    "preface",
    "foreword",
    "introduction",
    "版权",
    "目录",
    "编目",
    "推荐",
    "序言",
    "前言",
    "引言",
    "扉页",
)
_BACK_MARKERS = (
    "historical note",
    "afterword",
    "appendix",
    "notes",
    "附录",
    "后记",
    "尾注",
    "历史",
)
_SENTENCE_END = re.compile(r"[.!?。！？；;：:…]+[\"'”’]?\s*$")
_QUOTE_START = re.compile(r"^\s*(?:\"|“|‘|'|——)")
_QUOTE_END = re.compile(r"(?:\"|”|’|')\s*$")


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _chapter_number(chapter: Chapter) -> int | None:
    for value in (chapter.title, chapter.nav_label or ""):
        text = normalize_text(value)
        for pattern in (_NUMBERED_EN_RE, _NUMBERED_ZH_RE, _NUMBER_ONLY_RE):
            match = pattern.search(text)
            if match:
                try:
                    return int(match.group(1))
                except ValueError:
                    continue
    return None


def _title_has_marker(title: str, markers: tuple[str, ...]) -> bool:
    folded = normalize_text(title).casefold()
    return any(marker in folded for marker in markers)


def _classify_chapters(chapters: list[Chapter]) -> dict[str, ChapterRegion]:
    ordered = sorted(chapters, key=lambda item: item.ordinal)
    numbers = {chapter.chapter_id: _chapter_number(chapter) for chapter in ordered}
    numeric_ordinals = [chapter.ordinal for chapter in ordered if numbers[chapter.chapter_id] is not None]
    first_number = min(numeric_ordinals) if numeric_ordinals else None
    last_number = max(numeric_ordinals) if numeric_ordinals else None
    regions: dict[str, ChapterRegion] = {}
    for chapter in ordered:
        title = chapter.title
        number = numbers[chapter.chapter_id]
        primary = Region.BODY_TEXT
        confidence = 0.75
        reason = "no explicit front/back marker"
        numbered_body = number is not None
        if chapter.is_front_matter:
            primary = Region.FRONT_MATTER
            confidence = 0.95
            reason = "extractor_front_matter_flag"
        elif first_number is not None and chapter.ordinal < first_number:
            primary = Region.FRONT_MATTER
            confidence = 0.97
            reason = "before_first_numbered_body_chapter"
        elif last_number is not None and chapter.ordinal > last_number:
            primary = Region.APPENDIX if _title_has_marker(title, ("historical note", "appendix", "附录", "后记")) else Region.BACK_MATTER
            confidence = 0.90
            reason = "after_last_numbered_body_chapter"
        elif _title_has_marker(title, _FRONT_MARKERS):
            primary = Region.FRONT_MATTER
            confidence = 0.82
            reason = "front_matter_title_marker"
        elif _title_has_marker(title, _BACK_MARKERS):
            primary = Region.APPENDIX if _title_has_marker(title, ("historical note", "appendix", "附录", "后记")) else Region.BACK_MATTER
            confidence = 0.82
            reason = "back_matter_title_marker"
        elif first_number is None and last_number is None:
            primary = Region.BODY_TEXT
            confidence = 0.55
            reason = "no numbered chapter sequence; body assumed with review"
        regions[chapter.chapter_id] = ChapterRegion(
            chapter_id=chapter.chapter_id,
            side=chapter.side,
            primary_region=primary,
            body_eligible=primary == Region.BODY_TEXT,
            numbered_body=numbered_body,
            confidence=confidence,
            reason=reason,
            title=title,
            notes_present=False,
            structural_review=confidence < 0.70,
        )
    return regions


def _parse_document(
    archive: EpubArchive,
    chapter: Chapter,
    paragraph: Paragraph,
    cache: dict[str, ParsedDocument],
    max_xml_bytes: int,
) -> ParsedDocument:
    path = paragraph.source_location.epub_path
    if path in cache:
        return cache[path]
    data = archive.read_bytes(path, max_bytes=max_xml_bytes)
    parsed = parse_xhtml_document(
        data,
        path,
        paragraph.source_location.spine_index,
        allow_html_fallback=False,
        max_bytes=max_xml_bytes,
    )
    cache[path] = parsed
    return parsed


def _element_for(parsed: ParsedDocument, xpath: str) -> Any:
    matches = parsed.element_tree.xpath(xpath)
    if len(matches) != 1:
        raise ValueError(f"XPath {xpath!r} in {parsed.path} matched {len(matches)} nodes")
    return matches[0]


def _chain(element: Any) -> list[Any]:
    result = []
    current = element
    while current is not None:
        if isinstance(current.tag, str):
            result.append(current)
        current = current.getparent()
    return list(reversed(result))


def _attribute_tokens(elements: Iterable[Any]) -> set[str]:
    tokens: set[str] = set()
    for element in elements:
        for key in ("class", "role", "data-epub-type"):
            value = element.get(key)
            if value:
                tokens.update(part.strip().lower() for part in re.split(r"[\s,]+", value) if part.strip())
    return tokens


def _nearest(elements: list[Any], names: set[str]) -> Any | None:
    for element in reversed(elements):
        if isinstance(element.tag, str) and element.tag in names:
            return element
    return None


def _node_dom_metadata(parsed: ParsedDocument, paragraph: Paragraph) -> dict[str, Any]:
    element = _element_for(parsed, paragraph.source_location.dom_xpath)
    chain = _chain(element)
    table = _nearest(chain, {"table"})
    list_element = _nearest(chain, {"ul", "ol", "dl"})
    blockquote = _nearest(chain, {"blockquote"})
    figure = _nearest(chain, {"figure"})
    pre = _nearest(chain, {"pre"})
    tokens = _attribute_tokens(chain)
    tree = parsed.element_tree
    explicit: tuple[str, str, dict[str, Any], float, str] | None = None
    if table is not None:
        rows = [ancestor for ancestor in chain if isinstance(ancestor.tag, str) and ancestor.tag == "tr"]
        cells = [ancestor for ancestor in chain if isinstance(ancestor.tag, str) and ancestor.tag in {"td", "th"}]
        row_index = None
        if rows:
            all_rows = [item for item in table.iter() if isinstance(item.tag, str) and item.tag == "tr"]
            try:
                row_index = all_rows.index(rows[-1]) + 1
            except ValueError:
                row_index = None
        col_index = None
        if cells:
            parent = cells[-1].getparent()
            if parent is not None:
                siblings = [item for item in parent if isinstance(item.tag, str) and item.tag in {"td", "th"}]
                try:
                    col_index = siblings.index(cells[-1]) + 1
                except ValueError:
                    col_index = None
        explicit = (
            StructureType.TABLE,
            f"TABLE:{tree.getpath(table)}",
            {
                "dom_tag": "table",
                "row_index": row_index,
                "column_index": col_index,
                "cell_tag": cells[-1].tag if cells else None,
            },
            0.95,
            "DOM_TABLE",
        )
    elif list_element is not None:
        list_ancestors = [
            item for item in chain if isinstance(item.tag, str) and item.tag in {"ul", "ol", "dl"}
        ]
        list_tag = list_element.tag
        explicit = (
            StructureType.LIST,
            f"LIST:{tree.getpath(list_element)}",
            {
                "dom_tag": list_tag,
                "list_style": list_tag,
                "list_depth": len(list_ancestors),
            },
            0.92,
            "DOM_LIST",
        )
    elif blockquote is not None:
        explicit = (
            StructureType.BLOCKQUOTE,
            f"BLOCKQUOTE:{tree.getpath(blockquote)}",
            {
                "dom_tag": "blockquote",
                "class": blockquote.get("class"),
            },
            0.85,
            "DOM_BLOCKQUOTE",
        )
    elif figure is not None and paragraph.node_type in {"IMAGE", "FIGURE_CAPTION"}:
        explicit = (
            StructureType.IMAGE_CAPTION,
            f"IMAGE:{tree.getpath(figure)}",
            {"dom_tag": "figure"},
            0.90,
            "DOM_FIGURE",
        )
    elif pre is not None:
        explicit = (
            StructureType.PREFORMATTED,
            f"PREFORMATTED:{tree.getpath(pre)}",
            {"dom_tag": "pre"},
            0.90,
            "DOM_PREFORMATTED",
        )
    return {
        "chain": chain,
        "tokens": tokens,
        "explicit": explicit,
        "class_text": " ".join((item.get("class") or "") for item in chain).lower(),
        "epub_type_text": " ".join((item.get("data-epub-type") or "") for item in chain).lower(),
    }


def _is_note_heading(text: str, patterns: list[str]) -> bool:
    value = normalize_text(text).casefold()
    if not value or len(value) > 40:
        return False
    for pattern in patterns:
        folded = normalize_text(pattern).casefold()
        if value == folded or value.startswith(folded + "：") or value.startswith(folded + ":"):
            return True
    return False


def _detect_note_range(
    nodes: list[Paragraph],
    patterns: list[str],
) -> tuple[int, str] | None:
    if not nodes:
        return None
    candidate = None
    for index, paragraph in enumerate(nodes):
        if index < max(1, int(len(nodes) * 0.65)):
            continue
        if _is_note_heading(paragraph.normalized_text, patterns):
            candidate = index
            break
    footnote_indices = [i for i, p in enumerate(nodes) if p.node_type in {"FOOTNOTE", "ENDNOTE"}]
    if candidate is None and footnote_indices:
        candidate = min(footnote_indices)
        if candidate > 0 and _is_note_heading(nodes[candidate - 1].normalized_text, patterns):
            candidate -= 1
    if candidate is None:
        return None
    remaining = len(nodes) - candidate
    if remaining > max(30, int(len(nodes) * 0.25)):
        return None
    text = " ".join(p.normalized_text for p in nodes[candidate : candidate + 3]).casefold()
    region = Region.ENDNOTE if any(token in text for token in ("尾注", "endnote", "end note")) else Region.FOOTNOTE
    return candidate, region


def _find_implicit_table_ranges(
    nodes: list[Paragraph],
    patterns: list[str],
    max_short_len: int = 120,
) -> list[tuple[int, int, str]]:
    ranges: list[tuple[int, int, str]] = []
    headings = {normalize_text(pattern).casefold() for pattern in patterns}
    index = 0
    while index < len(nodes):
        text = normalize_text(nodes[index].normalized_text).casefold()
        if text not in headings:
            index += 1
            continue
        end = index + 1
        while end < len(nodes):
            candidate = nodes[end]
            if candidate.node_type in {"CHAPTER_TITLE", "SECTION_HEADING"}:
                break
            if _is_note_heading(candidate.normalized_text, patterns):
                break
            if len(candidate.normalized_text) > max_short_len:
                break
            if end - index > 60:
                break
            end += 1
        if end - index >= 2:
            ranges.append((index, end, "TABLE_HEADING_SHORT_RUN"))
            index = end
        else:
            index += 1
    return ranges


def _poetry_run(
    nodes: list[Paragraph],
    start: int,
    assigned: set[int],
    min_run: int,
    max_line_chars: int,
    config_confidence: float,
) -> tuple[int, int, float] | None:
    if start in assigned:
        return None
    first = nodes[start]
    if first.node_type not in {"BODY_PARAGRAPH", "BLOCKQUOTE"}:
        return None
    if len(first.normalized_text) > max_line_chars:
        return None
    if _QUOTE_START.search(first.normalized_text) and _QUOTE_END.search(first.normalized_text):
        return None
    end = start
    while end < len(nodes):
        paragraph = nodes[end]
        if end in assigned:
            break
        if paragraph.node_type not in {"BODY_PARAGRAPH", "BLOCKQUOTE"}:
            break
        text = paragraph.normalized_text
        if len(text) > max_line_chars:
            break
        if _QUOTE_START.search(text) and _QUOTE_END.search(text):
            break
        end += 1
    run = end - start
    if run < min_run:
        return None
    texts = [nodes[i].normalized_text for i in range(start, end)]
    no_terminal = sum(1 for text in texts if not _SENTENCE_END.search(text))
    previous_long = start > 0 and len(nodes[start - 1].normalized_text) > 150
    next_long = end < len(nodes) and len(nodes[end].normalized_text) > 150
    if run < 3 and not (run >= 2 and no_terminal == run and (previous_long or next_long)):
        return None
    # Do not mistake ordinary short narrative/dialogue for verse. Poetry-like
    # runs must be predominantly unpunctuated at line ends.
    if no_terminal / run < 0.50:
        return None
    confidence = config_confidence + min(0.15, 0.02 * run)
    if no_terminal == run:
        confidence += 0.08
    return start, end, min(confidence, 0.92)


def _build_assignment(
    paragraph: Paragraph,
    chapter_id: str,
    side: str,
    region: str,
    confidence: float,
    reason: str,
    structure_id: str | None = None,
    structure_type: str = StructureType.PROSE,
    role: str | None = None,
    order: int | None = None,
    body_eligible: bool = False,
    structural_review: bool = False,
    hints: list[str] | None = None,
) -> RegionAssignment:
    return RegionAssignment(
        paragraph_id=paragraph.paragraph_id,
        chapter_id=chapter_id,
        side=side,
        region=region,
        region_confidence=confidence,
        region_reason=reason,
        structure_id=structure_id,
        structure_type=structure_type,
        structure_role=role,
        order_in_structure=order,
        body_eligible=body_eligible,
        structural_review=structural_review,
        hints=list(hints or []),
    )


def analyze_chapter_regions(
    project: Project,
    config: AppConfig,
    side: str,
    chapter: Chapter,
    book: Book,
    *,
    archive: EpubArchive | None = None,
    parsed_cache: dict[str, ParsedDocument] | None = None,
    chapter_region: ChapterRegion | None = None,
) -> RegionMap:
    patterns = list(config.get("v2_alignment.regions.note_heading_patterns", []))
    table_patterns = list(config.get("v2_alignment.regions.table_heading_patterns", []))
    min_run = int(config.get("v2_alignment.regions.poetry_min_run", 2))
    max_line = int(config.get("v2_alignment.regions.poetry_max_line_chars", 80))
    candidate_conf = float(config.get("v2_alignment.regions.poetry_candidate_confidence", 0.55))
    max_xml = int(config.get("epub.max_xml_bytes", 33_554_432))
    primary = chapter_region or _classify_chapters([chapter])[chapter.chapter_id]
    # Work on a copy so callers can reuse a book-level classification.
    chapter_region = ChapterRegion(
        chapter_id=primary.chapter_id,
        side=primary.side,
        primary_region=primary.primary_region,
        body_eligible=primary.body_eligible,
        numbered_body=primary.numbered_body,
        confidence=primary.confidence,
        reason=primary.reason,
        title=primary.title,
        notes_present=primary.notes_present,
        structural_review=primary.structural_review,
    )
    notes = _detect_note_range(chapter.paragraphs, patterns) if primary.body_eligible else None
    note_start = notes[0] if notes else None
    note_region = notes[1] if notes else Region.FOOTNOTE
    if notes:
        chapter_region.notes_present = True

    assignments: dict[str, RegionAssignment] = {}
    # Nodes in non-body chapters are classified as their primary region.
    if not primary.body_eligible:
        for paragraph in chapter.paragraphs:
            assignments[paragraph.paragraph_id] = _build_assignment(
                paragraph,
                chapter.chapter_id,
                side,
                primary.primary_region,
                primary.confidence,
                primary.reason,
                body_eligible=False,
                structural_review=primary.structural_review,
            )
        return RegionMap(
            book_id=book.book_id,
            side=side,
            chapter_id=chapter.chapter_id,
            chapter=chapter_region,
            assignments=assignments,
            structures=[],
            schema_version=config.versions["schema_version"],
            region_schema_version=config.versions.get("region_schema_version", "1.0.0"),
        )

    if archive is None:
        raise ValueError("archive is required for body chapter region analysis")
    cache = parsed_cache if parsed_cache is not None else {}
    dom_meta: dict[str, dict[str, Any]] = {}
    for paragraph in chapter.paragraphs:
        try:
            parsed = _parse_document(archive, chapter, paragraph, cache, max_xml)
            dom_meta[paragraph.paragraph_id] = _node_dom_metadata(parsed, paragraph)
        except (ValueError, OSError) as exc:
            raise ValueError(
                f"cannot resolve DOM for {paragraph.paragraph_id} in {chapter.chapter_id}: {exc}"
            ) from exc

    # Priority 1: chapter-end notes.
    note_indices: set[int] = set()
    if note_start is not None:
        note_indices = set(range(note_start, len(chapter.paragraphs)))
    # Priority 2: implicit table/roster run, including a matching heading.
    implicit_table_indices: dict[int, tuple[int, int, str]] = {}
    for start, end, method in _find_implicit_table_ranges(chapter.paragraphs, table_patterns):
        for index in range(start, end):
            if index not in note_indices:
                implicit_table_indices[index] = (start, end, method)

    # Priority 3: explicit DOM structure. Determine first, then materialize in
    # document order so structure IDs are stable.
    explicit_by_index: dict[int, tuple[str, str, dict[str, Any], float, str]] = {}
    for index, paragraph in enumerate(chapter.paragraphs):
        if index in note_indices or index in implicit_table_indices:
            continue
        meta = dom_meta[paragraph.paragraph_id]
        explicit = meta.get("explicit")
        if explicit is not None:
            explicit_by_index[index] = explicit

    # Priority 4: poetry runs over remaining plain prose nodes.
    assigned_indices = set(note_indices) | set(implicit_table_indices) | set(explicit_by_index)
    poetry_runs: dict[int, tuple[int, int, float]] = {}
    index = 0
    while index < len(chapter.paragraphs):
        if index in assigned_indices:
            index += 1
            continue
        run = _poetry_run(chapter.paragraphs, index, assigned_indices, min_run, max_line, candidate_conf)
        if run is None:
            index += 1
            continue
        start, end, confidence = run
        for item in range(start, end):
            if item not in assigned_indices:
                poetry_runs[item] = run
        assigned_indices.update(range(start, end))
        index = end

    # Build structural groups in first-appearance order.
    group_for_index: dict[int, tuple[str, str, str, float, str, dict[str, Any]]] = {}
    counters: Counter[str] = Counter()

    def next_structure_id(prefix: str, occurrence_key: str) -> str:
        counters[prefix] += 1
        return f"{prefix}_{chapter.chapter_id}_{counters[prefix]:03d}"

    note_unit_id = None
    if note_start is not None:
        note_unit_id = next_structure_id("NOTE", "note")
        for index in range(note_start, len(chapter.paragraphs)):
            group_for_index[index] = (
                note_unit_id,
                note_region,
                StructureType.NOTE_GROUP,
                0.96,
                "TAIL_NOTE_SECTION",
                {},
            )
    # Implicit table ranges (one unit per range).
    range_ids: dict[tuple[int, int], str] = {}
    for index, (start, end, method) in sorted(implicit_table_indices.items()):
        key = (start, end)
        if key not in range_ids:
            range_ids[key] = next_structure_id("TBL", f"{start}:{end}")
        for offset, item in enumerate(range(start, end)):
            if item in note_indices:
                continue
            group_for_index[item] = (
                range_ids[key],
                Region.TABLE,
                StructureType.TABLE,
                0.88,
                method,
                {"dom_tag": None, "row_count": end - start, "column_count": 1},
            )
    # Explicit DOM structures.
    explicit_ids: dict[str, str] = {}
    for index, explicit in sorted(explicit_by_index.items()):
        struct_type, key, container, confidence, method = explicit
        if key not in explicit_ids:
            prefix = {
                StructureType.TABLE: "TBL",
                StructureType.LIST: "LST",
                StructureType.BLOCKQUOTE: "BQT",
                StructureType.IMAGE_CAPTION: "IMG",
                StructureType.PREFORMATTED: "PRE",
            }.get(struct_type, "STR")
            explicit_ids[key] = next_structure_id(prefix, key)
        group_for_index[index] = (
            explicit_ids[key],
            {
                StructureType.TABLE: Region.TABLE,
                StructureType.LIST: Region.LIST,
                StructureType.BLOCKQUOTE: Region.BLOCKQUOTE,
                StructureType.IMAGE_CAPTION: Region.IMAGE_CAPTION,
                StructureType.PREFORMATTED: Region.UNCLASSIFIED_CONTENT,
            }.get(struct_type, Region.UNCLASSIFIED_CONTENT),
            struct_type,
            confidence,
            method,
            container,
        )
    # Poetry.
    poetry_ids: dict[tuple[int, int], str] = {}
    for index, run in sorted(poetry_runs.items()):
        start, end, confidence = run
        if (start, end) not in poetry_ids:
            poetry_ids[(start, end)] = next_structure_id("POE", f"{start}:{end}")
        group_for_index[index] = (
            poetry_ids[(start, end)],
            Region.POETRY,
            StructureType.POETRY,
            confidence,
            "SHORT_LINE_RUN",
            {"line_count": end - start, "structure_confidence": confidence},
        )

    # Remaining nodes.
    for index, paragraph in enumerate(chapter.paragraphs):
        if index in group_for_index:
            continue
        if paragraph.node_type in {"IMAGE", "FIGURE_CAPTION"}:
            group_for_index[index] = (
                next_structure_id("IMG", f"{index}"),
                Region.IMAGE_CAPTION,
                StructureType.IMAGE_CAPTION,
                0.85,
                "NODE_TYPE_IMAGE",
                {},
            )
        elif paragraph.node_type in {"HEADER_FOOTER", "DECORATIVE_TEXT"}:
            group_for_index[index] = (
                None,
                Region.HEADER_FOOTER if paragraph.node_type == "HEADER_FOOTER" else Region.DECORATIVE,
                StructureType.PROSE,
                0.90,
                "NON_BODY_NODE",
                {},
            )
        elif paragraph.node_type == "UNCLASSIFIED_CONTENT":
            group_for_index[index] = (
                None,
                Region.UNCLASSIFIED_CONTENT,
                StructureType.UNKNOWN,
                0.55,
                "UNCLASSIFIED_CONTENT",
                {},
            )
        else:
            group_for_index[index] = (
                None,
                Region.BODY_TEXT,
                StructureType.PROSE,
                0.90,
                "DEFAULT_BODY_TEXT",
                {},
            )

    # Build assignments and units.
    groups: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
    for index, paragraph in enumerate(chapter.paragraphs):
        structure_id, region, structure_type, confidence, method, container = group_for_index[index]
        is_structural = structure_id is not None
        if structure_id is not None:
            group = groups.setdefault(
                structure_id,
                {
                    "chapter_id": chapter.chapter_id,
                    "side": side,
                    "region": region,
                    "structure_type": structure_type,
                    "confidence": confidence,
                    "detection_method": method,
                    "heading_paragraph_ids": [],
                    "ordered_paragraph_ids": [],
                    "container": dict(container),
                    "structural_warnings": [],
                },
            )
            group["ordered_paragraph_ids"].append(paragraph.paragraph_id)
            if (
                index == 0
                or _is_note_heading(paragraph.normalized_text, patterns)
                or paragraph.node_type in {"CHAPTER_TITLE", "SECTION_HEADING"}
                or (structure_type == StructureType.TABLE and not group["heading_paragraph_ids"])
            ):
                group["heading_paragraph_ids"].append(paragraph.paragraph_id)
        body_eligible = region == Region.BODY_TEXT and primary.body_eligible
        assignments[paragraph.paragraph_id] = _build_assignment(
            paragraph,
            chapter.chapter_id,
            side,
            region,
            confidence,
            method,
            structure_id=structure_id,
            structure_type=structure_type,
            role="HEADING" if (
                paragraph.node_type in {"CHAPTER_TITLE", "SECTION_HEADING"}
                or _is_note_heading(paragraph.normalized_text, patterns)
            ) else "BODY",
            order=len(groups[structure_id]["ordered_paragraph_ids"]) if structure_id else None,
            body_eligible=body_eligible,
            structural_review=(
                structure_type in {StructureType.POETRY_CANDIDATE, StructureType.UNKNOWN}
                or confidence < 0.60
            ),
            hints=[method],
        )

    units: list[StructuralUnit] = []
    for structure_id, group in groups.items():
        units.append(
            StructuralUnit(
                structure_id=structure_id,
                chapter_id=chapter.chapter_id,
                side=side,
                region=group["region"],
                structure_type=group["structure_type"],
                confidence=group["confidence"],
                detection_method=group["detection_method"],
                heading_paragraph_ids=list(dict.fromkeys(group["heading_paragraph_ids"])),
                ordered_paragraph_ids=list(group["ordered_paragraph_ids"]),
                container=dict(group["container"]),
                structural_warnings=list(group["structural_warnings"]),
            )
        )
    chapter_region.notes_present = bool(note_start is not None)
    chapter_region.structural_review = any(
        unit.structure_type in {StructureType.POETRY_CANDIDATE, StructureType.UNKNOWN}
        or unit.confidence < 0.55
        for unit in units
    )
    warnings = []
    if note_start is not None:
        warnings.append(
            f"note section detected from index {note_start} ({len(chapter.paragraphs) - note_start} nodes)"
        )
    if any(unit.structure_type == StructureType.TABLE and unit.detection_method != "DOM_TABLE" for unit in units):
        warnings.append("one or more table-like structural units were inferred from headings/short lines")
    return RegionMap(
        book_id=book.book_id,
        side=side,
        chapter_id=chapter.chapter_id,
        chapter=chapter_region,
        assignments=assignments,
        structures=units,
        schema_version=config.versions["schema_version"],
        region_schema_version=config.versions.get("region_schema_version", "1.0.0"),
        warnings=warnings,
    )


def build_region_maps(project: Project, config: AppConfig, *, persist: bool = True) -> dict[str, Any]:
    """Build v2 region/structure sidecars for all extracted chapters."""

    source_book = load_book(project, "source")
    target_book = load_book(project, "target")
    source_chapters = load_chapters(project, "source")
    target_chapters = load_chapters(project, "target")
    limits = EpubLimits.from_mapping(config.get("epub.limits", {}))
    max_xml = int(config.get("epub.max_xml_bytes", 33_554_432))
    results: dict[str, Any] = {"book_id": project.book_id, "source": {}, "target": {}, "warnings": []}
    for side, book, chapters, epub_path in (
        ("source", source_book, source_chapters, project.path.source_epub),
        ("target", target_book, target_chapters, project.path.target_epub),
    ):
        cache: dict[str, ParsedDocument] = {}
        ordered_chapters = sorted(chapters.values(), key=lambda item: item.ordinal)
        chapter_regions = _classify_chapters(ordered_chapters)
        with EpubArchive(epub_path, limits) as archive:
            for chapter in ordered_chapters:
                chapter_id = chapter.chapter_id
                region_map = analyze_chapter_regions(
                    project,
                    config,
                    side,
                    chapter,
                    book,
                    archive=archive,
                    parsed_cache=cache,
                    chapter_region=chapter_regions[chapter_id],
                )
                results[side][chapter_id] = region_map
                results["warnings"].extend(region_map.warnings)
                if persist:
                    ensure_dir(project.path.v2_regions_dir)
                    ensure_dir(project.path.v2_structures_dir)
                    atomic_write_json(
                        project.path.v2_region_file(side, chapter_id),
                        region_map.to_dict(),
                    )
                    atomic_write_json(
                        project.path.v2_structure_file(side, chapter_id),
                        {
                            "schema_version": config.versions["schema_version"],
                            "region_schema_version": config.versions.get("region_schema_version", "1.0.0"),
                            "book_id": project.book_id,
                            "chapter_id": chapter_id,
                            "side": side,
                            "structures": [unit.to_dict() for unit in region_map.structures],
                        },
                    )
    if persist:
        ensure_dir(project.path.v2_regions_dir)
        atomic_write_json(
            project.path.v2_regions_dir / "index.json",
            {
                "schema_version": config.versions["schema_version"],
                "region_schema_version": config.versions.get("region_schema_version", "1.0.0"),
                "book_id": project.book_id,
                "generated_at": _utc_now(),
                "chapters": {
                    side: {
                        chapter_id: {
                            "chapter": region_map.chapter.to_dict(),
                            "nodes": len(region_map.assignments),
                            "structural_units": len(region_map.structures),
                            "notes_present": region_map.chapter.notes_present,
                        }
                        for chapter_id, region_map in chapters.items()
                    }
                    for side, chapters in (("source", results["source"]), ("target", results["target"]))
                },
                "warnings": results["warnings"],
            },
        )
    return results


def load_region_map(project: Project, side: str, chapter_id: str) -> RegionMap:
    path = project.path.v2_region_file(side, chapter_id)
    if not path.exists():
        raise FileNotFoundError(f"v2 region map missing: {path}")
    data = read_json(path)
    from .models import ChapterRegion, RegionAssignment, StructuralUnit

    chapter = ChapterRegion(
        **{
            key: data["chapter"][key]
            for key in (
                "chapter_id",
                "side",
                "primary_region",
                "body_eligible",
                "numbered_body",
                "confidence",
                "reason",
                "title",
                "notes_present",
                "structural_review",
            )
        }
    )
    assignments = {
        key: RegionAssignment(
            paragraph_id=value["paragraph_id"],
            chapter_id=value["chapter_id"],
            side=value["side"],
            region=value["region"],
            region_confidence=value["region_confidence"],
            region_reason=value["region_reason"],
            structure_id=value.get("structure_id"),
            structure_type=value.get("structure_type", StructureType.PROSE),
            structure_role=value.get("structure_role"),
            order_in_structure=value.get("order_in_structure"),
            body_eligible=bool(value.get("body_eligible", False)),
            structural_review=bool(value.get("structural_review", False)),
            hints=list(value.get("hints", [])),
        )
        for key, value in data["assignments"].items()
    }
    structures = [
        StructuralUnit(
            structure_id=value["structure_id"],
            chapter_id=value["chapter_id"],
            side=value["side"],
            region=value["region"],
            structure_type=value["structure_type"],
            confidence=value["confidence"],
            detection_method=value["detection_method"],
            heading_paragraph_ids=list(value.get("heading_paragraph_ids", [])),
            ordered_paragraph_ids=list(value.get("ordered_paragraph_ids", [])),
            container=dict(value.get("container", {})),
            structural_warnings=list(value.get("structural_warnings", [])),
        )
        for value in data.get("structures", [])
    ]
    return RegionMap(
        book_id=data["book_id"],
        side=side,
        chapter_id=chapter_id,
        chapter=chapter,
        assignments=assignments,
        structures=structures,
        schema_version=data.get("schema_version", "1.0.0"),
        region_schema_version=data.get("region_schema_version", "1.0.0"),
        warnings=list(data.get("warnings", [])),
    )
