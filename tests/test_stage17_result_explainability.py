"""Stage 17 result explainability, context and Chinese-output tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests.stage11_helpers import make_env, valid_response
from translation_audit.audit.issue_context import (
    IssueContextResolver,
    TARGET_ALIGNMENT_UNRESOLVED,
    TARGET_CONTEXT_UNAVAILABLE,
    TARGET_EVIDENCE_ABSENT,
    TARGET_EVIDENCE_PRESENT,
)
from translation_audit.audit.language_check import check_audit_payload, check_text
from translation_audit.audit.report_builder import build_report_dataset, render_markdown
from translation_audit.audit.response_validator import ResponseValidator
from translation_audit.audit.task_builder import TaskBuilder
from translation_audit.audit.task_executor import TaskExecutor
from translation_audit.config import AppConfig
from translation_audit.prompts.registry import PromptRegistry


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _paragraph(
    paragraph_id: str,
    chapter_id: str,
    text: str,
    *,
    node_type: str = "BODY_PARAGRAPH",
    ordinal: int = 1,
) -> dict:
    return {
        "paragraph_id": paragraph_id,
        "chapter_id": chapter_id,
        "node_type": node_type,
        "ordinal": ordinal,
        "normalized_text": text,
        "raw_text": text,
        "source_location": {"text_sha256": _sha(text)},
    }


def _payload(chapter_id: str, paragraphs: list[dict]) -> dict:
    return {
        "chapters": [
            {
                "chapter_id": chapter_id,
                "title": chapter_id,
                "paragraphs": paragraphs,
            }
        ]
    }


def _issue(
    *,
    source_paragraph_id: str = "S_CH001_P0002",
    target_paragraph_id: str | None = "T_CH001_P0002",
    source_text: str = "The old lighthouse stood at the edge of the cliff.",
    target_text: str = "老灯塔矗立在悬崖边。",
    target_status: str = "PRESENT",
    checked_ids: list[str] | None = None,
    alignment_target_ids: list[str] | None = None,
    alignment_source_ids: list[str] | None = None,
    alignment_status: str = "HIGH",
    needs_agent_alignment: bool = False,
    target_locator_sha: str | None = None,
) -> dict:
    source_evidence = {
        "paragraph_id": source_paragraph_id,
        "quote": source_text,
        "text": source_text,
        "status": "PRESENT",
        "locator": {"text_sha256": _sha(source_text)},
    }
    target_evidence: dict = {
        "paragraph_id": target_paragraph_id,
        "quote": target_text if target_status == "PRESENT" else None,
        "text": target_text if target_status == "PRESENT" else None,
        "status": target_status,
        "locator": {"text_sha256": target_locator_sha or (_sha(target_text) if target_status == "PRESENT" else None)},
    }
    if target_status == "ABSENT":
        target_evidence["absence"] = {
            "checked_paragraph_ids": checked_ids or [],
            "alignment_id": "AL1",
            "rationale": "已检查的目标段落中未找到该原文内容。",
        }
    return {
        "issue_id": "ISS_TEST_0001",
        "chapter_id": "CH001",
        "source_chapter_id": "S_CH001",
        "target_chapter_id": "T_CH001",
        "severity": 2,
        "confidence": 0.8,
        "source_evidence": [source_evidence],
        "target_evidence": [target_evidence],
        "checked_target_paragraphs": [
            {"paragraph_id": pid, "text": ""} for pid in (checked_ids or [])
        ],
        "alignment_refs": [
            {
                "alignment_id": "AL1",
                "source_paragraph_ids": alignment_source_ids or [source_paragraph_id],
                "target_paragraph_ids": alignment_target_ids or ([target_paragraph_id] if target_paragraph_id else []),
                "status": alignment_status,
                "needs_agent_alignment": needs_agent_alignment,
            }
        ],
        "description": "译文此处存在语义偏差。",
        "semantic_difference": "原文强调位置，译文弱化了这一信息。",
        "suggested_revision": "参考修订。",
        "tags": ["HUMAN_REVIEW_REQUIRED"],
    }


def _resolver(**kwargs) -> IssueContextResolver:
    source = _payload(
        "S_CH001",
        [
            _paragraph("S_CH001_P0001", "S_CH001", "A Small Test Chapter", node_type="CHAPTER_TITLE", ordinal=1),
            _paragraph("S_CH001_P0002", "S_CH001", "The old lighthouse stood at the edge of the cliff.", ordinal=2),
            _paragraph("S_CH001_P0003", "S_CH001", "Every evening the keeper climbed the stairs.", ordinal=3),
            _paragraph("S_CH001_P0004", "S_CH001", "The storm was coming.", ordinal=4),
        ],
    )
    target = _payload(
        "T_CH001",
        [
            _paragraph("T_CH001_P0001", "T_CH001", "一个小测试章节", node_type="CHAPTER_TITLE", ordinal=1),
            _paragraph("T_CH001_P0002", "T_CH001", "老灯塔矗立在悬崖边。", ordinal=2),
            _paragraph("T_CH001_P0003", "T_CH001", "守塔人爬上楼梯。", ordinal=3),
            _paragraph("T_CH001_P0004", "T_CH001", "暴风雨要来了。", ordinal=4),
        ],
    )
    return IssueContextResolver(source, target)


def test_language_check_flags_english_analysis_but_not_quotes_or_terms() -> None:
    assert check_text("This is a complete English sentence.", path="x", field="description")
    assert check_text("译文漏译了 every evening 这个时间状语。", path="x", field="description") == []
    assert check_text('译文漏译了“Every evening”这一时间状语。', path="x", field="description") == []
    assert check_text("OpenCode Go", path="x", field="description") == []
    assert check_text("DeepSeek V4.1 Flash", path="x", field="description") == []
    assert check_text("S_CH001_P0002", path="x", field="description") == []
    assert check_text("This is wrong.", path="x", field="description")


def test_language_check_reports_explanatory_fields() -> None:
    payload = {
        "issues": [
            {
                "description": "This is an English description.",
                "semantic_difference": "原文与译文的语义重点不同。",
                "suggested_revision": "参考修订。",
                "intent_assessment": {"rationale": "No motive is inferred."},
                "verification": {"self_check": "已核对。", "notes": ["Checked the whole target scope."]},
                "target_evidence": {"absence": {"rationale": "Checked the whole target scope."}},
            }
        ],
        "chapter_summary": {"overall_assessment": "This is the overall assessment.", "notes": []},
        "notes": ["This note is English."],
    }
    errors = check_audit_payload(payload)
    fields = {item.field for item in errors}
    assert "description" in fields
    assert "intent_assessment.rationale" in fields
    assert "verification.notes" in fields
    assert "target_evidence.absence.rationale" in fields
    assert "chapter_summary.overall_assessment" in fields
    assert "notes" in fields


def test_validator_rejects_english_description_and_accepts_chinese(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        builder = TaskBuilder(env.config, env.projects, env.alignment)
        built = builder.build(
            env.project_id,
            "CH001",
            "RUN_LANG",
            prompt_id="translation_audit.chapter_audit",
            prompt_version="1.1.0",
            max_task_tokens=12_000,
        )
        task = built["tasks"][0]
        validator = ResponseValidator(AppConfig.load())
        payload = json.loads(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
        assert validator.validate(json.dumps(payload), task).valid is True
        payload["issues"][0]["description"] = "This issue is written in English."
        result = validator.validate(json.dumps(payload), task)
        assert result.valid is False
        assert any(item.code == "OUTPUT_LANGUAGE_MISMATCH" for item in result.errors)
        payload["issues"][0]["description"] = "该问题已用简体中文说明。"
        assert validator.validate(json.dumps(payload), task).valid is True
    finally:
        env.close()


def test_repair_prompt_inherits_chinese_language_contract(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        executor = TaskExecutor(
            env.config, None, PromptRegistry(), ResponseValidator(AppConfig.load())
        )
        messages = executor._repair_messages(
            task_input={"task_id": "T1", "source_paragraphs": [], "target_paragraphs": []},
            validation_errors=[{"code": "OUTPUT_LANGUAGE_MISMATCH", "message": "中文"}],
            original_content="{}",
        )
        assert "Simplified Chinese" in messages[0]["content"]
        assert "chapter_summary" in messages[0]["content"]
        assert "Output JSON Schema" in messages[0]["content"]
    finally:
        env.close()


def test_context_resolver_present_1_to_1_with_neighbors() -> None:
    resolver = _resolver()
    issue = _issue()
    enriched = resolver.enrich(issue)
    context = enriched["context_evidence"]
    assert context["status"] == TARGET_EVIDENCE_PRESENT
    source_ids = [item["paragraph_id"] for item in context["source"]["paragraphs"]]
    target_ids = [item["paragraph_id"] for item in context["target"]["paragraphs"]]
    assert "S_CH001_P0002" in source_ids
    assert "S_CH001_P0001" not in source_ids
    assert "S_CH001_P0003" in source_ids
    assert "T_CH001_P0002" in target_ids
    assert "T_CH001_P0001" not in target_ids
    assert "T_CH001_P0003" in target_ids
    source_anchor = next(item for item in context["source"]["paragraphs"] if item["paragraph_id"] == "S_CH001_P0002")
    assert source_anchor["role"] == "anchor"
    assert enriched["source_evidence"] == issue["source_evidence"]


def test_context_resolver_1_to_n_includes_all_group_targets() -> None:
    resolver = _resolver()
    issue = _issue(
        target_paragraph_id="T_CH001_P0002",
        target_text="老灯塔矗立在悬崖边。",
        alignment_target_ids=["T_CH001_P0002", "T_CH001_P0003"],
    )
    context = resolver.enrich(issue)["context_evidence"]
    target_ids = [item["paragraph_id"] for item in context["target"]["paragraphs"]]
    assert "T_CH001_P0002" in target_ids
    assert "T_CH001_P0003" in target_ids
    assert len(target_ids) == len(set(target_ids))


def test_context_resolver_n_to_1_includes_all_group_sources() -> None:
    resolver = _resolver()
    issue = _issue(
        source_paragraph_id="S_CH001_P0002",
        source_text="The old lighthouse stood at the edge of the cliff.",
        alignment_source_ids=["S_CH001_P0002", "S_CH001_P0003"],
    )
    context = resolver.enrich(issue)["context_evidence"]
    source_ids = [item["paragraph_id"] for item in context["source"]["paragraphs"]]
    assert "S_CH001_P0002" in source_ids
    assert "S_CH001_P0003" in source_ids


def test_context_resolver_absent_uses_checked_target_paragraphs() -> None:
    resolver = _resolver()
    issue = _issue(
        target_paragraph_id=None,
        target_status="ABSENT",
        checked_ids=["T_CH001_P0002", "T_CH001_P0003"],
    )
    context = resolver.enrich(issue)["context_evidence"]
    assert context["status"] == TARGET_EVIDENCE_ABSENT
    target_ids = [item["paragraph_id"] for item in context["target"]["paragraphs"]]
    assert "T_CH001_P0002" in target_ids
    assert "T_CH001_P0003" in target_ids
    assert "未找到直接对应译文" in context["target"]["note"]


def test_context_resolver_unresolved_alignment_does_not_invent_target() -> None:
    resolver = _resolver()
    issue = _issue(
        target_paragraph_id=None,
        target_status="ABSENT",
        alignment_target_ids=[],
        alignment_status="LOW",
        needs_agent_alignment=True,
    )
    context = resolver.enrich(issue)["context_evidence"]
    assert context["status"] == TARGET_ALIGNMENT_UNRESOLVED
    assert context["target"]["paragraphs"] == []
    assert "不会据此断言漏译" in context["target"]["note"]


def test_context_resolver_hash_mismatch_is_unavailable() -> None:
    resolver = _resolver()
    issue = _issue(target_locator_sha="0" * 64)
    context = resolver.enrich(issue)["context_evidence"]
    assert context["status"] == TARGET_CONTEXT_UNAVAILABLE
    assert context["target"]["paragraphs"] == []


def test_context_resolver_respects_chapter_boundary_and_non_body_nodes() -> None:
    source = {
        "chapters": [
            {
                "chapter_id": "S_CH001",
                "paragraphs": [
                    _paragraph("S_CH001_P0001", "S_CH001", "A Small Test Chapter", node_type="CHAPTER_TITLE", ordinal=1),
                    _paragraph("S_CH001_P0002", "S_CH001", "The old lighthouse stood at the edge of the cliff.", ordinal=2),
                ],
            },
            {
                "chapter_id": "S_CH002",
                "paragraphs": [
                    _paragraph("S_CH002_P0001", "S_CH002", "Another chapter paragraph.", ordinal=1),
                ],
            },
        ]
    }
    target = _payload(
        "T_CH001",
        [
            _paragraph("T_CH001_P0001", "T_CH001", "一个小测试章节", node_type="CHAPTER_TITLE", ordinal=1),
            _paragraph("T_CH001_P0002", "T_CH001", "老灯塔矗立在悬崖边。", ordinal=2),
        ],
    )
    resolver = IssueContextResolver(source, target)
    issue = _issue(source_paragraph_id="S_CH001_P0002", source_text="The old lighthouse stood at the edge of the cliff.")
    context = resolver.enrich(issue)["context_evidence"]
    source_ids = [item["paragraph_id"] for item in context["source"]["paragraphs"]]
    assert "S_CH002_P0001" not in source_ids
    assert "S_CH001_P0001" not in source_ids
    assert all(not pid.startswith("S_CH002") for pid in source_ids)


def test_mock_run_persists_context_and_language_status(tmp_path: Path) -> None:
    import time

    from tests.stage11_helpers import FakeProvider, make_run_service

    env = make_env(tmp_path)
    fake = FakeProvider(valid_response(env.source_paragraphs[1], env.target_paragraphs[1]))
    try:
        _, runs, worker, provider = make_run_service(env, fake)
        worker.start()
        try:
            run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
            runs.start(env.project_id, run["run_id"])
            deadline = time.time() + 20
            current = None
            while time.time() < deadline:
                current = runs.get_run(env.project_id, run["run_id"])
                if current["status"] == "COMPLETED":
                    break
                time.sleep(0.02)
            assert current is not None and current["status"] == "COMPLETED"
            dataset = runs.get_report_dataset(env.project_id, run["run_id"])
            issue = dataset["issues"][0]
            assert issue["language_status"] == "ZH_CN"
            assert issue["context_evidence"]["status"] == TARGET_EVIDENCE_PRESENT
            assert issue["context_evidence"]["source"]["status"] == "PRESENT"
            assert issue["context_evidence"]["target"]["status"] == TARGET_EVIDENCE_PRESENT
            assert "人工验证" not in render_markdown(dataset)
        finally:
            worker.stop()
    finally:
        env.close()


def test_report_builder_preserves_evidence_and_adds_context_and_no_human_verification() -> None:
    resolver = _resolver()
    issue = _issue()
    run = {
        "run_id": "RUN_1",
        "project_id": "PRJ_1",
        "chapter_id": "CH001",
        "source_chapter_id": "S_CH001",
        "target_chapter_id": "T_CH001",
        "provider_id": "PRV_1",
        "provider_name": "Provider",
        "provider_type": "OPENAI_COMPATIBLE",
        "model": "model",
        "prompt_id": "translation_audit.chapter_audit",
        "prompt_version": "1.1.0",
        "prompt_sha256": "sha",
        "task_count": 1,
        "succeeded_tasks": 1,
        "failed_tasks": 0,
        "validation_failures": 0,
        "input_tokens": 1,
        "output_tokens": 1,
        "cost_estimate": {},
        "manifest": {},
    }
    dataset = build_report_dataset(run, [issue], context_resolver=resolver)
    enriched = dataset["issues"][0]
    source_evidence = enriched["source_evidence"][0]
    target_evidence = enriched["target_evidence"][0]
    assert source_evidence["paragraph_id"] == issue["source_evidence"][0]["paragraph_id"]
    assert source_evidence["quote"] == issue["source_evidence"][0]["quote"]
    assert source_evidence["text"] == issue["source_evidence"][0]["text"]
    assert target_evidence["paragraph_id"] == issue["target_evidence"][0]["paragraph_id"]
    assert target_evidence["quote"] == issue["target_evidence"][0]["quote"]
    assert enriched["context_evidence"]["status"] == TARGET_EVIDENCE_PRESENT
    markdown = render_markdown(dataset)
    assert "Human verification" not in markdown
    assert "原文与译文上下文" in markdown
