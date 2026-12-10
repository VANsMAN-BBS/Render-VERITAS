"""Stage 20 TXT layout-aware segmentation tests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from translation_audit.txt.reader import (
    PARAGRAPH_RULE_VERSION,
    detect_chapters,
    extract_txt_book,
    read_text_file,
    segment_text,
    split_paragraphs,
)


def _write(tmp_path: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    path = tmp_path / name
    path.write_bytes(text.encode(encoding))
    return path


def test_blank_line_paragraphs() -> None:
    text = "第一段正文。\n\n第二段正文。\n\n第三段正文。"
    paragraphs = split_paragraphs(text)
    assert [p.text for p in paragraphs] == ["第一段正文。", "第二段正文。", "第三段正文。"]
    assert {p.layout for p in paragraphs} == {"BLANK_LINE"}


def test_crlf_lf_cr_and_mixed_newlines(tmp_path: Path) -> None:
    text = "第一段。\r\n\r\n第二段。\r\r第三段。\n\n第四段。"
    path = _write(tmp_path, "mixed.txt", text)
    decoded = read_text_file(path)
    assert decoded.newline_style == "CRLF"
    assert "\r" not in decoded.text
    paragraphs = split_paragraphs(decoded.text)
    assert [p.text for p in paragraphs] == ["第一段。", "第二段。", "第三段。", "第四段。"]


def test_utf8_bom_utf16_le_be(tmp_path: Path) -> None:
    text = "第一段。\r\n\r\n第二段。"
    bom_path = _write(tmp_path, "bom.txt", "\ufeff" + text, "utf-8")
    assert read_text_file(bom_path).text == "第一段。\n\n第二段。"
    for codec, prefix in (("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")):
        path = tmp_path / f"{codec}.txt"
        path.write_bytes(prefix + text.encode(codec))
        assert read_text_file(path).text == "第一段。\n\n第二段。"


def test_single_newline_sentence_lines_split() -> None:
    text = "第一段正文。\n第二段正文。\n第三段正文。"
    paragraphs = split_paragraphs(text)
    assert [p.text for p in paragraphs] == ["第一段正文。", "第二段正文。", "第三段正文。"]
    assert {p.layout for p in paragraphs} == {"SINGLE_LINE"}


def test_fixed_width_wrapped_lines_stay_one_paragraph() -> None:
    text = (
        "This is a deliberately long line of prose that reaches the width limit and\n"
        "continues on the next line without a sentence ending at the break point\n"
        "before the paragraph finally ends."
    )
    paragraphs = split_paragraphs(text)
    assert len(paragraphs) == 1
    assert paragraphs[0].layout == "WRAPPED_LINES"
    assert "\n" in paragraphs[0].text


def test_indented_one_line_per_paragraph() -> None:
    text = (
        "书名\n译者\n\n"
        "公元5406年\n\n"
        "\u3000\u3000第一段。\n"
        "\u3000\u3000第二段。\n"
        "\u3000\u3000第三段。\n"
        "\u3000\u3000第四段。\n"
    )
    paragraphs, metadata = segment_text(text)
    assert metadata["strategy"] == "INDENTED"
    assert [p.text for p in paragraphs] == [
        "书名\n译者",
        "公元5406年",
        "第一段。",
        "第二段。",
        "第三段。",
        "第四段。",
    ]
    assert {p.layout for p in paragraphs} == {"INDENTED_PARAGRAPH"}


def test_indented_continuation_is_appended() -> None:
    text = (
        "\u3000\u3000第一段的第一行。\n"
        "第一段的续行。\n"
        "\u3000\u3000第二段。\n"
        "\u3000\u3000第三段。\n"
    )
    paragraphs, metadata = segment_text(text)
    assert metadata["strategy"] == "INDENTED"
    assert len(paragraphs) == 3
    assert paragraphs[0].text == "第一段的第一行。\n第一段的续行。"


def test_dialogue_paragraph_boundaries() -> None:
    text = "“你准备好了吗？”\n“还没有。”\n“那就等等。”"
    paragraphs = split_paragraphs(text)
    assert [p.text for p in paragraphs] == ["“你准备好了吗？”", "“还没有。”", "“那就等等。”"]


def test_poetry_lines_preserved_without_forced_merge() -> None:
    text = "山高月小\n水落石出\n清风徐来"
    paragraphs, metadata = segment_text(text)
    assert len(paragraphs) == 1
    assert paragraphs[0].layout == "CONSERVATIVE_BLOCK"
    assert paragraphs[0].text == text
    assert metadata["warnings"]


def test_list_items_keep_item_boundaries() -> None:
    text = "- 第一项\n- 第二项\n- 第三项"
    paragraphs, metadata = segment_text(text)
    assert metadata["strategy"] == "LIST"
    assert [p.text for p in paragraphs] == ["- 第一项", "- 第二项", "- 第三项"]
    assert {p.layout for p in paragraphs} == {"LIST_ITEM"}


@pytest.mark.parametrize(
    "heading,second",
    [
        ("Chapter One", "Chapter Two"),
        ("CHAPTER ONE", "CHAPTER TWO"),
        ("第 一 章", "第 二 章"),
        ("第一章", "第二章"),
        ("序言", "第一章"),
        ("前言", "第一章"),
        ("Prologue", "Chapter One"),
        ("Epilogue", "Chapter One"),
        ("Appendix", "Chapter One"),
    ],
)
def test_chapter_heading_variants(heading: str, second: str) -> None:
    text = f"{heading}\n\nBody one.\n\n{second}\n\nBody two."
    chapters = detect_chapters(text)
    assert len(chapters) >= 2
    assert chapters[0].title.strip() == heading


def test_consecutive_blank_lines_do_not_create_empty_paragraphs() -> None:
    text = "第一段。\n\n\n\n第二段。\n\n\n第三段。\n\n"
    paragraphs = split_paragraphs(text)
    assert [p.text for p in paragraphs] == ["第一段。", "第二段。", "第三段。"]
    assert all(p.text.strip() for p in paragraphs)


def test_trailing_newline_no_extra_paragraph() -> None:
    paragraphs = split_paragraphs("第一段。\n\n第二段。\n")
    assert [p.text for p in paragraphs] == ["第一段。", "第二段。"]


def test_long_paragraph_not_truncated() -> None:
    text = "长" * 8000
    paragraphs = split_paragraphs(text)
    assert len(paragraphs) == 1
    assert len(paragraphs[0].text) == 8000


def test_duplicate_content_not_deduped() -> None:
    paragraphs = split_paragraphs("相同内容。\n\n相同内容。")
    assert [p.text for p in paragraphs] == ["相同内容。", "相同内容。"]


def test_offsets_cover_text_and_locators_are_valid(tmp_path: Path) -> None:
    text = (
        "Chapter One\n\n"
        "First paragraph line one.\n\n"
        "First paragraph line two.\n\n"
        "\u3000\u3000第二段第一行。\n"
        "\u3000\u3000第二段第二行。\n"
        "\u3000\u3000第二段第三行。\n"
    )
    path = _write(tmp_path, "offsets.txt", text)
    book, chapters, decoded = extract_txt_book(path, book_id="PRJ_TEST", side="source")
    paragraphs = [p for chapter in chapters for p in chapter.paragraphs]
    covered = "".join(
        decoded.text[
            p.source_location.attributes["char_start"] : p.source_location.attributes["char_end"]
        ]
        for p in paragraphs
    )
    assert re.sub(r"\s+", "", covered) == re.sub(r"\s+", "", decoded.text)
    for paragraph in paragraphs:
        attributes = paragraph.source_location.attributes
        start = attributes["char_start"]
        end = attributes["char_end"]
        assert 0 <= start < end <= len(decoded.text)
        assert decoded.text[start:end].strip() == paragraph.raw_text
        assert attributes["paragraph_rule_version"] == PARAGRAPH_RULE_VERSION
        assert attributes["paragraph_layout"]
        assert paragraph.chapter_id in {chapter.chapter_id for chapter in chapters}
    assert book.parse_report["paragraph_rule_version"] == PARAGRAPH_RULE_VERSION


def test_stable_parse_and_unique_ids(tmp_path: Path) -> None:
    text = "第一段。\n第二段。\n第三段。\n\n\u3000\u3000第四段。\n\u3000\u3000第五段。\n"
    path = _write(tmp_path, "stable.txt", text)
    first_book, first_chapters, _ = extract_txt_book(path, book_id="PRJ_TEST", side="target")
    second_book, second_chapters, _ = extract_txt_book(path, book_id="PRJ_TEST", side="target")
    first = [
        (
            p.paragraph_id,
            p.raw_text,
            p.source_location.attributes["char_start"],
            p.source_location.attributes["char_end"],
        )
        for chapter in first_chapters
        for p in chapter.paragraphs
    ]
    second = [
        (
            p.paragraph_id,
            p.raw_text,
            p.source_location.attributes["char_start"],
            p.source_location.attributes["char_end"],
        )
        for chapter in second_chapters
        for p in chapter.paragraphs
    ]
    assert first == second
    assert len({item[0] for item in first}) == len(first)
    assert first_book.parse_report["paragraph_layouts"] == second_book.parse_report["paragraph_layouts"]


def test_empty_file_rejected(tmp_path: Path) -> None:
    from translation_audit.txt.reader import TxtParseError

    path = _write(tmp_path, "empty.txt", " \n\n\t\n")
    with pytest.raises(TxtParseError):
        extract_txt_book(path, book_id="PRJ_TEST", side="source")
