"""Stage 11 prompt registry and renderer tests."""

from __future__ import annotations

import pytest

from translation_audit.prompts.registry import PromptError, PromptRegistry


def test_prompt_registry_loads_versioned_prompt_and_metadata() -> None:
    registry = PromptRegistry()
    definitions = registry.list()
    assert definitions
    prompt = registry.get("translation_audit.chapter_audit", "1.0.0")
    assert prompt.prompt_id == "translation_audit.chapter_audit"
    assert prompt.version == "1.0.0"
    assert prompt.template_sha256
    assert "Alignment difficulty is not evidence of omission" in prompt.template_text
    assert "suggested_revision" in prompt.template_text
    assert "HUMAN_REVIEW_REQUIRED" in prompt.template_text


def test_prompt_renderer_is_strict_and_hashable() -> None:
    registry = PromptRegistry()
    variables = {
        "book_title": "Book",
        "source_language": "en",
        "target_language": "zh",
        "chapter_id": "CH010",
        "source_chapter_id": "S_CH009",
        "target_chapter_id": "T_CH011",
        "task_id": "TASK_TEST",
        "task_json": '{"review_scope": {}}',
    }
    rendered = registry.render("translation_audit.chapter_audit", variables)
    assert rendered.content_sha256
    assert "TASK_TEST" in rendered.content
    assert "{{" not in rendered.content
    with pytest.raises(PromptError):
        registry.render(
            "translation_audit.chapter_audit",
            {key: value for key, value in variables.items() if key != "task_json"},
        )


def test_unknown_prompt_is_explicit() -> None:
    registry = PromptRegistry()
    with pytest.raises(PromptError):
        registry.get("does.not.exist")
