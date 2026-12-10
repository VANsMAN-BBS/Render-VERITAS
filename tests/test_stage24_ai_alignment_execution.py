"""Stage 24: AI alignment execution, streaming, concurrency and recovery."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_stage13_rule_alignment import build_project  # noqa: E402

from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.prompts.registry import PromptRegistry  # noqa: E402
from translation_audit.providers.errors import ProviderOutputTruncatedError  # noqa: E402
from translation_audit.providers.models import ProviderUsage  # noqa: E402
from translation_audit.services.ai_alignment_service import (  # noqa: E402
    AiAlignmentService,
    TASK_INTERRUPTED,
    TASK_NEEDS_REPLAN,
)
from translation_audit.services.rule_alignment_service import RuleAlignmentService  # noqa: E402


class ProviderServiceStub:
    def __init__(self, provider) -> None:
        self.provider = provider
        self.record = {
            "provider_id": "PRV_fake",
            "name": "Fake",
            "model": "fake-model",
        }

    def get(self, provider_id: str):
        return self.record

    def build_provider(self, provider_id: str):
        return self.provider


class ResultProvider:
    streaming_supported = False

    def __init__(
        self,
        responses: list[str] | None = None,
        *,
        truncate_first: bool = False,
        result_truncated: bool = False,
    ) -> None:
        self.responses = list(responses or [])
        self.truncate_first = truncate_first
        self.result_truncated = result_truncated
        self.calls = 0
        self.thread_count = 0
        self.max_thread_count = 0
        self._lock = threading.Lock()
        self.closed = False

    def _begin(self) -> None:
        with self._lock:
            self.calls += 1
            self.thread_count += 1
            self.max_thread_count = max(self.max_thread_count, self.thread_count)

    def _end(self) -> None:
        with self._lock:
            self.thread_count -= 1

    def _result(self, content: str):
        usage = ProviderUsage(
            input_tokens=10,
            output_tokens=5,
            total_tokens=15,
            usage_available=True,
        )
        return SimpleNamespace(
            content=content,
            model="fake-model",
            usage=usage,
            raw_response={
                "choices": [
                    {
                        "message": {"content": content},
                        "finish_reason": "length" if self.result_truncated else "stop",
                    }
                ],
                "usage": usage.model_dump(),
            },
            latency_ms=4.0,
            finish_reason="length" if self.result_truncated else "stop",
            reasoning_content="",
            truncated=self.result_truncated,
        )

    def chat(self, messages, *, response_format=None):
        self._begin()
        try:
            if self.truncate_first and self.calls == 1:
                raise ProviderOutputTruncatedError(
                    "synthetic truncation",
                    details={"finish_reason": "length", "usage": {"output_tokens": 16384, "reasoning_tokens": 16384}},
                )
            index = min(self.calls - 1, len(self.responses) - 1) if self.responses else 0
            content = self.responses[index] if self.responses else json.dumps(
                {"relations": [], "unresolved": []}
            )
            time.sleep(0.02)
            return self._result(content)
        finally:
            self._end()

    def close(self) -> None:
        self.closed = True


class StreamingProvider(ResultProvider):
    streaming_supported = True

    def stream_chat(self, messages, *, response_format=None, on_delta=None):
        self._begin()
        try:
            content = (
                self.responses[min(self.calls - 1, len(self.responses) - 1)]
                if self.responses
                else json.dumps({"relations": [], "unresolved": []})
            )
            if on_delta is not None and content:
                midpoint = max(1, len(content) // 2)
                on_delta(content[:midpoint])
                time.sleep(0.03)
                on_delta(content[midpoint:])
            time.sleep(0.08)
            return self._result(content)
        finally:
            self._end()


def _setup(tmp_path: Path, provider=None):
    runtime, projects, extraction, project_id = build_project(tmp_path)
    rule = RuleAlignmentService(runtime, projects, extraction, AppConfig.load())
    rule.run(project_id)
    service = AiAlignmentService(
        runtime,
        projects,
        extraction,
        ProviderServiceStub(provider or ResultProvider()),
        PromptRegistry(),
        AppConfig.load(),
    )
    return runtime, projects, extraction, project_id, service


def _wait(service, project_id, targets, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = service.status(project_id)
        if status["status"] in targets:
            return status
        time.sleep(0.05)
    raise AssertionError(f"timeout waiting for {targets}: {service.status(project_id)}")


def _wait_task(service, project_id, task_id, targets, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = service._load_task(project_id, task_id)
        if task["status"] in targets:
            return task
        time.sleep(0.05)
    raise AssertionError(
        f"timeout waiting for task {task_id} {targets}: {service._load_task(project_id, task_id)}"
    )


def _valid_for_task(service, project_id, task_id):
    task = service._load_task(project_id, task_id)
    relations = []
    unresolved = []
    for group in task["input"]["candidate_groups"]:
        if group["source_paragraph_ids"] and group["target_paragraph_ids"]:
            relations.append(
                {
                    "alignment_id": group["alignment_id"],
                    "source_paragraph_ids": group["source_paragraph_ids"],
                    "target_paragraph_ids": group["target_paragraph_ids"],
                    "status": "HIGH",
                    "confidence": 0.9,
                    "rationale": "synthetic",
                }
            )
        else:
            unresolved.append(
                {
                    "alignment_id": group["alignment_id"],
                    "reason": "one side only",
                }
            )
    return json.dumps(
        {"relations": relations, "unresolved": unresolved, "notes": []},
        ensure_ascii=False,
    )


def test_plan_uses_small_batches_and_isolates_complex_groups(tmp_path: Path) -> None:
    _, _, _, project_id, service = _setup(tmp_path)
    try:
        plan = service.plan(
            project_id, "PRV_fake", confidence_threshold=0.99, groups_per_window=2
        )
        assert plan["planner"]["engine"] == "STRUCTURAL_GROUPS_V2"
        assert plan["task_count"] >= 2
        sizes = [task["candidate_group_count"] for task in plan["tasks"]]
        assert max(sizes) <= 2
        assert plan["snapshot"] is not None
    finally:
        service.stop()


def test_streaming_preview_is_persisted_and_visible(tmp_path: Path) -> None:
    provider = StreamingProvider()
    _, _, _, project_id, service = _setup(tmp_path, provider)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
        service.run(project_id, "PRV_fake", task_ids=[plan["tasks"][0]["task_id"]], concurrency=1)
        task = _wait_task(
            service,
            project_id,
            plan["tasks"][0]["task_id"],
            {"SUCCEEDED", "PARTIALLY_COMPLETED"},
        )
        assert task["status"] in {"SUCCEEDED", "PARTIALLY_COMPLETED"}
        preview = Path(task["preview_path"])
        assert preview.is_file()
        payload = json.loads(preview.read_text(encoding="utf-8"))
        assert payload["streaming"] is True
        assert payload["content"]
        assert payload["complete"] is True
        assert payload["first_token_ms"] is not None
        monitor = service.monitor(project_id)
        assert monitor["saved_suggestion_count"] >= 0
        assert monitor["tasks"]
    finally:
        service.stop()


def test_partial_suggestions_are_persisted_when_one_group_is_rejected(
    tmp_path: Path,
) -> None:
    # The first planned task must contain two groups for this test.
    _, _, _, project_id, service = _setup(tmp_path, ResultProvider())
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
        task_row = next(task for task in plan["tasks"] if task["candidate_group_count"] >= 2)
        task = service._load_task(project_id, task_row["task_id"])
        groups = task["input"]["candidate_groups"]
        valid_group = groups[0]
        invalid_group = groups[1]
        payload = {
            "relations": [
                {
                    "alignment_id": valid_group["alignment_id"],
                    "source_paragraph_ids": valid_group["source_paragraph_ids"],
                    "target_paragraph_ids": valid_group["target_paragraph_ids"],
                    "status": "HIGH",
                    "confidence": 0.9,
                    "rationale": "valid",
                },
                {
                    "alignment_id": invalid_group["alignment_id"],
                    "source_paragraph_ids": ["S_CH999_P9999"],
                    "target_paragraph_ids": invalid_group["target_paragraph_ids"],
                    "status": "HIGH",
                    "confidence": 0.9,
                    "rationale": "invalid evidence",
                },
            ],
            "unresolved": [],
            "notes": [],
        }
        provider = service.providers.provider
        provider.responses = [json.dumps(payload, ensure_ascii=False)]
        service.run(
            project_id,
            "PRV_fake",
            task_ids=[task["task_id"]],
            concurrency=1,
            max_attempts=1,
        )
        fresh = _wait_task(
            service,
            project_id,
            task["task_id"],
            {"PARTIALLY_COMPLETED", "SUCCEEDED", "FAILED"},
        )
        assert fresh["status"] == "PARTIALLY_COMPLETED"
        validated = json.loads(
            Path(fresh["result_path"]).read_text(encoding="utf-8")
        )
        assert len(validated["relations"]) == 1
        assert validated["rejected_suggestions"]
    finally:
        service.stop()


def test_truncated_response_with_complete_json_is_salvaged(tmp_path: Path) -> None:
    provider = ResultProvider(result_truncated=True)
    _, _, _, project_id, service = _setup(tmp_path, provider)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99, groups_per_window=1)
        task_id = plan["tasks"][0]["task_id"]
        provider.responses = [_valid_for_task(service, project_id, task_id)]
        service.run(project_id, "PRV_fake", task_ids=[task_id], concurrency=1, max_attempts=1)
        task = _wait_task(
            service,
            project_id,
            task_id,
            {"PARTIALLY_COMPLETED", "SUCCEEDED", "FAILED"},
        )
        assert task["status"] == "PARTIALLY_COMPLETED"
        validated = json.loads(Path(task["result_path"]).read_text(encoding="utf-8"))
        assert validated["truncated"] is True
        assert any(
            warning.get("code") == "OUTPUT_TRUNCATED_SALVAGED"
            for warning in validated["warnings"]
        )
        assert validated["relations"]
    finally:
        service.stop()


def test_truncation_replans_multi_group_task_and_does_not_repeat_children(
    tmp_path: Path,
) -> None:
    provider = ResultProvider(truncate_first=True)
    _, _, _, project_id, service = _setup(tmp_path, provider)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
        multi = next(task for task in plan["tasks"] if task["candidate_group_count"] >= 2)
        service.run(
            project_id,
            "PRV_fake",
            task_ids=[multi["task_id"]],
            concurrency=1,
            max_attempts=1,
        )
        parent = _wait_task(
            service,
            project_id,
            multi["task_id"],
            {TASK_NEEDS_REPLAN, "FAILED"},
        )
        assert parent["status"] in {TASK_NEEDS_REPLAN, "FAILED"}
        replanned_plan = service._load_plan(project_id)
        children = [
            item
            for item in replanned_plan["tasks"]
            if item.get("parent_task_id") == multi["task_id"]
        ]
        assert children
        assert all(item["candidate_group_count"] == 1 for item in children)
        for child in children:
            child_task = _wait_task(
                service,
                project_id,
                child["task_id"],
                {"SUCCEEDED", "PARTIALLY_COMPLETED", "FAILED", "NEEDS_REPLAN"},
            )
            assert child_task["candidate_group_count"] == 1
            assert child_task["replan_depth"] == 1
        assert provider.calls >= 2
    finally:
        service.stop()


def test_concurrency_is_bounded_and_claim_is_atomic(tmp_path: Path) -> None:
    provider = StreamingProvider()
    _, _, _, project_id, service = _setup(tmp_path, provider)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99, groups_per_window=1)
        task_ids = [task["task_id"] for task in plan["tasks"]]
        service.run(
            project_id,
            "PRV_fake",
            task_ids=task_ids,
            concurrency=2,
        )
        _wait(service, project_id, {"SUCCEEDED", "PARTIAL_SUCCESS", "PARTIAL_FAILURE"})
        assert 1 <= provider.max_thread_count <= 2
        assert provider.max_thread_count >= 2
        assert service.status(project_id)["peak_concurrency"] >= 2
        for task_id in task_ids:
            assert service._load_task(project_id, task_id)["attempt"] == 1
    finally:
        service.stop()


def test_stale_snapshot_blocks_execution_without_provider_call(tmp_path: Path) -> None:
    provider = ResultProvider()
    runtime, _, _, project_id, service = _setup(tmp_path, provider)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
        task_id = plan["tasks"][0]["task_id"]
        chapters_path = runtime.project_alignment_dir(project_id) / "chapters.json"
        payload = json.loads(chapters_path.read_text(encoding="utf-8"))
        payload["stale_test_marker"] = True
        chapters_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        service.run(project_id, "PRV_fake", task_ids=[task_id], concurrency=1)
        task = _wait_task(service, project_id, task_id, {TASK_NEEDS_REPLAN, "FAILED"})
        assert task["status"] == TASK_NEEDS_REPLAN
        assert task["error_code"] == "ALIGNMENT_SNAPSHOT_STALE"
        assert provider.calls == 0
    finally:
        service.stop()


def test_restart_recovery_marks_orphaned_running_task_interrupted(
    tmp_path: Path,
) -> None:
    _, _, _, project_id, service = _setup(tmp_path)
    try:
        plan = service.plan(project_id, "PRV_fake", confidence_threshold=0.99)
        task_id = plan["tasks"][0]["task_id"]
        task = service._load_task(project_id, task_id)
        task["status"] = "RUNNING"
        task["process_id"] = 999999
        service._save_task(project_id, task)
        service.recover(project_id)
        recovered = service._load_task(project_id, task_id)
        assert recovered["status"] == TASK_INTERRUPTED
    finally:
        service.stop()
