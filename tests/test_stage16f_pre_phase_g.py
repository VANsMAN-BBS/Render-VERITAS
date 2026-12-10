"""Stage 16F-pre Phase G live test project and real recovery tests."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_stage16f_pre_anomaly_windows import (  # noqa: E402
    _service as build_phase_c_service,
)
from test_stage16f_pre_recovery_changesets import _prepare as prepare_aligned_project  # noqa: E402

from translation_audit.config import AppConfig  # noqa: E402
from translation_audit.prompts.registry import PromptRegistry  # noqa: E402
from translation_audit.services.alignment_editor_service import (  # noqa: E402
    AlignmentEditorService,
)
from translation_audit.services.extraction_service import ExtractionService  # noqa: E402
from translation_audit.services.local_recovery_service import (  # noqa: E402
    LocalRecoveryService,
    ProviderNotAuthorizedError,
)
from translation_audit.services.recovery_changeset_service import (  # noqa: E402
    ProtectedProjectError,
    RecoveryChangesetService,
)
from translation_audit.services.recovery_test_service import (  # noqa: E402
    RecoveryTestEnvironmentService,
)


class FakeUsage:
    def __init__(self, *, available: bool = True, input_tokens: int = 120, output_tokens: int = 40):
        self.available = available
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens

    def model_dump(self) -> dict:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
            "usage_available": self.available,
            "cost_estimate": None,
            "cost_basis": "UNKNOWN",
        }


class FakeProvider:
    def __init__(self, content: str | None = None, error: Exception | None = None, finish_reason: str = "stop"):
        self.content = content or ""
        self.error = error
        self.finish_reason = finish_reason
        self.calls = 0
        self.usage = FakeUsage()

    def chat(self, messages, *, response_format=None):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(
            content=self.content,
            model="real-model",
            usage=self.usage,
            raw_response={
                "choices": [{"finish_reason": self.finish_reason, "message": {"content": self.content}}],
                "usage": self.usage.model_dump(),
            },
            latency_ms=12.5,
        )


class FakeProviders:
    def __init__(self, provider: FakeProvider):
        self.provider = provider

    def get(self, provider_id: str) -> dict:
        return {
            "provider_id": provider_id,
            "name": "Real Provider",
            "model": "real-model",
            "protocol": "OPENAI_CHAT",
            "enabled": True,
            "has_api_key": True,
        }

    def build_provider(self, provider_id: str):
        return self.provider


def _workspace(tmp_path: Path, monkeypatch, provider: FakeProvider) -> dict:
    runtime, projects, project_id, windows, directory, result, snapshot = build_phase_c_service(tmp_path)
    imported = windows.import_scan(project_id, verify_input=False)
    windows_list = windows.list_windows(project_id, limit=500, check_validity=False)["windows"]
    window = next(item for item in windows_list if item["classification"] == "STRUCTURAL_SUSPICION")
    providers = FakeProviders(provider)
    service = LocalRecoveryService(
        runtime,
        projects,
        windows,
        allowed_project_ids={project_id},
        prompt_registry=PromptRegistry(),
        providers=providers,
        live_project_ids={project_id},
    )
    monkeypatch.setattr(service, "_current_snapshot", lambda pid: snapshot)
    original_get = windows.get_window

    def get_window(pid: str, window_id: str, *, check_validity: bool = True) -> dict:
        payload = original_get(pid, window_id, check_validity=False)
        payload["validity"] = {"valid": True, "differences": []}
        return payload

    monkeypatch.setattr(windows, "get_window", get_window)
    return {
        "runtime": runtime,
        "projects": projects,
        "project_id": project_id,
        "windows": windows,
        "windows_list": windows_list,
        "window": window,
        "snapshot": snapshot,
        "service": service,
        "provider": provider,
        "imported": imported,
    }


def _response_payload(service: LocalRecoveryService, project_id: str, task_id: str) -> dict:
    task = service.get_task(project_id, task_id, include_context=True)
    context = task["input_context"]
    return {
        "window_id": task["window_id"],
        "search_task_id": task["task_id"],
        "search_level": task["search_level"],
        "base_snapshot_id": task["snapshot_id"],
        "base_overlay_version": task["overlay_version"],
        "suggestions": [
            {
                "suggestion_id": "SUG_REAL",
                "hypothesis_type": "INSUFFICIENT_EVIDENCE",
                "current_relations": [],
                "proposed_relations": [],
                "affected_source_paragraph_ids": [],
                "affected_target_paragraph_ids": [],
                "preserved_relations": [],
                "unresolved_relations": [],
                "evidence": [{"observation": "real model returned insufficient evidence", "paragraph_ids": [], "alignment_ids": []}],
                "reasoning": "No safe structural change is proposed.",
                "confidence": 0.1,
                "alternative_explanations": [],
                "limitations": ["test fixture content for automated provider integration"],
            }
        ],
    }


def test_real_recovery_success_archives_usage_and_suggestion(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    state = _workspace(tmp_path, monkeypatch, provider)
    task = state["service"].create_task(
        state["project_id"],
        state["window"]["window_id"],
        "L1",
        provider_id="PRV_REAL",
        model_id="real-model",
        is_test_fixture=False,
        max_attempts=1,
    )
    provider.content = json.dumps(_response_payload(state["service"], state["project_id"], task["task_id"]))
    result = state["service"].run_real_task(
        state["project_id"], task["task_id"], authorized=True, reason="explicit real test"
    )
    assert result["task_status"] == "COMPLETED"
    assert result["validation_status"] == "VALID"
    assert result["finish_reason"] == "stop"
    assert result["usage"]["usage_available"] is True
    attempts = state["service"].list_attempts(state["project_id"], task["task_id"])
    assert attempts["count"] == 1
    attempt = attempts["attempts"][0]
    assert attempt["is_test_fixture"] is False
    assert attempt["usage_available"] is True
    assert attempt["raw_response"]["choices"][0]["finish_reason"] == "stop"
    suggestions = state["service"].list_suggestions(state["project_id"], task["task_id"])
    assert suggestions["count"] == 1
    assert suggestions["suggestions"][0]["is_test_fixture"] is False


def test_real_recovery_requires_explicit_authorization(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    state = _workspace(tmp_path, monkeypatch, provider)
    task = state["service"].create_task(
        state["project_id"], state["window"]["window_id"], "L1",
        provider_id="PRV_REAL", model_id="real-model", is_test_fixture=False,
    )
    with pytest.raises(ProviderNotAuthorizedError):
        state["service"].run_real_task(
            state["project_id"], task["task_id"], authorized=False, reason="no"
        )
    assert provider.calls == 0


def test_real_recovery_invalid_json_and_empty_response_are_archived(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider(content="not-json")
    state = _workspace(tmp_path, monkeypatch, provider)
    task = state["service"].create_task(
        state["project_id"], state["window"]["window_id"], "L1",
        provider_id="PRV_REAL", model_id="real-model", is_test_fixture=False, max_attempts=2,
    )
    first = state["service"].run_real_task(
        state["project_id"], task["task_id"], authorized=True, reason="invalid json"
    )
    assert first["task_status"] == "INVALID_RESPONSE"
    assert first["validation_status"] == "PARSE_ERROR"
    provider.content = ""
    second = state["service"].run_real_task(
        state["project_id"], task["task_id"], authorized=True, reason="empty response"
    )
    assert second["task_status"] == "INVALID_RESPONSE"
    attempts = state["service"].list_attempts(state["project_id"], task["task_id"])
    assert attempts["count"] == 2
    first_path = Path(attempts["attempts"][0]["response_path"])
    assert first_path.is_file()
    assert json.loads(first_path.read_text(encoding="utf-8"))["content"] == "not-json"


def test_real_recovery_schema_invalid_and_usage_unavailable(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider(content="{}")
    provider.usage = FakeUsage(available=False)
    state = _workspace(tmp_path, monkeypatch, provider)
    task = state["service"].create_task(
        state["project_id"], state["window"]["window_id"], "L1",
        provider_id="PRV_REAL", model_id="real-model", is_test_fixture=False,
    )
    result = state["service"].run_real_task(
        state["project_id"], task["task_id"], authorized=True, reason="schema invalid"
    )
    assert result["task_status"] == "INVALID_RESPONSE"
    assert result["validation_status"] == "SCHEMA_INVALID"
    attempts = state["service"].list_attempts(state["project_id"], task["task_id"])
    assert attempts["attempts"][0]["usage_available"] is False


def test_real_recovery_finish_reason_length_and_timeout(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider(finish_reason="length")
    state = _workspace(tmp_path, monkeypatch, provider)
    task = state["service"].create_task(
        state["project_id"], state["window"]["window_id"], "L1",
        provider_id="PRV_REAL", model_id="real-model", is_test_fixture=False, max_attempts=2,
    )
    provider.content = json.dumps(_response_payload(state["service"], state["project_id"], task["task_id"]))
    result = state["service"].run_real_task(
        state["project_id"], task["task_id"], authorized=True, reason="length test"
    )
    assert result["finish_reason"] == "length"
    provider.error = TimeoutError("provider timed out")
    with pytest.raises(Exception):
        state["service"].run_real_task(
            state["project_id"], task["task_id"], authorized=True, reason="timeout test"
        )
    attempts = state["service"].list_attempts(state["project_id"], task["task_id"])
    assert attempts["count"] == 2
    assert attempts["attempts"][1]["validation_status"] == "ERROR"
    assert attempts["attempts"][0]["validation_status"] == "VALID"


def test_real_attempt_limit_is_enforced(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider(content="not-json")
    state = _workspace(tmp_path, monkeypatch, provider)
    task = state["service"].create_task(
        state["project_id"], state["window"]["window_id"], "L1",
        provider_id="PRV_REAL", model_id="real-model", is_test_fixture=False, max_attempts=1,
    )
    state["service"].run_real_task(
        state["project_id"], task["task_id"], authorized=True, reason="first"
    )
    with pytest.raises(Exception):
        state["service"].run_real_task(
            state["project_id"], task["task_id"], authorized=True, reason="second"
        )
    assert state["service"].list_attempts(state["project_id"], task["task_id"])["count"] == 1


def test_real_suggestion_review_accept_reject_defer(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    state = _workspace(tmp_path, monkeypatch, provider)
    task = state["service"].create_task(
        state["project_id"], state["window"]["window_id"], "L1",
        provider_id="PRV_REAL", model_id="real-model", is_test_fixture=False, max_attempts=3,
    )
    provider.content = json.dumps(_response_payload(state["service"], state["project_id"], task["task_id"]))
    state["service"].run_real_task(
        state["project_id"], task["task_id"], authorized=True, reason="review test"
    )
    suggestion = state["service"].list_suggestions(state["project_id"], task["task_id"])["suggestions"][0]
    accepted = state["service"].review_suggestion(
        state["project_id"], task["task_id"], suggestion["suggestion_id"],
        action="ACCEPT", reason="manual accept",
    )
    assert accepted["status"] == "ACCEPTED"
    deferred = state["service"].review_suggestion(
        state["project_id"], task["task_id"], suggestion["suggestion_id"],
        action="DEFER", reason="need more context",
    )
    assert deferred["status"] == "DEFERRED"
    rejected = state["service"].review_suggestion(
        state["project_id"], task["task_id"], suggestion["suggestion_id"],
        action="REJECT", reason="not applicable",
    )
    assert rejected["status"] == "REJECTED"
    reviews = state["service"].list_suggestion_reviews(state["project_id"], task["task_id"])
    assert reviews["count"] == 3
    assert [item["action"] for item in reviews["reviews"]] == ["ACCEPT", "DEFER", "REJECT"]


def test_live_project_apply_and_undo_capability_are_disabled(tmp_path: Path, monkeypatch) -> None:
    state = _workspace(tmp_path, monkeypatch, FakeProvider())
    extraction = ExtractionService(state["runtime"], state["projects"])
    editor = AlignmentEditorService(
        state["runtime"], state["projects"], extraction, AppConfig.load()
    )
    changesets = RecoveryChangesetService(
        state["runtime"],
        state["projects"],
        extraction,
        editor,
        live_test_project_ids={state["project_id"]},
    )
    result = changesets.capability(state["project_id"])
    assert result["recovery_enabled"] is True
    assert result["changeset_enabled"] is True
    assert result["approval_enabled"] is True
    assert result["apply_enabled"] is False
    assert result["undo_enabled"] is False
    with pytest.raises(ProtectedProjectError):
        changesets.apply_changeset(
            state["project_id"], "CHG_NONE", authorized=True, reason="not allowed"
        )


def test_test_project_isolation_validation(tmp_path: Path) -> None:
    state = prepare_aligned_project(tmp_path)
    runtime = state["runtime"]
    projects = state["projects"]
    project_id = state["project_id"]
    environment = RecoveryTestEnvironmentService(
        runtime, projects, source_project_ids={project_id}
    )
    report = environment.create_from_project(
        project_id, name="Phase G isolated test"
    )
    assert report["verdict"] == "PASS"
    assert report["checks"]["different_project_paths"] is True
    assert report["checks"]["semantic_hash_equal"] is True
    assert report["checks"]["overlay_equal"] is True
    assert report["test_project_id"] != project_id
    before = {
        str(path.relative_to(runtime.project_dir(project_id))).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(runtime.project_dir(project_id).rglob("*"))
        if path.is_file()
    }
    environment.validate_isolation(project_id, report["test_project_id"])
    after = {
        str(path.relative_to(runtime.project_dir(project_id))).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(runtime.project_dir(project_id).rglob("*"))
        if path.is_file()
    }
    assert before == after
