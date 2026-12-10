from __future__ import annotations

from pathlib import Path

from translation_audit.models.alignment import ParagraphAlignment
from translation_audit.reports.book_report import build_book_report
from translation_audit.reports.chapter_report import build_chapter_report
from translation_audit.tasks.package_builder import build_packages
from translation_audit.tasks.task_manager import TaskManager
from translation_audit.utils.paths import read_json
from translation_audit.validation.result_validator import validate_and_store
from tests.helpers import (
    agent_result_from_template,
    build_basic_pair,
    group,
    make_issue,
    make_project,
    write_result,
)


def test_chapter_and_book_reports_are_json_derived(tmp_path: Path, config) -> None:
    source, target = build_basic_pair(tmp_path)
    project = make_project(config, source, target)
    build_packages(project, config, chapter="CH001")
    selected = group(project)
    from translation_audit.epub.reader import load_chapters

    source_map = load_chapters(project, "source")
    target_map = load_chapters(project, "target")
    source_chapters = [source_map[chapter_id] for chapter_id in selected.source_chapter_ids]
    target_chapters = [target_map[chapter_id] for chapter_id in selected.target_chapter_ids]
    alignment = ParagraphAlignment.from_dict(
        read_json(project.path.paragraph_alignment("CH001"))
    )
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
    assert report["completion_status"] == "NEEDS_REVIEW"
    chapter_path = build_chapter_report(project, config, selected)
    chapter_text = chapter_path.read_text(encoding="utf-8")
    assert "ISS_CH001_0001" in chapter_text
    assert "not verified" in chapter_text
    assert "PARTIAL_OMISSION" in chapter_text
    paths = build_book_report(project, config)
    assert all(path.exists() for path in paths.values())
    consolidated = read_json(paths["consolidated_json"])
    assert consolidated["completion_status"] == "INCOMPLETE"
    assert "CH002" in consolidated["pending_chapters"]
    statistics = read_json(paths["statistics"])
    assert statistics["totals"]["critical_issues"] == 1
    assert statistics["totals"]["high_severity_required_reviews"] == 1
    critical = paths["critical_md"].read_text(encoding="utf-8")
    assert "ISS_CH001_0001" in critical
    patterns = paths["patterns_md"].read_text(encoding="utf-8")
    assert "PARTIAL_OMISSION" in patterns
    book_md = paths["consolidated_md"].read_text(encoding="utf-8")
    assert "INCOMPLETE" in book_md
    assert "Pending chapters" in book_md
