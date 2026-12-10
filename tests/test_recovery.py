from __future__ import annotations

from pathlib import Path

from translation_audit.models.alignment import ParagraphAlignment
from translation_audit.tasks.package_builder import build_packages
from translation_audit.tasks.recovery import run_recovery
from translation_audit.tasks.task_manager import TaskManager
from translation_audit.utils.paths import read_json
from translation_audit.validation.result_validator import validate_and_store
from tests.helpers import (
    agent_result_from_template,
    build_basic_pair,
    group,
    make_project,
    write_result,
)


def test_recovery_after_agent_result_and_validation(tmp_path: Path, config) -> None:
    source, target = build_basic_pair(tmp_path)
    project = make_project(config, source, target)
    build_packages(project, config, chapter="CH001")
    selected = group(project)
    result = agent_result_from_template(project)
    write_result(project, result)
    recovered = run_recovery(project, config)
    assert recovered["counts"].get("PROCESSING") == 1
    status = read_json(project.path.task_file("CH001", "status.json"))
    assert status["status"] == "PROCESSING"

    from translation_audit.epub.reader import load_chapters

    source_map = load_chapters(project, "source")
    target_map = load_chapters(project, "target")
    source_chapters = [source_map[chapter_id] for chapter_id in selected.source_chapter_ids]
    target_chapters = [target_map[chapter_id] for chapter_id in selected.target_chapter_ids]
    alignment = ParagraphAlignment.from_dict(
        read_json(project.path.paragraph_alignment("CH001"))
    )
    with TaskManager(project, config) as manager:
        validate_and_store(
            project,
            config,
            selected,
            source_chapters,
            target_chapters,
            alignment,
            result,
            manager,
        )
    assert read_json(project.path.task_file("CH001", "status.json"))["status"] == "VERIFIED"
    # Simulate loss of both JSON status and the SQLite index; verification data
    # must be enough to restore the verified state.
    project.path.task_file("CH001", "status.json").unlink()
    project.path.state_db.unlink()
    run_recovery(project, config)
    status = read_json(project.path.task_file("CH001", "status.json"))
    assert status["status"] == "VERIFIED"
    assert read_json(project.path.task_file("CH001", "agent_result.json")) == result
