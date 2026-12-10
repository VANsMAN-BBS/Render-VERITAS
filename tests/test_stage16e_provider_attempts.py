"""Stage 16E provider-attempt archival regression tests (fake provider only)."""

from __future__ import annotations

import json
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_stage13_ai_alignment import _valid_response  # noqa: E402
from test_stage13_rule_alignment import build_project  # noqa: E402

from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.prompts.registry import PromptRegistry  # noqa: E402
from translation_audit.providers.errors import ProviderTimeoutError  # noqa: E402
from translation_audit.providers.models import ProviderUsage  # noqa: E402
from translation_audit.services.ai_alignment_service import AiAlignmentService  # noqa: E402
from translation_audit.services.alignment_editor_service import AlignmentEditorService  # noqa: E402
from translation_audit.services.rule_alignment_service import RuleAlignmentService  # noqa: E402


class AttemptProvider:
    def __init__(self, behaviors: list[str], responses: list[str]) -> None:
        self.behaviors = list(behaviors)
        self.responses = list(responses)
        self.calls = 0

    def chat(self, messages, *, response_format=None):
        index = min(self.calls, len(self.behaviors) - 1)
        behavior = self.behaviors[index]
        content = self.responses[min(index, len(self.responses) - 1)]
        self.calls += 1
        if behavior == "timeout":
            raise ProviderTimeoutError("provider request timed out")
        if behavior == "empty":
            content = ""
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
            latency_ms=1.0,
            raw_response={
                "id": f"fake-{self.calls}",
                "model": "fake-model",
                "choices": [
                    {
                        "finish_reason": "length" if behavior == "empty" else "stop",
                        "message": {"role": "assistant", "content": content},
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    def close(self) -> None:
        return None


class AttemptProviderService:
    def __init__(self, provider: AttemptProvider, api_key: str = "sk-stage16e-secret") -> None:
        self.provider = provider
        self.record = {
            "provider_id": "PRV_fake",
            "name": "Fake",
            "model": "fake-model",
            "api_key": api_key,
        }

    def get(self, provider_id: str):
        if provider_id != "PRV_fake":
            raise KeyError(provider_id)
        return self.record

    def build_provider(self, provider_id: str):
        if provider_id != "PRV_fake":
            raise KeyError(provider_id)
        return self.provider


def _env(tmp_path: Path, behaviors: list[str], responses: list[str]):
    runtime, projects, extraction, project_id = build_project(tmp_path)
    RuleAlignmentService(runtime, projects, extraction, AppConfig.load()).run(project_id)
    editor = AlignmentEditorService(runtime, projects, extraction, AppConfig.load())
    provider = AttemptProvider(behaviors, responses)
    service = AiAlignmentService(
        runtime,
        projects,
        extraction,
        AttemptProviderService(provider),
        PromptRegistry(),
        AppConfig.load(),
        alignment_editor=editor,
    )
    return runtime, projects, extraction, project_id, editor, service, provider


def _prepare(tmp_path: Path, behaviors: list[str]):
    valid_placeholder = '{"relations": [], "unresolved": []}'
    runtime, projects, extraction, project_id, editor, service, provider = _env(
        tmp_path, behaviors, [valid_placeholder] * len(behaviors)
    )
    plan = service.plan_scope(
        project_id, "PRV_fake", chapter_ids=["CH001"], max_candidates_per_task=1
    )
    task = plan["tasks"][0]
    valid = _valid_response(service, project_id, task["task_id"])
    responses = []
    for behavior in behaviors:
        if behavior == "invalid_json":
            responses.append('{"relations": [}')
        elif behavior == "invalid":
            responses.append('{"relations": "bad"}')
        elif behavior == "empty":
            responses.append("")
        else:
            responses.append(valid)
    provider.responses = responses
    return runtime, projects, extraction, project_id, editor, service, provider, plan


def _wait(
    service: AiAlignmentService,
    project_id: str,
    task_id: str,
    timeout: float = 30.0,
) -> dict:
    """Wait on one task; the scope may contain other unexecuted tasks."""

    deadline = time.time() + timeout
    while time.time() < deadline:
        task = service._load_task(project_id, task_id)
        if task["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return task
        time.sleep(0.1)
    raise AssertionError("timeout waiting for AI alignment task")


def _attempt_dir(project_id: str, runtime, task_id: str, attempt: int) -> Path:
    return runtime.project_alignment_dir(project_id) / "ai" / "attempts" / task_id / f"attempt{attempt:03d}"


def test_invalid_then_valid_preserves_both_attempts(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider, plan = _prepare(
        tmp_path, ["invalid", "valid"]
    )
    task_id = plan["tasks"][0]["task_id"]
    service.run_scope(
        project_id,
        "PRV_fake",
        task_ids=[task_id],
        max_attempts=2,
    )
    status = _wait(service, project_id, task_id)
    assert status["status"] == "SUCCEEDED"
    first = _attempt_dir(project_id, runtime, task_id, 1)
    second = _attempt_dir(project_id, runtime, task_id, 2)
    assert (first / "response.json").is_file()
    assert (first / "meta.json").is_file()
    assert (second / "response.json").is_file()
    first_meta = json.loads((first / "meta.json").read_text(encoding="utf-8"))
    second_meta = json.loads((second / "meta.json").read_text(encoding="utf-8"))
    assert first_meta["status"] == "INVALID"
    assert second_meta["status"] == "VALIDATED"
    assert first_meta["validation_errors"]
    for meta in (first_meta, second_meta):
        assert meta["request_started_at"]
        assert meta["response_saved_at"]
        assert meta["attempt_id"].endswith(f"attempt{meta['attempt']:03d}")
    task = service._load_task(project_id, task_id)
    assert [item["attempt"] for item in task["attempts"]] == [1, 2]
    service.stop()


def test_malformed_json_then_valid_preserves_both_attempts(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider, plan = _prepare(
        tmp_path, ["invalid_json", "valid"]
    )
    task_id = plan["tasks"][0]["task_id"]
    service.run_scope(
        project_id,
        "PRV_fake",
        task_ids=[task_id],
        max_attempts=2,
    )
    status = _wait(service, project_id, task_id)
    assert status["status"] == "SUCCEEDED"
    first = _attempt_dir(project_id, runtime, task_id, 1)
    meta = json.loads((first / "meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "INVALID"
    response = json.loads((first / "response.json").read_text(encoding="utf-8"))
    assert response["content"] == '{"relations": [}'
    assert (_attempt_dir(project_id, runtime, task_id, 2) / "response.json").is_file()
    service.stop()


def test_empty_then_valid_preserves_empty_content(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider, plan = _prepare(
        tmp_path, ["empty", "valid"]
    )
    task_id = plan["tasks"][0]["task_id"]
    service.run_scope(
        project_id,
        "PRV_fake",
        task_ids=[task_id],
        max_attempts=2,
    )
    status = _wait(service, project_id, task_id)
    assert status["status"] == "SUCCEEDED"
    first = _attempt_dir(project_id, runtime, task_id, 1)
    meta = json.loads((first / "meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "INVALID"
    assert meta["content_length"] == 0
    response = json.loads((first / "response.json").read_text(encoding="utf-8"))
    assert response["content"] == ""
    service.stop()


def test_timeout_then_valid_preserves_error_attempt(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider, plan = _prepare(
        tmp_path, ["timeout", "valid"]
    )
    task_id = plan["tasks"][0]["task_id"]
    service.run_scope(
        project_id,
        "PRV_fake",
        task_ids=[task_id],
        max_attempts=2,
    )
    status = _wait(service, project_id, task_id)
    assert status["status"] == "SUCCEEDED"
    first = _attempt_dir(project_id, runtime, task_id, 1)
    meta = json.loads((first / "meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "FAILED"
    assert "PROVIDER_TIMEOUT" in (meta["error_summary"] or "")
    service.stop()


def test_two_failures_preserve_both_attempts(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider, plan = _prepare(
        tmp_path, ["invalid", "invalid"]
    )
    task_id = plan["tasks"][0]["task_id"]
    service.run_scope(
        project_id,
        "PRV_fake",
        task_ids=[task_id],
        max_attempts=2,
    )
    status = _wait(service, project_id, task_id)
    assert status["status"] == "FAILED"
    for attempt in (1, 2):
        meta = json.loads(
            (_attempt_dir(project_id, runtime, task_id, attempt) / "meta.json").read_text(
                encoding="utf-8"
            )
        )
        assert meta["status"] == "INVALID"
    service.stop()


def test_attempt_archive_has_no_api_key(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider, plan = _prepare(
        tmp_path, ["invalid", "valid"]
    )
    task_id = plan["tasks"][0]["task_id"]
    service.run_scope(
        project_id,
        "PRV_fake",
        task_ids=[task_id],
        max_attempts=2,
    )
    _wait(service, project_id, task_id)
    attempt_root = runtime.project_alignment_dir(project_id) / "ai" / "attempts" / task_id
    for path in attempt_root.rglob("*.json"):
        assert "sk-stage16e-secret" not in path.read_text(encoding="utf-8")
    service.stop()


def test_restart_keeps_attempt_archive(tmp_path: Path) -> None:
    runtime, projects, extraction, project_id, editor, service, provider, plan = _prepare(
        tmp_path, ["invalid", "valid"]
    )
    task_id = plan["tasks"][0]["task_id"]
    service.run_scope(
        project_id,
        "PRV_fake",
        task_ids=[task_id],
        max_attempts=2,
    )
    _wait(service, project_id, task_id)
    service.stop()
    reopened = AiAlignmentService(
        runtime,
        projects,
        extraction,
        AttemptProviderService(provider),
        PromptRegistry(),
        AppConfig.load(),
        alignment_editor=editor,
    )
    status = reopened.scope_status(project_id)
    assert status["tasks"][0]["status"] == "SUCCEEDED"
    assert (_attempt_dir(project_id, runtime, task_id, 1) / "meta.json").is_file()
    assert (_attempt_dir(project_id, runtime, task_id, 2) / "meta.json").is_file()
    reopened.stop()


def test_audit_worker_attempt_files_and_diagnostic_zip(tmp_path: Path) -> None:
    from tests.stage11_helpers import FakeProvider, make_env, valid_response
    from test_stage11_worker import _wait as wait_run, make_run_service

    env = make_env(tmp_path)
    fake = FakeProvider(
        valid_response(env.source_paragraphs[1], env.target_paragraphs[1]),
        failures=1,
    )
    providers, runs, worker, provider = make_run_service(env, fake)
    worker.start()
    try:
        run = runs.create_run(env.project_id, "CH001", provider["provider_id"])
        runs.start(env.project_id, run["run_id"])
        final = wait_run(runs, env.project_id, run["run_id"])
        assert final["status"] == "COMPLETED"
        run_dir = env.config.project_runs_dir(env.project_id) / run["run_id"]
        responses = run_dir / "responses"
        assert list(responses.glob("*.attempt*.error.json"))
        assert list(responses.glob("*.attempt*.raw.json"))
        archive = tmp_path / "run-diagnostic.zip"
        from translation_audit.services.event_log import write_diagnostic_package

        write_diagnostic_package(
            archive,
            project_id=env.project_id,
            run_id=run["run_id"],
            app_version="test",
            run_dir=run_dir,
        )
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            contents = {
                name: zf.read(name).decode("utf-8", "replace")
                for name in names
                if name.endswith(".json")
            }
        assert any(
            "provider_responses/" in name and "attempt1" in name and "error" in name
            for name in names
        )
        assert any(
            "provider_responses/" in name and "attempt2" in name and "raw" in name
            for name in names
        )
        for name, text in contents.items():
            assert "sk-test-secret" not in text, name
    finally:
        worker.stop()
        env.close()
