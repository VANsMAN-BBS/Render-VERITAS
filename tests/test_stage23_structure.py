"""Stage 23: nested TOC and chapter-boundary reliability."""

from __future__ import annotations

import os
import pathlib

import pytest

from translation_audit.config import AppConfig
from translation_audit.epub.reader import read_epub
from tests.epub_factory import DocumentSpec, NavSpec, write_epub, xhtml


@pytest.fixture()
def config() -> AppConfig:
    return AppConfig.load()


def _chapter(result, title: str):
    return next(chapter for chapter in result.chapters if chapter.title == title)


def test_epub3_nested_part_keeps_parent_and_chapter_hierarchy(tmp_path, config) -> None:
    path = tmp_path / "nested3.epub"
    write_epub(
        path,
        title="Nested",
        documents=[
            DocumentSpec("part1", "Text/part1.xhtml", "Part One", xhtml("Part One", "<h1>Part One</h1>")),
            DocumentSpec("ch1", "Text/ch1.xhtml", "One", xhtml("One", "<h2>One</h2><p>" + "Body one. " * 40 + "</p>")),
            DocumentSpec("ch2", "Text/ch2.xhtml", "Two", xhtml("Two", "<h2>Two</h2><p>" + "Body two. " * 40 + "</p>")),
        ],
        navigation=[
            NavSpec(
                "Part One",
                "Text/part1.xhtml",
                children=[
                    NavSpec("One", "Text/ch1.xhtml"),
                    NavSpec("Two", "Text/ch2.xhtml"),
                ],
            )
        ],
    )
    result = read_epub(path, "BOOK_NEST3", "source", config)
    assert [chapter.title for chapter in result.chapters] == ["One", "Two"]
    assert all(chapter.is_formal_chapter for chapter in result.chapters)
    assert _chapter(result, "One").part_label == "Part One"
    assert _chapter(result, "Two").part_label == "Part One"
    structure = result.book.parse_report["structure"]
    assert structure["node_count"] == 3
    part = next(item for item in structure["nodes"] if item["label"] == "Part One")
    assert part["classification"] == "PART_TITLE_PAGE"
    assert part["is_formal_chapter"] is False


def test_epub2_nested_ncx_part_has_children_and_formal_chapters(tmp_path, config) -> None:
    path = tmp_path / "nested2.epub"
    write_epub(
        path,
        title="Nested NCX",
        version="2.0",
        documents=[
            DocumentSpec("part", "Text/part.xhtml", "Book One", xhtml("Book One", "<h1>Book One</h1>")),
            DocumentSpec("ch1", "Text/ch1.xhtml", "First", xhtml("First", "<h2>First</h2><p>" + "Alpha. " * 30 + "</p>")),
            DocumentSpec("ch2", "Text/ch2.xhtml", "Second", xhtml("Second", "<h2>Second</h2><p>" + "Beta. " * 30 + "</p>")),
        ],
        navigation=[
            NavSpec(
                "Book One",
                "Text/part.xhtml",
                children=[
                    NavSpec("First", "Text/ch1.xhtml"),
                    NavSpec("Second", "Text/ch2.xhtml"),
                ],
            )
        ],
    )
    result = read_epub(path, "BOOK_NEST2", "source", config)
    assert result.book.parse_report["nav_source"] == "EPUB2_NCX"
    assert [chapter.title for chapter in result.chapters] == ["First", "Second"]
    assert result.book.parse_report["formal_chapter_count"] == 2


def test_part_page_with_real_body_is_preserved_but_not_formal(tmp_path, config) -> None:
    path = tmp_path / "partbody.epub"
    write_epub(
        path,
        title="Part Body",
        documents=[
            DocumentSpec(
                "part",
                "Text/part.xhtml",
                "Part One",
                xhtml("Part One", "<h1>Part One</h1><p>" + "Real part introduction. " * 30 + "</p>"),
            ),
            DocumentSpec("ch1", "Text/ch1.xhtml", "One", xhtml("One", "<h2>One</h2><p>" + "Chapter body. " * 30 + "</p>")),
        ],
        navigation=[
            NavSpec(
                "Part One",
                "Text/part.xhtml",
                children=[NavSpec("One", "Text/ch1.xhtml")],
            )
        ],
    )
    result = read_epub(path, "BOOK_PARTBODY", "source", config)
    part = _chapter(result, "Part One")
    assert part.is_formal_chapter is False
    assert part.structure_type == "PART_WITH_CONTENT"
    assert any("Real part introduction" in paragraph.normalized_text for paragraph in part.paragraphs)
    formal = [chapter for chapter in result.chapters if chapter.is_formal_chapter]
    assert [chapter.title for chapter in formal] == ["One"]


def test_title_only_transition_page_does_not_become_a_chapter(tmp_path, config) -> None:
    path = tmp_path / "transition.epub"
    transition = DocumentSpec("trans", "Text/trans.xhtml", "Part Two", xhtml("Part Two", "<h1>Part Two</h1>"))
    write_epub(
        path,
        title="Transition",
        documents=[
            DocumentSpec("ch1", "Text/ch1.xhtml", "One", xhtml("One", "<h2>One</h2><p>" + "One. " * 30 + "</p>")),
            transition,
            DocumentSpec("ch2", "Text/ch2.xhtml", "Two", xhtml("Two", "<h2>Two</h2><p>" + "Two. " * 30 + "</p>")),
        ],
        navigation=[
            NavSpec("One", "Text/ch1.xhtml"),
            NavSpec("Part Two", "Text/trans.xhtml"),
            NavSpec("Two", "Text/ch2.xhtml"),
        ],
    )
    result = read_epub(path, "BOOK_TRANS", "source", config)
    assert [chapter.title for chapter in result.chapters] == ["One", "Two"]
    structure = result.book.parse_report["structure"]
    excluded = structure["excluded_nodes"]
    assert any(item["label"] == "Part Two" and item["classification"] == "PART_TITLE_PAGE" for item in excluded)


