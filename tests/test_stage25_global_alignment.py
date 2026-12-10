"""Stage 25: semantic blocks, global alignment and drift detection."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from translation_audit.alignment.global_aligner import (
    _detect_offset_shift,
    align_paragraphs_global,
)
from translation_audit.alignment.numeric_features import numeric_anchor_score, numeric_values
from translation_audit.alignment.review_queue import build_review_windows
from translation_audit.alignment.semantic_blocks import build_semantic_blocks
from translation_audit.config import AppConfig
from translation_audit.models.alignment import ChapterAlignment
from translation_audit.models.chapter import Chapter
from translation_audit.utils.hashing import sha256_text


def _paragraph(pid: str, chapter_id: str, ordinal: int, text: str):
    from translation_audit.models.paragraph import Paragraph, ParagraphLocation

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


def _chapter(chapter_id: str, side: str, texts: list[str]) -> Chapter:
    return Chapter(
        chapter_id=chapter_id,
        side=side,
        book_id="BOOK_STAGE25",
        ordinal=1,
        title=chapter_id,
        nav_label=chapter_id,
        source_files=["OEBPS/ch.xhtml"],
        spine_indices=[1],
        paragraphs=[
            _paragraph(f"{chapter_id}_P{index:04d}", chapter_id, index, text)
            for index, text in enumerate(texts, start=1)
        ],
    )


def _group() -> ChapterAlignment:
    return ChapterAlignment(
        chapter_id="CH001",
        source_chapter_ids=["S_CH001"],
        target_chapter_ids=["T_CH001"],
        relation="ONE_TO_ONE",
        status="MEDIUM",
        confidence=0.6,
        method="TEST",
    )


def test_numeric_words_and_chinese_numerals_are_cross_language_anchors() -> None:
    assert "1" in numeric_values("only one hand")
    assert "1" in numeric_values("一个巴掌")
    assert numeric_anchor_score(("1",), ("1",))[0] > 0
    approximate, evidence = numeric_anchor_score(("12",), ("10",))
    assert approximate > 0
    assert "APPROX" in evidence
    conflict, evidence = numeric_anchor_score(("4",), ("30",))
    assert conflict == 0.0
    assert "CONFLICT" in evidence


def test_semantic_blocks_preserve_paragraph_ids_and_merge_short_text() -> None:
    paragraphs = [
        _paragraph("S_CH001_P0001", "S_CH001", 1, "“Where are you?”"),
        _paragraph("S_CH001_P0002", "S_CH001", 2, "“Here,” she said."),
        _paragraph("S_CH001_P0003", "S_CH001", 3, "A long narrative " + "word " * 100),
    ]
    blocks = build_semantic_blocks(paragraphs, side="source", chapter_id="S_CH001")
    assert [pid for block in blocks for pid in block.paragraph_ids] == [
        "S_CH001_P0001",
        "S_CH001_P0002",
        "S_CH001_P0003",
    ]
    assert len(blocks[0].paragraph_ids) == 2
    assert blocks[0].kind == "MERGED_SEMANTIC"
    assert len(blocks[1].paragraph_ids) == 1


def test_global_engine_supports_split_merge_and_unmatched() -> None:
    source = _chapter(
        "S_CH001",
        "source",
        [
            "Between the rocks there were two ships.",
            "The captain opened the sealed orders.",
            "At dusk the fog covered the harbor.",
        ],
    )
    target = _chapter(
        "T_CH001",
        "target",
        [
            "礁石之间有两艘船。",
            "船长打开了密封的命令。",
            "黄昏时，浓雾覆盖了港口。",
            "这一句没有对应原文。",
        ],
    )
    alignment = align_paragraphs_global(_group(), [source], [target], AppConfig.load())
    source_owned = [
        pid for group in alignment.groups for pid in group.source_paragraph_ids
    ]
    target_owned = [
        pid for group in alignment.groups for pid in group.target_paragraph_ids
    ]
    assert sorted(source_owned) == sorted(
        paragraph.paragraph_id for paragraph in source.paragraphs
    )
    assert sorted(target_owned) == sorted(
        paragraph.paragraph_id for paragraph in target.paragraphs
    )
    assert len(source_owned) == len(set(source_owned))
    assert len(target_owned) == len(set(target_owned))
    assert alignment.quality_report["calibration_version"] == "UNCALIBRATED_STRUCTURAL_V2"
    assert alignment.engine == "GLOBAL_SEMANTIC_V2"


def test_drift_detection_flags_numeric_conflict_and_never_auto_confirms() -> None:
    source = _chapter(
        "S_CH001",
        "source",
        ["The engine had four cylinders.", "The mechanic replaced the filter.", "They left at noon."],
    )
    target = _chapter(
        "T_CH001",
        "target",
        ["这台发动机有三十个汽缸。", "机械师更换了滤芯。", "他们中午离开了。"],
    )
    alignment = align_paragraphs_global(_group(), [source], [target], AppConfig.load())
    types = {item["type"] for item in alignment.anomalies}
    assert "ANCHOR_CONFLICT" in types
    assert "SEMANTIC_MISMATCH" in types
    conflict_group = next(
        group
        for group in alignment.groups
        if group.source_paragraph_ids == ["S_CH001_P0001"]
    )
    assert conflict_group.quality in {"LOW", "UNRESOLVED"}
    assert conflict_group.needs_agent_alignment is True


def test_offset_shift_detector_reports_sustained_local_shift() -> None:
    from translation_audit.models.alignment import AlignmentGroup

    groups = []
    source_index = {f"S_P{index:04d}": index for index in range(14)}
    target_index = {f"T_P{index:04d}": index for index in range(14)}
    for source in range(6):
        groups.append(
            AlignmentGroup(
                alignment_id=f"AL_{source:04d}",
                source_paragraph_ids=[f"S_P{source:04d}"],
                target_paragraph_ids=[f"T_P{source:04d}"],
                status="MEDIUM",
                method="TEST",
                confidence=0.7,
            )
        )
    for source in range(6, 10):
        groups.append(
            AlignmentGroup(
                alignment_id=f"AL_{source:04d}",
                source_paragraph_ids=[f"S_P{source:04d}"],
                target_paragraph_ids=[f"T_P{source + 3:04d}"],
                status="MEDIUM",
                method="TEST",
                confidence=0.7,
            )
        )
    anomalies = _detect_offset_shift(groups, source_index, target_index)
    assert len(anomalies) == 1
    assert anomalies[0]["type"] == "OFFSET_SHIFT"
    assert anomalies[0]["severity"] == "MEDIUM"
    assert anomalies[0]["source_paragraph_ids"] == [
        "S_P0006",
        "S_P0007",
        "S_P0008",
        "S_P0009",
    ]
    assert anomalies[0]["needs_ai_review"] is True


def test_ai_review_queue_is_bounded_and_preserves_ids() -> None:
    source = _chapter(
        "S_CH001",
        "source",
        ["The engine had four cylinders."]
        + [f"Sentence number {index}." for index in range(2, 9)],
    )
    target = _chapter(
        "T_CH001",
        "target",
        ["这台发动机有三十个汽缸。"]
        + [f"句子{index}。" for index in range(2, 9)],
    )
    alignment = align_paragraphs_global(_group(), [source], [target], AppConfig.load())
    windows = build_review_windows(alignment, max_windows=3, context_groups=2)
    assert 0 < len(windows) <= 3
    allowed = {
        paragraph.paragraph_id
        for chapter in (source, target)
        for paragraph in chapter.paragraphs
    }
    for window in windows:
        assert set(window["source_paragraph_ids"]).issubset(allowed)
        assert set(window["target_paragraph_ids"]).issubset(allowed)
        assert window["instructions"]["do_not_cross_chapter"] is True
        assert window["instructions"]["allow_unresolved"] is True


@pytest.mark.skipif(
    not (
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "TranslationAudit"
        / "projects"
        / "PRJ_a00b7e54d57a"
        / "extracted"
        / "source.json"
    ).is_file(),
    reason="Moon project fixture is not available",
)
def test_moon_known_failure_candidates() -> None:
    from translation_audit.models.chapter import Chapter

    root = (
        Path(os.environ["LOCALAPPDATA"])
        / "TranslationAudit"
        / "projects"
        / "PRJ_a00b7e54d57a"
    )
    source_payload = json.loads(
        (root / "extracted" / "source.json").read_text(encoding="utf-8")
    )
    target_payload = json.loads(
        (root / "extracted" / "target.json").read_text(encoding="utf-8")
    )
    source = next(
        Chapter.from_dict(item)
        for item in source_payload["chapters"]
        if item["chapter_id"] == "S_CH021"
    )
    target = next(
        Chapter.from_dict(item)
        for item in target_payload["chapters"]
        if item["chapter_id"] == "T_CH014"
    )
    alignment = align_paragraphs_global(_group(), [source], [target], AppConfig.load())
    mapping = {
        tuple(group.source_paragraph_ids): set(group.target_paragraph_ids)
        for group in alignment.groups
    }
    assert mapping[("S_CH021_P0004",)] == {
        "T_CH014_P0004",
        "T_CH014_P0005",
    }
    assert mapping[("S_CH021_P0005",)] == {"T_CH014_P0006"}
    assert mapping[("S_CH021_P0006",)] == {"T_CH014_P0007"}
    assert mapping[("S_CH021_P0007",)] == {
        "T_CH014_P0008",
        "T_CH014_P0009",
    }
    assert mapping[("S_CH021_P0008",)] == {"T_CH014_P0010"}
    assert mapping[("S_CH021_P0009",)] == {
        "T_CH014_P0011",
        "T_CH014_P0012",
    }
    # S_CH021_P0014 remains LOW/UNRESOLVED and must be reviewable, not forced.
    fink = next(
        group
        for group in alignment.groups
        if group.source_paragraph_ids == ["S_CH021_P0014"]
    )
    assert fink.quality in {"LOW", "UNRESOLVED"}
    windows = build_review_windows(alignment, max_windows=8, context_groups=3)
    assert any(
        "S_CH021_P0014" in window["source_paragraph_ids"]
        and {"T_CH014_P0018", "T_CH014_P0019"}.issubset(
            set(window["target_paragraph_ids"])
        )
        for window in windows
    )
