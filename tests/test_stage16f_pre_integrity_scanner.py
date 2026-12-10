"""Stage 16F-pre Phase B deterministic integrity scanner tests."""

from __future__ import annotations

import json

from translation_audit.alignment.integrity_scanner import scan_snapshot


def paragraph(
    pid: str,
    side: str,
    chapter: str,
    ordinal: int,
    *,
    node_type: str = "BODY_PARAGRAPH",
    chars: int = 100,
) -> dict:
    return {
        "paragraph_id": pid,
        "side": side,
        "chapter_id": chapter,
        "ordinal": ordinal,
        "node_type": node_type,
        "char_len": chars,
        "text_excerpt": "x" * min(chars, 40),
        "text_sha256": "0" * 64,
    }


def chapter(
    chapter_id: str = "CH001",
    mapping_id: str = "CM_001",
    source: str = "S_CH001",
    target: str = "T_CH001",
) -> dict:
    return {
        "chapter_id": chapter_id,
        "chapter_mapping_id": mapping_id,
        "source_chapter_ids": [source],
        "target_chapter_ids": [target],
        "overlay_applied": False,
    }


def relation(
    alignment_id: str,
    source: list[str],
    target: list[str],
    *,
    chapter_id: str = "CH001",
    mapping_id: str = "CM_001",
    status: str = "MEDIUM",
    confidence: float = 0.9,
    origin: str = "RULE",
    locked: bool = False,
) -> dict:
    if status == "UNRESOLVED":
        alignment_type = "UNRESOLVED"
    elif not target:
        alignment_type = "UNMATCHED_SOURCE"
    elif not source:
        alignment_type = "UNMATCHED_TARGET"
    elif len(source) == 1 and len(target) == 1:
        alignment_type = "ONE_TO_ONE"
    elif len(source) == 1:
        alignment_type = "ONE_TO_MANY"
    elif len(target) == 1:
        alignment_type = "MANY_TO_ONE"
    else:
        alignment_type = "MANY_TO_MANY"
    return {
        "alignment_id": alignment_id,
        "chapter_id": chapter_id,
        "chapter_mapping_id": mapping_id,
        "source_paragraph_ids": source,
        "target_paragraph_ids": target,
        "status": status,
        "alignment_type": alignment_type,
        "confidence": confidence,
        "origin": origin,
        "locked": locked,
        "method": "TEST",
        "rationale": None,
        "extraction_set_id": "EXS_TEST",
        "source_extraction_version_id": "EXV_SOURCE_TEST",
        "target_extraction_version_id": "EXV_TARGET_TEST",
    }


def snapshot(relations: list[dict], paragraphs: list[dict], chapters: list[dict] | None = None) -> dict:
    chapter_list = chapters or [chapter()]
    manual = [
        {
            "alignment_id": item["alignment_id"],
            "chapter_id": item["chapter_id"],
            "chapter_mapping_id": item["chapter_mapping_id"],
            "source_paragraph_ids": item["source_paragraph_ids"],
            "target_paragraph_ids": item["target_paragraph_ids"],
            "status": item["status"],
            "alignment_type": item["alignment_type"],
            "locked": item["locked"],
            "origin": item["origin"],
        }
        for item in relations
        if item["origin"] in {"MANUAL", "AI_ACCEPTED"} or item["locked"]
    ]
    return {
        "schema_version": "1.0.0",
        "scanner_version": "1.0.0",
        "project_id": "PRJ_TEST",
        "snapshot_id": "ALSNAP_TEST",
        "source_snapshot_id": "ALSNAP_SOURCE",
        "relation_semantic_hash": "test",
        "overlay_version": 1,
        "extraction_set_id": "EXS_TEST",
        "source_extraction_version_id": "EXV_SOURCE_TEST",
        "target_extraction_version_id": "EXV_TARGET_TEST",
        "chapter_count": len(chapter_list),
        "chapters": chapter_list,
        "paragraphs": {item["paragraph_id"]: item for item in paragraphs},
        "relations": relations,
        "manual_relations": manual,
        "file_hashes": {},
        "input_digest": "test",
        "paragraph_count": len(paragraphs),
        "relation_count": len(relations),
    }


def types(result: dict) -> list[str]:
    return [item["anomaly_type"] for item in result["anomalies"]]


def clean_paragraphs() -> list[dict]:
    return [
        paragraph("S_CH001_P1", "source", "S_CH001", 1),
        paragraph("S_CH001_P2", "source", "S_CH001", 2),
        paragraph("S_CH001_P3", "source", "S_CH001", 3),
        paragraph("T_CH001_P1", "target", "T_CH001", 1),
        paragraph("T_CH001_P2", "target", "T_CH001", 2),
        paragraph("T_CH001_P3", "target", "T_CH001", 3),
    ]


