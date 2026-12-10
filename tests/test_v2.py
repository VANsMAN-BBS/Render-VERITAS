from __future__ import annotations

import json
from pathlib import Path

from translation_audit.epub.reader import load_chapters
from translation_audit.utils.paths import read_json
from translation_audit.v2.blocks import build_block_sets
from translation_audit.v2.regions import build_region_maps, load_region_map
from translation_audit.v2.shadow import build_shadow_results
from translation_audit.v2.tasks import build_alignment_tasks
from translation_audit.v2.validator import validate_chapter_run, validate_task_result
from tests.epub_factory import DocumentSpec, write_epub, xhtml
from tests.helpers import make_project


def _structure_pair(tmp_path: Path):
    source_body = (
        "<h1>Chapter 1</h1>"
        "<p>Normal body paragraph one.</p>"
        "<p>Table of Organization</p>"
        "<p>Cpt. A</p>"
        "<p>Fleet Sergeant</p>"
        "<p>" + "Long narrative after the roster. " * 18 + "</p>"
        "<ol><li>List item one</li><li>List item two</li></ol>"
        "<blockquote><p>Quoted text.</p></blockquote>"
        "<p>Poem line one</p><p>Poem line two</p><p>Poem line three</p>"
        "<p>" + "Long narrative after the verse. " * 18 + "</p>"
        "<p>注释</p><p class=\"footnote\">Note text.</p>"
    )
    target_body = (
        "<h1>第一章</h1>"
        "<p>普通正文第一段。</p>"
        "<p>组织结构表</p>"
        "<p>甲上尉</p><p>军士长</p>"
        "<p>" + "名单之后的长叙事。" * 30 + "</p>"
        "<ol><li>列表一</li><li>列表二</li></ol>"
        "<blockquote><p>引用文字。</p></blockquote>"
        "<p>诗行一</p><p>诗行二</p><p>诗行三</p>"
        "<p>" + "诗行之后的长叙事。" * 30 + "</p>"
        "<p>注释</p><p class=\"footnote\">注释文字。</p>"
    )
    source_path = tmp_path / "source_v2.epub"
    target_path = tmp_path / "target_v2.epub"
    write_epub(
        source_path,
        title="V2 Source",
        documents=[
            DocumentSpec("front", "Text/front.xhtml", "Cover", xhtml("Cover", "<h1>Cover</h1><p>Front matter.</p>")),
            DocumentSpec("body", "Text/body.xhtml", "Chapter 1", xhtml("Chapter 1", source_body)),
            DocumentSpec("back", "Text/back.xhtml", "Historical Note", xhtml("Historical Note", "<h1>Historical Note</h1><p>Back matter.</p>")),
        ],
    )
    write_epub(
        target_path,
        title="V2 Target",
        language="zh",
        documents=[
            DocumentSpec("front", "Text/front.xhtml", "封面", xhtml("封面", "<h1>封面</h1><p>前言。</p>", language="zh")),
            DocumentSpec("body", "Text/body.xhtml", "第一章", xhtml("第一章", target_body, language="zh")),
            DocumentSpec("back", "Text/back.xhtml", "历史附记", xhtml("历史附记", "<h1>历史附记</h1><p>后置内容。</p>", language="zh")),
        ],
    )
    return source_path, target_path


