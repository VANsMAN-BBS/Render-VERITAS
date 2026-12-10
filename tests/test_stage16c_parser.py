"""Stage 16C XHTML parser regression tests."""

from __future__ import annotations

from pathlib import Path

from translation_audit.epub.xhtml_parser import (
    parse_xhtml_document,
    resolve_xpath_text,
    text_for_element,
)
from translation_audit.utils.text import normalize_text

FIXTURES = Path(__file__).parent / "fixtures" / "stage16c"


def xhtml(body: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
        f"{body}</body></html>"
    ).encode("utf-8")


def parse(body: str, path: str = "test.xhtml"):
    return parse_xhtml_document(xhtml(body), path, 0)


def texts(nodes):
    return [normalize_text(node.raw_text) for node in nodes]


def test_standard_p_paragraphs() -> None:
    parsed = parse("<div><p>One</p><p>Two</p></div>")
    assert [node.node_type for node in parsed.nodes] == ["BODY_PARAGRAPH"] * 2
    assert texts(parsed.nodes) == ["One", "Two"]


def test_single_br_stays_in_one_paragraph() -> None:
    parsed = parse("<div>Line one<br/>Line two</div>")
    assert len(parsed.nodes) == 1
    assert "\n" in parsed.nodes[0].raw_text
    assert normalize_text(parsed.nodes[0].raw_text) == "Line one Line two"


def test_double_br_is_a_paragraph_boundary() -> None:
    parsed = parse("<div>Para one<br/><br/>Para two</div>")
    assert len(parsed.nodes) == 2
    assert texts(parsed.nodes) == ["Para one", "Para two"]


def test_three_br_makes_two_paragraphs_without_empty_node() -> None:
    parsed = parse("<div>Para one<br/><br/><br/>Para two</div>")
    assert len(parsed.nodes) == 2
    assert texts(parsed.nodes) == ["Para one", "Para two"]
    assert all(node.raw_text.strip() for node in parsed.nodes)


def test_div_with_inline_span_keeps_order() -> None:
    parsed = parse("<div>Alpha <span>Beta</span> Gamma<br/><br/>Delta</div>")
    assert len(parsed.nodes) == 2
    assert texts(parsed.nodes) == ["Alpha Beta Gamma", "Delta"]


def test_div_with_em_and_strong_keeps_inline_text() -> None:
    parsed = parse("<div><em>Em</em> and <strong>Strong</strong></div>")
    assert len(parsed.nodes) == 1
    assert texts(parsed.nodes) == ["Em and Strong"]


def test_heading_precedes_body_inside_container() -> None:
    parsed = parse("<div><h3>Heading</h3>Body one<br/><br/>Body two</div>")
    assert [node.node_type for node in parsed.nodes] == [
        "SECTION_HEADING",
        "BODY_PARAGRAPH",
        "BODY_PARAGRAPH",
    ]
    assert texts(parsed.nodes) == ["Heading", "Body one", "Body two"]


def test_nested_div_preserves_order_and_does_not_duplicate() -> None:
    parsed = parse("<div>Outer<div>Inner<br/><br/>Inner two</div>Tail</div>")
    assert texts(parsed.nodes) == ["Outer", "Inner", "Inner two", "Tail"]
    assert len(parsed.nodes) == 4


def test_nested_p_is_emitted_separately_in_order() -> None:
    parsed = parse("<div>Outer<p>Inner p</p>Tail</div>")
    assert texts(parsed.nodes) == ["Outer", "Inner p", "Tail"]


def test_empty_div_and_empty_p_do_not_create_fake_text() -> None:
    assert parse("<div>   </div>").nodes == []
    parsed = parse("<div><p></p>Text</div>")
    assert texts(parsed.nodes) == ["Text"]


def test_chinese_punctuation_is_preserved() -> None:
    parsed = parse("<div>第一段。第二句！<br/><br/>第二段？</div>")
    assert len(parsed.nodes) == 2
    assert "。" in parsed.nodes[0].raw_text
    assert "！" in parsed.nodes[0].raw_text
    assert "？" in parsed.nodes[1].raw_text


def test_english_quotes_apostrophes_and_dash_are_preserved() -> None:
    parsed = parse("<div>“Quote” and it's — dash<br/><br/>Next</div>")
    assert len(parsed.nodes) == 2
    assert "“Quote”" in parsed.nodes[0].raw_text
    assert "it's" in parsed.nodes[0].raw_text
    assert "—" in parsed.nodes[0].raw_text


def test_mixed_chinese_english_text() -> None:
    parsed = parse("<div>中文 English 混排<br/><br/>第二段</div>")
    assert texts(parsed.nodes) == ["中文 English 混排", "第二段"]


def test_nested_inline_elements() -> None:
    parsed = parse("<div><span><em>Deep</em> text</span> tail</div>")
    assert len(parsed.nodes) == 1
    assert texts(parsed.nodes) == ["Deep text tail"]


def test_irregular_whitespace_does_not_create_empty_paragraphs() -> None:
    parsed = parse("<div>  A  <br/><br/>  <br/><br/>  B  </div>")
    assert [text for text in texts(parsed.nodes) if text] == ["A", "B"]
    assert all(node.raw_text.strip() for node in parsed.nodes)


def test_real_zh_div_br_excerpt() -> None:
    data = (FIXTURES / "zh_div_br_excerpt.xhtml").read_bytes()
    parsed = parse_xhtml_document(data, "zh_div_br_excerpt.xhtml", 0)
    assert parsed.nodes[0].node_type == "SECTION_HEADING"
    body = [node for node in parsed.nodes if node.node_type == "BODY_PARAGRAPH"]
    assert len(body) == 4
    assert "你从火中行过" in texts(body)[0]
    assert "以赛亚书" in texts(body)[1]
    assert "火坑" in texts(body)[2]
    assert "强调" in texts(body)[3] and "加粗" in texts(body)[3]
    joined = normalize_text(" ".join(node.raw_text for node in body))
    assert "你从火中行过，必不被燃烧。" in joined
    assert joined.endswith("强调与加粗文字。")


def test_real_en_p_excerpt_is_unchanged() -> None:
    data = (FIXTURES / "en_p_paragraphs.xhtml").read_bytes()
    parsed = parse_xhtml_document(data, "en_p_paragraphs.xhtml", 0)
    assert [node.node_type for node in parsed.nodes] == [
        "CHAPTER_TITLE",
        "BODY_PARAGRAPH",
        "BODY_PARAGRAPH",
        "BLOCKQUOTE",
    ]
    assert texts(parsed.nodes)[1] == "First paragraph."
    assert "Second paragraph" in texts(parsed.nodes)[2]


def test_segment_locator_resolves_exact_segment() -> None:
    data = xhtml("<div>Para one<br/><br/>Para two</div>")
    parsed = parse_xhtml_document(data, "segments.xhtml", 0)
    assert len(parsed.nodes) == 2
    for node in parsed.nodes:
        assert text_for_element(node.element, node.text_mode) == node.raw_text
        text, digest = resolve_xpath_text(
            data,
            "segments.xhtml",
            parsed.xpath_for(node.element),
            node.text_mode,
        )
        assert text == node.raw_text
        assert digest
