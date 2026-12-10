from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from translation_audit.epub.reader import load_chapters
from translation_audit.models.alignment import ParagraphAlignment
from translation_audit.tasks.package_builder import build_packages
from translation_audit.tasks.review_manager import build_review_index, ingest_review
from translation_audit.tasks.state_manager import load_status_file
from translation_audit.tasks.task_manager import TaskManager
from translation_audit.utils.paths import read_json
from translation_audit.validation.result_validator import (
    load_result,
    validate_and_store,
)
from translation_audit.validation.schema_validator import SchemaValidator
from tests.epub_factory import DocumentSpec, write_epub, xhtml
from tests.helpers import (
    agent_result_from_template,
    build_basic_pair,
    group,
    make_issue,
    make_project,
    write_result,
)


def _prepare(tmp_path: Path, config):
    source, target = build_basic_pair(tmp_path)
    project = make_project(config, source, target)
    build_packages(project, config, chapter="CH001")
    selected = group(project)
    source_map = load_chapters(project, "source")
    target_map = load_chapters(project, "target")
    source_chapters = [source_map[chapter_id] for chapter_id in selected.source_chapter_ids]
    target_chapters = [target_map[chapter_id] for chapter_id in selected.target_chapter_ids]
    alignment = ParagraphAlignment.from_dict(
        read_json(project.path.paragraph_alignment("CH001"))
    )
    return project, selected, source_chapters, target_chapters, alignment


def _validate(project, config, selected, source_chapters, target_chapters, alignment, result):
    write_result(project, result)
    with TaskManager(project, config) as manager:
        report = validate_and_store(
            project,
            config,
            selected,
            source_chapters,
            target_chapters,
            alignment,
            result,
            manager,
        )
    return report


