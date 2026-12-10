from __future__ import annotations

import copy
from pathlib import Path

from translation_audit.epub.locator import EpubLocator
from translation_audit.epub.reader import read_epub


def _complex_book(tmp_path: Path, config):
    from tests.epub_factory import DocumentSpec, write_epub, xhtml

    path = tmp_path / "locator.epub"
    write_epub(
        path,
        title="Locator",
        documents=[
            DocumentSpec(
                "c1",
                "Text/ch.xhtml",
                "Chapter",
                xhtml("Chapter", "<section><h1>Chapter</h1><p>Locate me.</p><div>Direct text</div></section>"),
            )
        ],
    )
    return path, read_epub(path, "BOOK_LOC00001", "source", config)


def test_locator_round_trip(tmp_path: Path, config) -> None:
    path, result = _complex_book(tmp_path, config)
    with EpubLocator(path, result.book) as locator:
        checks = [locator.check(paragraph) for paragraph in result.chapters[0].paragraphs]
    assert checks
    assert all(check.status == "PASS" for check in checks)


def test_locator_detects_wrong_hash(tmp_path: Path, config) -> None:
    path, result = _complex_book(tmp_path, config)
    paragraph = copy.deepcopy(result.chapters[0].paragraphs[0])
    paragraph.source_location.text_sha256 = "0" * 64
    with EpubLocator(path, result.book) as locator:
        check = locator.check(paragraph)
    assert check.status == "FAIL"
    assert "hash mismatch" in check.reason


def test_locator_detects_wrong_xpath(tmp_path: Path, config) -> None:
    path, result = _complex_book(tmp_path, config)
    paragraph = copy.deepcopy(result.chapters[0].paragraphs[0])
    paragraph.source_location.dom_xpath = "/html/body/nope[1]"
    with EpubLocator(path, result.book) as locator:
        check = locator.check(paragraph)
    assert check.status == "FAIL"
    assert "XPath" in check.reason


def test_locator_detects_wrong_spine(tmp_path: Path, config) -> None:
    path, result = _complex_book(tmp_path, config)
    paragraph = copy.deepcopy(result.chapters[0].paragraphs[0])
    paragraph.source_location.spine_index = 9
    with EpubLocator(path, result.book) as locator:
        check = locator.check(paragraph)
    assert check.status == "FAIL"
    assert "spine index" in check.reason


def test_locator_does_not_guess_alternate_location(tmp_path: Path, config) -> None:
    path, result = _complex_book(tmp_path, config)
    paragraph = copy.deepcopy(result.chapters[0].paragraphs[0])
    paragraph.source_location.dom_xpath = "/html/body/section/p[99]"
    with EpubLocator(path, result.book) as locator:
        check = locator.check(paragraph)
    assert check.status == "FAIL"
    assert check.actual_sha256 is None
