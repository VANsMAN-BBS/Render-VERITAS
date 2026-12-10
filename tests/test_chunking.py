from __future__ import annotations

import json
from pathlib import Path

from translation_audit.models.alignment import ParagraphAlignment
from translation_audit.tasks.package_builder import build_packages
from translation_audit.tasks.result_ingest import import_agent_result
from translation_audit.tasks.task_manager import TaskManager
from translation_audit.utils.paths import read_json
from translation_audit.validation.result_validator import validate_and_store
from tests.helpers import (
    agent_result_from_template,
    build_basic_pair,
    group,
    make_project,
)


def test_chunk_results_merge_then_validate_whole_chapter(tmp_path: Path, config) -> None:
    source, target = build_basic_pair(tmp_path)
    project = make_project(config, source, target)
    config.raw["task"]["max_estimated_tokens"] = 100
    config.raw["task"]["chunk_target_tokens"] = 200
    built = build_packages(project, config, chapter="CH001")
    assert built[0].requires_chunking is True
    selected = group(project)
    task_dir = project.path.task_dir("CH001")
    manifest = read_json(task_dir / "task_manifest.json")
    assert len(manifest["chunks"]) >= 2
    final_result = None
    for chunk_meta in manifest["chunks"]:
        chunk = read_json(project.path.book_dir / chunk_meta["path"])
        result = agent_result_from_template(project)
        result["review_scope"] = {
            "source_paragraph_ids": chunk["coverage"]["source_paragraph_ids"],
            "target_paragraph_ids": chunk["coverage"]["target_paragraph_ids"],
        }
        result["reviewed_source_paragraph_ids"] = chunk["coverage"]["source_paragraph_ids"]
        result["reviewed_target_paragraph_ids"] = chunk["coverage"]["target_paragraph_ids"]
        result["chapter_summary"] = {
            "overall_assessment": f"Reviewed {chunk['chunk_id']}.",
            "notes": [],
        }
        source_file = tmp_path / f"{chunk['chunk_id']}.json"
        source_file.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        final_result = import_agent_result(
            project,
            config,
            selected,
            source_file,
            chunk_id=chunk["chunk_id"],
        )
    assert final_result is not None
    assert final_result["merged"] is True
    merged = read_json(project.path.task_file("CH001", "agent_result.json"))
    assert merged["agent"]["name"] == "MERGED_CHUNK_RESULTS"
    assert set(merged["review_scope"]["source_paragraph_ids"]) == set(
        agent_result_from_template(project)["review_scope"]["source_paragraph_ids"]
    )
    from translation_audit.epub.reader import load_chapters

    source_map = load_chapters(project, "source")
    target_map = load_chapters(project, "target")
    source_chapters = [source_map[chapter_id] for chapter_id in selected.source_chapter_ids]
    target_chapters = [target_map[chapter_id] for chapter_id in selected.target_chapter_ids]
    alignment = ParagraphAlignment.from_dict(
        read_json(project.path.paragraph_alignment("CH001"))
    )
    with TaskManager(project, config) as manager:
        report = validate_and_store(
            project,
            config,
            selected,
            source_chapters,
            target_chapters,
            alignment,
            merged,
            manager,
        )
    assert report["completion_status"] == "VERIFIED"
