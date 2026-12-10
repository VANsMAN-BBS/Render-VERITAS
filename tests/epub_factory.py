"""Small synthetic EPUB factory used by tests and the demo script.

This module is test support code. It deliberately builds standards-compliant
EPUB 2/3 containers without relying on EbookLib so parser behaviour is
exercised against independently produced ZIP/XML files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo


@dataclass
class DocumentSpec:
    id: str
    href: str
    title: str
    body: str
    in_spine: bool = True
    media_type: str = "application/xhtml+xml"


@dataclass
class NavSpec:
    label: str
    href: str
    children: list["NavSpec"] = field(default_factory=list)


def _nav_html(entries: Iterable[NavSpec]) -> str:
    def render(items: Iterable[NavSpec]) -> str:
        output = []
        for item in items:
            children = f"<ol>{render(item.children)}</ol>" if item.children else ""
            output.append(f'<li><a href="{item.href}">{item.label}</a>{children}</li>')
        return "".join(output)

    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops">'
        "<head><title>Contents</title></head><body>"
        '<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>'
        f"{render(entries)}</ol></nav></body></html>"
    )


def _ncx(entries: Iterable[NavSpec]) -> str:
    counter = [0]

    def render(items: Iterable[NavSpec], depth: int) -> str:
        output = []
        for item in items:
            counter[0] += 1
            play_order = counter[0]
            output.append(
                f'<navPoint id="np{play_order}" playOrder="{play_order}">'
                f"<navLabel><text>{item.label}</text></navLabel>"
                f'<content src="{item.href}"/>'
                f"{render(item.children, depth + 1)}</navPoint>"
            )
        return "".join(output)

    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        '<head><meta name="dtb:uid" content="test-book"/></head>'
        '<docTitle><text>Test</text></docTitle>'
        f"<navMap>{render(entries, 0)}</navMap></ncx>"
    )


def write_epub(
    path: str | Path,
    *,
    title: str,
    language: str = "en",
    version: str = "3.0",
    documents: list[DocumentSpec],
    navigation: list[NavSpec] | None = None,
    authors: list[str] | None = None,
    publisher: str = "Test Press",
    isbn: str = "9780000000001",
    extra_manifest: list[str] | None = None,
    extra_files: dict[str, str | bytes] | None = None,
    spine_order: list[str] | None = None,
    style: str | None = None,
    include_ncx_for_epub3: bool = False,
) -> Path:
    """Write a deterministic EPUB 2 or EPUB 3 file."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    by_id = {document.id: document for document in documents}
    order = spine_order or [document.id for document in documents if document.in_spine]
    nav_entries = navigation
    if nav_entries is None:
        nav_entries = [
            NavSpec(document.title, document.href)
            for document in documents
            if document.in_spine
        ]
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        def add(name: str, data: str | bytes, compress_type: int = ZIP_DEFLATED) -> None:
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = compress_type
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)

        add("mimetype", "application/epub+zip", ZIP_STORED)
        add(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        manifest_items = []
        for document in documents:
            manifest_items.append(
                f'<item id="{document.id}" href="{document.href}" '
                f'media-type="{document.media_type}"/>'
            )
            add(f"OEBPS/{document.href}", document.body)
        if style:
            manifest_items.append(
                '<item id="style" href="Styles/style.css" media-type="text/css"/>'
            )
            add("OEBPS/Styles/style.css", style)
        if version.startswith("3."):
            manifest_items.append(
                '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            )
            add("OEBPS/nav.xhtml", _nav_html(nav_entries))
        if version.startswith("2.") or include_ncx_for_epub3:
            manifest_items.append(
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
            )
            add("OEBPS/toc.ncx", _ncx(nav_entries))
        if extra_manifest:
            manifest_items.extend(extra_manifest)
        if extra_files:
            for name, data in extra_files.items():
                add(f"OEBPS/{name}", data)
        creators = "".join(f"<dc:creator>{author}</dc:creator>" for author in (authors or []))
        spine = "".join(f'<itemref idref="{item_id}"/>' for item_id in order)
        toc_attr = ' toc="ncx"' if version.startswith("2.") else ""
        add(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" '
            f'version="{version}" unique-identifier="bookid">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{title}</dc:title>{creators}"
            f"<dc:language>{language}</dc:language>"
            f"<dc:publisher>{publisher}</dc:publisher>"
            f'<dc:identifier id="bookid">urn:isbn:{isbn}</dc:identifier>'
            "</metadata>"
            f"<manifest>{''.join(manifest_items)}</manifest>"
            f"<spine{toc_attr}>{spine}</spine>"
            "</package>",
        )
    return target


def xhtml(
    title: str,
    body: str,
    *,
    language: str = "en",
    css: str | None = None,
    epub_namespace: bool = True,
) -> str:
    """Wrap a body fragment in a minimal XHTML document."""

    epub_ns = ' xmlns:epub="http://www.idpf.org/2007/ops"' if epub_namespace else ""
    css_link = f'<link rel="stylesheet" href="{css}"/>' if css else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<html xmlns="http://www.w3.org/1999/xhtml"{epub_ns} xml:lang="{language}" lang="{language}">'
        f"<head><title>{title}</title>{css_link}</head><body>{body}</body></html>"
    )
