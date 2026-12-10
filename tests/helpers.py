from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .epub_factory import DocumentSpec, write_epub, xhtml
from translation_audit.alignment.pipeline import run_alignment
from translation_audit.config import AppConfig, Project, Workspace
from translation_audit.epub.reader import persist_extraction, read_epub
from translation_audit.utils.paths import read_json


def build_basic_pair(tmp_path: Path) -> tuple[Path, Path]:
    source_docs = [
        DocumentSpec(
            "s1",
            "Text/ch1.xhtml",
            "Chapter One",
            xhtml(
                "Chapter One",
                "<section><h1>Chapter One</h1>"
                "<p>The first paragraph contains 101 and starts the story.</p>"
                "<p>The second paragraph contains 102 and ends the chapter.</p>"
                "</section>",
            ),
        ),
        DocumentSpec(
            "s2",
            "Text/ch2.xhtml",
            "Chapter Two",
            xhtml(
                "Chapter Two",
                "<section><h1>Chapter Two</h1>"
                "<p>Another chapter contains 201.</p>"
                "<p>The final paragraph contains 202.</p>"
                "</section>",
            ),
        ),
    ]
    target_docs = [
        DocumentSpec(
            "t1",
            "Text/ch1.xhtml",
            "第一章",
            xhtml(
                "第一章",
                "<section><h1>第一章</h1>"
                "<p>第一段包含 101，故事由此开始。</p>"
                "<p>第二段包含 102，本章结束。</p>"
                "</section>",
                language="zh",
            ),
        ),
        DocumentSpec(
            "t2",
            "Text/ch2.xhtml",
            "第二章",
            xhtml(
                "第二章",
                "<section><h1>第二章</h1>"
                "<p>另一章包含 201。</p>"
                "<p>最后一段包含 202。</p>"
                "</section>",
                language="zh",
            ),
        ),
    ]
    source = tmp_path / "source.epub"
    target = tmp_path / "target.epub"
    write_epub(source, title="Source Book", documents=source_docs, authors=["Author A"])
    write_epub(
        target,
        title="Target Book",
        language="zh",
        documents=target_docs,
        authors=["Translator B"],
    )
    return source, target


def make_project(config: AppConfig, source: Path, target: Path) -> Project:
    workspace = Workspace.from_config(config)
    workspace.initialize()
    project = Project.create(config, workspace, source, target)
    source_result = read_epub(project.path.source_epub, project.book_id, "source", config)
    target_result = read_epub(project.path.target_epub, project.book_id, "target", config)
    persist_extraction(project, source_result)
    persist_extraction(project, target_result)
    project.manifest["source_title"] = source_result.book.metadata.title
    project.manifest["target_title"] = target_result.book.metadata.title
    project.update_status("EXTRACTED")
    run_alignment(project, config)
    project.update_status("ALIGNED")
    return project


def group(project: Project, chapter_id: str = "CH001"):
    from translation_audit.models.alignment import ChapterAlignment

    data = read_json(project.path.chapter_alignment_index)
    for item in data["groups"]:
        value = ChapterAlignment.from_dict(item)
        if value.chapter_id == chapter_id:
            return value
    raise KeyError(chapter_id)


def agent_result_from_template(
    project: Project,
    group_id: str = "CH001",
    *,
    issues: list[dict[str, Any]] | None = None,
    reviewed_source: list[str] | None = None,
    reviewed_target: list[str] | None = None,
    coverage_exceptions: list[dict[str, Any]] | None = None,
    agent_name: str = "TestAgent",
    run_id: str = "run-001",
) -> dict[str, Any]:
    path = project.path.task_file(group_id, "agent_result.template.json")
    result = json.loads(path.read_text(encoding="utf-8"))
    result["book_id"] = project.book_id
    result["agent"] = {
        "name": agent_name,
        "run_id": run_id,
        "model": "test-model",
        "started_at": None,
        "completed_at": None,
    }
    if reviewed_source is None:
        reviewed_source = list(result["review_scope"]["source_paragraph_ids"])
    if reviewed_target is None:
        reviewed_target = list(result["review_scope"]["target_paragraph_ids"])
    result["reviewed_source_paragraph_ids"] = reviewed_source
    result["reviewed_target_paragraph_ids"] = reviewed_target
    result["coverage_exceptions"] = coverage_exceptions or []
    result["issues"] = issues or []
    result["chapter_summary"] = {
        "overall_assessment": "Synthetic test review.",
        "notes": [],
    }
    result["notes"] = []
    return result


def make_issue(
    issue_id: str,
    source_id: str,
    target_id: str,
    *,
    source_quote: str,
    target_quote: str,
    severity: int = 3,
    category: str = "SEMANTIC_ACCURACY",
    subtype: str = "MISINTERPRETATION",
    intent: str = "NONE",
    chapter_id: str = "CH001",
) -> dict[str, Any]:
    return {
        "issue_id": issue_id,
        "chapter_id": chapter_id,
        "category": category,
        "subtype": subtype,
        "severity": severity,
        "confidence": 0.9,
        "source_evidence": {
            "paragraph_id": source_id,
            "quote": source_quote,
            "status": "PRESENT",
        },
        "target_evidence": {
            "paragraph_id": target_id,
            "quote": target_quote,
            "status": "PRESENT",
        },
        "description": "Synthetic issue used to test deterministic validation.",
        "semantic_difference": "Synthetic semantic difference.",
        "suggested_translation": "Synthetic suggestion.",
        "intent_assessment": {
            "level": intent,
            "rationale": "Synthetic rationale for testing.",
        },
        "verification": {
            "self_check": "Synthetic self-check.",
            "evidence_complete": True,
            "notes": [],
        },
        "tags": ["test"],
    }


def write_result(project: Project, result: dict[str, Any], group_id: str = "CH001") -> Path:
    path = project.path.task_file(group_id, "agent_result.json")
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
