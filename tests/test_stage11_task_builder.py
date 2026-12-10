"""Stage 11 task builder tests using an isolated synthetic project."""

from __future__ import annotations

from pathlib import Path

from translation_audit.audit.task_builder import TaskBuilder
from translation_audit.services.alignment_service import AlignmentService
from tests.stage11_helpers import make_env


def test_task_builder_covers_every_paragraph_exactly_once(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        builder = TaskBuilder(env.config, env.projects, env.alignment)
        built = builder.build(
            env.project_id,
            "CH001",
            "RUN_TEST",
            prompt_id="translation_audit.chapter_audit",
            prompt_version="1.0.0",
            max_task_tokens=12_000,
        )
        assert built["task_count"] >= 1
        source_owned = [
            pid
            for task in built["tasks"]
            for pid in task["review_scope"]["source_paragraph_ids"]
        ]
        target_owned = [
            pid
            for task in built["tasks"]
            for pid in task["review_scope"]["target_paragraph_ids"]
        ]
        expected_source = [p["paragraph_id"] for p in env.source_paragraphs]
        expected_target = [p["paragraph_id"] for p in env.target_paragraphs]
        assert sorted(source_owned) == sorted(expected_source)
        assert len(source_owned) == len(set(source_owned))
        assert sorted(target_owned) == sorted(expected_target)
        assert len(target_owned) == len(set(target_owned))
        assert all(task["review_scope"]["source_paragraph_ids"] for task in built["tasks"])
        assert all(task["review_scope"]["target_paragraph_ids"] for task in built["tasks"])
        assert all(task["input_hash"] for task in built["tasks"])
        assert all(task["estimated_input_tokens"] > 0 for task in built["tasks"])
    finally:
        env.close()


def test_task_builder_is_deterministic_for_same_inputs(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        builder = TaskBuilder(env.config, env.projects, env.alignment)
        first = builder.build(
            env.project_id, "CH001", "RUN_A",
            prompt_id="translation_audit.chapter_audit",
            prompt_version="1.0.0",
            max_task_tokens=10_000,
        )
        second = builder.build(
            env.project_id, "CH001", "RUN_A",
            prompt_id="translation_audit.chapter_audit",
            prompt_version="1.0.0",
            max_task_tokens=10_000,
        )
        first_scopes = [
            (task["review_scope"], task["input_hash"]) for task in first["tasks"]
        ]
        second_scopes = [
            (task["review_scope"], task["input_hash"]) for task in second["tasks"]
        ]
        assert first_scopes == second_scopes
    finally:
        env.close()


def test_task_builder_context_does_not_duplicate_ownership(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        builder = TaskBuilder(env.config, env.projects, env.alignment)
        built = builder.build(
            env.project_id, "CH001", "RUN_CTX",
            prompt_id="translation_audit.chapter_audit",
            prompt_version="1.0.0",
            context_groups=1,
            groups_per_window=1,
        )
        assert built["task_count"] >= 2
        for task in built["tasks"]:
            owned = set(task["review_scope"]["source_paragraph_ids"])
            context = {
                item["paragraph_id"] for item in task["context"]["source_paragraphs"]
            }
            assert not owned.intersection(context)
    finally:
        env.close()
