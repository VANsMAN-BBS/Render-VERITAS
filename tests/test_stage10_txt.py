"""Stage 10 TXT reader and segmenter tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from translation_audit.txt.reader import (
    CHAPTER_RULE_VERSION,
    PARAGRAPH_RULE_VERSION,
    TxtDecodingError,
    detect_chapters,
    extract_txt_book,
    read_text_file,
    split_paragraphs,
)


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_txt_utf8_and_utf8_bom(tmp_path: Path) -> None:
    text = "Chapter 1\r\n\r\nHello world.\r\n"
    plain = _write(tmp_path, "plain.txt", text.encode("utf-8"))
    decoded = read_text_file(plain)
    assert decoded.encoding == "utf-8"
    assert decoded.bom is False
    assert decoded.text == "Chapter 1\n\nHello world.\n"
    assert decoded.newline_style == "CRLF"
    assert decoded.sha256 == hashlib.sha256(plain.read_bytes()).hexdigest()

    bom_path = _write(tmp_path, "bom.txt", b"\xef\xbb\xbf" + text.encode("utf-8"))
    decoded_bom = read_text_file(bom_path)
    assert decoded_bom.encoding == "utf-8-sig"
    assert decoded_bom.bom is True
    assert decoded_bom.text == "Chapter 1\n\nHello world.\n"


@pytest.mark.parametrize("codec,prefix", [("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")])
def test_txt_utf16_with_bom(tmp_path: Path, codec: str, prefix: bytes) -> None:
    text = "Chapter 1\r\n\r\nHello world.\r\n"
    path = _write(tmp_path, f"{codec}.txt", prefix + text.encode(codec))
    decoded = read_text_file(path)
    assert decoded.encoding == "utf-16"
    assert decoded.bom is True
    assert decoded.text == "Chapter 1\n\nHello world.\n"


@pytest.mark.parametrize("codec", ["utf-16-le", "utf-16-be"])
def test_txt_utf16_without_bom_heuristic(tmp_path: Path, codec: str) -> None:
    text = "Chapter 1\r\n\r\nHello world.\r\n"
    path = _write(tmp_path, f"{codec}-nobom.txt", text.encode(codec))
    decoded = read_text_file(path)
    assert decoded.encoding == codec
    assert decoded.bom is False
    assert decoded.text == "Chapter 1\n\nHello world.\n"


def test_txt_explicit_encoding_override(tmp_path: Path) -> None:
    text = "Café.\r\n\r\nNext paragraph."
    path = _write(tmp_path, "cp1252.txt", text.encode("cp1252"))
    decoded = read_text_file(path, encoding="cp1252")
    assert decoded.encoding == "cp1252"
    assert "Café" in decoded.text


def test_txt_undecodable_requires_explicit_encoding(tmp_path: Path) -> None:
    path = _write(tmp_path, "unknown.txt", b"\x81\x82\x83\x84")
    with pytest.raises(TxtDecodingError):
        read_text_file(path)
    with pytest.raises(TxtDecodingError):
        read_text_file(path, encoding="no-such-codec")


def test_txt_paragraph_segmentation_offsets_and_chapters(tmp_path: Path) -> None:
    text = (
        "Chapter 1\n\n"
        "First paragraph line one.\n\n"
        "Second paragraph.\n\n"
        "Chapter 2\n\n"
        "Third paragraph.\n"
    )
    path = tmp_path / "book.txt"
    path.write_text(text, encoding="utf-8")
    book, chapters, decoded = extract_txt_book(path, book_id="PRJ_TEST", side="source")

    assert decoded.encoding == "utf-8"
    assert [chapter.title for chapter in chapters] == ["Chapter 1", "Chapter 2"]
    assert [len(chapter.paragraphs) for chapter in chapters] == [3, 2]
    assert all(chapter.node_type_counts().get("CHAPTER_TITLE") == 1 for chapter in chapters)
    assert book.parse_report["chapter_rule_version"] == CHAPTER_RULE_VERSION
    assert book.parse_report["paragraph_rule_version"] == PARAGRAPH_RULE_VERSION

    all_paragraphs = [paragraph for chapter in chapters for paragraph in chapter.paragraphs]
    assert [paragraph.ordinal for chapter in chapters for paragraph in chapter.paragraphs] == [
        1,
        2,
        3,
        1,
        2,
    ]
    for paragraph in all_paragraphs:
        attributes = paragraph.source_location.attributes
        start = attributes["char_start"]
        end = attributes["char_end"]
        assert 0 <= start < end <= len(text)
        assert text[start:end].strip() == paragraph.raw_text
        assert attributes["paragraph_rule_version"] == PARAGRAPH_RULE_VERSION
    # Chapter title paragraph sits before its body paragraphs.
    assert chapters[0].paragraphs[0].node_type == "CHAPTER_TITLE"
    assert chapters[0].paragraphs[0].raw_text == "Chapter 1"


def test_txt_single_line_is_one_paragraph() -> None:
    paragraphs = split_paragraphs("A single line that must not be split.")
    assert len(paragraphs) == 1
    assert paragraphs[0].text == "A single line that must not be split."


def test_txt_no_reliable_heading_falls_back_without_losing_text(tmp_path: Path) -> None:
    text = "Just one line.\n\nAnother line.\n\nA third line."
    path = tmp_path / "fallback.txt"
    path.write_text(text, encoding="utf-8")
    book, chapters, _ = extract_txt_book(path, book_id="PRJ_TEST", side="target")
    assert len(chapters) == 1
    assert book.parse_report["chapter_methods"] == ["WHOLE_TEXT_FALLBACK"]
    assert [paragraph.raw_text for paragraph in chapters[0].paragraphs] == [
        "Just one line.",
        "Another line.",
        "A third line.",
    ]
    assert chapters[0].paragraphs[0].source_location.attributes["char_start"] == 0


def test_txt_user_chapter_separator() -> None:
    text = "Intro\n\n***\n\nBody one.\n\n***\n\nBody two."
    chapters = detect_chapters(text, chapter_separator=r"(?m)^\*\*\*$")
    assert len(chapters) == 3
    assert {chapter.method for chapter in chapters} == {"USER_SEPARATOR"}


def test_txt_custom_paragraph_separator(tmp_path: Path) -> None:
    text = "Line one\nLine two\nLine three"
    path = tmp_path / "lines.txt"
    path.write_text(text, encoding="utf-8")
    _, chapters, _ = extract_txt_book(
        path,
        book_id="PRJ_TEST",
        side="source",
        paragraph_separator=r"\n",
    )
    assert [paragraph.raw_text for paragraph in chapters[0].paragraphs] == [
        "Line one",
        "Line two",
        "Line three",
    ]


def test_txt_empty_file_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.txt"
    path.write_text("   \n\n", encoding="utf-8")
    from translation_audit.txt.reader import TxtParseError

    with pytest.raises(TxtParseError):
        extract_txt_book(path, book_id="PRJ_TEST", side="source")
