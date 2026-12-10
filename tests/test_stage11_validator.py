"""Stage 11 response-validation tests."""

from __future__ import annotations

import json
from pathlib import Path

from translation_audit.audit.response_validator import ResponseValidator
from translation_audit.audit.task_builder import TaskBuilder
from translation_audit.config import AppConfig
from tests.stage11_helpers import make_env, valid_response


def _task(tmp_path: Path):
    env = make_env(tmp_path)
    builder = TaskBuilder(env.config, env.projects, env.alignment)
    built = builder.build(
        env.project_id, "CH001", "RUN_VALID",
        prompt_id="translation_audit.chapter_audit",
        prompt_version="1.0.0",
        max_task_tokens=10_000,
    )
    return env, built["tasks"][0]


def test_valid_response_is_normalized_to_stage8_compatible_issue(tmp_path: Path) -> None:
    env, task = _task(tmp_path)
    try:
        validator = ResponseValidator(AppConfig.load())
        content = valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
        result = validator.validate(content, task)
        assert result.valid is True
        assert len(result.issues) == 1
        issue = result.issues[0]
        assert issue["issue_id"] == "ISS_TASK_CH001_TEST_0001"
        assert issue["normalized_category"] == "SEMANTIC_ACCURACY"
        assert issue["source_evidence"][0]["paragraph_id"] == task["review_scope"]["source_paragraph_ids"][1]
        assert issue["target_evidence"][0]["paragraph_id"] == task["review_scope"]["target_paragraph_ids"][1]
        assert issue["human_verification_status"] == "NOT_REVIEWED"
        assert issue["ai_verification_status"] == "MODEL_SELF_CHECK"
        assert "HUMAN_REVIEW_REQUIRED" not in issue["tags"]
    finally:
        env.close()


def test_invalid_quote_and_unknown_paragraph_are_rejected(tmp_path: Path) -> None:
    env, task = _task(tmp_path)
    try:
        validator = ResponseValidator(AppConfig.load())
        payload = json.loads(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
        payload["issues"][0]["source_evidence"]["quote"] = "not in the paragraph"
        result = validator.validate(json.dumps(payload), task)
        assert result.valid is False
        assert any(item.code == "SOURCE_EVIDENCE_ERROR" for item in result.errors)

        payload = json.loads(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
        payload["issues"][0]["target_evidence"]["paragraph_id"] = "T_CH999_P9999"
        result = validator.validate(json.dumps(payload), task)
        assert result.valid is False
        assert any(item.code == "TARGET_EVIDENCE_ERROR" for item in result.errors)
    finally:
        env.close()


def test_duplicate_issue_and_category_mismatch_are_rejected(tmp_path: Path) -> None:
    env, task = _task(tmp_path)
    try:
        validator = ResponseValidator(AppConfig.load())
        payload = json.loads(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
        payload["issues"].append(dict(payload["issues"][0]))
        result = validator.validate(json.dumps(payload), task)
        assert result.valid is False
        assert any(item.code == "DUPLICATE_ISSUE_ID" for item in result.errors)

        payload = json.loads(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
        payload["issues"][0]["category"] = "CONTENT_COMPLETENESS"
        result = validator.validate(json.dumps(payload), task)
        assert result.valid is False
        assert any(item.code == "CATEGORY_SUBTYPE_MISMATCH" for item in result.errors)
    finally:
        env.close()


def test_absent_target_evidence_requires_real_checked_paragraphs(tmp_path: Path) -> None:
    env, task = _task(tmp_path)
    try:
        validator = ResponseValidator(AppConfig.load())
        payload = json.loads(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
        issue = payload["issues"][0]
        issue["category"] = "CONTENT_COMPLETENESS"
        issue["subtype"] = "MISSED_TRANSLATION"
        issue["target_evidence"] = {
            "paragraph_id": None,
            "quote": None,
            "status": "ABSENT",
            "absence": {
                "checked_paragraph_ids": [item["paragraph_id"] for item in env.target_paragraphs],
                "alignment_id": None,
                "rationale": "已检查完整的目标段落范围。",
            },
        }
        result = validator.validate(json.dumps(payload), task)
        assert result.valid is True
        assert result.issues[0]["target_evidence"][0]["status"] == "ABSENT"

        issue["target_evidence"]["absence"]["checked_paragraph_ids"] = ["T_CH999_P9999"]
        result = validator.validate(json.dumps(payload), task)
        assert result.valid is False
        assert any(item.code == "ABSENT_SCOPE_ERROR" for item in result.errors)
    finally:
        env.close()


def test_invalid_json_and_missing_schema_field_are_rejected(tmp_path: Path) -> None:
    env, task = _task(tmp_path)
    try:
        validator = ResponseValidator(AppConfig.load())
        assert validator.validate("not json", task).valid is False
        payload = json.loads(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
        del payload["issues"][0]["suggested_revision"]
        result = validator.validate(json.dumps(payload), task)
        assert result.valid is False
        assert any(item.code == "SCHEMA_ERROR" for item in result.errors)
    finally:
        env.close()
