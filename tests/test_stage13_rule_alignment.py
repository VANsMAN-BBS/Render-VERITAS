"""Stage 13 rule-alignment tests on product-shaped extracted data."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from translation_audit.config import AppConfig
from translation_audit.models.book import Book, BookMetadata
from translation_audit.models.chapter import Chapter
from translation_audit.models.paragraph import Paragraph, ParagraphLocation
from translation_audit.services.extraction_service import ExtractionService
from translation_audit.services.project_service import ProjectService
from translation_audit.services.rule_alignment_service import RuleAlignmentService
from translation_audit.services.runtime import RuntimeConfig
from translation_audit.utils.hashing import sha256_text
from translation_audit.utils.paths import atomic_write_json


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


def _chapter(
    chapter_id: str,
    side: str,
    book_id: str,
    ordinal: int,
    title: str,
    texts: list[str],
) -> Chapter:
    return Chapter(
        chapter_id=chapter_id,
        side=side,
        book_id=book_id,
        ordinal=ordinal,
        title=title,
        nav_label=title,
        source_files=["OEBPS/ch.xhtml"],
        spine_indices=[ordinal],
        paragraphs=[
            _paragraph(f"{chapter_id}_P{index:04d}", chapter_id, index, text)
            for index, text in enumerate(texts, start=1)
        ],
    )


def _book(book_id: str, side: str, chapters: list[Chapter], language: str) -> Book:
    return Book(
        book_id=book_id,
        side=side,
        metadata=BookMetadata(title="Synthetic", language=language),
        epub_version="3.0",
        opf_path="OEBPS/content.opf",
        nav_path=None,
        ncx_path=None,
        spine=[],
        navigation=[],
        source_sha256="0" * 64,
        parser_version="1.0.0",
        schema_version="1.0.0",
        chapters=[
            {"chapter_id": chapter.chapter_id, "paragraph_count": len(chapter.paragraphs)}
            for chapter in chapters
        ],
        parse_report={},
    )


def build_project(tmp_path: Path) -> tuple[RuntimeConfig, ProjectService, ExtractionService, str]:
    runtime = RuntimeConfig.from_env(data_dir=tmp_path / "data").ensure()
    projects = ProjectService(runtime)
    project = projects.create_project(
        "Stage 13 synthetic", source_language="en", target_language="zh-CN"
    )
    project_id = project["project_id"]
    extraction = ExtractionService(runtime, projects)

    source_chapters = [
        _chapter(
            "S_CH001",
            "source",
            project_id,
            1,
            "Chapter 1",
            [
                "The ship arrived at 10 o'clock with 3 passengers.",
                "Captain Lee checked the engine and the 7 cargo boxes.",
                "They left the port before sunset.",
            ],
        ),
        _chapter(
            "S_CH002",
            "source",
            project_id,
            2,
            "Chapter 2",
            [
                "The second day began with 2 alarms.",
                "A storm forced the crew to wait for 5 hours.",
            ],
        ),
    ]
    target_chapters = [
        _chapter(
            "T_CH001",
            "target",
            project_id,
            1,
            "第 1 章",
            [
                "飞船在10点抵达，载有3名乘客。",
                "李船长检查了引擎和7个货箱。",
                "他们在日落前离开了港口。",
            ],
        ),
        _chapter(
            "T_CH002",
            "target",
            project_id,
            2,
            "第 2 章",
            [
                "第二天以2次警报开始。",
                "风暴迫使船员等待了5个小时。",
            ],
        ),
    ]
    for side, chapters, language in (
        ("source", source_chapters, "en"),
        ("target", target_chapters, "zh-CN"),
    ):
        book = _book(project_id, side, chapters, language)
        payload = {
            "schema_version": "1.0.0",
            "book": book.to_dict(),
            "chapters": [chapter.to_dict() for chapter in chapters],
            "extraction": {"side": side, "format": "EPUB"},
        }
        atomic_write_json(runtime.project_extracted_dir(project_id) / f"{side}.json", payload)
    return runtime, projects, extraction, project_id


def test_rule_alignment_writes_product_alignment_layout(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id = build_project(tmp_path)
    service = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
    stats = service.run(project_id)

    alignment_dir = runtime.project_alignment_dir(project_id)
    assert (alignment_dir / "chapters.json").is_file()
    assert (alignment_dir / "paragraphs" / "CH001.json").is_file()
    assert (alignment_dir / "alignment_stats.json").is_file()
    assert stats["chapter_group_count"] >= 1
    assert stats["source_paragraph_count"] == 5
    assert stats["target_paragraph_count"] == 5
    assert stats["matched_paragraph_groups"] >= 1
    assert 0.0 <= stats["rule_coverage"] <= 1.0

    chapter_payload = json.loads((alignment_dir / "chapters.json").read_text(encoding="utf-8"))
    assert chapter_payload["groups"]
    paragraph_payload = json.loads(
        (alignment_dir / "paragraphs" / "CH001.json").read_text(encoding="utf-8")
    )
    assert paragraph_payload["chapter_id"] == "CH001"
    assert paragraph_payload["groups"]


def test_rule_alignment_is_idempotent(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id = build_project(tmp_path)
    service = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
    first = service.run(project_id)
    second = service.run(project_id)
    assert first["chapter_group_count"] == second["chapter_group_count"]
    files = list((runtime.project_alignment_dir(project_id) / "paragraphs").glob("CH*.json"))
    assert len(files) == len({path.name for path in files})


def test_rule_alignment_requires_extraction(tmp_path: Path) -> None:
    runtime = RuntimeConfig.from_env(data_dir=tmp_path / "data").ensure()
    projects = ProjectService(runtime)
    project = projects.create_project("empty", source_language="en", target_language="zh-CN")
    extraction = ExtractionService(runtime, projects)
    service = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
    with pytest.raises(Exception):
        service.run(project["project_id"])


def test_alignment_stats_before_run(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id = build_project(tmp_path)
    service = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
    stats = service.stats(project_id)
    assert stats["status"] in {"NOT_RUN", "IDLE"}


def test_background_alignment_job_completes(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id = build_project(tmp_path)
    service = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
    job = service.start(project_id)
    assert job["status"] in {"RUNNING", "DONE"}
    deadline = time.time() + 30
    while time.time() < deadline:
        job = service.job_status(project_id)
        if job["status"] in {"DONE", "FAILED"}:
            break
        time.sleep(0.05)
    assert job["status"] == "DONE", job
    assert service.is_aligned(project_id)
