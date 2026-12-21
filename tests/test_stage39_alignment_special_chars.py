"""Stage 39 rule-alignment special-character compatibility tests.

Deterministic synthetic cases cover square/full-width brackets, decorative
wrappers, HTML entities, cross-line brackets, unbalanced brackets, raw evidence
preservation, Stage 33 ordering and classification-only wrapper stripping.
No real project or Provider is used.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from translation_audit.alignment.alignment_validator import validate_paragraph_alignment
from translation_audit.alignment.global_aligner import align_paragraphs_global
from translation_audit.config import AppConfig
from translation_audit.epub.structure import _label_kind
from translation_audit.models.alignment import ChapterAlignment
from translation_audit.models.chapter import Chapter
from translation_audit.models.paragraph import Paragraph, ParagraphLocation
from translation_audit.services.extraction_service import ExtractionService
from translation_audit.services.import_service import ImportService
from translation_audit.services.project_service import ProjectService
from translation_audit.services.rule_alignment_service import RuleAlignmentService
from translation_audit.services.runtime import RuntimeConfig
from translation_audit.txt.reader import detect_chapters
from translation_audit.utils.hashing import sha256_text
from translation_audit.utils.paths import atomic_write_json
from translation_audit.utils.text import (
    normalize_for_match,
    normalize_text,
    strip_decorative_wrappers,
)
from tests.epub_factory import DocumentSpec, NavSpec, write_epub, xhtml


def _paragraph(pid: str, chapter_id: str, ordinal: int, text: str) -> Paragraph:
    return Paragraph.create(
        paragraph_id=pid,
        chapter_id=chapter_id,
        node_type="BODY_PARAGRAPH",
        raw_text=text,
        source_location=ParagraphLocation(
            epub_path="OEBPS/ch.xhtml",
            spine_index=ordinal,
            dom_xpath=f"/html/body/p[{ordinal}]",
            text_sha256=sha256_text(text),
        ),
        ordinal=ordinal,
    )


def _build_alignment_project(
    tmp_path: Path,
    source_texts: list[str],
    target_texts: list[str],
    *,
    source_title: str = "[Chapter One]",
    target_title: str = "［第一章］",
):
    runtime = RuntimeConfig.from_env(data_dir=tmp_path / "data").ensure()
    projects = ProjectService(runtime)
    project_id = projects.create_project(
        "Stage 39 brackets", source_language="en", target_language="zh-CN"
    )["project_id"]
    extraction = ExtractionService(runtime, projects)
    for side, texts, title in (
        ("source", source_texts, source_title),
        ("target", target_texts, target_title),
    ):
        cid = ("S_" if side == "source" else "T_") + "CH001"
        paragraphs = [
            _paragraph(f"{cid}_P{index:04d}", cid, index, text)
            for index, text in enumerate(texts, start=1)
        ]
        chapter = {
            "chapter_id": cid,
            "side": side,
            "book_id": project_id,
            "ordinal": 1,
            "title": title,
            "nav_label": title,
            "source_files": [],
            "spine_indices": [0],
            "paragraphs": [paragraph.to_dict() for paragraph in paragraphs],
        }
        payload = {
            "schema_version": "1.0.0",
            "book": {
                "book_id": project_id,
                "side": side,
                "metadata": {"title": "Synthetic"},
                "epub_version": "3.0",
                "opf_path": "x",
                "parser_version": "1.0.0",
                "schema_version": "1.0.0",
                "chapters": [
                    {"chapter_id": cid, "ordinal": 1, "title": title}
                ],
            },
            "chapters": [chapter],
            "extraction": {"side": side, "format": "EPUB"},
        }
        atomic_write_json(runtime.project_extracted_dir(project_id) / f"{side}.json", payload)
    service = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
    return runtime, projects, extraction, project_id, service


BRACKET_PAIRS = [
    ("[Chapter One]", "［第一章］"),
    ("He said [quietly] and left.", "他[轻声地]说完便离开了。"),
    ("[Wait!] He shouted.", "“[等等！]”他喊道。"),
    ("[[Note]]", "［［注］］"),
    ("[]", "［］"),
    ("[12]", "［12］"),
    ("[A-B/C]", "［A-B/C］"),
    ("[注释]（说明）", "［注释］（说明）"),
    ("[A+B] (C?) {D}", "［A+B］ (C?) {D}"),
    ("【注】〈说明〉", "【注】〈说明〉"),
]


def test_bracket_table_alignment_matches_in_order_and_preserves_raw_text(
    tmp_path: Path,
) -> None:
    sources = [item[0] for item in BRACKET_PAIRS]
    targets = [item[1] for item in BRACKET_PAIRS]
    runtime, projects, _extraction, project_id, service = _build_alignment_project(
        tmp_path, sources, targets
    )
    try:
        stats = service.run(project_id)
        assert stats["chapter_group_count"] == 1
        assert stats["matched_paragraph_groups"] == len(BRACKET_PAIRS)
        assert stats["unmatched_source_paragraphs"] == 0
        assert stats["unmatched_target_paragraphs"] == 0
        payload = json.loads(
            (
                runtime.project_alignment_dir(project_id) / "paragraphs" / "CH001.json"
            ).read_text(encoding="utf-8")
        )
        groups = payload["groups"]
        assert len(groups) == len(BRACKET_PAIRS)
        source_positions: list[int] = []
        target_positions: list[int] = []
        for index, group in enumerate(groups, start=1):
            assert group["source_paragraph_ids"] == [f"S_CH001_P{index:04d}"]
            assert group["target_paragraph_ids"] == [f"T_CH001_P{index:04d}"]
            source_positions.append(
                int(group["source_paragraph_ids"][0].rsplit("P", 1)[1])
            )
            target_positions.append(
                int(group["target_paragraph_ids"][0].rsplit("P", 1)[1])
            )
        assert source_positions == list(range(1, len(BRACKET_PAIRS) + 1))
        assert target_positions == list(range(1, len(BRACKET_PAIRS) + 1))

        # Extracted raw/normalized evidence must still contain the exact brackets.
        for side in ("source", "target"):
            extracted = json.loads(
                (runtime.project_extracted_dir(project_id) / f"{side}.json").read_text(
                    encoding="utf-8"
                )
            )
            expected = sources if side == "source" else targets
            paragraphs = extracted["chapters"][0]["paragraphs"]
            assert [item["raw_text"] for item in paragraphs] == expected
            for item, raw in zip(paragraphs, expected):
                assert normalize_text(raw) == item["normalized_text"]
                assert normalize_text(raw) == normalize_text(raw)
    finally:
        projects.close()


def test_bracket_edge_variants_cross_line_unbalanced_and_spacing(tmp_path: Path) -> None:
    sources = [
        "[ spaced ] and [spaced] spaces around brackets",
        "   [leading and trailing]   ",
        "He began [a note\nthat crosses lines] and ended.",
        "Unbalanced [ bracket only",
        "Closing ] only",
        "[A+B]? (C*) {D} [E|F] \\ [G^H]",
    ]
    targets = [
        "［ 带空格 ］和［带空格］ 方括号前后空格",
        "   ［开头和结尾］   ",
        "他开始[跨行注释\n继续]并结束。",
        "不平衡 [ 括号",
        "只有 ]",
        "［A+B］？ (C*) {D} ［E|F］ \\ ［G^H］",
    ]
    runtime, projects, _extraction, project_id, service = _build_alignment_project(
        tmp_path, sources, targets
    )
    try:
        stats = service.run(project_id)
        assert stats["chapter_group_count"] == 1
        assert stats["matched_paragraph_groups"] == len(sources)
        assert stats["unmatched_source_paragraphs"] == 0
        assert stats["unmatched_target_paragraphs"] == 0
        for side, expected in (("source", sources), ("target", targets)):
            extracted = json.loads(
                (runtime.project_extracted_dir(project_id) / f"{side}.json").read_text(
                    encoding="utf-8"
                )
            )
            paragraphs = extracted["chapters"][0]["paragraphs"]
            assert [item["raw_text"] for item in paragraphs] == expected
            joined = "".join(item["raw_text"] for item in paragraphs)
            brackets = "[]" if side == "source" else "［］"
            assert all(char in joined for char in brackets)
    finally:
        projects.close()


def test_mixed_source_only_target_only_bracket_groups_keep_stage33_order(
    tmp_path: Path,
) -> None:
    sources = [
        "Source one has [anchor] 11.",
        "Source-only paragraph [only in source] 22.",
        "Source three has [anchor] 33.",
    ]
    targets = [
        "译文一包含[锚点] 11。",
        "仅译文存在的段落[只在译文] 44。",
        "译文三包含[锚点] 33。",
    ]
    runtime, projects, _extraction, project_id, service = _build_alignment_project(
        tmp_path, sources, targets
    )
    try:
        stats = service.run(project_id)
        assert stats["chapter_group_count"] == 1
        payload = json.loads(
            (
                runtime.project_alignment_dir(project_id) / "paragraphs" / "CH001.json"
            ).read_text(encoding="utf-8")
        )
        groups = payload["groups"]
        source_order = [
            int(pid.rsplit("P", 1)[1])
            for group in groups
            for pid in group["source_paragraph_ids"]
        ]
        target_order = [
            int(pid.rsplit("P", 1)[1])
            for group in groups
            for pid in group["target_paragraph_ids"]
        ]
        assert source_order == sorted(source_order)
        assert target_order == sorted(target_order)
        assert len(source_order) == len(set(source_order))
        assert len(target_order) == len(set(target_order))
        assert stats["source_paragraph_count"] == 3
        assert stats["target_paragraph_count"] == 3
    finally:
        projects.close()


def test_txt_bracket_heading_detection_preserves_titles_and_avoids_false_positives() -> None:
    text = (
        "[Chapter One]\n\n"
        "He said [quietly] and left.\n\n"
        "［第二章］\n\n"
        "第二段包含[方括号]。\n\n"
        "【序章】\n\n"
        "[1] This is not a chapter heading.\n"
        "[Chapter Four is mentioned in prose, without closing bracket\n"
    )
    chapters = detect_chapters(text)
    assert [chapter.title for chapter in chapters] == [
        "[Chapter One]",
        "［第二章］",
        "【序章】",
    ]
    assert all(chapter.method == "HEADING_PATTERN" for chapter in chapters)
    assert "[" in chapters[0].title and "]" in chapters[0].title
    assert "［" in chapters[1].title and "］" in chapters[1].title
    # Raw text ranges still cover the complete source without deleting brackets.
    covered = "".join(text[chapter.start : chapter.end] for chapter in chapters)
    assert "[quietly]" in covered
    assert "【序章】" in covered
    assert "[1] This is not a chapter heading." in covered


def test_utf8_and_decorative_wrapper_classification_is_conservative() -> None:
    assert strip_decorative_wrappers("  [Chapter One]  ") == "Chapter One"
    assert strip_decorative_wrappers("［第一章］") == "第一章"
    assert strip_decorative_wrappers("[[Note]]") == "Note"
    assert strip_decorative_wrappers("[Part One") == "[Part One"
    assert strip_decorative_wrappers("Part One]") == "Part One]"
    assert strip_decorative_wrappers("[A)") == "[A)"
    assert strip_decorative_wrappers("[]") == "[]"
    # Classification is wrapper tolerant, but normalized text is not rewritten.
    assert _label_kind("[Part One]") == "part"
    assert _label_kind("【目录】") == "front"
    assert _label_kind("《附录》") == "back"
    assert _label_kind("[Chapter One]") is None
    assert normalize_text("[Chapter One]") == "[Chapter One]"
    assert normalize_for_match("[Chapter One]") == "[chapter one]"
    assert normalize_for_match("[Note]") != normalize_for_match("Note")
    assert normalize_text("［第一章］") == "［第一章］"


def test_epub_bracket_entity_decoding_extraction_and_alignment(tmp_path: Path) -> None:
    source_body = (
        "<section><h1>[Chapter One]</h1>"
        "<p>[Note] A bracket at the start.</p>"
        "<p>He said [quietly] and left.</p>"
        "<p>[[Note]] and [] and [12] and [A-B/C].</p>"
        "<p>[A+B] (C?) {D} and [注释]（说明）.</p>"
        "<p>&lbrack;Entity&rbrack; and &#91;12&#93; and &amp; kept.</p>"
        "<p>[Cross-line note\ncontinues here] at the end.</p>"
        "</section>"
    )
    target_body = (
        "<section><h1>［第一章］</h1>"
        "<p>［注］开头就有方括号。</p>"
        "<p>他[轻声地]说完便离开了。</p>"
        "<p>［［注］］和［］以及［12］和［A-B/C］。</p>"
        "<p>［A+B］ (C?) {D} 和［注释］（说明）。</p>"
        "<p>［实体］和［12］以及 和 保留。</p>"
        "<p>［跨行注释\n继续］在结尾。</p>"
        "</section>"
    )
    source_epub = write_epub(
        tmp_path / "source.epub",
        title="Bracket Source",
        documents=[
            DocumentSpec(
                "s1",
                "Text/ch1.xhtml",
                "[Chapter One]",
                xhtml("[Chapter One]", source_body),
            )
        ],
        navigation=[NavSpec("[Chapter One]", "Text/ch1.xhtml")],
    )
    target_epub = write_epub(
        tmp_path / "target.epub",
        title="Bracket Target",
        language="zh",
        documents=[
            DocumentSpec(
                "t1",
                "Text/ch1.xhtml",
                "［第一章］",
                xhtml("［第一章］", target_body, language="zh"),
            )
        ],
        navigation=[NavSpec("［第一章］", "Text/ch1.xhtml")],
    )
    runtime = RuntimeConfig.from_env(data_dir=tmp_path / "data").ensure()
    projects = ProjectService(runtime)
    project_id = projects.create_project(
        "Stage 39 EPUB brackets", source_language="en", target_language="zh-CN"
    )["project_id"]
    imports = ImportService(runtime, projects)
    imports.import_file(project_id, "source", source_epub)
    imports.import_file(project_id, "target", target_epub)
    extraction = ExtractionService(runtime, projects, AppConfig.load())
    try:
        extraction.extract(project_id)
        extracted_texts: dict[str, list[str]] = {}
        for side in ("source", "target"):
            payload = extraction.load_extracted(project_id, side)
            assert len(payload["chapters"]) == 1
            chapter = payload["chapters"][0]
            assert chapter["title"] in {"[Chapter One]", "［第一章］"}
            texts = [paragraph["raw_text"] for paragraph in chapter["paragraphs"]]
            extracted_texts[side] = texts
            assert any("[" in text or "［" in text for text in texts)
        # Named/numeric HTML entities are decoded to literal bracket characters.
        assert any("&lbrack;" not in text for text in extracted_texts["source"])
        assert any(
            "[Entity] and [12] and & kept." in text for text in extracted_texts["source"]
        )
        assert any("[Cross-line note" in text for text in extracted_texts["source"])

        service = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
        stats = service.run(project_id)
        assert stats["chapter_group_count"] == 1
        assert stats["matched_paragraph_groups"] == 7
        assert stats["unmatched_source_paragraphs"] == 0
        assert stats["unmatched_target_paragraphs"] == 0
        # Extraction payload stays byte-for-byte semantically untouched after alignment.
        for side in ("source", "target"):
            payload = extraction.load_extracted(project_id, side)
            paragraphs = payload["chapters"][0]["paragraphs"]
            assert [paragraph["raw_text"] for paragraph in paragraphs] == extracted_texts[side]
    finally:
        projects.close()


def test_bracket_alignment_fuzz_is_deterministic_and_never_drops_brackets() -> None:
    rng = random.Random(39)
    alphabet = list(
        "abc XYZ .,!?[]［］【】〈〉(){}0123456789+-*/\\^$|?*“”‘’—：；。，、"
    ) + ["[1]", "［2］", "[[Note]]", "[]"]
    config = AppConfig.load()

    def make_chapter(chapter_id: str, side: str, texts: list[str]) -> Chapter:
        return Chapter(
            chapter_id=chapter_id,
            side=side,
            book_id="BOOK_STAGE39_FUZZ",
            ordinal=1,
            title="[Title]",
            nav_label="[Title]",
            source_files=["OEBPS/ch.xhtml"],
            spine_indices=[1],
            paragraphs=[
                _paragraph(f"{chapter_id}_P{index:04d}", chapter_id, index, text)
                for index, text in enumerate(texts, start=1)
            ],
        )

    for _ in range(80):
        source_texts = [
            "["
            + "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 18)))
            + "]"
            + ("[" if rng.random() < 0.3 else "")
            for _ in range(rng.randint(1, 6))
        ]
        target_texts = [
            "［"
            + "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 18)))
            + "］"
            for _ in range(rng.randint(1, 6))
        ]
        source = make_chapter("S_CH001", "source", source_texts)
        target = make_chapter("T_CH001", "target", target_texts)
        group = ChapterAlignment(
            chapter_id="CH001",
            source_chapter_ids=["S_CH001"],
            target_chapter_ids=["T_CH001"],
            relation="ONE_TO_ONE",
            status="HIGH",
            confidence=0.9,
            method="STAGE39_FUZZ",
        )
        alignment = align_paragraphs_global(group, [source], [target], config)
        check = validate_paragraph_alignment(alignment, [source], [target], config)
        assert check["valid"] is True, check["errors"]
        assert [p.raw_text for p in source.paragraphs] == source_texts
        assert [p.raw_text for p in target.paragraphs] == target_texts
        source_ids = [pid for g in alignment.groups for pid in g.source_paragraph_ids]
        target_ids = [pid for g in alignment.groups for pid in g.target_paragraph_ids]
        assert source_ids == sorted(source_ids)
        assert target_ids == sorted(target_ids)
        assert len(source_ids) == len(set(source_ids))
        assert len(target_ids) == len(set(target_ids))