def clean_relations() -> list[dict]:
    return [
        relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"]),
        relation("AL_2", ["S_CH001_P2"], ["T_CH001_P2"]),
        relation("AL_3", ["S_CH001_P3"], ["T_CH001_P3"]),
    ]


def test_clean_alignment_has_no_anomalies() -> None:
    result = scan_snapshot(snapshot(clean_relations(), clean_paragraphs()))
    assert result["hard_error_count"] == 0
    assert result["structural_suspicion_count"] == 0
    assert result["anomalies"] == []


def test_isolated_source_paragraph_is_reviewable_gap_not_hard_error() -> None:
    paragraphs = clean_paragraphs()
    relations = [
        relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"]),
        relation("AL_3", ["S_CH001_P3"], ["T_CH001_P3"]),
    ]
    result = scan_snapshot(snapshot(relations, paragraphs))
    assert "UNCOVERED_BODY_PARAGRAPH" in types(result)
    anomaly = next(
        item
        for item in result["anomalies"]
        if item["anomaly_type"] == "UNCOVERED_BODY_PARAGRAPH"
        and item["source_paragraph_ids"] == ["S_CH001_P2"]
    )
    assert anomaly["classification"] == "STRUCTURAL_SUSPICION"
    assert result["hard_error_count"] == 0


def test_isolated_target_paragraph_is_reviewable_gap() -> None:
    relations = [
        relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"]),
        relation("AL_3", ["S_CH001_P3"], ["T_CH001_P3"]),
    ]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    anomaly = next(item for item in result["anomalies"] if item["anomaly_type"] == "UNCOVERED_BODY_PARAGRAPH")
    assert anomaly["target_paragraph_ids"] == ["T_CH001_P2"]


def test_consecutive_uncovered_paragraphs_are_grouped() -> None:
    relations = [relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"])]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    anomaly = next(
        item
        for item in result["anomalies"]
        if item["anomaly_type"] == "CONSECUTIVE_UNCOVERED_PARAGRAPHS"
        and item["source_paragraph_ids"] == ["S_CH001_P2", "S_CH001_P3"]
    )
    assert anomaly["evidence"]["count"] == 2