def test_ncx_parent_alias_does_not_duplicate_chapter(tmp_path, config) -> None:
    path = tmp_path / "alias.epub"
    write_epub(
        path,
        title="Alias",
        version="2.0",
        documents=[
            DocumentSpec("ch1", "Text/ch1.xhtml", "First", xhtml("First", "<h1>First</h1><p>" + "First. " * 30 + "</p>")),
            DocumentSpec("ch2", "Text/ch2.xhtml", "Second", xhtml("Second", "<h1>Second</h1><p>" + "Second. " * 30 + "</p>")),
        ],
        navigation=[
            NavSpec(
                "First",
                "Text/ch1.xhtml",
                children=[
                    NavSpec("First", "Text/ch1.xhtml"),
                    NavSpec("Second", "Text/ch2.xhtml"),
                ],
            )
        ],
    )
    result = read_epub(path, "BOOK_ALIAS", "source", config)
    assert [chapter.title for chapter in result.chapters] == ["First", "Second"]
    assert len({chapter.source_files[0] for chapter in result.chapters}) == 2


def test_spine_order_wins_when_toc_order_disagrees(tmp_path, config) -> None:
    path = tmp_path / "order.epub"
    write_epub(
        path,
        title="Order",
        documents=[
            DocumentSpec("ch1", "Text/ch1.xhtml", "One", xhtml("One", "<h2>One</h2><p>" + "One. " * 30 + "</p>")),
            DocumentSpec("ch2", "Text/ch2.xhtml", "Two", xhtml("Two", "<h2>Two</h2><p>" + "Two. " * 30 + "</p>")),
        ],
        navigation=[
            NavSpec("Two", "Text/ch2.xhtml"),
            NavSpec("One", "Text/ch1.xhtml"),
        ],
    )
    result = read_epub(path, "BOOK_ORDER", "source", config)
    assert [chapter.title for chapter in result.chapters] == ["One", "Two"]


def test_broken_toc_href_falls_back_without_crashing(tmp_path, config) -> None:
    path = tmp_path / "broken.epub"
    write_epub(
        path,
        title="Broken",
        documents=[
            DocumentSpec("ch1", "Text/ch1.xhtml", "Chapter One", xhtml("Chapter One", "<h1>Chapter One</h1><p>" + "One. " * 30 + "</p>")),
            DocumentSpec("ch2", "Text/ch2.xhtml", "Chapter Two", xhtml("Chapter Two", "<h1>Chapter Two</h1><p>" + "Two. " * 30 + "</p>")),
        ],
        navigation=[
            NavSpec("Missing", "Text/missing.xhtml"),
            NavSpec("Chapter One", "Text/ch1.xhtml"),
        ],
    )
    result = read_epub(path, "BOOK_BROKEN", "source", config)
    assert result.chapters
    assert any("navigation target missing" in warning for warning in result.book.parse_report["warnings"])
    assert all(chapter.paragraphs for chapter in result.chapters)


def test_front_and_back_matter_are_not_formal(tmp_path, config) -> None:
    path = tmp_path / "matter.epub"
    write_epub(
        path,
        title="Matter",
        documents=[
            DocumentSpec("copy", "Text/copy.xhtml", "Copyright", xhtml("Copyright", "<p>Copyright text.</p>")),
            DocumentSpec("ch1", "Text/ch1.xhtml", "Chapter One", xhtml("Chapter One", "<h1>Chapter One</h1><p>" + "One. " * 30 + "</p>")),
            DocumentSpec("about", "Text/about.xhtml", "About the Author", xhtml("About the Author", "<p>" + "Author bio. " * 20 + "</p>")),
        ],
        navigation=[
            NavSpec("Copyright", "Text/copy.xhtml"),
            NavSpec("Chapter One", "Text/ch1.xhtml"),
            NavSpec("About the Author", "Text/about.xhtml"),
        ],
    )
    result = read_epub(path, "BOOK_MATTER", "source", config)
    assert [chapter.title for chapter in result.chapters] == ["Copyright", "Chapter One", "About the Author"]
    assert [chapter.is_formal_chapter for chapter in result.chapters] == [False, True, False]


def test_moon_project_regression_if_local_fixture_exists(config) -> None:
    root = (
        pathlib.Path(os.environ.get("LOCALAPPDATA", ""))
        / "TranslationAudit"
        / "projects"
        / "PRJ_a00b7e54d57a"
        / "input"
    )
    if not (root / "source.epub").is_file() or not (root / "target.epub").is_file():
        pytest.skip("local Moon project fixture is not available")
    source = read_epub(root / "source.epub", "PRJ_a00b7e54d57a", "source", config)
    target = read_epub(root / "target.epub", "PRJ_a00b7e54d57a", "target", config)
    source_formal = [chapter for chapter in source.chapters if chapter.is_formal_chapter]
    target_formal = [chapter for chapter in target.chapters if chapter.is_formal_chapter]
    assert len(source_formal) == 30
    assert len(target_formal) == 30
    assert [chapter.title for chapter in source_formal[:3]] == ["ONE", "TWO", "THREE"]
    assert source_formal[0].part_label == "BOOK ONE | THAT DINKUM THINKUM"
    assert target_formal[0].title == "第一章"
