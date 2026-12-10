"""Single-task execution with prompt rendering, provider call and validation."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..prompts.registry import PromptRegistry
from ..providers.errors import (
    ProviderEmptyContentError,
    ProviderError,
    ProviderOutputTruncatedError,
    provider_error_context,
)
from ..providers.models import ProviderUsage
from ..providers.service import ProviderService
from ..services.event_log import log_event
from ..services.runtime import RuntimeConfig
from ..services.storage import utc_now
from ..utils.paths import atomic_write_json, ensure_dir
from .errors import ResponseValidationError, TaskCancelledError
from .response_validator import ResponseValidator


@dataclass
class TaskExecutionResult:
    issues: list[dict[str, Any]]
    validation: dict[str, Any]
    usage: ProviderUsage
    response_path: str
    validated_path: str
    request_path: str
    rendered_prompt_path: str
    rendered_prompt_sha256: str
    model: str | None
    repair_count: int = 0
    notes: list[str] = field(default_factory=list)
    partial: bool = False
    streaming_used: bool = False
    first_token_ms: float | None = None
    preview_path: str | None = None


class _PreviewWriter:
    """Bounded-frequency, atomic preview snapshots for one attempt."""

    def __init__(self, path: Path, *, task_id: str, attempt: int) -> None:
        self.path = path
        self.task_id = task_id
        self.attempt = attempt
        self.created_at = utc_now()
        self.first_token_at: str | None = None
        self._last_write = 0.0
        self._last_length = 0
        self.update("", phase="starting", complete=False, force=True)

    def mark_first_token(self) -> None:
        if self.first_token_at is None:
            self.first_token_at = utc_now()

    def update(
        self,
        content: str,
        *,
        phase: str = "streaming",
        complete: bool = False,
        force: bool = False,
    ) -> None:
        now = time.monotonic()
        if (
            not force
            and now - self._last_write < 0.35
            and len(content) - self._last_length < 1200
        ):
            return
        self._last_write = now
        self._last_length = len(content)
        atomic_write_json(
            self.path,
            {
                "task_id": self.task_id,
                "attempt": self.attempt,
                "phase": phase,
                "content": content,
                "content_length": len(content),
                "complete": complete,
                "first_token_at": self.first_token_at,
                "updated_at": utc_now(),
                "created_at": self.created_at,
            },
        )


def _usage_from_details(details: dict[str, Any] | None) -> ProviderUsage:
    if not isinstance(details, dict):
        return ProviderUsage()
    raw = details.get("raw_response") if isinstance(details.get("raw_response"), dict) else {}
    usage = details.get("usage") or raw.get("usage")
    return ProviderUsage.from_openai_usage(usage if isinstance(usage, dict) else None)


def _failure_stage(exc: Exception) -> str:
    if isinstance(exc, ProviderOutputTruncatedError):
        return "output_truncated"
    if isinstance(exc, ProviderEmptyContentError):
        return "content_empty"
    code = getattr(exc, "code", "")
    mapping = {
        "PROVIDER_TIMEOUT": "provider_timeout",
        "PROVIDER_RATE_LIMITED": "provider_rate_limited",
        "PROVIDER_CONNECTION_FAILED": "provider_connection",
        "PROVIDER_AUTHENTICATION_FAILED": "provider_auth",
        "PROVIDER_RESPONSE_INVALID": "provider_response",
    }
    return mapping.get(code, "provider_error")


def _validation_stage(errors: list[dict[str, Any]]) -> str:
    codes = {str(item.get("code")) for item in errors}
    if "INVALID_JSON" in codes or "RESPONSE_TOO_LARGE" in codes:
        return "json_parse"
    if codes and codes <= {"SCHEMA_ERROR", "MODEL_SHAPE_ERROR"}:
        return "schema_validation"
    if codes:
        return "semantic_validation"
    return "validation"


class TaskExecutor:
    def __init__(
        self,
        config: RuntimeConfig,
        providers: ProviderService,
        prompts: PromptRegistry,
        validator: ResponseValidator,
        *,
        repair_attempts: int = 1,
        max_repair_context_chars: int = 160_000,
    ) -> None:
        self.config = config
        self.providers = providers
        self.prompts = prompts
        self.validator = validator
        self.repair_attempts = max(0, repair_attempts)
        self.max_repair_context_chars = max(2_000, int(max_repair_context_chars))

    def _run_dir(self, project_id: str, run_id: str) -> Path:
        return self.config.project_runs_dir(project_id) / run_id

    @staticmethod
    def _usage_add(total: ProviderUsage, item: ProviderUsage) -> ProviderUsage:
        return ProviderUsage(
            input_tokens=total.input_tokens + item.input_tokens,
            output_tokens=total.output_tokens + item.output_tokens,
            total_tokens=total.total_tokens + item.total_tokens,
            reasoning_tokens=(
                (total.reasoning_tokens or 0) + (item.reasoning_tokens or 0)
                if total.reasoning_usage_available or item.reasoning_usage_available
                else None
            ),
            cached_tokens=(
                (total.cached_tokens or 0) + (item.cached_tokens or 0)
                if total.cached_usage_available or item.cached_usage_available
                else None
            ),
            reasoning_usage_available=(
                total.reasoning_usage_available or item.reasoning_usage_available
            ),
            cached_usage_available=(
                total.cached_usage_available or item.cached_usage_available
            ),
            usage_available=total.usage_available or item.usage_available,
            cost_estimate=(
                (total.cost_estimate or 0.0) + (item.cost_estimate or 0.0)
                if total.cost_estimate is not None or item.cost_estimate is not None
                else None
            ),
            cost_basis=(
                item.cost_basis
                if item.cost_basis != "UNKNOWN"
                else total.cost_basis
            ),
        )

    def _archive_raw_attempt(
        self,
        responses_dir: Path,
        task_id: str,
        attempt: int,
        *,
        content: str | None,
        raw_response: dict[str, Any] | None,
        usage: ProviderUsage,
        finish_reason: str | None,
        http_status: int | None,
        raw_id: str | None,
        error: dict[str, Any] | None = None,
        suffix: str = "raw",
    ) -> str:
        payload = {
            "task_id": task_id,
            "attempt": attempt,
            "content": content,
            "content_length": len(content) if isinstance(content, str) else 0,
            "usage": usage.model_dump(),
            "finish_reason": finish_reason,
            "http_status": http_status,
            "raw_id": raw_id,
            "raw_response": raw_response,
            "saved_at": utc_now(),
        }
        if error:
            payload["error"] = error
        path = responses_dir / f"{task_id}.attempt{attempt}.{suffix}.json"
        atomic_write_json(path, payload)
        return str(path)

    def _repair_context(self, task_input: dict[str, Any]) -> str:
        keys = (
            "task_id",
            "chapter_id",
            "source_chapter_id",
            "target_chapter_id",
            "review_scope",
            "source_paragraphs",
            "target_paragraphs",
            "alignment_groups",
            "chapter_coverage",
        )
        context = {key: task_input.get(key) for key in keys}
        text = json.dumps(context, ensure_ascii=False, indent=2)
        if len(text) > self.max_repair_context_chars:
            text = (
                text[: self.max_repair_context_chars]
                + "\n... [task context truncated for repair; keep evidence quotes within the supplied scope]"
            )
        return text

    def _repair_messages(
        self,
        *,
        task_input: dict[str, Any],
        validation_errors: list[dict[str, Any]],
        original_content: str,
    ) -> list[dict[str, str]]:
        schema_text = json.dumps(self.validator.schema, ensure_ascii=False, indent=2)
        required = self.validator.schema.get("required", [])
        system = (
            "You are repairing an invalid translation-audit JSON response. "
            "Return one JSON object and nothing else. Do not add issues that are "
            "not supported by exact evidence, do not invent paragraph IDs or "
            "quotes, and do not remove required fields.\n"
            "All explanatory fields (description, semantic_difference, "
            "suggested_revision, intent_assessment.rationale, verification, "
            "chapter_summary, notes, absence.rationale) MUST be written in "
            "Simplified Chinese. Do not translate or alter source/target quote "
            "evidence. Proper nouns and technical identifiers may remain as-is.\n"
            f"Required top-level fields: {json.dumps(required, ensure_ascii=False)}\n"
            "Output JSON Schema:\n"
            f"{schema_text}\n"
            "Validation errors:\n"
            f"{json.dumps(validation_errors, ensure_ascii=False)}"
        )
        user = (
            "Task input context:\n"
            + self._repair_context(task_input)
            + "\n\nOriginal response:\n"
            + original_content
            + "\n\nReturn the corrected JSON object only. Include issues, "
            "chapter_summary and notes with the exact required types."
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    @staticmethod
    def _emit(
        event_cb: Callable[[str, str, dict[str, Any]], None] | None,
        event_type: str,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if event_cb is None:
            return
        try:
            event_cb(event_type, message, payload or {})
        except Exception:
            # Monitor event persistence must never break the audit request.
            return

    def _call_provider(
        self,
        provider: Any,
        messages: list[dict[str, str]],
        *,
        response_format: str | None,
        preview_writer: _PreviewWriter,
        event_cb: Callable[[str, str, dict[str, Any]], None] | None,
        task_id: str,
        attempt: int,
    ) -> tuple[Any, bool, float | None]:
        chunks: list[str] = []
        started = time.perf_counter()
        first_token_ms: float | None = None
        last_delta_event = 0.0
        self._emit(
            event_cb,
            "REQUEST_SENT",
            "provider request sent",
            {"task_id": task_id, "attempt": attempt},
        )

        def on_delta(chunk: str) -> None:
            nonlocal first_token_ms, last_delta_event
            if not chunk:
                return
            if first_token_ms is None:
                first_token_ms = (time.perf_counter() - started) * 1000
                preview_writer.mark_first_token()
                self._emit(
                    event_cb,
                    "RESPONSE_FIRST_TOKEN",
                    "first response content received",
                    {
                        "task_id": task_id,
                        "attempt": attempt,
                        "first_token_ms": round(first_token_ms, 2),
                    },
                )
            chunks.append(chunk)
            preview_writer.update("".join(chunks), phase="streaming", complete=False)
            now = time.perf_counter()
            if now - last_delta_event >= 0.75:
                last_delta_event = now
                self._emit(
                    event_cb,
                    "RESPONSE_DELTA",
                    "response content is streaming",
                    {
                        "task_id": task_id,
                        "attempt": attempt,
                        "received_chars": sum(len(item) for item in chunks),
                    },
                )

        streaming_supported = bool(getattr(provider, "streaming_supported", False))
        stream_method = getattr(provider, "stream_chat", None)
        try:
            if streaming_supported and callable(stream_method):
                result = stream_method(
                    messages, response_format=response_format, on_delta=on_delta
                )
                streaming_used = True
            else:
                result = provider.chat(messages, response_format=response_format)
                streaming_used = False
                if isinstance(result.content, str) and result.content:
                    on_delta(result.content)
        except Exception as exc:
            preview_writer.update(
                "".join(chunks), phase="failed", complete=True, force=True
            )
            self._emit(
                event_cb,
                "RESPONSE_FAILED",
                "provider response failed",
                {
                    "task_id": task_id,
                    "attempt": attempt,
                    "error_type": type(exc).__name__,
                    "code": getattr(exc, "code", None),
                    "message": str(exc)[:500],
                    "received_chars": sum(len(item) for item in chunks),
                },
            )
            raise
        preview_writer.update(
            result.content or "".join(chunks),
            phase="complete",
            complete=True,
            force=True,
        )
        self._emit(
            event_cb,
            "RESPONSE_COMPLETED",
            "provider response completed",
            {
                "task_id": task_id,
                "attempt": attempt,
                "streaming": streaming_used,
                "first_token_ms": round(first_token_ms, 2)
                if first_token_ms is not None
                else None,
                "content_length": len(result.content or ""),
                "finish_reason": result.finish_reason,
                "usage": result.usage.model_dump(),
            },
        )
        return result, streaming_used, first_token_ms

    @staticmethod
    def _emit_validation_events(
        event_cb: Callable[[str, str, dict[str, Any]], None] | None,
        validation: Any,
        *,
        task_id: str,
        attempt: int,
    ) -> None:
        errors = [item.model_dump() for item in validation.errors]
        codes = {str(item.get("code")) for item in errors}
        parse_failed = bool(codes & {"INVALID_JSON", "RESPONSE_TOO_LARGE"})
        schema_failed = bool(codes & {"SCHEMA_ERROR", "MODEL_SHAPE_ERROR"})
        TaskExecutor._emit(
            event_cb,
            "PARSE_STARTED",
            "parsing model response JSON",
            {"task_id": task_id, "attempt": attempt},
        )
        TaskExecutor._emit(
            event_cb,
            "PARSE_COMPLETED",
            "JSON parse completed",
            {
                "task_id": task_id,
                "attempt": attempt,
                "ok": not parse_failed,
                "errors": errors[:20],
            },
        )
        TaskExecutor._emit(
            event_cb,
            "VALIDATION_STARTED",
            "schema validation started",
            {"task_id": task_id, "attempt": attempt},
        )
        TaskExecutor._emit(
            event_cb,
            "VALIDATION_COMPLETED",
            "schema validation completed",
            {
                "task_id": task_id,
                "attempt": attempt,
                "ok": not parse_failed and not schema_failed,
                "errors": errors[:20],
            },
        )
        TaskExecutor._emit(
            event_cb,
            "SEMANTIC_CHECK_STARTED",
            "semantic and evidence checks started",
            {"task_id": task_id, "attempt": attempt},
        )
        TaskExecutor._emit(
            event_cb,
            "SEMANTIC_CHECK_COMPLETED",
            "semantic and evidence checks completed",
            {
                "task_id": task_id,
                "attempt": attempt,
                "ok": bool(validation.valid),
                "issue_count": len(validation.issues),
                "errors": errors[:20],
            },
        )

    def execute(
        self,
        run: dict[str, Any],
        task: dict[str, Any],
        *,
        is_cancelled: Callable[[], bool] | None = None,
        event_cb: Callable[[str, str, dict[str, Any]], None] | None = None,
    ) -> TaskExecutionResult:
        project_id = run["project_id"]
        run_id = run["run_id"]
        task_id = task["task_id"]
        attempt = int(task.get("attempt", 1) or 1)
        if is_cancelled is not None and is_cancelled():
            raise TaskCancelledError(
                "run was cancelled before the provider request",
                details={"failure_stage": "cancelled_before_request", "retryable": False},
            )
        run_dir = self._run_dir(project_id, run_id)
        task_dir = ensure_dir(run_dir / "tasks" / task_id)
        responses_dir = ensure_dir(run_dir / "responses")
        validated_dir = ensure_dir(run_dir / "validated")
        prompt = self.prompts.get(run["prompt_id"], run["prompt_version"])
        task_input = task.get("input") or {}
        manifest = run.get("manifest") or {}
        variables = {
            "book_title": manifest.get("source_title") or manifest.get("project_name", ""),
            "source_language": manifest.get("source_language", "en"),
            "target_language": manifest.get("target_language", "zh-CN"),
            "chapter_id": task["chapter_id"],
            "source_chapter_id": task["input"].get("source_chapter_id", ""),
            "target_chapter_id": task["input"].get("target_chapter_id", ""),
            "task_id": task_id,
            "task_json": json.dumps(task_input, ensure_ascii=False, indent=2),
        }
        rendered = self.prompts.render(
            prompt.prompt_id, variables, version=prompt.version
        )
        prompt_path = task_dir / "prompt.md"
        prompt_path.write_text(rendered.content, encoding="utf-8")
        messages = [
            {"role": "system", "content": rendered.content},
            {"role": "user", "content": "Return the required JSON object now."},
        ]
        budget = task_input.get("token_budget") or {}
        request_meta = {
            "provider_id": run["provider_id"],
            "model": run["model"],
            "prompt_id": rendered.prompt_id,
            "prompt_version": rendered.version,
            "template_sha256": rendered.template_sha256,
            "rendered_prompt_sha256": rendered.content_sha256,
            "input_hash": task["input_hash"],
            "message_count": len(messages),
            "tool": "OPENAI_COMPATIBLE_CHAT_COMPLETIONS",
            "estimated_input_tokens": budget.get("estimated_input_tokens"),
            "input_budget_tokens": budget.get("input_budget_tokens"),
            "output_budget_tokens": budget.get("output_budget_tokens"),
            "estimator_version": budget.get("estimator_version"),
        }
        request_path = task_dir / "request.json"
        atomic_write_json(request_path, request_meta)

        self._emit(
            event_cb,
            "REQUEST_PREPARING",
            "preparing provider request",
            {"task_id": task_id, "attempt": attempt},
        )
        provider = self.providers.build_provider(run["provider_id"])
        preview_writer = _PreviewWriter(
            responses_dir / f"{task_id}.attempt{attempt}.preview.json",
            task_id=task_id,
            attempt=attempt,
        )
        total_usage = ProviderUsage()
        started = time.perf_counter()
        log_event(
            "INFO",
            "provider.request.started",
            "Audit provider request started",
            project_id=project_id,
            task_id=task_id,
            run_id=run_id,
            stage="provider",
            provider_id=run["provider_id"],
            model=run.get("model"),
            chapter_id=task.get("chapter_id"),
            details={
                "attempt": attempt,
                "estimated_input_tokens": budget.get("estimated_input_tokens"),
                "input_budget_tokens": budget.get("input_budget_tokens"),
            },
        )
        try:
            result, streaming_used, first_token_ms = self._call_provider(
                provider,
                messages,
                response_format="json",
                preview_writer=preview_writer,
                event_cb=event_cb,
                task_id=task_id,
                attempt=attempt,
            )
        except ProviderError as exc:
            context = provider_error_context(exc)
            usage = _usage_from_details(getattr(exc, "details", None))
            stage = _failure_stage(exc)
            raw_path = None
            details = getattr(exc, "details", {}) or {}
            raw_body = details.get("raw_body") if isinstance(details, dict) else None
            if isinstance(details, dict) and (
                details.get("raw_response")
                or details.get("raw_usage")
                or isinstance(raw_body, str)
            ):
                raw_path = self._archive_raw_attempt(
                    responses_dir,
                    task_id,
                    attempt,
                    content=(
                        details.get("partial_content")
                        if isinstance(details.get("partial_content"), str)
                        else (raw_body if isinstance(raw_body, str) else None)
                    ),
                    raw_response=details.get("raw_response"),
                    usage=usage,
                    finish_reason=details.get("finish_reason"),
                    http_status=details.get("http_status"),
                    raw_id=(
                        details.get("raw_response", {}).get("id")
                        if isinstance(details.get("raw_response"), dict)
                        else None
                    ),
                    error={"code": getattr(exc, "code", "PROVIDER_ERROR"), "message": str(exc)},
                    suffix="error.raw",
                )
            error_payload = {
                "task_id": task_id,
                "run_id": run_id,
                "project_id": project_id,
                "provider_id": run["provider_id"],
                "model": run.get("model"),
                "error_type": type(exc).__name__,
                "code": getattr(exc, "code", "PROVIDER_ERROR"),
                "message": str(exc),
                "attempt": attempt,
                "failure_stage": stage,
                "retryable": bool(getattr(exc, "retryable", False)),
                "http_status": context.get("http_status"),
                "finish_reason": context.get("finish_reason"),
                "truncation_cause": context.get("truncation_cause"),
                "reasoning_tokens": context.get("reasoning_tokens"),
                "cached_tokens": context.get("cached_tokens"),
                "raw_usage": details.get("raw_usage") if isinstance(details, dict) else None,
                "usage": usage.model_dump(),
                "content_length": context.get("content_length"),
                "reasoning_length": context.get("reasoning_length"),
                "sanitized_response": context,
                "raw_response_path": raw_path,
                "request": request_meta,
                "saved_at": utc_now(),
            }
            atomic_write_json(responses_dir / f"{task_id}.error.json", error_payload)
            atomic_write_json(
                responses_dir / f"{task_id}.attempt{attempt}.error.json",
                error_payload,
            )
            log_event(
                "ERROR",
                "provider.request.failed",
                "Audit provider request failed",
                project_id=project_id,
                task_id=task_id,
                run_id=run_id,
                stage="provider",
                provider_id=run["provider_id"],
                model=run.get("model"),
                chapter_id=task.get("chapter_id"),
                error_type=type(exc).__name__,
                retry_count=attempt - 1,
                details={
                    "code": getattr(exc, "code", "PROVIDER_ERROR"),
                    "message": str(exc),
                    "failure_stage": stage,
                    "retryable": bool(getattr(exc, "retryable", False)),
                    "usage": usage.model_dump(),
                    "finish_reason": context.get("finish_reason"),
                    "http_status": context.get("http_status"),
                },
            )
            # Attach the normalized usage to the exception so the run service can
            # persist it even when the task ends in FAILED.
            if isinstance(getattr(exc, "details", None), dict):
                exc.details.setdefault("usage", usage.model_dump())
                exc.details.setdefault("failure_stage", stage)
                exc.details.setdefault("retryable", bool(getattr(exc, "retryable", False)))
            raise
        else:
            usage = result.usage
            total_usage = self._usage_add(total_usage, usage)
            log_event(
                "INFO" if not result.truncated else "WARNING",
                "provider.request.completed",
                "Audit provider request completed",
                project_id=project_id,
                task_id=task_id,
                run_id=run_id,
                stage="provider",
                provider_id=run["provider_id"],
                model=result.model,
                chapter_id=task.get("chapter_id"),
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                details={
                    "usage": usage.model_dump(),
                    "finish_reason": result.finish_reason,
                    "http_status": result.http_status,
                    "truncated": result.truncated,
                },
            )
            self._emit(
                event_cb,
                "PERSISTENCE_STARTED",
                "persisting provider response",
                {"task_id": task_id, "attempt": attempt, "artifact": "raw_response"},
            )
            raw_payload = {
                "task_id": task_id,
                "provider_id": run["provider_id"],
                "model": result.model,
                "content": result.content,
                "content_length": len(result.content or ""),
                "usage": usage.model_dump(),
                "latency_ms": result.latency_ms,
                "raw_response": result.raw_response,
                "finish_reason": result.finish_reason,
                "http_status": result.http_status,
                "raw_id": result.raw_id,
                "truncated": result.truncated,
                "attempt": attempt,
                "streaming": {
                    "used": streaming_used,
                    "first_token_ms": round(first_token_ms, 2)
                    if first_token_ms is not None
                    else None,
                    "preview_path": str(
                        preview_writer.path.relative_to(run_dir)
                    ).replace("\\", "/"),
                },
            }
            raw_path = responses_dir / f"{task_id}.attempt{attempt}.raw.json"
            atomic_write_json(raw_path, raw_payload)
            # Keep the legacy single-attempt path only for attempt 1 to avoid
            # overwriting an earlier retry's evidence.
            if attempt == 1:
                atomic_write_json(responses_dir / f"{task_id}.raw.json", raw_payload)
            if is_cancelled is not None and is_cancelled():
                raise TaskCancelledError(
                    "run was cancelled after the provider response",
                    details={
                        "failure_stage": "cancelled_after_response",
                        "retryable": False,
                        "usage": usage.model_dump(),
                        "finish_reason": result.finish_reason,
                    },
                )
            salvaged_validation = None
            if result.truncated:
                content_text = result.content or ""
                reasoning_text = result.reasoning_content or ""
                reasoning_tokens = result.usage.reasoning_tokens or 0
                if not content_text.strip() and (reasoning_text or reasoning_tokens):
                    truncation_cause = "REASONING_ONLY_OUTPUT_LIMIT"
                    truncation_message = (
                        "provider output limit reached: reasoning content "
                        "consumed max_output_tokens and no visible JSON was returned"
                    )
                elif not content_text.strip():
                    truncation_cause = "EMPTY_VISIBLE_OUTPUT_LIMIT"
                    truncation_message = (
                        "provider output limit reached before any visible content "
                        "was returned"
                    )
                else:
                    truncation_cause = "VISIBLE_CONTENT_OUTPUT_LIMIT"
                    truncation_message = (
                        "provider output limit reached: the visible response was cut "
                        "off before a complete JSON result"
                    )
                details = {
                    "raw_response": result.raw_response,
                    "http_status": result.http_status,
                    "finish_reason": result.finish_reason,
                    "model": result.model,
                    "usage": usage.model_dump(),
                    "content_length": len(content_text),
                    "reasoning_length": len(reasoning_text),
                    "reasoning_tokens": reasoning_tokens,
                    "truncated": True,
                    "truncation_cause": truncation_cause,
                    "partial_content": result.content,
                    "failure_stage": "output_truncated",
                }
                truncated_payload = {
                    "task_id": task_id,
                    "run_id": run_id,
                    "project_id": project_id,
                    "provider_id": run["provider_id"],
                    "model": result.model,
                    "error_type": "ProviderOutputTruncatedError",
                    "code": "OUTPUT_TRUNCATED",
                    "message": truncation_message,
                    "truncation_cause": truncation_cause,
                    "attempt": attempt,
                    "failure_stage": "output_truncated",
                    "retryable": False,
                    "http_status": result.http_status,
                    "finish_reason": result.finish_reason,
                    "usage": usage.model_dump(),
                    "content_length": len(content_text),
                    "reasoning_length": len(reasoning_text),
                    "reasoning_tokens": reasoning_tokens,
                    "sanitized_response": {
                        "error_code": "OUTPUT_TRUNCATED",
                        "finish_reason": result.finish_reason,
                        "http_status": result.http_status,
                        "usage": usage.model_dump(),
                        "content_length": len(result.content or ""),
                        "reasoning_length": len(result.reasoning_content or ""),
                    },
                    "raw_response_path": str(raw_path.relative_to(run_dir)).replace("\\", "/"),
                    "request": request_meta,
                    "saved_at": utc_now(),
                }
                # A truncated response can still contain a complete JSON
                # object (the cut can fall after the closing brace). Keep the
                # independently validated issues, but never invent missing
                # content or pretend the task is fully complete.
                if content_text.strip():
                    try:
                        candidate = self.validator.validate_truncated(
                            result.content, task_input
                        )
                    except Exception:
                        candidate = None
                    if candidate is not None and candidate.valid and candidate.issues:
                        candidate.partial = True
                        candidate.warnings = list(candidate.warnings) + [
                            {
                                "code": "OUTPUT_TRUNCATED_SALVAGED",
                                "message": truncation_message,
                                "truncation_cause": truncation_cause,
                                "finish_reason": result.finish_reason,
                                "remaining_work": "INCOMPLETE_REQUIRES_REPLAN",
                            }
                        ]
                        salvaged_validation = candidate
                        truncated_payload["salvaged_issue_count"] = len(
                            candidate.issues
                        )
                atomic_write_json(
                    responses_dir / f"{task_id}.attempt{attempt}.error.json",
                    truncated_payload,
                )
                atomic_write_json(
                    responses_dir / f"{task_id}.error.json", truncated_payload
                )
                if salvaged_validation is None:
                    raise ProviderOutputTruncatedError(
                        truncation_message, details=details
                    )
                self._emit(
                    event_cb,
                    "OUTPUT_TRUNCATED_SALVAGED",
                    "truncated response kept validated issues",
                    {
                        "task_id": task_id,
                        "attempt": attempt,
                        "accepted_issues": len(salvaged_validation.issues),
                        "truncation_cause": truncation_cause,
                    },
                )
            validation = (
                salvaged_validation
                if salvaged_validation is not None
                else self.validator.validate_partial(result.content, task_input)
            )
            self._emit_validation_events(
                event_cb, validation, task_id=task_id, attempt=attempt
            )
            repair_count = 0
            final_content = result.content
            final_model = result.model
            first_failure = [item.model_dump() for item in validation.errors]
            last_failure = list(first_failure)
            if not validation.valid and self.repair_attempts > 0:
                for repair_index in range(1, self.repair_attempts + 1):
                    if is_cancelled is not None and is_cancelled():
                        raise TaskCancelledError(
                            "run was cancelled before a repair request",
                            details={
                                "failure_stage": "cancelled_before_repair",
                                "retryable": False,
                                "usage": total_usage.model_dump(),
                            },
                        )
                    errors = [item.model_dump() for item in validation.errors]
                    repair_messages = self._repair_messages(
                        task_input=task_input,
                        validation_errors=errors,
                        original_content=final_content,
                    )
                    self._emit(
                        event_cb,
                        "REPAIR_STARTED",
                        "repair request started",
                        {
                            "task_id": task_id,
                            "attempt": attempt,
                            "repair_index": repair_index,
                        },
                    )
                    repair_preview = _PreviewWriter(
                        responses_dir
                        / f"{task_id}.attempt{attempt}.repair{repair_index}.preview.json",
                        task_id=task_id,
                        attempt=attempt,
                    )
                    try:
                        repaired, repair_streaming, repair_first_token = self._call_provider(
                            provider,
                            repair_messages,
                            response_format="json",
                            preview_writer=repair_preview,
                            event_cb=event_cb,
                            task_id=task_id,
                            attempt=attempt,
                        )
                    except ProviderError as exc:
                        repair_usage = _usage_from_details(getattr(exc, "details", None))
                        total_usage = self._usage_add(total_usage, repair_usage)
                        repair_error = {
                            "task_id": task_id,
                            "run_id": run_id,
                            "project_id": project_id,
                            "provider_id": run["provider_id"],
                            "model": run.get("model"),
                            "error_type": type(exc).__name__,
                            "code": getattr(exc, "code", "PROVIDER_ERROR"),
                            "message": str(exc),
                            "attempt": attempt,
                            "repair_index": repair_index,
                            "failure_stage": "repair_provider_error",
                            "retryable": bool(getattr(exc, "retryable", False)),
                            "usage": repair_usage.model_dump(),
                            "repair_usage": repair_usage.model_dump(),
                            "previous_usage": total_usage.model_dump(),
                            "saved_at": utc_now(),
                        }
                        atomic_write_json(
                            responses_dir
                            / f"{task_id}.attempt{attempt}.repair{repair_index}.error.json",
                            repair_error,
                        )
                        if isinstance(getattr(exc, "details", None), dict):
                            exc.details.setdefault("usage", total_usage.model_dump())
                            exc.details.setdefault("failure_stage", "repair_provider_error")
                        raise
                    total_usage = self._usage_add(total_usage, repaired.usage)
                    repair_count += 1
                    repair_payload = {
                        "task_id": task_id,
                        "provider_id": run["provider_id"],
                        "model": repaired.model,
                        "content": repaired.content,
                        "content_length": len(repaired.content or ""),
                        "usage": repaired.usage.model_dump(),
                        "latency_ms": repaired.latency_ms,
                        "raw_response": repaired.raw_response,
                        "finish_reason": repaired.finish_reason,
                        "http_status": repaired.http_status,
                        "raw_id": repaired.raw_id,
                        "truncated": repaired.truncated,
                        "attempt": repair_index + 1,
                        "task_attempt": attempt,
                        "repair_index": repair_index,
                        "repair_contract": {
                            "schema_included": True,
                            "required_fields": self.validator.schema.get("required", []),
                            "task_context_included": True,
                        },
                    }
                    atomic_write_json(
                        responses_dir / f"{task_id}.repair{repair_index}.json",
                        repair_payload,
                    )
                    atomic_write_json(
                        responses_dir
                        / f"{task_id}.attempt{attempt}.repair{repair_index}.json",
                        repair_payload,
                    )
                    if is_cancelled is not None and is_cancelled():
                        raise TaskCancelledError(
                            "run was cancelled after the repair response",
                            details={
                                "failure_stage": "cancelled_after_repair",
                                "retryable": False,
                                "usage": total_usage.model_dump(),
                            },
                        )
                    if repaired.truncated:
                        repair_content = repaired.content or ""
                        repair_reasoning = repaired.reasoning_content or ""
                        repair_cause = (
                            "REASONING_ONLY_OUTPUT_LIMIT"
                            if not repair_content.strip() and repair_reasoning
                            else (
                                "EMPTY_VISIBLE_OUTPUT_LIMIT"
                                if not repair_content.strip()
                                else "VISIBLE_CONTENT_OUTPUT_LIMIT"
                            )
                        )
                        raise ProviderOutputTruncatedError(
                            "repair attempt reached the provider output limit "
                            f"({repair_cause})",
                            details={
                                "raw_response": repaired.raw_response,
                                "http_status": repaired.http_status,
                                "finish_reason": repaired.finish_reason,
                                "model": repaired.model,
                                "usage": total_usage.model_dump(),
                                "repair_usage": repaired.usage.model_dump(),
                                "content_length": len(repair_content),
                                "reasoning_length": len(repair_reasoning),
                                "truncated": True,
                                "truncation_cause": repair_cause,
                                "partial_content": repaired.content,
                                "failure_stage": "repair_output_truncated",
                            },
                        )
                    final_content = repaired.content
                    final_model = repaired.model
                    validation = self.validator.validate_partial(final_content, task_input)
                    self._emit_validation_events(
                        event_cb, validation, task_id=task_id, attempt=attempt
                    )
                    self._emit(
                        event_cb,
                        "REPAIR_COMPLETED",
                        "repair response validated",
                        {
                            "task_id": task_id,
                            "attempt": attempt,
                            "repair_index": repair_index,
                            "ok": bool(validation.valid),
                            "streaming": repair_streaming,
                            "first_token_ms": round(repair_first_token, 2)
                            if repair_first_token is not None
                            else None,
                        },
                    )
                    last_failure = [item.model_dump() for item in validation.errors]
                    if validation.valid:
                        break
            validation_payload = validation.model_dump()
            if validation.partial:
                partial_payload = {
                    **validation_payload,
                    "task_attempt": attempt,
                    "repair_count": repair_count,
                    "accepted_issue_count": len(validation.issues),
                    "rejected_issue_count": len(validation.rejected_issues),
                }
                atomic_write_json(task_dir / "validation_partial.json", partial_payload)
                atomic_write_json(
                    responses_dir / f"{task_id}.attempt{attempt}.partial.json",
                    partial_payload,
                )
            if not validation.valid:
                errors = [item.model_dump() for item in validation.errors]
                stage = _validation_stage(errors)
                validation_path = task_dir / "validation_failed.json"
                payload = {
                    **validation_payload,
                    "task_attempt": attempt,
                    "repair_count": repair_count,
                    "first_failure": first_failure,
                    "last_failure": last_failure,
                    "failure_stage": stage,
                    "failure_code": (
                        "REPAIR_SCHEMA_FAILURE"
                        if repair_count and stage == "schema_validation"
                        else "MODEL_RESPONSE_INVALID"
                    ),
                    "retryable": False,
                    "usage": total_usage.model_dump(),
                }
                atomic_write_json(validation_path, payload)
                atomic_write_json(
                    responses_dir
                    / f"{task_id}.attempt{attempt}.validation_failed.json",
                    payload,
                )
                log_event(
                    "ERROR",
                    "validation.failed",
                    "Audit response failed schema validation",
                    project_id=project_id,
                    task_id=task_id,
                    run_id=run_id,
                    stage="validation",
                    error_type="ResponseValidationError",
                    details={
                        "errors": errors,
                        "failure_stage": stage,
                        "failure_code": payload["failure_code"],
                        "repair_count": repair_count,
                        "usage": total_usage.model_dump(),
                    },
                )
                raise ResponseValidationError(
                    "model response failed validation after repair attempts",
                    details={
                        "errors": errors,
                        "first_failure": first_failure,
                        "last_failure": last_failure,
                        "response_path": str(raw_path.relative_to(run_dir)).replace("\\", "/"),
                        "task_id": task_id,
                        "failure_stage": stage,
                        "failure_code": payload["failure_code"],
                        "repair_count": repair_count,
                        "retryable": False,
                        "usage": total_usage.model_dump(),
                    },
                )
            validated_path = validated_dir / f"{task_id}.json"
            atomic_write_json(
                validated_path,
                {
                    "task_id": task_id,
                    "run_id": run_id,
                    "chapter_id": task["chapter_id"],
                    "provider_id": run["provider_id"],
                    "model": final_model,
                    "issues": validation.issues,
                    "chapter_summary": validation.chapter_summary,
                    "notes": validation.notes,
                    "validation": {
                        "valid": True,
                        "repair_count": repair_count,
                        "schema": "stage11_audit_response.schema.json",
                    },
                    "usage": total_usage.model_dump(),
                },
            )
            preview_relative = str(
                preview_writer.path.relative_to(run_dir)
            ).replace("\\", "/")
            self._emit(
                event_cb,
                "PERSISTENCE_COMPLETED",
                "validated result persisted",
                {
                    "task_id": task_id,
                    "attempt": attempt,
                    "response_path": str(raw_path.relative_to(run_dir)).replace("\\", "/"),
                    "validated_path": str(validated_path.relative_to(run_dir)).replace("\\", "/"),
                    "preview_path": preview_relative,
                },
            )
            return TaskExecutionResult(
                issues=validation.issues,
                validation=validation_payload,
                usage=total_usage,
                response_path=str(raw_path.relative_to(run_dir)).replace("\\", "/"),
                validated_path=str(validated_path.relative_to(run_dir)).replace("\\", "/"),
                request_path=str(request_path.relative_to(run_dir)).replace("\\", "/"),
                rendered_prompt_path=str(prompt_path.relative_to(run_dir)).replace("\\", "/"),
                rendered_prompt_sha256=rendered.content_sha256,
                model=final_model,
                repair_count=repair_count,
                notes=validation.notes,
                partial=bool(validation.partial),
                streaming_used=streaming_used,
                first_token_ms=first_token_ms,
                preview_path=preview_relative,
            )
        finally:
            close = getattr(provider, "close", None)
            if callable(close):
                close()

    def execute_repair_placeholder(self) -> None:
        """Reserved for future provider-specific repair strategies."""


__all__ = ["TaskExecutor", "TaskExecutionResult"]