def test_valid_one_to_many_is_not_abnormal() -> None:
    paragraphs = [
        paragraph("S_CH001_P1", "source", "S_CH001", 1, chars=100),
        paragraph("T_CH001_P1", "target", "T_CH001", 1, chars=35),
        paragraph("T_CH001_P2", "target", "T_CH001", 2, chars=35),
    ]
    relations = [relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1", "T_CH001_P2"])]
    result = scan_snapshot(snapshot(relations, paragraphs))
    assert "ABNORMAL_GROUPING" not in types(result)


def test_valid_many_to_one_is_not_abnormal() -> None:
    paragraphs = [
        paragraph("S_CH001_P1", "source", "S_CH001", 1, chars=35),
        paragraph("S_CH001_P2", "source", "S_CH001", 2, chars=35),
        paragraph("T_CH001_P1", "target", "T_CH001", 1, chars=70),
    ]
    relations = [relation("AL_1", ["S_CH001_P1", "S_CH001_P2"], ["T_CH001_P1"])]
    result = scan_snapshot(snapshot(relations, paragraphs))
    assert "ABNORMAL_GROUPING" not in types(result)


def test_non_contiguous_one_to_many_is_abnormal() -> None:
    paragraphs = [
        paragraph("S_CH001_P1", "source", "S_CH001", 1, chars=100),
        paragraph("T_CH001_P1", "target", "T_CH001", 1, chars=50),
        paragraph("T_CH001_P2", "target", "T_CH001", 2, chars=50),
        paragraph("T_CH001_P3", "target", "T_CH001", 3, chars=50),
    ]
    relations = [relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1", "T_CH001_P3"])]
    result = scan_snapshot(snapshot(relations, paragraphs))
    assert "ABNORMAL_GROUPING" in types(result)


def test_local_order_inversion_is_detected() -> None:
    relations = [
        relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"]),
        relation("AL_2", ["S_CH001_P2"], ["T_CH001_P3"]),
        relation("AL_3", ["S_CH001_P3"], ["T_CH001_P2"]),
    ]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    assert "LOCAL_ORDER_INVERSION" in types(result)


def test_cascade_suspicion_is_detected() -> None:
    paragraphs = [
        paragraph(f"S_CH001_P{i}", "source", "S_CH001", i) for i in range(1, 7)
    ] + [paragraph(f"T_CH001_P{i}", "target", "T_CH001", i) for i in range(1, 9)]
    relations = [
        relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"]),
        relation("AL_2", ["S_CH001_P2"], ["T_CH001_P2"]),
        relation("AL_3", ["S_CH001_P3"], ["T_CH001_P3"]),
        relation("AL_4", ["S_CH001_P4"], ["T_CH001_P6"]),
        relation("AL_5", ["S_CH001_P5"], ["T_CH001_P7"]),
        relation("AL_6", ["S_CH001_P6"], ["T_CH001_P8"]),
    ]
    result = scan_snapshot(snapshot(relations, paragraphs))
    assert "CASCADE_SUSPICION" in types(result)


def test_cross_chapter_is_hard_error() -> None:
    paragraphs = clean_paragraphs() + [
        paragraph("S_CH002_P1", "source", "S_CH002", 1),
    ]
    relations = [
        relation("AL_1", ["S_CH002_P1"], ["T_CH001_P1"]),
    ]
    result = scan_snapshot(snapshot(relations, paragraphs))
    assert "CROSS_CHAPTER_SOURCE" in types(result)
    assert result["hard_error_count"] >= 1


def test_duplicate_ownership_is_hard_error() -> None:
    relations = [
        relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"]),
        relation("AL_2", ["S_CH001_P1"], ["T_CH001_P2"]),
    ]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    assert "DUPLICATE_SOURCE_OWNERSHIP" in types(result)
    assert result["hard_error_count"] >= 1


def test_unknown_paragraph_is_hard_error() -> None:
    relations = [relation("AL_1", ["S_CH999_P1"], ["T_CH001_P1"])]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    assert "UNKNOWN_PARAGRAPH" in types(result)
    assert result["hard_error_count"] >= 1


def test_empty_relation_is_hard_error() -> None:
    relations = [relation("AL_1", [], [], status="UNRESOLVED")]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    assert "EMPTY_RELATION" in types(result)
    assert result["hard_error_count"] >= 1


def test_manual_relation_is_protected_and_not_hard_error() -> None:
    relations = clean_relations()
    relations[1]["origin"] = "MANUAL"
    relations[1]["locked"] = True
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    protected = next(item for item in result["manual_protection"] if item["alignment_id"] == "AL_2")
    assert protected["manual_protected"] is True
    assert protected["hard_error_ids"] == []
    assert result["hard_error_count"] == 0


def test_unresolved_relation_is_expected_not_error() -> None:
    relations = [relation("AL_1", ["S_CH001_P1"], [], status="UNMATCHED_SOURCE")]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    assert "EXPECTED_UNRESOLVED" in types(result)
    assert result["hard_error_count"] == 0


def test_manual_unresolved_two_sided_is_expected_and_protected() -> None:
    relations = [
        relation(
            "AL_1",
            ["S_CH001_P1"],
            ["T_CH001_P1"],
            status="UNRESOLVED",
            origin="MANUAL",
            locked=True,
        )
    ]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    anomaly = next(item for item in result["anomalies"] if item["anomaly_type"] == "EXPECTED_UNRESOLVED")
    assert anomaly["classification"] == "EXPECTED_UNRESOLVED"
    assert anomaly["manual_protected"] is True
    assert result["hard_error_count"] == 0


def test_low_confidence_is_review_signal_not_error() -> None:
    relations = [relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"], confidence=0.5)]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    anomaly = next(item for item in result["anomalies"] if item["anomaly_type"] == "LOW_CONFIDENCE_RELATION")
    assert anomaly["classification"] == "LOW_CONFIDENCE"
    assert result["hard_error_count"] == 0


def test_chapter_mapping_mismatch_is_hard_error() -> None:
    relations = [relation("AL_1", ["S_CH001_P1"], ["T_CH001_P1"], mapping_id="CM_999")]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    assert "CHAPTER_MAPPING_MISMATCH" in types(result)
    assert result["hard_error_count"] >= 1


def test_status_cardinality_mismatch_is_hard_error() -> None:
    relations = [
        relation(
            "AL_1",
            ["S_CH001_P1"],
            ["T_CH001_P1"],
            status="UNMATCHED_SOURCE",
        )
    ]
    result = scan_snapshot(snapshot(relations, clean_paragraphs()))
    assert "STATUS_CARDINALITY_MISMATCH" in types(result)
    assert result["hard_error_count"] >= 1


def test_same_input_is_deterministic() -> None:
    data = snapshot(clean_relations(), clean_paragraphs())
    first = scan_snapshot(data)
    second = scan_snapshot(data)
    assert first["anomalies"] == second["anomalies"]
    assert first["classification_counts"] == second["classification_counts"]
    assert first["verdict"] == second["verdict"]
