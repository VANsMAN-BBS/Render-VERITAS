from __future__ import annotations

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from translation_audit.epub.container import (
    EpubArchive,
    EpubParseError,
    EpubSecurityError,
    EpubLimits,
    parse_xml_secure,
)
from translation_audit.epub.reader import read_epub
from tests.epub_factory import DocumentSpec, NavSpec, write_epub, xhtml


def test_epub3_metadata_spine_navigation(tmp_path: Path, config) -> None:
    path = tmp_path / "book3.epub"
    write_epub(
        path,
        title="Book Three",
        language="en",
        documents=[
            DocumentSpec("c1", "Text/ch1.xhtml", "Chapter One", xhtml("Chapter One", "<p>One</p>")),
            DocumentSpec("c2", "Text/ch2.xhtml", "Chapter Two", xhtml("Chapter Two", "<p>Two</p>")),
        ],
        authors=["Ada Writer"],
        publisher="Example Press",
        isbn="9781234567890",
    )
    result = read_epub(path, "BOOK_TEST0001", "source", config)
    assert result.book.metadata.title == "Book Three"
    assert result.book.metadata.creators == ["Ada Writer"]
    assert result.book.metadata.language == "en"
    assert result.book.metadata.isbn == "9781234567890"
    assert result.book.epub_version == "3.0"
    assert result.book.opf_path == "OEBPS/content.opf"
    assert result.book.nav_path == "OEBPS/nav.xhtml"
    assert [item.href for item in result.book.spine] == [
        "OEBPS/Text/ch1.xhtml",
        "OEBPS/Text/ch2.xhtml",
    ]
    assert [chapter.title for chapter in result.chapters] == ["Chapter One", "Chapter Two"]
    assert result.book.parse_report["ebooklib_cross_check"]["parsed"] is True


def test_epub2_ncx_fallback(tmp_path: Path, config) -> None:
    path = tmp_path / "book2.epub"
    write_epub(
        path,
        title="Book Two",
        version="2.0",
        documents=[
            DocumentSpec("c1", "Text/ch1.xhtml", "First", xhtml("First", "<h1>First</h1><p>Text</p>")),
            DocumentSpec("c2", "Text/ch2.xhtml", "Second", xhtml("Second", "<h1>Second</h1><p>Text</p>")),
        ],
        navigation=[
            NavSpec("First", "Text/ch1.xhtml"),
            NavSpec("Second", "Text/ch2.xhtml"),
        ],
    )
    result = read_epub(path, "BOOK_TEST0002", "source", config)
    assert result.book.epub_version == "2.0"
    assert result.book.ncx_path == "OEBPS/toc.ncx"
    assert result.book.parse_report["nav_source"] == "EPUB2_NCX"
    assert [chapter.title for chapter in result.chapters] == ["First", "Second"]


def test_archive_rejects_path_traversal(tmp_path: Path) -> None:
    path = tmp_path / "evil.epub"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            'version="1.0"><rootfiles><rootfile full-path="content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr("../escape.txt", "bad")
    with pytest.raises(EpubSecurityError):
        with EpubArchive(path):
            pass


def test_archive_rejects_duplicate_paths(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.epub"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            'version="1.0"><rootfiles><rootfile full-path="content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr("dup.txt", "one")
        archive.writestr("dup.txt", "two")
    with pytest.raises(EpubSecurityError):
        with EpubArchive(path):
            pass


def test_archive_rejects_too_many_entries(tmp_path: Path) -> None:
    path = tmp_path / "many.epub"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            'version="1.0"><rootfiles><rootfile full-path="content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        for index in range(5):
            archive.writestr(f"extra{index}.txt", "x")
    with pytest.raises(EpubSecurityError):
        with EpubArchive(path, EpubLimits(max_entries=4)):
            pass


def test_xml_rejects_entity_declaration() -> None:
    payload = (
        b'<?xml version="1.0"?><!DOCTYPE html [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b"<html><body>&xxe;</body></html>"
    )
    with pytest.raises(EpubSecurityError):
        parse_xml_secure(payload, "evil.xhtml")


def test_xml_repairs_common_named_entities() -> None:
    payload = b'<?xml version="1.0"?><html><body><p>A&nbsp;B&mdash;C</p></body></html>'
    root, warnings = parse_xml_secure(payload, "entity.xhtml")
    assert "".join(root.itertext()) == "A\u00a0B\u2014C"
    assert any("named entity" in warning for warning in warnings)


def test_missing_container_is_explicit(tmp_path: Path) -> None:
    path = tmp_path / "empty.epub"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip")
    with pytest.raises(EpubParseError):
        with EpubArchive(path):
            pass
