from __future__ import annotations

from pathlib import Path

from translation_audit.alignment.alignment_validator import (
    validate_chapter_alignment,
    validate_paragraph_alignment,
)
from translation_audit.alignment.chapter_matcher import match_chapters
from translation_audit.alignment.paragraph_matcher import align_paragraphs
from translation_audit.epub.reader import read_epub
from tests.epub_factory import DocumentSpec, write_epub, xhtml


def _read_pair(tmp_path: Path, config, source_docs, target_docs):
    source_path = tmp_path / "source.epub"
    target_path = tmp_path / "target.epub"
    write_epub(source_path, title="Source", documents=source_docs)
    write_epub(target_path, title="Target", language="zh", documents=target_docs)
    source = read_epub(source_path, "BOOK_ALIGN001", "source", config)
    target = read_epub(target_path, "BOOK_ALIGN001", "target", config)
    return source, target


def test_chapter_one_to_many_and_many_to_one(tmp_path: Path, config) -> None:
    source_docs = [
        DocumentSpec("s1", "Text/s1.xhtml", "One", xhtml("One", "<h1>One</h1><p>First has 101.</p><p>First has 102.</p>")),
        DocumentSpec("s2", "Text/s2.xhtml", "Two", xhtml("Two", "<h1>Two</h1><p>Split begins with 201.</p><p>Split ends with 202.</p>")),
        DocumentSpec("s3", "Text/s3.xhtml", "Three", xhtml("Three", "<h1>Three</h1><p>Merge first 301.</p>")),
        DocumentSpec("s4", "Text/s4.xhtml", "Four", xhtml("Four", "<h1>Four</h1><p>Merge second 302.</p>")),
    ]
    target_docs = [
        DocumentSpec("t1", "Text/t1.xhtml", "一", xhtml("一", "<h1>第一章</h1><p>第一有 101。</p><p>第一有 102。</p>", language="zh")),
        DocumentSpec("t2", "Text/t2.xhtml", "二上", xhtml("二上", "<h1>第二章 上</h1><p>拆分开始，含 201。</p>", language="zh")),
        DocumentSpec("t3", "Text/t3.xhtml", "二下", xhtml("二下", "<h1>第二章 下</h1><p>拆分结束，含 202。</p>", language="zh")),
        DocumentSpec("t4", "Text/t4.xhtml", "三", xhtml("三", "<h1>第三章</h1><p>合并第一 301。</p><p>合并第二 302。</p>", language="zh")),
    ]
    source, target = _read_pair(tmp_path, config, source_docs, target_docs)
    index = match_chapters(source.book, target.book, source.chapters, target.chapters, config)
    check = validate_chapter_alignment(index, source.chapters, target.chapters, config)
    assert check["valid"], check["errors"]
    relations = [group.relation for group in index.groups]
    assert relations == ["ONE_TO_ONE", "ONE_TO_MANY", "MANY_TO_ONE"]
    assert index.groups[1].source_chapter_ids == ["S_CH002"]
    assert index.groups[1].target_chapter_ids == ["T_CH002", "T_CH003"]
    assert index.groups[2].source_chapter_ids == ["S_CH003", "S_CH004"]
    assert index.groups[2].target_chapter_ids == ["T_CH004"]
    assert index.groups[1].needs_agent_alignment is True
    assert index.groups[2].needs_agent_alignment is True


def test_paragraph_split_and_merge(tmp_path: Path, config) -> None:
    source_docs = [
        DocumentSpec(
            "s1",
            "Text/s.xhtml",
            "Chapter",
            xhtml(
                "Chapter",
                "<h1>Chapter</h1>"
                "<p>Split body has 501 and ends here. Split body also has 502 and continues.</p>"
                "<p>Merge first has 601.</p>"
                "<p>Merge second has 602.</p>",
            ),
        )
    ]
    target_docs = [
        DocumentSpec(
            "t1",
            "Text/t.xhtml",
            "Chapter",
            xhtml(
                "Chapter",
                "<h1>第一章</h1>"
                "<p>拆分主体包含 501，到此结束。</p>"
                "<p>拆分主体还包含 502，继续。</p>"
                "<p>合并第一部分有 601。合并第二部分有 602。</p>",
                language="zh",
            ),
        )
    ]
    source, target = _read_pair(tmp_path, config, source_docs, target_docs)
    index = match_chapters(source.book, target.book, source.chapters, target.chapters, config)
    group = index.groups[0]
    alignment = align_paragraphs(
        group,
        [source.chapters[0]],
        [target.chapters[0]],
        config,
    )
    check = validate_paragraph_alignment(
        alignment, [source.chapters[0]], [target.chapters[0]], config
    )
    assert check["valid"], check["errors"]
    matched = [
        group
        for group in alignment.groups
        if group.source_paragraph_ids and group.target_paragraph_ids
    ]
    split_groups = [
        group
        for group in matched
        if len(group.source_paragraph_ids) == 1 and len(group.target_paragraph_ids) == 2
    ]
    merge_groups = [
        group
        for group in matched
        if len(group.source_paragraph_ids) == 2 and len(group.target_paragraph_ids) == 1
    ]
    assert split_groups, [(g.source_paragraph_ids, g.target_paragraph_ids) for g in matched]
    assert merge_groups, [(g.source_paragraph_ids, g.target_paragraph_ids) for g in matched]
    assert all(group.needs_agent_alignment for group in split_groups + merge_groups)


