"""Stage 26: output-risk planning, truncation recovery and severity calibration."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from translation_audit.audit.impact_assessment import (
    assess_issue_impact,
    summarize_impacts,
)
from translation_audit.audit.models import TaskStatus
from translation_audit.audit.output_budget import (
    estimate_output_risk,
    plan_group_windows,
)
from translation_audit.audit.response_validator import ResponseValidator
from translation_audit.audit.run_service import RunService
from translation_audit.audit.task_builder import TaskBuilder
from translation_audit.audit.truncation_recovery import extract_complete_issues
from translation_audit.config import AppConfig
from translation_audit.prompts.registry import PromptRegistry
from translation_audit.providers.errors import ProviderOutputTruncatedError
from translation_audit.providers.models import ProviderUsage
from translation_audit.utils.hashing import sha256_json


def _group(index: int, source_chars: int = 220) -> dict[str, Any]:
    return {
        "alignment_id": f"AL_CH001_{index:04d}",
        "source_paragraph_ids": [f"S_CH001_P{index:04d}"],
        "target_paragraph_ids": [f"T_CH001_P{index:04d}"],
        "status": "MEDIUM",
        "method": "TEST",
        "confidence": 0.74,
        "needs_agent_alignment": False,
    }


def _cards(count: int, chars: int) -> tuple[dict[str, Any], dict[str, Any]]:
    source = {
        f"S_CH001_P{index:04d}": {
            "paragraph_id": f"S_CH001_P{index:04d}",
            "text": "s" * chars,
        }
        for index in range(1, count + 1)
    }
    target = {
        f"T_CH001_P{index:04d}": {
            "paragraph_id": f"T_CH001_P{index:04d}",
            "text": "t" * chars,
        }
        for index in range(1, count + 1)
    }
    return source, target


def _issue(
    *,
    severity: int = 3,
    subtype: str = "PARTIAL_OMISSION",
    source_text: str = "Both Chinee and Indian looked alert.",
    target_text: str = "印度委员好像吃了一惊",
    target_status: str = "PRESENT",
    confidence: float = 0.9,
    description: str = "原文有两个人物，译文只剩一个。",
) -> dict[str, Any]:
    target_evidence: dict[str, Any] = {
        "paragraph_id": "T_CH001_P0001" if target_status == "PRESENT" else None,
        "quote": target_text if target_status == "PRESENT" else None,
        "status": target_status,
    }
    if target_status == "ABSENT":
        target_evidence["absence"] = {
            "checked_paragraph_ids": ["T_CH001_P0001"],
            "rationale": "已检查目标段落，未找到对应内容。",
        }
        target_evidence["checked_target_paragraphs"] = [
            {"paragraph_id": "T_CH001_P0001", "text": target_text}
        ]
    return {
        "issue_id": "ISS_TEST_0001",
        "category": "CONTENT_COMPLETENESS",
        "subtype": subtype,
        "severity": severity,
        "confidence": confidence,
        "description": description,
        "semantic_difference": "",
        "source_evidence": [
            {
                "paragraph_id": "S_CH001_P0001",
                "quote": source_text,
                "text": source_text,
                "status": "PRESENT",
            }
        ],
        "target_evidence": [target_evidence],
        "verification": {"evidence_complete": True},
        "intent_assessment": {"level": "NONE", "rationale": "不推断动机。"},
    }


def test_output_risk_planner_splits_complete_groups_without_loss() -> None:
    count = 20
    groups = [_group(index) for index in range(1, count + 1)]
    source, target = _cards(count, 260)
    windows, risks = plan_group_windows(
        groups,
        source,
        target,
        max_output_tokens=16384,
        groups_per_window=8,
    )
    assert len(windows) > 1
    assert [g["alignment_id"] for window in windows for g in window] == [
        g["alignment_id"] for g in groups
    ]
    assert all(1 <= len(window) <= 8 for window in windows)
    assert len(risks) == len(windows)
    for risk in risks:
        assert risk["estimated_utilization"] <= 1.0 or risk.get("oversize_group")
        assert risk["split_reason"]


def test_split_task_input_covers_parent_scope_and_preserves_ids() -> None:
    count = 6
    groups = [_group(index) for index in range(1, count + 1)]
    source, target = _cards(count, 220)
    task_input = {
        "task_id": "TASK_CH001_RUN_W001",
        "run_id": "RUN_TEST",
        "chapter_id": "CH001",
        "window_id": "W001",
        "review_scope": {
            "source_paragraph_ids": [f"S_CH001_P{index:04d}" for index in range(1, count + 1)],
            "target_paragraph_ids": [f"T_CH001_P{index:04d}" for index in range(1, count + 1)],
        },
        "source_paragraphs": list(source.values()),
        "target_paragraphs": list(target.values()),
        "alignment_groups": groups,
        "context": {},
        "chapter_coverage": {},
        "token_budget": {
            "input_budget_tokens": 12000,
            "output_budget_tokens": 16384,
            "estimated_input_tokens": 9000,
        },
        "structural_window": {},
    }
    builder = TaskBuilder.__new__(TaskBuilder)
    builder.app_config = None
    children = builder.split_task_input(
        task_input, parts=2, depth=1, parent_task_id=task_input["task_id"]
    )
    assert len(children) == 2
    covered_source = [
        pid for child in children for pid in child["review_scope"]["source_paragraph_ids"]
    ]
    covered_target = [
        pid for child in children for pid in child["review_scope"]["target_paragraph_ids"]
    ]
    assert covered_source == task_input["review_scope"]["source_paragraph_ids"]
    assert covered_target == task_input["review_scope"]["target_paragraph_ids"]
    assert all(child["recovery"]["parent_task_id"] == task_input["task_id"] for child in children)
    assert all(child["recovery"]["depth"] == 1 for child in children)
    assert all(child["input_hash"] for child in children)


def test_truncated_json_keeps_complete_objects_only() -> None:
    good = {
        "issue_id": "ISS_1",
        "category": "SEMANTIC_ACCURACY",
        "subtype": "MISINTERPRETATION",
        "severity": 2,
        "confidence": 0.8,
        "description": "完整对象",
    }
    text = (
        '{"issues": ['
        + json.dumps(good, ensure_ascii=False)
        + ', {"issue_id": "ISS_2", "category": "SEMANTIC_ACCURACY", "subtype": "MISINTERPRETATION",'
        ' "severity": 2, "confidence": 0.8, "description": "被截断'
    )
    extracted = extract_complete_issues(text)
    assert len(extracted["issues"]) == 1
    assert extracted["issues"][0]["issue_id"] == "ISS_1"
    assert extracted["trailing_partial_object"] is True


class _FakeRecoveryRepo:
    def __init__(self) -> None:
        self.tasks: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []

    def list_tasks(self, run_id: str) -> list[dict[str, Any]]:
        return list(self.tasks.values())

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        return self.tasks.get(task_id)

    def create_tasks(self, records: list[dict[str, Any]]) -> None:
        for record in records:
            self.tasks[record["task_id"]] = {
                **record,
                "request": record.get("request") or {},
                "validation": {},
            }

    def update_task(self, task_id: str, fields: dict[str, Any]) -> None:
        task = self.tasks.setdefault(task_id, {"task_id": task_id, "request": {}})
        if "request_json" in fields:
            task["request"] = fields.pop("request_json")
        if "validation_json" in fields:
            task["validation"] = fields.pop("validation_json")
        task.update(fields)

    def add_event(self, run_id: str, event_type: str, message: str, **kwargs: Any) -> None:
        self.events.append({"type": event_type, **kwargs})


class _RunDirConfig:
    def __init__(self, root: Path) -> None:
        self.root = root

    def project_runs_dir(self, project_id: str) -> Path:
        return self.root / project_id


def test_truncation_schedules_bounded_child_tasks(tmp_path: Path) -> None:
    count = 4
    groups = [_group(index) for index in range(1, count + 1)]
    source, target = _cards(count, 220)
    task = {
        "task_id": "TASK_CH001_RUN_W001",
        "run_id": "RUN_TEST",
        "project_id": "PRJ_TEST",
        "chapter_id": "CH001",
        "window_id": "W001",
        "prompt_id": "translation_audit.chapter_audit",
        "prompt_version": "1.2.0",
        "prompt_sha256": "abc",
        "source_paragraph_ids": [f"S_CH001_P{index:04d}" for index in range(1, count + 1)],
        "target_paragraph_ids": [f"T_CH001_P{index:04d}" for index in range(1, count + 1)],
        "input": {
            "task_id": "TASK_CH001_RUN_W001",
            "run_id": "RUN_TEST",
            "chapter_id": "CH001",
            "window_id": "W001",
            "review_scope": {
                "source_paragraph_ids": [
                    f"S_CH001_P{index:04d}" for index in range(1, count + 1)
                ],
                "target_paragraph_ids": [
                    f"T_CH001_P{index:04d}" for index in range(1, count + 1)
                ],
            },
            "source_paragraphs": list(source.values()),
            "target_paragraphs": list(target.values()),
            "alignment_groups": groups,
            "context": {},
            "chapter_coverage": {},
            "token_budget": {
                "input_budget_tokens": 12000,
                "output_budget_tokens": 16384,
                "estimated_input_tokens": 8000,
            },
            "structural_window": {},
        },
        "request": {
            "attempts": [
                {
                    "attempt": 1,
                    "usage": {
                        "input_tokens": 123,
                        "output_tokens": 16384,
                        "total_tokens": 16507,
                        "reasoning_tokens": 14000,
                        "reasoning_usage_available": True,
                        "usage_available": True,
                    },
                    "failure": {"code": "OUTPUT_TRUNCATED"},
                }
            ]
        },
    }
    repo = _FakeRecoveryRepo()
    repo.tasks[task["task_id"]] = {**task, "status": TaskStatus.RUNNING.value}
    service = RunService.__new__(RunService)
    service.config = _RunDirConfig(tmp_path)
    service.app_config = None
    builder = TaskBuilder.__new__(TaskBuilder)
    builder.app_config = None
    service.task_builder = builder
    service._run_dir = lambda project_id, run_id: (tmp_path / project_id / run_id)
    (tmp_path / "PRJ_TEST" / "RUN_TEST").mkdir(parents=True)
    error = ProviderOutputTruncatedError(
        "truncated",
        details={"failure_stage": "output_truncated"},
    )
    recovery = service._schedule_recovery(repo, "PRJ_TEST", "RUN_TEST", task, error)
    assert recovery is not None
    assert len(recovery["children"]) == 2
    assert recovery["coverage_ok"] is True
    parent = repo.tasks[task["task_id"]]
    assert parent["status"] == TaskStatus.INVALIDATED.value
    assert parent["validation"]["invalidated"] is True
    assert parent["request"]["recovery"]["children"] == recovery["children"]
    assert parent["request"]["attempts"][0]["usage"]["reasoning_tokens"] == 14000
    child_ids = recovery["children"]
    assert all(
        repo.tasks[child_id]["max_attempts"] == 3
        and repo.tasks[child_id]["request"]["parent_task_id"] == task["task_id"]
        for child_id in child_ids
    )
    covered = {
        pid
        for child_id in child_ids
        for pid in repo.tasks[child_id]["source_paragraph_ids"]
    }
    assert covered == set(task["source_paragraph_ids"])


def test_real_participant_loss_is_severity_four_with_political_flag() -> None:
    assessment = assess_issue_impact(_issue())
    assert assessment.model_severity == 3
    assert assessment.calibrated_severity == 4
    assert "ACTOR_OMISSION" in assessment.risk_flags
    assert "POLITICALLY_SALIENT_CONTENT_LOSS" in assessment.risk_flags
    assert assessment.impact_dimensions["character_entity_impact"]["level"] == "HIGH"
    assert assessment.review_status == "REVIEW_REQUIRED"
    assert assessment.calibrated_severity != 5


def test_minor_adjective_loss_is_not_automatically_escalated() -> None:
    issue = _issue(
        severity=2,
        subtype="MISINTERPRETATION",
        source_text="The tall man waited.",
        target_text="那个人在等待。",
        description="漏掉了形容词 tall。",
    )
    assessment = assess_issue_impact(issue)
    assert assessment.calibrated_severity == 2
    assert "ACTOR_OMISSION" not in assessment.risk_flags


def test_political_vocabulary_alone_does_not_raise_severity() -> None:
    issue = _issue(
        severity=2,
        subtype="MISINTERPRETATION",
        source_text="The government committee met.",
        target_text="政府委员会开会了。",
        description="措辞略有不同。",
    )
    assessment = assess_issue_impact(issue)
    assert assessment.calibrated_severity == 2
    assert "POLITICALLY_SALIENT_CONTENT_LOSS" not in assessment.risk_flags


def test_stance_reversal_is_severity_four() -> None:
    issue = _issue(
        severity=3,
        subtype="STANCE_REVERSAL",
        source_text="The delegation supports the proposal.",
        target_text="代表团反对该提案。",
        description="立场反转。",
    )
    assessment = assess_issue_impact(issue)
    assert assessment.calibrated_severity == 4
    assert "VIEWPOINT_REVERSAL_OR_SHIFT" in assessment.risk_flags


def test_no_evidence_does_not_raise_severity() -> None:
    issue = _issue(
        severity=2,
        subtype="PARTIAL_OMISSION",
        source_text="",
        target_text="",
        description="无证据的猜测。",
    )
    assessment = assess_issue_impact(issue)
    assert assessment.calibrated_severity == 2
    assert assessment.impact_dimensions["information_loss"]["level"] == "NONE"


def test_substring_historical_terms_do_not_create_false_flags() -> None:
    awareness = _issue(
        severity=2,
        subtype="PARTIAL_OMISSION",
        source_text="Mike’s self-awareness",
        target_text="迈克的事",
        description="关键限定被泛化。",
    )
    assessment = assess_issue_impact(awareness)
    assert "HISTORICALLY_SALIENT_CONTENT_LOSS" not in assessment.risk_flags

    warrens = _issue(
        severity=2,
        subtype="PARTIAL_OMISSION",
        source_text="ministers from warrens other than Luna City",
        target_text="来自月球的部长",
        description="地点限定缺失。",
    )
    assessment = assess_issue_impact(warrens)
    assert "HISTORICALLY_SALIENT_CONTENT_LOSS" not in assessment.risk_flags


def test_impact_summary_counts_flags_and_critical_issues() -> None:
    payload = [
        {
            "severity": 4,
            "model_severity": 3,
            "calibrated_severity": 4,
            "risk_flags": ["ACTOR_OMISSION", "POLITICALLY_SALIENT_CONTENT_LOSS"],
            "impact_dimensions": {
                "information_loss": {"level": "HIGH", "evidence": ["x"]}
            },
        },
        {
            "severity": 2,
            "model_severity": 2,
            "calibrated_severity": 2,
            "risk_flags": [],
            "impact_dimensions": {
                "information_loss": {"level": "LOW", "evidence": ["y"]}
            },
        },
    ]
    summary = summarize_impacts(payload)
    assert summary["critical_issues"] == 1
    assert summary["calibrated_up_count"] == 1
    assert summary["risk_flag_counts"]["ACTOR_OMISSION"] == 1


def test_reasoning_usage_is_separated_from_visible_output() -> None:
    usage = ProviderUsage.from_openai_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 200,
            "total_tokens": 300,
            "completion_tokens_details": {"reasoning_tokens": 150},
            "prompt_tokens_details": {"cached_tokens": 20},
        }
    )
    assert usage.output_tokens == 200
    assert usage.reasoning_tokens == 150
    assert usage.cached_tokens == 20
    assert usage.reasoning_usage_available is True
    assert usage.cached_usage_available is True
    unknown = ProviderUsage.from_openai_usage(
        {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
    )
    assert unknown.reasoning_tokens is None
    assert unknown.reasoning_usage_available is False


def test_stream_reasoning_only_truncation_is_classified() -> None:
    import httpx
    from translation_audit.providers.models import ModelConfig, ProviderConfig
    from translation_audit.providers.openai_compatible import OpenAICompatibleProvider

    sse = (
        'data: {"id":"x","model":"m","choices":[],"usage":'
        '{"prompt_tokens":10,"completion_tokens":16384,"total_tokens":16394,'
        '"completion_tokens_details":{"reasoning_tokens":16384}}}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=sse, headers={"content-type": "text/event-stream"}
        )

    config = ProviderConfig(
        provider_id="PRV_TEST",
        name="test",
        base_url="http://test.local/v1",
        model="deepseek-test",
        model_config_data=ModelConfig(max_output_tokens=16384),
    )
    provider = OpenAICompatibleProvider(
        config, "key", transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(ProviderOutputTruncatedError) as caught:
            provider.stream_chat(
                [{"role": "user", "content": "audit"}],
                response_format="json",
            )
        details = caught.value.details
        assert details["truncation_cause"] == "REASONING_ONLY_OUTPUT_LIMIT"
        assert details["finish_reason"] == "length"
        assert details["raw_usage"]["completion_tokens_details"]["reasoning_tokens"] == 16384
        assert details["content_length"] == 0
    finally:
        provider.close()


def test_validate_truncated_keeps_complete_issue_and_marks_partial(tmp_path: Path) -> None:
    from tests.stage11_helpers import make_env, valid_response

    env = make_env(tmp_path)
    try:
        builder = TaskBuilder(env.config, env.projects, env.alignment)
        built = builder.build(
            env.project_id,
            "CH001",
            "RUN_VALID",
            prompt_id="translation_audit.chapter_audit",
            prompt_version="1.2.0",
            max_task_tokens=10_000,
        )
        task = built["tasks"][0]
        full = valid_response(env.source_paragraphs[1], env.target_paragraphs[1])
        truncated = full.rstrip()
        assert truncated.endswith("}")
        truncated = truncated[:-1] + ', {"issue_id": "ISS_BROKEN"'
        validator = ResponseValidator(AppConfig.load())
        result = validator.validate_truncated(truncated, task)
        assert result.valid is True
        assert result.partial is True
        assert len(result.issues) == 1
        assert any(
            warning.get("code") == "OUTPUT_TRUNCATED_COMPLETE_OBJECTS"
            for warning in result.warnings
        )
        assert result.issues[0]["issue_id"] == "ISS_TASK_CH001_TEST_0001"
    finally:
        env.close()


class _RecoveryProvider:
    streaming_supported = False

    def __init__(self) -> None:
        self.calls = 0

    def chat(self, messages, *, response_format=None):
        from translation_audit.providers.models import ProviderUsage
        from translation_audit.providers.openai_compatible import ProviderResult

        self.calls += 1
        if self.calls == 1:
            return ProviderResult(
                content='{"issues": [',
                model="fake-model",
                usage=ProviderUsage(
                    input_tokens=100,
                    output_tokens=50,
                    total_tokens=150,
                    reasoning_tokens=40,
                    reasoning_usage_available=True,
                    usage_available=True,
                ),
                raw_response={"fake": True},
                latency_ms=1.0,
                finish_reason="length",
                truncated=True,
            )
        return ProviderResult(
            content=json.dumps(
                {
                    "issues": [],
                    "chapter_summary": {
                        "overall_assessment": "本窗口未发现可确认问题。",
                        "notes": [],
                    },
                    "notes": [],
                },
                ensure_ascii=False,
            ),
            model="fake-model",
            usage=ProviderUsage(
                input_tokens=50,
                output_tokens=20,
                total_tokens=70,
                reasoning_tokens=10,
                reasoning_usage_available=True,
                usage_available=True,
            ),
            raw_response={"fake": True},
            latency_ms=1.0,
        )

    def test_connection(self):
        from translation_audit.providers.models import ProviderTestResult

        return ProviderTestResult(ok=True, message="fake", model="fake-model")

    def close(self) -> None:
        pass


def test_execute_run_splits_truncated_window_and_runs_children(tmp_path: Path) -> None:
    from tests.stage11_helpers import make_env
    from translation_audit.audit.response_validator import ResponseValidator
    from translation_audit.audit.worker import LocalWorker
    from translation_audit.providers.models import ProviderCreateConfig, ProviderTestResult
    from translation_audit.providers.registry import ProviderRegistry
    from translation_audit.providers.credentials import MemoryCredentialStore
    from translation_audit.providers.service import ProviderService
    from translation_audit.config import AppConfig

    env = make_env(tmp_path)
    fake = _RecoveryProvider()
    registry = ProviderRegistry()
    registry.register("OPENAI_COMPATIBLE", lambda config, api_key: fake)
    registry.register("OPENAI_CHAT", lambda config, api_key: fake)
    providers = ProviderService(
        env.projects.app_db,
        env.config.data_dir,
        credentials=MemoryCredentialStore(),
        registry=registry,
    )
    providers.create(
        ProviderCreateConfig(
            name="Fake Provider",
            base_url="http://fake.invalid/v1",
            model="fake-model",
            api_key="sk-test-secret",
            max_output_tokens=16384,
        )
    )
    provider = providers.list()[0]
    runs = RunService(
        env.config,
        env.projects,
        providers,
        PromptRegistry(),
        env.alignment,
        ResponseValidator(AppConfig.load()),
        app_config=AppConfig.load(),
    )
    worker = LocalWorker(runs)
    runs.attach_worker(worker)
    worker.start()
    try:
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        runs.start(env.project_id, run["run_id"])
        deadline = time.time() + 15
        while time.time() < deadline:
            current = runs.get_run(env.project_id, run["run_id"])
            if current["status"] in {"FAILED", "COMPLETED", "COMPLETED_WITH_ERRORS"}:
                break
            time.sleep(0.02)
        final = runs.get_run(env.project_id, run["run_id"])
        assert final["status"] == "COMPLETED"
        tasks = runs.list_tasks(env.project_id, run["run_id"])
        assert len(tasks) == 3
        assert final["task_count"] == 2
        assert final["invalidated_tasks"] == 1
        parent = next(task for task in tasks if task["task_id"].endswith("W001"))
        children = [
            task
            for task in tasks
            if task["task_id"].startswith(parent["task_id"] + "_R1_")
        ]
        assert parent["status"] == TaskStatus.INVALIDATED.value
        assert len(children) == 2
        assert all(child["status"] == TaskStatus.SUCCEEDED.value for child in children)
        assert all(child["parent_task_id"] == parent["task_id"] for child in children)
        assert parent["request"]["recovery"]["state"] == "RECOVERED"
        assert final["manifest"]["recovery"]["child_task_count"] == 2
        assert final["manifest"]["final_task_counts"]["invalidated"] == 1
        assert all(
            attempt.get("retry_decision") == "SPLIT_FOR_RECOVERY"
            and attempt.get("output_truncated") is True
            for attempt in parent["request"]["attempts"][:1]
        )
    finally:
        worker.stop()
        env.close()


