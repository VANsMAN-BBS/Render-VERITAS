"""Conservative TXT reader and segmenter for Stage 10."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models.book import Book, BookMetadata
from ..models.chapter import Chapter
from ..models.paragraph import Paragraph, ParagraphLocation
from ..utils.hashing import sha256_file, sha256_text
from ..utils.text import normalize_text

PARAGRAPH_RULE_VERSION = "TXT_LAYOUT_2"
CHAPTER_RULE_VERSION = "TXT_CONSERVATIVE_CHAPTER_2"
TXT_PARSER_VERSION = "stage20-txt-2"

_NUMBER_WORDS = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)"
)
_CHAPTER_CORE = (
    r"(?:chapter[ \t]+(?:[0-9]+|[ivxlcdm]+|" + _NUMBER_WORDS + r"(?:[ \t-]+" + _NUMBER_WORDS + r")?)"
    r"|第\s*[0-9一二三四五六七八九十百千]+\s*[章节回卷部篇]"
    r"|(?:序言|前言|序章|楔子|后记|尾声|附录)"
    r"|(?:prologue|epilogue|appendix|introduction|preface|foreword))"
)
_CHAPTER_WRAPPERS = (
    ("[", "]"),
    ("［", "］"),
    ("【", "】"),
    ("〔", "〕"),
    ("〖", "〗"),
    ("〈", "〉"),
    ("(", ")"),
    ("（", "）"),
)
_CHAPTER_WRAPPED = "|".join(
    re.escape(left)
    + r"[ \t\u3000]*"
    + _CHAPTER_CORE
    + r"[ \t\u3000]*"
    + re.escape(right)
    for left, right in _CHAPTER_WRAPPERS
)
_CHAPTER_PATTERN = re.compile(
    r"(?mi)^(?:"
    + _CHAPTER_CORE
    + r"|"
    + _CHAPTER_WRAPPED
    + r")[^\S\r\n]*[^\r\n]{0,80}$"
)

_INDENT_RE = re.compile(r"^[ \t\u3000\u00a0\u2000-\u200a\u202f\u205f]+")
_LIST_ITEM_RE = re.compile(
    r"^[ \t\u3000]*(?:[-*•·]|\d{1,3}[.)、]|[（(]\d{1,3}[)）])\s+"
)
_SENTENCE_END_CHARS = set(".!?…。！？\"'”’」』）)》")


class TxtError(RuntimeError):
    """Base TXT error."""


class TxtDecodingError(TxtError):
    """Raised when no reliable text encoding can be selected."""


class TxtParseError(TxtError):
    """Raised when TXT content cannot be segmented."""


@dataclass
class DecodedText:
    text: str
    encoding: str
    bom: bool
    size_bytes: int
    sha256: str
    newline_style: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class TextParagraph:
    text: str
    start: int
    end: int
    line_start: int
    line_end: int
    node_type: str = "BODY_PARAGRAPH"
    layout: str = "BLANK_LINE"


@dataclass
class TextChapter:
    title: str
    start: int
    end: int
    content_start: int
    method: str
    confidence: float
    paragraphs: list[TextParagraph] = field(default_factory=list)


def _newline_style(text: str) -> str:
    if "\r\n" in text:
        return "CRLF"
    if "\r" in text:
        return "CR"
    return "LF"


def _printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    printable = sum(1 for char in text if char.isprintable() or char in "\n\r\t")
    return printable / len(text)


def detect_encoding(data: bytes, explicit: str | None = None) -> tuple[str, bool, list[str]]:
    warnings: list[str] = []
    if explicit:
        return explicit, explicit.lower().replace("_", "-").startswith("utf-8-sig"), warnings
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig", True, warnings
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return "utf-16", True, warnings
    # UTF-16 without BOM: inspect NUL distribution before accepting UTF-8,
    # because ASCII-like UTF-16 bytes are technically valid UTF-8 (with NULs).
    if len(data) >= 4:
        even_nuls = data[::2].count(0)
        odd_nuls = data[1::2].count(0)
        half = max(1, len(data) // 2)
        candidates = []
        if odd_nuls / half > 0.25 and even_nuls / half < 0.05:
            candidates.append("utf-16-le")
        if even_nuls / half > 0.25 and odd_nuls / half < 0.05:
            candidates.append("utf-16-be")
        for candidate in candidates:
            try:
                decoded = data.decode(candidate, errors="strict")
            except UnicodeDecodeError:
                continue
            if _printable_ratio(decoded) >= 0.90:
                warnings.append(f"selected {candidate} by NUL-byte heuristic")
                return candidate, False, warnings
    try:
        data.decode("utf-8", errors="strict")
        return "utf-8", False, warnings
    except UnicodeDecodeError:
        pass
    raise TxtDecodingError(
        "could not reliably detect TXT encoding; pass an explicit encoding "
        "(for example utf-8, utf-8-sig, utf-16-le, utf-16-be)"
    )


def read_text_file(
    path: str | Path,
    *,
    encoding: str | None = None,
    max_bytes: int | None = None,
) -> DecodedText:
    source = Path(path)
    if not source.is_file():
        raise TxtParseError(f"TXT file not found: {source.name}")
    size = source.stat().st_size
    if max_bytes is not None and size > max_bytes:
        raise TxtParsingTooLarge(
            f"TXT file exceeds extracted-size limit: {size} > {max_bytes}"
        )
    data = source.read_bytes()
    selected, bom, warnings = detect_encoding(data, encoding)
    try:
        text = data.decode(selected, errors="strict")
    except (UnicodeDecodeError, LookupError) as exc:
        raise TxtDecodingError(f"cannot decode TXT as {selected}: {exc}") from exc
    if text.startswith("\ufeff"):
        text = text[1:]
    style = _newline_style(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return DecodedText(
        text=text,
        encoding=selected,
        bom=bom,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        newline_style=style,
        warnings=warnings,
    )


class TxtParsingTooLarge(TxtError):
    """Raised when TXT exceeds the configured extracted-size limit."""


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


@dataclass
class _PhysicalLine:
    text: str
    start: int
    end: int
    indented: bool
    list_item: bool


def _physical_lines(text: str) -> list[_PhysicalLine]:
    lines: list[_PhysicalLine] = []
    cursor = 0
    for raw in text.split("\n"):
        end = cursor + len(raw)
        if raw.strip():
            lines.append(
                _PhysicalLine(
                    text=raw,
                    start=cursor,
                    end=end,
                    indented=bool(_INDENT_RE.match(raw)),
                    list_item=bool(_LIST_ITEM_RE.match(raw)),
                )
            )
        cursor = end + 1
    return lines


def _group_blocks(lines: list[_PhysicalLine]) -> list[list[_PhysicalLine]]:
    blocks: list[list[_PhysicalLine]] = []
    current: list[_PhysicalLine] = []
    for line in lines:
        if current and line.start > current[-1].end + 1:
            blocks.append(current)
            current = []
        current.append(line)
    if current:
        blocks.append(current)
    return blocks


def _line_ends_sentence(value: str) -> bool:
    stripped = value.rstrip()
    return bool(stripped) and stripped[-1] in _SENTENCE_END_CHARS


def _cjk_ratio(values: list[str]) -> float:
    total = sum(len(value) for value in values)
    if not total:
        return 0.0
    cjk = sum(
        1
        for value in values
        for char in value
        if "\u3400" <= char <= "\u4dbf"
        or "\u4e00" <= char <= "\u9fff"
        or "\uf900" <= char <= "\ufaff"
    )
    return cjk / total


def _looks_like_wrapped_lines(lines: list[_PhysicalLine]) -> bool:
    values = [line.text.strip() for line in lines if line.text.strip()]
    lengths = [len(value) for value in values]
    if len(lengths) < 2:
        return False
    longest = max(lengths)
    if longest <= 0:
        return False
    # Hard-wrapped prose usually has many lines close to the same width and
    # most lines do not end at a sentence boundary. Short, varied lines are
    # much more likely to be real one-line paragraphs or dialogue.
    width_threshold = 30 if _cjk_ratio(values) >= 0.2 else 60
    near_longest = sum(1 for length in lengths if length >= longest * 0.85) / len(lengths)
    sentence_ratio = sum(1 for value in values if _line_ends_sentence(value)) / len(values)
    return (
        longest >= width_threshold
        and near_longest >= 0.55
        and sentence_ratio < 0.75
    )


def _looks_like_line_paragraphs(lines: list[_PhysicalLine]) -> bool:
    values = [line.text.strip() for line in lines if line.text.strip()]
    if len(values) <= 1:
        return False
    sentence_ratio = sum(1 for value in values if _line_ends_sentence(value)) / len(values)
    return sentence_ratio >= 0.75


def _group_by_marker(
    block: list[_PhysicalLine], is_marker
) -> list[list[_PhysicalLine]]:
    groups: list[list[_PhysicalLine]] = []
    current: list[_PhysicalLine] = []
    for line in block:
        if current and is_marker(line):
            groups.append(current)
            current = []
        current.append(line)
    if current:
        groups.append(current)
    return groups


def _choose_layout_strategy(
    lines: list[_PhysicalLine], blocks: list[list[_PhysicalLine]]
) -> str:
    indented = sum(1 for line in lines if line.indented)
    list_items = sum(1 for line in lines if line.list_item)
    if list_items >= 3 and list_items / len(lines) >= 0.5:
        return "LIST"
    if indented >= 3 and indented / len(lines) >= 0.5:
        return "INDENTED"
    if len(blocks) >= 2 and len(blocks) / len(lines) >= 0.25:
        return "BLANK_LINE"
    return "SINGLE_LINE_AUTO"


def segment_text(
    text: str, separator: str | None = None
) -> tuple[list[TextParagraph], dict[str, Any]]:
    """Split normalized TXT text into conservative paragraph units.

    Explicit separators keep the historical behavior. Without one, the layout
    is inspected first: indentation-led paragraphs, list items, blank-line
    paragraphs, then a conservative single-newline decision. Ambiguous blocks
    stay together and retain their internal line breaks.
    """

    if separator:
        pattern = re.compile(separator)
        spans = []
        cursor = 0
        for match in pattern.finditer(text):
            if match.start() > cursor:
                spans.append((cursor, match.start()))
            cursor = match.end()
        if cursor < len(text):
            spans.append((cursor, len(text)))
        paragraphs: list[TextParagraph] = []
        for start, end in spans:
            raw = text[start:end]
            if not raw.strip():
                continue
            paragraphs.append(
                TextParagraph(
                    text=raw.strip(),
                    start=start,
                    end=end,
                    line_start=_line_number(text, start),
                    line_end=_line_number(text, end),
                    layout="EXPLICIT_SEPARATOR",
                )
            )
        if not paragraphs and text.strip():
            paragraphs.append(
                TextParagraph(
                    text=text.strip(),
                    start=0,
                    end=len(text),
                    line_start=1,
                    line_end=_line_number(text, len(text)),
                    layout="EXPLICIT_SEPARATOR",
                )
            )
        return paragraphs, {
            "strategy": "EXPLICIT_SEPARATOR",
            "warnings": [],
            "layout_counts": dict(Counter(item.layout for item in paragraphs)),
        }

    lines = _physical_lines(text)
    if not lines:
        return [], {"strategy": "EMPTY", "warnings": [], "layout_counts": {}}
    blocks = _group_blocks(lines)
    strategy = _choose_layout_strategy(lines, blocks)
    paragraphs = []
    warnings: list[str] = []

    def emit(group: list[_PhysicalLine], layout: str) -> None:
        if not group:
            return
        start = group[0].start
        end = group[-1].end
        raw = text[start:end]
        if not raw.strip():
            return
        paragraphs.append(
            TextParagraph(
                text=raw.strip(),
                start=start,
                end=end,
                line_start=_line_number(text, start),
                line_end=_line_number(text, end),
                layout=layout,
            )
        )

    for block in blocks:
        if strategy == "LIST":
            for group in _group_by_marker(block, lambda line: line.list_item):
                emit(group, "LIST_ITEM")
            continue
        if strategy == "INDENTED":
            for group in _group_by_marker(block, lambda line: line.indented):
                emit(group, "INDENTED_PARAGRAPH")
            continue
        if strategy == "BLANK_LINE":
            emit(block, "BLANK_LINE")
            continue

        # SINGLE_LINE_AUTO: a block without blank-line separators.
        if any(line.list_item for line in block):
            for group in _group_by_marker(block, lambda line: line.list_item):
                emit(group, "LIST_ITEM")
            continue
        if _looks_like_wrapped_lines(block):
            emit(block, "WRAPPED_LINES")
            continue
        if _looks_like_line_paragraphs(block):
            for line in block:
                emit([line], "SINGLE_LINE")
            continue
        emit(block, "CONSERVATIVE_BLOCK")
        warnings.append(
            "lines "
            f"{_line_number(text, block[0].start)}-{_line_number(text, block[-1].end)}: "
            "single-newline boundaries are ambiguous; kept as one paragraph with original line breaks"
        )

    return paragraphs, {
        "strategy": strategy,
        "warnings": warnings,
        "layout_counts": dict(Counter(item.layout for item in paragraphs)),
    }


def split_paragraphs(text: str, separator: str | None = None) -> list[TextParagraph]:
    return segment_text(text, separator)[0]


def detect_chapters(
    text: str,
    *,
    chapter_separator: str | None = None,
) -> list[TextChapter]:
    if chapter_separator:
        parts = []
        cursor = 0
        for match in re.finditer(chapter_separator, text):
            if match.start() > cursor:
                parts.append((cursor, match.start()))
            cursor = match.end()
        if cursor < len(text):
            parts.append((cursor, len(text)))
        chapters = []
        for index, (start, end) in enumerate(parts):
            segment = text[start:end]
            lines = segment.splitlines()
            title = lines[0].strip() if lines else f"Chapter {index + 1}"
            content_start = start + (len(lines[0]) + 1 if lines and lines[0].strip() else 0)
            if content_start > end:
                content_start = end
            chapters.append(
                TextChapter(
                    title=title or f"Chapter {index + 1}",
                    start=start,
                    end=end,
                    content_start=content_start,
                    method="USER_SEPARATOR",
                    confidence=0.80,
                )
            )
        if len(chapters) >= 2:
            return chapters
    matches = list(_CHAPTER_PATTERN.finditer(text))
    if len(matches) >= 2:
        chapters = []
        for index, match in enumerate(matches):
            start = match.start()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            title = match.group(0).strip()
            content_start = match.end()
            while content_start < end and text[content_start] in "\r\n":
                content_start += 1
            chapters.append(
                TextChapter(
                    title=title,
                    start=start,
                    end=end,
                    content_start=content_start,
                    method="HEADING_PATTERN",
                    confidence=0.72,
                )
            )
        return chapters
    # Conservative fallback: never drop text because a heading was not reliable.
    lines = text.splitlines()
    title = lines[0].strip() if lines and lines[0].strip() else "Full Text"
    content_start = 0
    if lines and _CHAPTER_PATTERN.match(lines[0]):
        content_start = len(lines[0])
        while content_start < len(text) and text[content_start] in "\r\n":
            content_start += 1
    return [
        TextChapter(
            title=title,
            start=0,
            end=len(text),
            content_start=content_start,
            method="WHOLE_TEXT_FALLBACK",
            confidence=0.30,
        )
    ]


def _assign_paragraphs(
    text: str,
    chapters: list[TextChapter],
    paragraph_separator: str | None,
) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for chapter in chapters:
        content = text[chapter.content_start : chapter.end]
        local, metadata = segment_text(content, paragraph_separator)
        for item in local:
            item.start += chapter.content_start
            item.end += chapter.content_start
            item.line_start = _line_number(text, item.start)
            item.line_end = _line_number(text, item.end)
        chapter.paragraphs = local
        summaries.append(metadata)
        if chapter.content_start > chapter.start:
            heading_text = text[chapter.start : chapter.content_start].strip()
            if heading_text:
                heading = TextParagraph(
                    text=heading_text,
                    start=chapter.start,
                    end=chapter.content_start,
                    line_start=_line_number(text, chapter.start),
                    line_end=_line_number(text, chapter.content_start),
                    node_type="CHAPTER_TITLE",
                    layout="CHAPTER_TITLE",
                )
                chapter.paragraphs.insert(0, heading)
    return summaries


def extract_txt_book(
    path: str | Path,
    *,
    book_id: str,
    side: str,
    schema_version: str = "1.0.0",
    encoding: str | None = None,
    chapter_separator: str | None = None,
    paragraph_separator: str | None = None,
    max_bytes: int | None = None,
) -> tuple[Book, list[Chapter], DecodedText]:
    if side not in {"source", "target"}:
        raise ValueError("side must be 'source' or 'target'")
    source = Path(path)
    decoded = read_text_file(source, encoding=encoding, max_bytes=max_bytes)
    text = decoded.text
    if not text.strip():
        raise TxtParseError("TXT file contains no text")
    chapters = detect_chapters(text, chapter_separator=chapter_separator)
    segmentation = _assign_paragraphs(text, chapters, paragraph_separator)
    segmentation_warnings = [
        warning for metadata in segmentation for warning in metadata.get("warnings", [])
    ]
    decoded.warnings.extend(segmentation_warnings)
    if not any(chapter.paragraphs for chapter in chapters):
        raise TxtParseError("TXT file produced no paragraphs")

    book_chapters: list[Chapter] = []
    for ordinal, text_chapter in enumerate(chapters, start=1):
        chapter_id = f"{'S' if side == 'source' else 'T'}_CH{ordinal:03d}"
        paragraphs: list[Paragraph] = []
        for p_ordinal, item in enumerate(text_chapter.paragraphs, start=1):
            paragraph_id = f"{chapter_id}_P{p_ordinal:04d}"
            location = ParagraphLocation(
                epub_path=source.name,
                spine_index=ordinal - 1,
                dom_xpath=f"/txt/chapter[{ordinal}]/p[{p_ordinal}]",
                text_sha256=sha256_text(item.text),
                text_mode="txt",
                attributes={
                    "char_start": item.start,
                    "char_end": item.end,
                    "line_start": item.line_start,
                    "line_end": item.line_end,
                    "chapter_method": text_chapter.method,
                    "chapter_confidence": text_chapter.confidence,
                    "paragraph_rule_version": PARAGRAPH_RULE_VERSION,
                    "paragraph_layout": item.layout,
                    "chapter_rule_version": CHAPTER_RULE_VERSION,
                    "offset_basis": "normalized_lf",
                },
            )
            paragraphs.append(
                Paragraph.create(
                    paragraph_id=paragraph_id,
                    chapter_id=chapter_id,
                    node_type=item.node_type,
                    raw_text=item.text,
                    source_location=location,
                    ordinal=p_ordinal,
                )
            )
        book_chapters.append(
            Chapter(
                chapter_id=chapter_id,
                side=side,
                book_id=book_id,
                ordinal=ordinal,
                title=text_chapter.title,
                nav_label=text_chapter.title,
                source_files=[source.name],
                spine_indices=[],
                paragraphs=paragraphs,
                extraction_warnings=[],
                is_front_matter=False,
            )
        )
    paragraph_count = sum(len(chapter.paragraphs) for chapter in book_chapters)
    book = Book(
        book_id=book_id,
        side=side,
        metadata=BookMetadata(
            title=book_chapters[0].title if book_chapters else source.stem,
            language="",
            publisher="",
        ),
        epub_version="TXT",
        opf_path="",
        nav_path=None,
        ncx_path=None,
        spine=[],
        navigation=[],
        source_sha256=decoded.sha256,
        parser_version=TXT_PARSER_VERSION,
        schema_version=schema_version,
        chapters=[
            {
                "chapter_id": chapter.chapter_id,
                "ordinal": chapter.ordinal,
                "title": chapter.title,
                "source_files": chapter.source_files,
                "spine_indices": chapter.spine_indices,
                "paragraph_count": len(chapter.paragraphs),
                "node_type_counts": chapter.node_type_counts(),
                "is_front_matter": False,
                "detection_method": text_chapter.method,
                "confidence": text_chapter.confidence,
            }
            for chapter, text_chapter in zip(book_chapters, chapters)
        ],
        parse_report={
            "source_format": "TXT",
            "encoding": decoded.encoding,
            "bom": decoded.bom,
            "newline_style": decoded.newline_style,
            "source_size_bytes": decoded.size_bytes,
            "source_sha256": decoded.sha256,
            "text_chars": len(text),
            "chapter_count": len(book_chapters),
            "paragraph_count": paragraph_count,
            "chapter_rule_version": CHAPTER_RULE_VERSION,
            "paragraph_rule_version": PARAGRAPH_RULE_VERSION,
            "offset_basis": "normalized_lf",
            "chapter_methods": [chapter.method for chapter in chapters],
            "segmentation_strategies": [
                metadata.get("strategy") for metadata in segmentation
            ],
            "paragraph_layouts": dict(
                Counter(
                    paragraph.layout
                    for chapter in chapters
                    for paragraph in chapter.paragraphs
                )
            ),
            "segmentation_warnings": segmentation_warnings,
            "warnings": list(decoded.warnings),
        },
    )
    return book, book_chapters, decoded


__all__ = [
    "CHAPTER_RULE_VERSION",
    "PARAGRAPH_RULE_VERSION",
    "TXT_PARSER_VERSION",
    "DecodedText",
    "TextChapter",
    "TextParagraph",
    "TxtDecodingError",
    "TxtError",
    "TxtParseError",
    "TxtParsingTooLarge",
    "detect_chapters",
    "detect_encoding",
    "extract_txt_book",
    "read_text_file",
    "segment_text",
    "split_paragraphs",
]
