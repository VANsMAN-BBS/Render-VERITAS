from __future__ import annotations

from pathlib import Path

from translation_audit.epub.locator import EpubLocator
from translation_audit.epub.reader import read_epub
from translation_audit.utils.text import normalize_text
from tests.epub_factory import DocumentSpec, NavSpec, write_epub, xhtml


def test_node_classification_text_modes_and_footnotes(tmp_path: Path, config) -> None:
    body = """
    <header><p>Running header</p></header>
    <section>
      <h1>Complex Chapter</h1>
      <div>Direct div text that has no paragraph wrapper.</div>
      <p>Body text with a note<a href="#fn1" epub:type="noteref">1</a> and   spacing<br/>next line.</p>
      <blockquote><p>A quoted paragraph.</p></blockquote>
      <ul><li>List item one</li><li><p>List item two in a paragraph.</p></li></ul>
      <figure>
        <img src="figure.png" alt="Alt text for figure"/>
        <figcaption>Figure caption text.</figcaption>
      </figure>
      <table>
        <caption>Table caption text.</caption>
        <tr><th>Header cell</th><td>Table cell text.</td></tr>
      </table>
      <aside epub:type="footnote" id="fn1"><p>Footnote text.</p></aside>
      <div class="custom-block">Unknown direct text.<p>Unknown nested paragraph.</p></div>
      <customtag>Unknown tag text.</customtag>
    </section>
    <footer><p>Running footer</p></footer>
    """
    path = tmp_path / "complex.epub"
    write_epub(
        path,
        title="Complex",
        documents=[
            DocumentSpec(
                "c1",
                "Text/ch1.xhtml",
                "Complex Chapter",
                xhtml("Complex Chapter", body),
            )
        ],
    )
    result = read_epub(path, "BOOK_COMPLEX01", "source", config)
    chapter = result.chapters[0]
    types = [paragraph.node_type for paragraph in chapter.paragraphs]
    assert "CHAPTER_TITLE" in types
    assert "BODY_PARAGRAPH" in types
    assert "HEADER_FOOTER" in types
    assert "UNCLASSIFIED_CONTENT" in types
    assert "BLOCKQUOTE" in types
    assert "LIST_ITEM" in types
    assert "FIGURE_CAPTION" in types
    assert "IMAGE" in types
    assert "TABLE_CAPTION" in types
    assert "TABLE_HEADER" in types
    assert "TABLE_CONTENT" in types
    assert "FOOTNOTE" in types
    assert len(chapter.footnote_links) == 1
    assert chapter.footnote_links[0]["status"] == "RESOLVED"
    footnote_ref = next(
        paragraph for paragraph in chapter.paragraphs if paragraph.footnote_refs
    )
    assert footnote_ref.footnote_refs[0]["target_fragment"] == "fn1"
    body_paragraph = next(
        paragraph
        for paragraph in chapter.paragraphs
        if paragraph.node_type == "BODY_PARAGRAPH" and "Body text" in paragraph.raw_text
    )
    assert "\n" in body_paragraph.raw_text
    assert "  " in body_paragraph.raw_text
    assert "  " not in body_paragraph.normalized_text
    assert body_paragraph.raw_text != body_paragraph.normalized_text
    image = next(paragraph for paragraph in chapter.paragraphs if paragraph.node_type == "IMAGE")
    assert image.raw_text == "Alt text for figure"
    assert image.source_location.text_mode == "attribute:alt"
    with EpubLocator(path, result.book) as locator:
        summary = locator.check_many(chapter.paragraphs)
    assert summary["failed"] == 0


def test_same_document_split_into_two_chapters(tmp_path: Path, config) -> None:
    path = tmp_path / "split.epub"
    body = (
        '<section id="ch1"><h1>Chapter A</h1><p>Alpha body.</p></section>'
        '<section id="ch2"><h1>Chapter B</h1><p>Beta body.</p></section>'
    )
    write_epub(
        path,
        title="Split",
        documents=[
            DocumentSpec("all", "Text/all.xhtml", "Chapters", xhtml("Chapters", body))
        ],
        navigation=[
            NavSpec("Chapter A", "Text/all.xhtml#ch1"),
            NavSpec("Chapter B", "Text/all.xhtml#ch2"),
        ],
    )
    result = read_epub(path, "BOOK_SPLIT001", "source", config)
    assert [chapter.title for chapter in result.chapters] == ["Chapter A", "Chapter B"]
    assert result.chapters[0].source_files == ["OEBPS/Text/all.xhtml"]
    assert result.chapters[0].paragraphs[-1].normalized_text == "Alpha body."
    assert result.chapters[1].paragraphs[-1].normalized_text == "Beta body."
    assert result.chapters[0].paragraphs[0].paragraph_id == "S_CH001_P0001"
    assert result.chapters[1].paragraphs[0].paragraph_id == "S_CH002_P0001"