def test_unmatched_source_chapter_is_retained(tmp_path: Path, config) -> None:
    source_docs = [
        DocumentSpec("s1", "Text/s1.xhtml", "One", xhtml("One", "<h1>One</h1><p>Body 701.</p>")),
        DocumentSpec("s2", "Text/s2.xhtml", "Two", xhtml("Two", "<h1>Two</h1><p>Body 702.</p>")),
    ]
    target_docs = [
        DocumentSpec("t1", "Text/t1.xhtml", "一", xhtml("一", "<h1>一</h1><p>正文 701。</p>", language="zh")),
    ]
    source, target = _read_pair(tmp_path, config, source_docs, target_docs)
    index = match_chapters(source.book, target.book, source.chapters, target.chapters, config)
    assert index.unmatched_source == ["S_CH002"]
    unmatched = [
        group for group in index.groups if group.relation == "UNMATCHED_SOURCE"
    ]
    assert unmatched and unmatched[0].target_chapter_ids == []
    assert validate_chapter_alignment(index, source.chapters, target.chapters, config)["valid"]


def test_source_paragraph_without_target_is_retained(tmp_path: Path, config) -> None:
    source_docs = [
        DocumentSpec(
            "s1",
            "Text/s.xhtml",
            "Chapter",
            xhtml(
                "Chapter",
                "<h1>Chapter</h1><p>Present one 801.</p><p>Missing two 802.</p><p>Present three 803.</p>",
            ),
        )
    ]
    target_docs = [
        DocumentSpec(
            "t1",
            "Text/t.xhtml",
            "一",
            xhtml("一", "<h1>一</h1><p>存在一 801。</p><p>存在三 803。</p>", language="zh"),
        )
    ]
    source, target = _read_pair(tmp_path, config, source_docs, target_docs)
    index = match_chapters(source.book, target.book, source.chapters, target.chapters, config)
    alignment = align_paragraphs(
        index.groups[0], [source.chapters[0]], [target.chapters[0]], config
    )
    unmatched = [
        group
        for group in alignment.groups
        if group.status == "UNMATCHED_SOURCE"
    ]
    assert len(unmatched) == 1
    assert unmatched[0].needs_agent_alignment is True


def test_target_extra_paragraph_is_retained(tmp_path: Path, config) -> None:
    source_docs = [
        DocumentSpec(
            "s1",
            "Text/s.xhtml",
            "Chapter",
            xhtml("Chapter", "<h1>Chapter</h1><p>Present one 811.</p>"),
        )
    ]
    target_docs = [
        DocumentSpec(
            "t1",
            "Text/t.xhtml",
            "一",
            xhtml(
                "一",
                "<h1>一</h1><p>存在一 811。</p><p>额外段落 999。</p>",
                language="zh",
            ),
        )
    ]
    source, target = _read_pair(tmp_path, config, source_docs, target_docs)
    index = match_chapters(source.book, target.book, source.chapters, target.chapters, config)
    alignment = align_paragraphs(
        index.groups[0], [source.chapters[0]], [target.chapters[0]], config
    )
    unmatched = [
        group
        for group in alignment.groups
        if group.status == "UNMATCHED_TARGET"
    ]
    assert len(unmatched) == 1
    assert unmatched[0].needs_agent_alignment is True


def test_alignment_validator_rejects_duplicate_paragraph(tmp_path: Path, config) -> None:
    source_docs = [
        DocumentSpec("s1", "Text/s.xhtml", "Chapter", xhtml("Chapter", "<h1>Chapter</h1><p>Body.</p>"))
    ]
    target_docs = [
        DocumentSpec("t1", "Text/t.xhtml", "一", xhtml("一", "<h1>一</h1><p>正文。</p>", language="zh"))
    ]
    source, target = _read_pair(tmp_path, config, source_docs, target_docs)
    index = match_chapters(source.book, target.book, source.chapters, target.chapters, config)
    alignment = align_paragraphs(
        index.groups[0], [source.chapters[0]], [target.chapters[0]], config
    )
    first = alignment.groups[0]
    alignment.groups.append(first)
    check = validate_paragraph_alignment(
        alignment, [source.chapters[0]], [target.chapters[0]], config
    )
    assert check["valid"] is False
    assert any("duplicate alignment id" in error for error in check["errors"])
