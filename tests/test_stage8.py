from __future__ import annotations

import json
from pathlib import Path

from translation_audit.stage8.builder import build_stage8_report
from translation_audit.stage8.categories import normalize_category


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _fixture(tmp_path: Path) -> tuple[Path, Path]:
    stage7 = tmp_path / "stage7"
    stage71 = tmp_path / "stage71"
    locator_source = {
        "paragraph_id": "S_CH001_P0001",
        "epub_path": "OEBPS/Text/ch001.xhtml",
        "spine_index": 1,
        "dom_xpath": "/html/body/p[1]",
        "text_sha256": "a" * 64,
        "text_mode": "TEXT_NODE",
    }
    locator_target = {
        "paragraph_id": "T_CH001_P0001",
        "epub_path": "OEBPS/Text/ch001.xhtml",
        "spine_index": 1,
        "dom_xpath": "/html/body/p[1]",
        "text_sha256": "b" * 64,
        "text_mode": "TEXT_NODE",
    }
    _write(
        stage7 / "results" / "audit_results.json",
        {
            "issues": [
                {
                    "issue_id": "ISS_TEST_001",
                    "task_id": "ALIGN_TEST_W001",
                    "chapter_id": "CH001",
                    "source_chapter_id": "S_CH001",
                    "target_chapter_id": "T_CH001",
                    "category": "SEMANTIC_ACCURACY",
                    "subtype": "NEGATION_REVERSAL",
                    "severity": 3,
                    "confidence": 0.9,
                    "source_evidence": {
                        "paragraph_id": "S_CH001_P0001",
                        "quote": "He did not go.",
                        "status": "PRESENT",
                    },
                    "target_evidence": {
                        "paragraph_id": "T_CH001_P0001",
                        "quote": "他去了。",
                        "status": "PRESENT",
                    },
                    "description": "Negation is reversed.",
                    "semantic_difference": "The meaning is reversed.",
                    "suggested_translation": "他没去。",
                    "intent_assessment": {"level": "NONE", "rationale": "No intent claim."},
                    "verification": {"self_check": "checked", "evidence_complete": True},
                    "tags": ["test"],
                }
            ]
        },
    )
    _write(
        stage7 / "tasks" / "alignment" / "ALIGN_TEST_W001" / "input.json",
        {
            "task_id": "ALIGN_TEST_W001",
            "book_id": "BOOK_TEST",
            "chapter_id": "CH001",
            "source_chapter_ids": ["S_CH001"],
            "target_chapter_ids": ["T_CH001"],
            "alignment_run_id": "ALRUN_TEST",
            "owned_source_block_ids": ["S_CH001_B0001"],
            "owned_target_block_ids": ["T_CH001_B0001"],
            "source_blocks": [
                {
                    "block_id": "S_CH001_B0001",
                    "region": "BODY_TEXT",
                    "content_structure": {"structure_type": "PROSE"},
                    "ordered_paragraph_ids": ["S_CH001_P0001"],
                    "normalized_text": "He did not go.",
                    "original_epub_locations": [locator_source],
                }
            ],
            "target_blocks": [
                {
                    "block_id": "T_CH001_B0001",
                    "region": "BODY_TEXT",
                    "content_structure": {"structure_type": "PROSE"},
                    "ordered_paragraph_ids": ["T_CH001_P0001"],
                    "normalized_text": "他去了。",
                    "original_epub_locations": [locator_target],
                }
            ],
        },
    )
    _write(
        stage7 / "results" / "alignment_results.json",
        {
            "source_run_id": "ALRUN_TEST",
            "relations": [
                {
                    "alignment_id": "BA_TEST_0001",
                    "task_id": "ALIGN_TEST_W001",
                    "chapter_id": "CH001",
                    "window_id": "W001",
                    "relation_type": "ONE_TO_ONE",
                    "source_block_ids": ["S_CH001_B0001"],
                    "target_block_ids": ["T_CH001_B0001"],
                    "source_paragraph_ids": ["S_CH001_P0001"],
                    "target_paragraph_ids": ["T_CH001_P0001"],
                    "paragraph_groups": [
                        {
                            "source_paragraph_ids": ["S_CH001_P0001"],
                            "target_paragraph_ids": ["T_CH001_P0001"],
                            "relation_type": "ONE_TO_ONE",
                            "model_confidence": 0.8,
                            "boundary_notes": "",
                        }
                    ],
                    "requires_human_review": False,
                    "model_confidence": 0.8,
                }
            ],
        },
    )
    _write(
        stage71 / "alignment" / "repaired_alignment.json",
        {
            "schema_version": "1.0.0",
            "stage": "7.1",
            "source_stage7_run_id": "ALRUN_TEST",
            "generated_at": "2026-01-01T00:00:00Z",
            "repairs": [],
            "repaired_relations": [],
            "structural_containments": [],
            "window_boundaries": [],
            "summary": {},
            "validation": {},
        },
    )
    return stage7, stage71


def test_stage8_category_mapping() -> None:
    mapped = normalize_category("SEMANTIC_ACCURACY", "NEGATION_REVERSAL")
    assert mapped["normalized_category"] == "SEMANTIC_ACCURACY"
    assert mapped["normalized_subtype"] == "MEANING_REVERSAL"
    assert mapped["mapping_confidence"] > 0.9

    term = normalize_category("SEMANTIC_ACCURACY", "TERM_MEANING_ERROR")
    assert term["normalized_category"] == "TERMINOLOGY_CONSISTENCY"

    other = normalize_category("UNKNOWN", "WHATEVER")
    assert other["normalized_category"] == "OTHER"
    assert other["normalized_subtype"] == "UNCLASSIFIED"


def test_stage8_build_report_from_synthetic_data(tmp_path: Path) -> None:
    stage7, stage71 = _fixture(tmp_path)
    output = tmp_path / "report"
    result = build_stage8_report(stage7, stage71, output, run_id="ALRUN_TEST")
    assert result["report_status"] == "PASS"
    assert result["issue_count"] == 1
    index = (output / "index.html").read_text(encoding="utf-8")
    assert "ISS_TEST_001" in index
    assert "Human verification: Not performed" in index
    assert "He did not go." in index
    assert "他去了。" in index
    assert "他没去。" in index
    assert 'src="http' not in index
    data = json.loads((output / "data" / "issues.json").read_text(encoding="utf-8"))
    assert len(data["issues"]) == 1
    assert data["issues"][0]["normalized_category"] == "SEMANTIC_ACCURACY"
    assert data["issues"][0]["human_verification_status"] == "NOT_REVIEWED"
    assert (output / "data" / "patterns.json").exists()
    assert (output / "data" / "terminology.json").exists()
    assert (output / "data" / "completeness.json").exists()
    assert (output / "data" / "intervention.json").exists()
    assert (output / "report_manifest.json").exists()