def test_chapter_spanning_multiple_documents(tmp_path: Path, config) -> None:
    path = tmp_path / "span.epub"
    write_epub(
        path,
        title="Span",
        documents=[
            DocumentSpec("c1", "Text/a.xhtml", "One", xhtml("One", "<h1>One</h1><p>Start.</p>")),
            DocumentSpec("c2", "Text/b.xhtml", "Middle", xhtml("Middle", "<p>Continuation.</p>")),
            DocumentSpec("c3", "Text/c.xhtml", "Two", xhtml("Two", "<h1>Two</h1><p>End.</p>")),
        ],
        navigation=[
            NavSpec("One", "Text/a.xhtml"),
            NavSpec("Two", "Text/c.xhtml"),
        ],
    )
    result = read_epub(path, "BOOK_SPAN0001", "source", config)
    assert len(result.chapters) == 2
    assert result.chapters[0].source_files == [
        "OEBPS/Text/a.xhtml",
        "OEBPS/Text/b.xhtml",
    ]
    assert result.chapters[0].paragraphs[-1].normalized_text == "Continuation."
    assert result.chapters[1].source_files == ["OEBPS/Text/c.xhtml"]


def test_raw_text_is_preserved_and_normalization_is_non_destructive(tmp_path: Path, config) -> None:
    text = "  A\u00a0B   C\nD  "
    path = tmp_path / "normalize.epub"
    write_epub(
        path,
        title="Normalize",
        documents=[
            DocumentSpec(
                "c1",
                "Text/ch.xhtml",
                "Chapter",
                xhtml("Chapter", f"<h1>Chapter</h1><p>{text}</p>"),
            )
        ],
    )
    result = read_epub(path, "BOOK_NORM0001", "source", config)
    paragraph = result.chapters[0].paragraphs[-1]
    assert "\u00a0" in paragraph.raw_text
    assert "  " in paragraph.raw_text
    assert paragraph.normalized_text == normalize_text(paragraph.raw_text)
    assert "\u00a0" not in paragraph.normalized_text


def test_spine_fallback_splits_multiple_h1_and_documents(tmp_path: Path, config) -> None:
    path = tmp_path / "fallback.epub"
    write_epub(
        path,
        title="Fallback",
        documents=[
            DocumentSpec(
                "c1",
                "Text/a.xhtml",
                "A",
                xhtml(
                    "A",
                    "<h1>Chapter A</h1><p>Alpha.</p>"
                    "<h1>Chapter B</h1><p>Beta.</p>",
                ),
            ),
            DocumentSpec("c2", "Text/b.xhtml", "C", xhtml("C", "<h1>Chapter C</h1><p>Gamma.</p>")),
        ],
        navigation=[NavSpec("Only one boundary", "Text/a.xhtml")],
    )
    result = read_epub(path, "BOOK_FALL0001", "source", config)
    assert [chapter.title for chapter in result.chapters] == [
        "Chapter A",
        "Chapter B",
        "Chapter C",
    ]
    assert result.book.parse_report["segmentation_method"] == "SPINE_HEADING_FALLBACK"


def test_deterministic_ids_on_repeated_extraction(tmp_path: Path, config) -> None:
    path = tmp_path / "deterministic.epub"
    write_epub(
        path,
        title="Deterministic",
        documents=[
            DocumentSpec("c1", "Text/ch.xhtml", "Chapter", xhtml("Chapter", "<h1>Chapter</h1><p>Body.</p>"))
        ],
    )
    first = read_epub(path, "BOOK_DET00001", "source", config)
    second = read_epub(path, "BOOK_DET00001", "source", config)
    assert [p.paragraph_id for p in first.chapters[0].paragraphs] == [
        p.paragraph_id for p in second.chapters[0].paragraphs
    ]
    assert [p.source_location.dom_xpath for p in first.chapters[0].paragraphs] == [
        p.source_location.dom_xpath for p in second.chapters[0].paragraphs
    ]
