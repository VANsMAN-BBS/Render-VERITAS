"""XHTML body extraction and conservative node classification.

Every text-bearing block is retained. Nodes whose role cannot be determined
are emitted as ``UNCLASSIFIED_CONTENT`` instead of being silently discarded.
The parser preserves an absolute XPath for each node so it can be re-resolved
against the original EPUB.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Iterator
from urllib.parse import urlparse

from lxml import etree

from ..utils.hashing import sha256_text
from ..utils.paths import PathSafetyError, resolve_relative
from .container import (
    EpubParseError,
    EpubSecurityError,
    epub_types,
    local_name,
    parse_xml_secure,
    strip_namespaces,
)

IGNORED_TAGS = {
    "head",
    "script",
    "style",
    "meta",
    "link",
    "title",
    "template",
    "noscript",
}
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
TABLE_TAGS = {"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "colgroup", "col"}
LIST_TAGS = {"ul", "ol", "dl", "li", "dt", "dd"}
CONTAINER_TAGS = {
    "html",
    "body",
    "div",
    "section",
    "article",
    "aside",
    "header",
    "footer",
    "figure",
    "main",
    "nav",
    "details",
    "summary",
    "address",
    "center",
    "blockquote",
}
TEXT_BLOCK_TAGS = (
    HEADING_TAGS
    | TABLE_TAGS
    | LIST_TAGS
    | CONTAINER_TAGS
    | {"p", "pre", "figcaption", "hr", "img"}
)
BOUNDARY_BLOCK_TAGS = (
    HEADING_TAGS
    | TABLE_TAGS
    | LIST_TAGS
    | CONTAINER_TAGS
    | {"p", "pre", "figcaption", "hr"}
)
INLINE_TAGS = {
    "a",
    "abbr",
    "b",
    "bdi",
    "bdo",
    "br",
    "cite",
    "code",
    "data",
    "del",
    "dfn",
    "em",
    "i",
    "img",
    "ins",
    "kbd",
    "mark",
    "q",
    "rp",
    "rt",
    "ruby",
    "s",
    "samp",
    "small",
    "span",
    "strong",
    "sub",
    "sup",
    "time",
    "u",
    "var",
    "wbr",
}
NOTE_CLASS_RE = re.compile(
    r"(?:^|[\s_-])(?:foot|end|rear)?notes?(?:$|[\s_-])", re.IGNORECASE
)
NOTE_ID_RE = re.compile(r"^(?:fn|note|endnote|rearnote)[-_]?\d+$", re.IGNORECASE)


@dataclass
class RawNode:
    element: Any
    element_order: int
    node_type: str
    raw_text: str
    text_mode: str
    footnote_refs: list[dict[str, Any]] = field(default_factory=list)
    attributes: dict[str, str] = field(default_factory=dict)
    element_id: str | None = None


@dataclass
class ParsedDocument:
    path: str
    spine_index: int
    root: Any
    body: Any
    nodes: list[RawNode]
    warnings: list[str] = field(default_factory=list)
    element_order: dict[Any, int] = field(default_factory=dict)
    id_to_element: dict[str, Any] = field(default_factory=dict)

    @property
    def element_tree(self) -> Any:
        return self.root.getroottree()

    def xpath_for(self, element: Any) -> str:
        return self.element_tree.getpath(element)

    def nodes_in_range(self, start_order: int, end_order: int | None) -> list[RawNode]:
        result = []
        for node in self.nodes:
            if node.element_order < start_order:
                continue
            if end_order is not None and node.element_order >= end_order:
                break
            result.append(node)
        return result

    def first_node_order_after_element(self, element: Any) -> int:
        target_order = self.element_order.get(element, 10**12)
        for node in self.nodes:
            if node.element_order >= target_order:
                return node.element_order
        return 10**12


def _is_hidden(element: Any) -> bool:
    if (element.get("hidden") or "").lower() in {"true", "hidden", ""}:
        if element.get("hidden") is not None:
            return True
    if (element.get("aria-hidden") or "").lower() == "true":
        return True
    style = (element.get("style") or "").replace(" ", "").lower()
    if "display:none" in style or "visibility:hidden" in style:
        return True
    return False


def _note_kind(element: Any, ancestors: list[Any]) -> str | None:
    for current in [*ancestors, element]:
        types = epub_types(current)
        if types & {"endnote", "endnotes", "rearnote", "rearnotes"}:
            return "ENDNOTE"
        if types & {"footnote", "footnotes", "note", "notes"}:
            return "FOOTNOTE"
        classes = f"{current.get('class', '')} {current.get('id', '')}".strip()
        if classes and NOTE_CLASS_RE.search(classes):
            if "end" in classes.lower() or "rear" in classes.lower():
                return "ENDNOTE"
            return "FOOTNOTE"
        identifier = (current.get("id") or "").strip()
        if identifier and NOTE_ID_RE.match(identifier):
            return "FOOTNOTE"
    return None


def _context_node_type(element: Any, ancestors: list[Any], default: str) -> str:
    if any(_is_hidden(node) for node in [*ancestors, element]):
        return "DECORATIVE_TEXT"
    note = _note_kind(element, ancestors)
    if note:
        return note
    if default in {"IMAGE", "TABLE_HEADER", "TABLE_CAPTION"}:
        return default
    tags = {local_name(node.tag) for node in [*ancestors, element] if isinstance(node.tag, str)}
    if "header" in tags or "footer" in tags:
        return "HEADER_FOOTER"
    if "table" in tags:
        return "TABLE_CONTENT"
    if "figure" in tags:
        return "FIGURE_CAPTION"
    if "aside" in tags:
        return "ASIDE_CONTENT"
    if "blockquote" in tags:
        return "BLOCKQUOTE"
    if "li" in tags and default in {"BODY_PARAGRAPH", "LIST_ITEM"}:
        return "LIST_ITEM"
    if "dd" in tags and default == "BODY_PARAGRAPH":
        return "DEFINITION_ITEM"
    return default


def _contains_blockish(element: Any, cache: dict[Any, bool] | None = None) -> bool:
    if cache is None:
        cache = {}
    if element in cache:
        return cache[element]
    for child in element:
        if not isinstance(child.tag, str):
            continue
        tag = local_name(child.tag)
        if tag in BOUNDARY_BLOCK_TAGS or _contains_blockish(child, cache):
            cache[element] = True
            return True
    cache[element] = False
    return False


def _text_mode(element: Any, mode: str) -> str:
    if mode == "full":
        return _full_text(element)
    if mode == "direct":
        return _direct_text(element)
    if mode.startswith("direct_segment:"):
        _, start, end = mode.split(":", 2)
        direct = _direct_text(element)
        return direct[int(start) : int(end)]
    if mode.startswith("attribute:"):
        return element.get(mode.split(":", 1)[1], "") or ""
    raise ValueError(f"unsupported text mode: {mode}")


def _full_text(element: Any) -> str:
    parts: list[str] = []
    cache: dict[Any, bool] = {}

    def walk(node: Any) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            if not isinstance(child.tag, str):
                if child.tail:
                    parts.append(child.tail)
                continue
            tag = local_name(child.tag)
            if tag in IGNORED_TAGS:
                pass
            elif tag == "br":
                parts.append("\n")
            else:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(element)
    return "".join(parts)


def _direct_text(element: Any) -> str:
    """Text that belongs to this block, excluding nested block descendants."""

    parts: list[str] = []
    cache: dict[Any, bool] = {}

    def walk(node: Any) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            if not isinstance(child.tag, str):
                if child.tail:
                    parts.append(child.tail)
                continue
            tag = local_name(child.tag)
            if tag in IGNORED_TAGS:
                pass
            elif tag == "br":
                parts.append("\n")
            elif tag in BOUNDARY_BLOCK_TAGS or _contains_blockish(child, cache):
                pass
            else:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(element)
    return "".join(parts)


def _collect_refs(element: Any, document_path: str, direct_only: bool = False) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    cache: dict[Any, bool] = {}

    def add_ref(anchor: Any) -> None:
        href = (anchor.get("href") or "").strip()
        if not href:
            return
        parsed = urlparse(href)
        target_path = document_path
        target_fragment = None
        if href.startswith("#"):
            target_fragment = href[1:]
        else:
            try:
                target_path, target_fragment = resolve_relative(
                    posixpath.dirname(document_path), href
                )
            except PathSafetyError:
                return
        refs.append(
            {
                "href": href,
                "target_path": target_path,
                "target_fragment": target_fragment,
                "ref_text": " ".join("".join(anchor.itertext()).split()),
                "external": parsed.scheme in {"http", "https"},
            }
        )

    def walk(node: Any) -> None:
        for child in node:
            if not isinstance(child.tag, str):
                continue
            tag = local_name(child.tag)
            if tag in IGNORED_TAGS:
                continue
            if tag == "a":
                types = epub_types(child)
                role = (child.get("role") or "").lower()
                classes = (child.get("class") or "").lower()
                if "noteref" in types or "doc-noteref" in role or "noteref" in classes:
                    add_ref(child)
            if direct_only and (tag in BOUNDARY_BLOCK_TAGS or _contains_blockish(child, cache)):
                continue
            walk(child)

    walk(element)
    return refs


def _attributes(element: Any) -> dict[str, str]:
    keep = (
        "id",
        "class",
        "role",
        "data-epub-type",
        "lang",
        "xml-lang",
        "alt",
        "title",
        "src",
        "href",
    )
    return {key: str(element.get(key)) for key in keep if element.get(key) is not None}


def _classify_heading(element: Any) -> str:
    tag = local_name(element.tag)
    if tag == "h1":
        return "CHAPTER_TITLE"
    return "SECTION_HEADING"


def _collect_nodes(body: Any, document_path: str) -> tuple[list[RawNode], list[str]]:
    """Collect text nodes in document order.

    Containers are traversed in order instead of emitting their whole direct
    text before their block children. This keeps headings before their body and
    lets ``div`` + ``br`` layouts split logical paragraphs:

    * one ``<br/>`` is a line break inside the current paragraph;
    * two or more consecutive ``<br/>`` (whitespace ignored) are a paragraph
      boundary;
    * nested block elements are emitted separately and never absorbed.
    """

    nodes: list[RawNode] = []
    warnings: list[str] = []
    element_order = {element: index for index, element in enumerate(body.getroottree().iter())}

    def append(
        element: Any,
        node_type: str,
        raw_text: str,
        text_mode: str,
        refs: list[dict[str, Any]] | None = None,
        segment: tuple[int, int] | None = None,
    ) -> None:
        if not raw_text or not raw_text.strip():
            return
        final_type = _context_node_type(element, _ancestors(element, body), node_type)
        attributes = _attributes(element)
        if segment is not None:
            attributes["char_start"] = str(segment[0])
            attributes["char_end"] = str(segment[1])
        nodes.append(
            RawNode(
                element=element,
                element_order=element_order.get(element, 0),
                node_type=final_type,
                raw_text=raw_text,
                text_mode=text_mode,
                footnote_refs=list(refs or []),
                attributes=attributes,
                element_id=element.get("id"),
            )
        )

    def emit_image(element: Any) -> None:
        alt = element.get("alt") or ""
        if alt.strip():
            append(element, "IMAGE", alt, "attribute:alt")
            return
        title = element.get("title") or ""
        if title.strip():
            append(element, "IMAGE", title, "attribute:title")

    def flush_container(
        element: Any,
        buffer: list[str],
        start: int,
        end: int,
    ) -> None:
        raw_text = "".join(buffer)
        if raw_text.strip():
            append(
                element,
                "BODY_PARAGRAPH",
                raw_text,
                f"direct_segment:{start}:{end}",
                _collect_refs(element, document_path, True),
                segment=(start, end),
            )
        buffer.clear()

    def tokens(element: Any) -> Iterator[tuple[str, Any]]:
        if element.text:
            yield ("text", element.text)
        for child in element:
            if not isinstance(child.tag, str):
                if child.tail:
                    yield ("text", child.tail)
                continue
            tag = local_name(child.tag)
            if tag in IGNORED_TAGS:
                pass
            elif tag == "br":
                yield ("br", child)
            elif tag == "img":
                yield ("image", child)
            elif tag == "hr":
                yield ("hr", child)
            elif tag in INLINE_TAGS:
                yield ("inline", child)
            else:
                # Unknown or block-level elements keep their own node so text is
                # not silently absorbed into the surrounding paragraph.
                yield ("block", child)
            if child.tail:
                yield ("text", child.tail)

    def walk_container(element: Any) -> None:
        token_list = list(tokens(element))
        buffer: list[str] = []
        cursor = 0
        segment_start = 0
        index = 0
        while index < len(token_list):
            kind, value = token_list[index]
            if kind == "br":
                run_start = cursor
                br_count = 0
                whitespace: list[str] = []
                scan = index
                while scan < len(token_list):
                    scan_kind, scan_value = token_list[scan]
                    if scan_kind == "br":
                        br_count += 1
                        scan += 1
                        continue
                    if scan_kind == "text" and not str(scan_value).strip():
                        whitespace.append(str(scan_value))
                        cursor += len(str(scan_value))
                        scan += 1
                        continue
                    break
                cursor += br_count
                if br_count >= 2:
                    # A run of two or more <br/> is a paragraph boundary. The
                    # newlines and whitespace inside the run are separators, not
                    # paragraph text.
                    flush_container(element, buffer, segment_start, run_start)
                    segment_start = cursor
                else:
                    buffer.append("\n")
                    buffer.extend(whitespace)
                index = scan
                continue
            if kind == "text":
                text = str(value)
                buffer.append(text)
                cursor += len(text)
            elif kind == "inline":
                text = _full_text(value)
                if text:
                    buffer.append(text)
                    cursor += len(text)
            elif kind == "block":
                flush_container(element, buffer, segment_start, cursor)
                segment_start = cursor
                walk(value)
            elif kind == "image":
                flush_container(element, buffer, segment_start, cursor)
                segment_start = cursor
                emit_image(value)
            elif kind == "hr":
                flush_container(element, buffer, segment_start, cursor)
                segment_start = cursor
                warnings.append("non-text horizontal rule preserved only as structural markup")
            index += 1
        flush_container(element, buffer, segment_start, cursor)

    def walk(element: Any) -> None:
        if not isinstance(element.tag, str):
            return
        tag = local_name(element.tag)
        if tag in IGNORED_TAGS:
            return
        if tag == "img":
            emit_image(element)
            return
        if tag in HEADING_TAGS:
            append(
                element,
                _classify_heading(element),
                _full_text(element),
                "full",
                _collect_refs(element, document_path),
            )
            return
        if tag == "p":
            append(element, "BODY_PARAGRAPH", _full_text(element), "full", _collect_refs(element, document_path))
            return
        if tag in {"figcaption", "caption"}:
            node_type = "TABLE_CAPTION" if tag == "caption" else "FIGURE_CAPTION"
            append(element, node_type, _full_text(element), "full", _collect_refs(element, document_path))
            return
        if tag == "pre":
            append(element, "PREFORMATTED", _full_text(element), "full", _collect_refs(element, document_path))
            return
        if tag in {"td", "th"}:
            direct = _direct_text(element)
            node_type = "TABLE_HEADER" if tag == "th" else "TABLE_CONTENT"
            append(element, node_type, direct, "direct", _collect_refs(element, document_path, True))
            for child in element:
                if isinstance(child.tag, str) and _should_recurse(child):
                    walk(child)
            return
        if tag in {"li", "dd"}:
            direct = _direct_text(element)
            note_type = _note_kind(element, _ancestors(element, body))
            node_type = note_type or ("DEFINITION_ITEM" if tag == "dd" else "LIST_ITEM")
            append(element, node_type, direct, "direct", _collect_refs(element, document_path, True))
            for child in element:
                if isinstance(child.tag, str) and _should_recurse(child):
                    walk(child)
            return
        if tag in CONTAINER_TAGS:
            walk_container(element)
            return
        if tag in {"hr"}:
            warnings.append("non-text horizontal rule preserved only as structural markup")
            return
        # Unknown element: emit direct text as unclassified, then descend into
        # any block structures it contains.
        append(
            element,
            "UNCLASSIFIED_CONTENT",
            _direct_text(element),
            "direct",
            _collect_refs(element, document_path, True),
        )
        for child in element:
            if isinstance(child.tag, str) and _should_recurse(child):
                walk(child)

    walk(body)
    return nodes, warnings


def _should_recurse(element: Any) -> bool:
    tag = local_name(element.tag)
    if tag in IGNORED_TAGS:
        return False
    if tag in BOUNDARY_BLOCK_TAGS or tag in {"img"}:
        return True
    return any(
        isinstance(child.tag, str) and _should_recurse(child) for child in element
    )


def _ancestors(element: Any, body: Any) -> list[Any]:
    result: list[Any] = []
    current = element.getparent()
    while current is not None:
        result.append(current)
        if current is body:
            break
        current = current.getparent()
    result.reverse()
    return result


def parse_xhtml_document(
    data: bytes,
    path: str,
    spine_index: int,
    *,
    allow_html_fallback: bool = False,
    max_bytes: int = 33_554_432,
) -> ParsedDocument:
    """Parse an XHTML document and return classified text nodes."""

    warnings: list[str] = []
    try:
        root, xml_warnings = parse_xml_secure(data, path, max_bytes=max_bytes)
        warnings.extend(xml_warnings)
    except (EpubParseError, EpubSecurityError) as exc:
        if not allow_html_fallback:
            raise
        warnings.append(f"strict XML parse failed; HTML recovery used: {exc}")
        try:
            html_parser = etree.HTMLParser(recover=True, no_network=True, remove_comments=False)
            root = etree.fromstring(data, parser=html_parser)
        except (etree.XMLSyntaxError, ValueError) as fallback_exc:
            raise EpubParseError(f"cannot parse XHTML {path}: {fallback_exc}") from fallback_exc
        if root is None:
            raise EpubParseError(f"empty XHTML document: {path}")
    strip_namespaces(root)
    body = None
    if local_name(root.tag) == "body":
        body = root
    else:
        for element in root.iter():
            if isinstance(element.tag, str) and local_name(element.tag) == "body":
                body = element
                break
    if body is None:
        raise EpubParseError(f"XHTML document has no body element: {path}")
    nodes, node_warnings = _collect_nodes(body, path)
    warnings.extend(node_warnings)
    element_order = {element: index for index, element in enumerate(root.iter())}
    id_to_element = {
        str(element.get("id")): element
        for element in root.iter()
        if isinstance(element.tag, str) and element.get("id")
    }
    return ParsedDocument(
        path=path,
        spine_index=spine_index,
        root=root,
        body=body,
        nodes=nodes,
        warnings=warnings,
        element_order=element_order,
        id_to_element=id_to_element,
    )


def text_for_element(element: Any, text_mode: str) -> str:
    """Return text for a resolved element using a stored extraction mode."""

    return _text_mode(element, text_mode)


def resolve_xpath_text(
    data: bytes,
    path: str,
    xpath: str,
    text_mode: str,
    *,
    allow_html_fallback: bool = False,
    max_bytes: int = 33_554_432,
) -> tuple[str, str]:
    """Re-read a location and return ``(text, sha256)``.

    Raises ``LookupError`` when the XPath does not resolve to exactly one
    element. No alternative location is guessed.
    """

    parsed = parse_xhtml_document(
        data,
        path,
        0,
        allow_html_fallback=allow_html_fallback,
        max_bytes=max_bytes,
    )
    try:
        matches = parsed.element_tree.xpath(xpath)
    except etree.XPathError as exc:
        raise LookupError(f"invalid XPath {xpath!r} in {path}: {exc}") from exc
    if len(matches) != 1 or not isinstance(matches[0], etree._Element):
        raise LookupError(
            f"XPath {xpath!r} resolved to {len(matches)} elements in {path}; expected exactly 1"
        )
    text = _text_mode(matches[0], text_mode)
    return text, sha256_text(text)
