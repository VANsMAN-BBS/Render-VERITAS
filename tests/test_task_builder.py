from __future__ import annotations

import json
from pathlib import Path

from translation_audit.tasks.package_builder import build_packages
from translation_audit.utils.paths import read_json
from translation_audit.validation.schema_validator import SchemaValidator
from tests.helpers import build_basic_pair, make_project


def test_task_package_contains_isolated_chapter_and_locations(tmp_path: Path, config) -> None:
    source, target = build_basic_pair(tmp_path)
    project = make_project(config, source, target)
    results = build_packages(project, config, chapter="CH001")
    assert len(results) == 1
    result = results[0]
    assert result.requires_chunking is False
    task_dir = project.path.task_dir("CH001")
    for name in (
        "input.json",
        "source.txt",
        "target.txt",
        "alignment.json",
        "locations.json",
        "task_manifest.json",
        "status.json",
        "context.json",
        "agent_result.template.json",
    ):
        assert (task_dir / name).exists(), name
    input_text = (task_dir / "input.json").read_text(encoding="utf-8")
    assert "S_CH001_P0001" in input_text
    assert "S_CH002" not in input_text
    assert "T_CH002" not in input_text
    source_text = (task_dir / "source.txt").read_text(encoding="utf-8")
    assert "S_CH001_P0001" in source_text
    assert "Another chapter contains 201" not in source_text
    locations = read_json(task_dir / "locations.json")
    assert "S_CH001_P0001" in locations["source"]
    assert "T_CH001_P0001" in locations["target"]
    manifest = read_json(task_dir / "task_manifest.json")
    assert manifest["task_id"] == "TASK_CH001"
    assert manifest["output_path"] == "agent_result.json"
    assert manifest["estimated_tokens"] > 0
    schema = SchemaValidator(config).validate(manifest, "manifest.schema.json")
    assert schema["valid"], schema["errors"]
    status = read_json(task_dir / "status.json")
    assert status["status"] == "PENDING"
    assert status["package_status"] == "BUILT"


def test_package_reuse_preserves_agent_result(tmp_path: Path, config) -> None:
    source, target = build_basic_pair(tmp_path)
    project = make_project(config, source, target)
    build_packages(project, config, chapter="CH001")
    result_path = project.path.task_file("CH001", "agent_result.json")
    result_path.write_text('{"preserve": true}', encoding="utf-8")
    second = build_packages(project, config, chapter="CH001")
    assert second[0].reused is True
    assert result_path.read_text(encoding="utf-8") == '{"preserve": true}'
    forced = build_packages(project, config, chapter="CH001", force=True)
    assert forced[0].reused is False
    assert result_path.read_text(encoding="utf-8") == '{"preserve": true}'
    status = read_json(project.path.task_file("CH001", "status.json"))
    assert status["status"] == "NEEDS_REVIEW"


def test_chunking_preserves_all_paragraphs_and_whole_files(tmp_path: Path, config) -> None:
    source, target = build_basic_pair(tmp_path)
    project = make_project(config, source, target)
    config.raw["task"]["max_estimated_tokens"] = 100
    config.raw["task"]["chunk_target_tokens"] = 200
    results = build_packages(project, config, chapter="CH001")
    assert results[0].requires_chunking is True
    task_dir = project.path.task_dir("CH001")
    manifest = read_json(task_dir / "task_manifest.json")
    assert manifest["requires_chunking"] is True
    assert manifest["chunks"]
    full_input = read_json(task_dir / "input.json")
    full_source_ids = {
        paragraph["paragraph_id"]
        for chapter in full_input["source"]["chapters"]
        for paragraph in chapter["paragraphs"]
    }
    full_target_ids = {
        paragraph["paragraph_id"]
        for chapter in full_input["target"]["chapters"]
        for paragraph in chapter["paragraphs"]
    }
    chunk_source_ids: set[str] = set()
    chunk_target_ids: set[str] = set()
    for chunk_meta in manifest["chunks"]:
        chunk = read_json(project.path.book_dir / chunk_meta["path"])
        chunk_source_ids.update(chunk["coverage"]["source_paragraph_ids"])
        chunk_target_ids.update(chunk["coverage"]["target_paragraph_ids"])
    assert chunk_source_ids == full_source_ids
    assert chunk_target_ids == full_target_ids
    assert (task_dir / "source.txt").exists()
    assert (task_dir / "target.txt").exists()


def test_unmatched_chapter_is_not_packaged(tmp_path: Path, config) -> None:
    from tests.epub_factory import DocumentSpec, write_epub, xhtml

    source_path = tmp_path / "source.epub"
    target_path = tmp_path / "target.epub"
    write_epub(
        source_path,
        title="Source",
        documents=[
            DocumentSpec("s1", "Text/s1.xhtml", "One", xhtml("One", "<h1>One</h1><p>701</p>")),
            DocumentSpec("s2", "Text/s2.xhtml", "Two", xhtml("Two", "<h1>Two</h1><p>702</p>")),
        ],
    )
    write_epub(
        target_path,
        title="Target",
        language="zh",
        documents=[
            DocumentSpec("t1", "Text/t1.xhtml", "一", xhtml("一", "<h1>一</h1><p>701</p>", language="zh"))
        ],
    )
    project = make_project(config, source_path, target_path)
    results = build_packages(project, config, all_chapters=True)
    assert [result.chapter_id for result in results] == ["CH001"]
    assert not project.path.task_dir("CH002").exists()