def test_v2_regions_blocks_tasks_and_shadow_contract(tmp_path: Path, config) -> None:
    source_path, target_path = _structure_pair(tmp_path)
    project = make_project(config, source_path, target_path)
    build_region_maps(project, config, persist=True)
    build_block_sets(project, config, persist=True)
    build_alignment_tasks(project, config, persist=True)

    source_map = load_region_map(project, "source", "S_CH002")
    target_map = load_region_map(project, "target", "T_CH002")
    assert source_map.chapter.primary_region == "BODY_TEXT"
    assert target_map.chapter.notes_present is True
    assert any(
        assignment.region == "FOOTNOTE"
        for assignment in target_map.assignments.values()
    )
    assert any(
        unit.structure_type == "TABLE"
        for unit in source_map.structures
    )
    assert any(
        unit.structure_type == "TABLE"
        for unit in target_map.structures
    )

    index = read_json(project.path.chapter_alignment_index)
    body_group = next(
        group for group in index["groups"]
        if "S_CH002" in group["source_chapter_ids"]
    )
    block_set = json.loads(
        project.path.v2_block_file(body_group["chapter_id"]).read_text(encoding="utf-8")
    )
    assert block_set["body_eligible"] is True
    source_blocks = block_set["source_blocks"]
    target_blocks = block_set["target_blocks"]
    assert all(block["block_id"].startswith("S_") for block in source_blocks)
    assert all(block["block_id"].startswith("T_") for block in target_blocks)
    assert any(block["region"] == "TABLE" for block in source_blocks)
    assert all(
        block["excluded_from_body"]
        for block in target_blocks
        if block["region"] in {"FOOTNOTE", "ENDNOTE"}
    )
    assert (
        sum(len(block["ordered_paragraph_ids"]) for block in source_blocks)
        == len(load_chapters(project, "source")["S_CH002"].paragraphs)
    )

    task_index = read_json(project.path.v2_tasks_dir / "index.json")
    assert task_index["task_count"] >= 1
    task = read_json(
        project.path.v2_task_dir(body_group["chapter_id"], "W001") / "input.json"
    )
    assert task["owned_source_block_ids"]
    assert "S_CH002" in task["source_chapter_ids"]

    shadow = build_shadow_results(project, config, force=True)
    result_path = project.path.v2_result_file(body_group["chapter_id"], "W001")
    assert result_path.exists()
    result = read_json(result_path)
    report = validate_task_result(project, config, task, result)
    assert report.status != "FAIL"
    assert report.coverage["unaccounted_paragraphs"] == 0
    assert report.metrics["model_confidence_not_accuracy"] is True
    assert shadow["alignment_run_id"] == task["alignment_run_id"]

    validation = validate_chapter_run(
        project, config, body_group["chapter_id"], persist=True
    )
    assert validation.status != "FAIL"
    assert validation.coverage["body_unaccounted"] == 0
    assert validation.coverage["task_count"] >= 1
    assert (project.path.v2_validation_file(body_group["chapter_id"])).exists()


def test_v2_many_to_many_relation_is_validatable(tmp_path: Path, config) -> None:
    source_path, target_path = _structure_pair(tmp_path)
    project = make_project(config, source_path, target_path)
    build_region_maps(project, config, persist=True)
    build_block_sets(project, config, persist=True)
    build_alignment_tasks(project, config, persist=True)
    index = read_json(project.path.chapter_alignment_index)
    group_id = next(
        group["chapter_id"] for group in index["groups"] if "S_CH002" in group["source_chapter_ids"]
    )
    block_set = json.loads(
        project.path.v2_block_file(group_id).read_text(encoding="utf-8")
    )
    source_blocks = [b for b in block_set["source_blocks"] if b["region"] == "BODY_TEXT"][:2]
    target_blocks = [b for b in block_set["target_blocks"] if b["region"] == "BODY_TEXT"][:2]
    assert len(source_blocks) == 2 and len(target_blocks) == 2
    source_ids = [pid for b in source_blocks for pid in b["ordered_paragraph_ids"]]
    target_ids = [pid for b in target_blocks for pid in b["ordered_paragraph_ids"]]
    task = {
        "task_id": "ALIGN_TEST_MM",
        "chapter_id": group_id,
        "alignment_run_id": "ALRUN_TEST",
        "source_chapter_ids": ["S_CH002"],
        "target_chapter_ids": ["T_CH002"],
        "owned_source_block_ids": [b["block_id"] for b in source_blocks],
        "owned_target_block_ids": [b["block_id"] for b in target_blocks],
        "context_source_block_ids": [],
        "context_target_block_ids": [],
        "source_block_ids": [b["block_id"] for b in source_blocks],
        "target_block_ids": [b["block_id"] for b in target_blocks],
        "source_blocks": source_blocks,
        "target_blocks": target_blocks,
    }
    source_chapters = load_chapters(project, "source")
    target_chapters = load_chapters(project, "target")
    source_para = {p.paragraph_id: p for p in source_chapters["S_CH002"].paragraphs}
    target_para = {p.paragraph_id: p for p in target_chapters["T_CH002"].paragraphs}
    result = {
        "schema_version": "1.0.0",
        "task_id": "ALIGN_TEST_MM",
        "book_id": project.book_id,
        "chapter_id": group_id,
        "agent": {"name": "test", "run_id": "test", "model": None},
        "relations": [
            {
                "alignment_id": "BA_TEST_MM_0001",
                "source_block_ids": [b["block_id"] for b in source_blocks],
                "target_block_ids": [b["block_id"] for b in target_blocks],
                "source_paragraph_ids": source_ids,
                "target_paragraph_ids": target_ids,
                "relation_type": "MANY_TO_MANY",
                "model_confidence": 0.8,
                "evidence": [
                    {
                        "source_paragraph_id": source_ids[0],
                        "source_quote": source_para[source_ids[0]].normalized_text,
                        "target_paragraph_id": target_ids[0],
                        "target_quote": target_para[target_ids[0]].normalized_text,
                        "note": "synthetic many-to-many contract test",
                    }
                ],
                "paragraph_groups": [
                    {
                        "source_paragraph_ids": source_ids,
                        "target_paragraph_ids": target_ids,
                        "relation_type": "MANY_TO_MANY",
                        "model_confidence": 0.8,
                        "boundary_notes": "synthetic",
                    }
                ],
                "reasoning_summary": "synthetic validator contract test",
                "boundary_notes": "synthetic",
                "requires_human_review": False,
                "seam_relation": False,
            }
        ],
        "unresolved": [],
        "notes": [],
    }
    report = validate_task_result(project, config, task, result)
    assert report.status != "FAIL", report.errors
    assert report.coverage["accepted_paragraphs"] == len(source_ids) + len(target_ids)
    assert report.coverage["unaccounted_paragraphs"] == 0


