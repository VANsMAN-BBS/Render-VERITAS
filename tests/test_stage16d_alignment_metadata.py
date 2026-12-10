"""Stage 16D alignment metadata passthrough test."""

from __future__ import annotations

from translation_audit.services.alignment_editor_service import AlignmentEditorService


def test_normalize_preserves_extraction_and_mapping_metadata() -> None:
    normalized = AlignmentEditorService._normalize(
        {
            "alignment_id": "AL_CH001_0001",
            "source_paragraph_ids": ["S_CH007_P0002"],
            "target_paragraph_ids": ["T_CH005_P0002"],
            "status": "HIGH",
            "confidence": 0.95,
            "method": "BIBLE_CITATION_BOOK_CHAPTER",
            "chapter_mapping_id": "CM_001",
            "extraction_set_id": "EXS_8F153C3FA982",
            "source_extraction_version_id": "EXV_SOURCE_3CE20D187867",
            "target_extraction_version_id": "EXV_TARGET_205CA97C83DC",
            "alignment_type": "ONE_TO_ONE",
        }
    )
    assert normalized["chapter_mapping_id"] == "CM_001"
    assert normalized["extraction_set_id"] == "EXS_8F153C3FA982"
    assert normalized["source_extraction_version_id"] == "EXV_SOURCE_3CE20D187867"
    assert normalized["target_extraction_version_id"] == "EXV_TARGET_205CA97C83DC"
    assert normalized["alignment_type"] == "ONE_TO_ONE"
    assert normalized["alignment_id"] == "AL_CH001_0001"