def test_valid_result_is_verified(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    result = agent_result_from_template(project)
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["overall_status"] == "PASS"
    assert report["completion_status"] == "VERIFIED"
    assert report["coverage"]["unreviewed_source_nodes"] == 0
    assert (project.path.task_file("CH001", "audit.json")).exists()
    verification = read_json(project.path.task_file("CH001", "verification.json"))
    assert verification["completion_status"] == "VERIFIED"
    schema = SchemaValidator(config).validate(
        verification, "chapter_verification.schema.json"
    )
    assert schema["valid"], schema["errors"]
    status = load_status_file(project, "CH001")
    assert status.status == "VERIFIED"
    assert read_json(project.path.task_file("CH001", "agent_result.json")) == result


def test_schema_failure_blocks_completion(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    result = agent_result_from_template(project)
    del result["agent"]
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["overall_status"] == "FAIL"
    assert report["completion_status"] == "FAILED"
    assert report["checks"]["schema"]["valid"] is False
    audit = read_json(project.path.task_file("CH001", "audit.json"))
    assert audit["issues"] == []
    assert load_status_file(project, "CH001").status == "FAILED"


def test_evidence_quote_mismatch_fails(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    issue = make_issue(
        "ISS_CH001_0001",
        "S_CH001_P0002",
        "T_CH001_P0002",
        source_quote="This quote does not exist in the source paragraph.",
        target_quote=target_chapters[0].paragraphs[1].normalized_text,
    )
    result = agent_result_from_template(project, issues=[issue])
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["completion_status"] == "FAILED"
    assert report["checks"]["evidence"]["valid"] is False


def test_coverage_missing_is_incomplete(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    result = agent_result_from_template(project)
    result["reviewed_source_paragraph_ids"] = result["reviewed_source_paragraph_ids"][1:]
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["overall_status"] == "PARTIAL"
    assert report["completion_status"] == "INCOMPLETE"
    assert report["coverage"]["unreviewed_source_nodes"] == 1
    assert load_status_file(project, "CH001").status == "PARTIAL"


def test_absent_target_evidence_is_allowed_for_omission(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    source_paragraph = source_chapters[0].paragraphs[1]
    alignment_group = next(
        item
        for item in alignment.groups
        if "S_CH001_P0002" in item.source_paragraph_ids
    )
    issue = make_issue(
        "ISS_CH001_0001",
        "S_CH001_P0002",
        "",
        source_quote=source_paragraph.normalized_text,
        target_quote="",
        severity=3,
        category="CONTENT_COMPLETENESS",
        subtype="MISSED_TRANSLATION",
    )
    issue["target_evidence"] = {
        "paragraph_id": None,
        "quote": None,
        "status": "ABSENT",
        "absence": {
            "checked_paragraph_ids": alignment_group.target_paragraph_ids,
            "alignment_id": alignment_group.alignment_id,
            "rationale": "The aligned target paragraphs do not contain this sentence.",
        },
    }
    result = agent_result_from_template(project, issues=[issue])
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["checks"]["evidence"]["valid"] is True
    assert report["completion_status"] == "VERIFIED"


def test_evidence_across_alignment_groups_fails(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    issue = make_issue(
        "ISS_CH001_0001",
        "S_CH001_P0002",
        "T_CH001_P0003",
        source_quote=source_chapters[0].paragraphs[1].normalized_text,
        target_quote=target_chapters[0].paragraphs[2].normalized_text,
    )
    result = agent_result_from_template(project, issues=[issue])
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["checks"]["evidence"]["valid"] is False
    assert report["completion_status"] == "FAILED"


def test_tampered_original_epub_breaks_locator(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    result = agent_result_from_template(project)
    replacement = tmp_path / "replacement_target.epub"
    write_epub(
        replacement,
        title="Replacement",
        language="zh",
        documents=[
            DocumentSpec(
                "t1",
                "Text/ch1.xhtml",
                "第一章",
                xhtml("第一章", "<h1>第一章</h1><p>完全不同的文本。</p><p>第二段不同。</p>", language="zh"),
            ),
            DocumentSpec(
                "t2",
                "Text/ch2.xhtml",
                "第二章",
                xhtml("第二章", "<h1>第二章</h1><p>不同。</p><p>也不同。</p>", language="zh"),
            ),
        ],
    )
    shutil.copyfile(replacement, project.path.target_epub)
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["checks"]["locator_target"]["valid"] is False
    assert report["completion_status"] == "FAILED"


def test_schema_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "invalid.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        load_result(path)


def test_high_severity_review_flow(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    issue = make_issue(
        "ISS_CH001_0001",
        "S_CH001_P0002",
        "T_CH001_P0002",
        source_quote=source_chapters[0].paragraphs[1].normalized_text,
        target_quote=target_chapters[0].paragraphs[1].normalized_text,
        severity=4,
        category="CONTENT_COMPLETENESS",
        subtype="PARTIAL_OMISSION",
        intent="POSSIBLE",
    )
    result = agent_result_from_template(project, issues=[issue])
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["completion_status"] == "NEEDS_REVIEW"
    index = build_review_index(project, config, selected, result)
    assert index["verification_status"] == "PENDING"
    assert index["required_count"] == 1
    review = {
        "schema_version": "1.0.0",
        "review_id": "REV_ISS_CH001_0001",
        "chapter_id": "CH001",
        "issue_id": "ISS_CH001_0001",
        "original_severity": 4,
        "verdict": "CONFIRMED",
        "confirmed_severity": 4,
        "rationale": "The issue is confirmed by the quoted evidence.",
        "reviewer": {"name": "ReviewAgent", "run_id": "rev-001", "model": None},
        "reviewed_at": "2026-01-01T00:00:00Z",
        "notes": [],
    }
    ingest_review(project, config, selected, result, review)
    audit_before = read_json(project.path.task_file("CH001", "audit.json"))
    report2 = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report2["completion_status"] == "VERIFIED"
    assert report2["high_severity_review"]["completed"] == 1
    audit_after = read_json(project.path.task_file("CH001", "audit.json"))
    assert audit_after["issues"] == audit_before["issues"]
    assert load_status_file(project, "CH001").status == "VERIFIED"


def test_special_content_has_separate_coverage(tmp_path: Path, config) -> None:
    source_path = tmp_path / "special_source.epub"
    target_path = tmp_path / "special_target.epub"
    source_body = (
        "<header><p>Header</p></header><section><h1>Chapter</h1><p>Body 901.</p>"
        '<figure><figcaption>Caption 902.</figcaption></figure>'
        '<aside epub:type="footnote" id="fn1"><p>Note 903.</p></aside></section>'
    )
    target_body = (
        "<header><p>页眉</p></header><section><h1>第一章</h1><p>正文 901。</p>"
        '<figure><figcaption>说明 902。</figcaption></figure>'
        '<aside epub:type="footnote" id="fn1"><p>注释 903。</p></aside></section>'
    )
    write_epub(
        source_path,
        title="Special Source",
        documents=[DocumentSpec("s1", "Text/s.xhtml", "Chapter", xhtml("Chapter", source_body))],
    )
    write_epub(
        target_path,
        title="Special Target",
        language="zh",
        documents=[
            DocumentSpec("t1", "Text/t.xhtml", "第一章", xhtml("第一章", target_body, language="zh"))
        ],
    )
    project = make_project(config, source_path, target_path)
    build_packages(project, config, chapter="CH001")
    selected = group(project)
    source_map = load_chapters(project, "source")
    target_map = load_chapters(project, "target")
    source_chapters = [source_map[chapter_id] for chapter_id in selected.source_chapter_ids]
    target_chapters = [target_map[chapter_id] for chapter_id in selected.target_chapter_ids]
    alignment = ParagraphAlignment.from_dict(
        read_json(project.path.paragraph_alignment("CH001"))
    )
    result = agent_result_from_template(project)
    report = _validate(
        project, config, selected, source_chapters, target_chapters, alignment, result
    )
    assert report["completion_status"] == "VERIFIED"
    coverage = report["coverage"]
    assert coverage["source_special_nodes"] == 2
    assert coverage["target_special_nodes"] == 2
    assert coverage["source_body_nodes"] == 2
    assert coverage["unreviewed_special_source_nodes"] == 0


def test_review_verdict_consistency_is_checked(tmp_path: Path, config) -> None:
    project, selected, source_chapters, target_chapters, alignment = _prepare(tmp_path, config)
    issue = make_issue(
        "ISS_CH001_0001",
        "S_CH001_P0002",
        "T_CH001_P0002",
        source_quote=source_chapters[0].paragraphs[1].normalized_text,
        target_quote=target_chapters[0].paragraphs[1].normalized_text,
        severity=4,
        category="CONTENT_COMPLETENESS",
        subtype="PARTIAL_OMISSION",
    )
    result = agent_result_from_template(project, issues=[issue])
    build_review_index(project, config, selected, result)
    review = {
        "schema_version": "1.0.0",
        "review_id": "REV_ISS_CH001_0001",
        "chapter_id": "CH001",
        "issue_id": "ISS_CH001_0001",
        "original_severity": 4,
        "verdict": "CONFIRMED",
        "confirmed_severity": 3,
        "rationale": "Bad synthetic review.",
        "reviewer": {"name": "ReviewAgent", "run_id": "rev-001", "model": None},
        "reviewed_at": "2026-01-01T00:00:00Z",
        "notes": [],
    }
    with pytest.raises(ValueError):
        ingest_review(project, config, selected, result, review)