def test_v2_sqlite_additive_tables_and_front_exclusion(tmp_path: Path, config) -> None:
    source_path, target_path = _structure_pair(tmp_path)
    project = make_project(config, source_path, target_path)
    build_region_maps(project, config, persist=True)
    build_block_sets(project, config, persist=True)
    build_alignment_tasks(project, config, persist=True)
    task_index = read_json(project.path.v2_tasks_dir / "index.json")
    assert task_index["task_count"] >= 1
    assert all(task["chapter_id"] not in {"CH001", "CH003"} for task in task_index["tasks"])
    import sqlite3

    # Create the legacy state tables in the same DB, then confirm v2 tables are
    # additive and do not remove them.
    from translation_audit.tasks.state_manager import StateManager

    StateManager(project.path.state_db).close()
    connection = sqlite3.connect(str(project.path.state_db))
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        for name in (
            "alignment_runs",
            "semantic_blocks",
            "alignment_tasks",
            "alignment_relations",
            "paragraph_links",
            "alignment_validation_runs",
            "chapters",
            "events",
        ):
            assert name in tables
    finally:
        connection.close()


def test_v2_validator_rejects_duplicate_paragraph(tmp_path: Path, config) -> None:
    source_path, target_path = _structure_pair(tmp_path)
    project = make_project(config, source_path, target_path)
    build_region_maps(project, config, persist=True)
    build_block_sets(project, config, persist=True)
    build_alignment_tasks(project, config, persist=True)
    build_shadow_results(project, config, force=True)
    index = read_json(project.path.chapter_alignment_index)
    group_id = next(
        group["chapter_id"] for group in index["groups"] if "S_CH002" in group["source_chapter_ids"]
    )
    task = read_json(project.path.v2_task_dir(group_id, "W001") / "input.json")
    result = read_json(project.path.v2_result_file(group_id, "W001"))
    assert result["relations"]
    # Add a duplicate source paragraph, which must be rejected.
    first = result["relations"][0]
    if first["source_paragraph_ids"]:
        first["source_paragraph_ids"].append(first["source_paragraph_ids"][0])
    else:
        first["target_paragraph_ids"].append(first["target_paragraph_ids"][0])
    report = validate_task_result(project, config, task, result)
    assert report.status == "FAIL"
    assert report.errors
