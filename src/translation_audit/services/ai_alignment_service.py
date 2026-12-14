"""AI-assisted alignment for product projects.

The service reuses the Stage 11 ProviderService, PromptRegistry and JSON-schema
validation approach. It only sends the ambiguous candidate groups produced by
the rule alignment step, never the whole book. Results are persisted as JSON
under ``alignment/ai`` so no database schema migration is required.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable

from jsonschema import Draft202012Validator

from ..config import AppConfig
from ..prompts.registry import PromptRegistry
from ..providers.errors import (
    ProviderError,
    ProviderOutputTruncatedError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    provider_error_context,
)
from ..providers.service import ProviderService
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from ..utils.text import estimate_tokens
from .alignment_editor_service import AlignmentEditorService
from .concurrency import (
    DEFAULT_CONCURRENCY,
    MAX_CONCURRENCY,
    MIN_CONCURRENCY,
    stored_concurrency,
    validate_concurrency,
)
from .errors import ServiceError
from .event_log import log_event
from .extraction_service import ExtractionService
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import ProjectDatabase, utc_now


class AiAlignmentError(ServiceError):
    code = "AI_ALIGNMENT_ERROR"
    status_code = 400


class AiAlignmentValidationError(AiAlignmentError):
    def __init__(self, message: str, *, error_code: str = "VALIDATION_FAILED") -> None:
        super().__init__(message, details={"error_code": error_code})
        self.error_code = error_code


class AiAlignmentStaleError(AiAlignmentError):
    code = "ALIGNMENT_SNAPSHOT_STALE"


class AlignmentPreviewWriter:
    """Atomic, throttled visible-content preview for one AI alignment attempt."""

    def __init__(
        self,
        path: Path,
        *,
        task_id: str,
        attempt: int,
        streaming: bool,
    ) -> None:
        self.path = path
        self.task_id = task_id
        self.attempt = attempt
        self.streaming = streaming
        self.first_token_at: str | None = None
        self.first_token_ms: float | None = None
        self._started = time.perf_counter()
        self._last_write = 0.0
        self._last_length = 0

    def mark_first_token(self) -> None:
        if self.first_token_at is None:
            self.first_token_at = utc_now()
            self.first_token_ms = round((time.perf_counter() - self._started) * 1000, 2)

    def update(
        self,
        content: str,
        *,
        phase: str,
        complete: bool,
        extra: dict[str, Any] | None = None,
        force: bool = False,
    ) -> None:
        now = time.perf_counter()
        if (
            not force
            and not complete
            and now - self._last_write < 0.35
            and len(content) - self._last_length < 400
        ):
            return
        self._last_write = now
        self._last_length = len(content)
        payload = {
            "schema_version": "1.0.0",
            "task_id": self.task_id,
            "attempt": self.attempt,
            "streaming": self.streaming,
            "phase": phase,
            "content": content,
            "content_length": len(content),
            "complete": complete,
            "first_token_at": self.first_token_at,
            "first_token_ms": self.first_token_ms,
            "updated_at": utc_now(),
            **(extra or {}),
        }
        atomic_write_json(self.path, payload)


AI_CANDIDATE_STATUSES = {"LOW", "UNMATCHED_SOURCE", "UNMATCHED_TARGET"}
TASK_PENDING = "PENDING"
TASK_QUEUED = "QUEUED"
TASK_RUNNING = "RUNNING"
TASK_STREAMING = "STREAMING"
TASK_VALIDATING = "VALIDATING"
TASK_SUCCEEDED = "SUCCEEDED"
TASK_PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
TASK_FAILED = "FAILED"
TASK_INTERRUPTED = "INTERRUPTED"
TASK_CANCELLED = "CANCELLED"
TASK_NEEDS_REPLAN = "NEEDS_REPLAN"
TASK_STALE = "STALE"


class AlignmentResponseValidator:
    """Strict JSON-schema and paragraph-ID validation for alignment responses."""

    def __init__(self, app_config: AppConfig, schema_path: str | Path | None = None) -> None:
        self.schema_path = (
            Path(schema_path)
            if schema_path
            else app_config.schema_dir / "alignment_response.schema.json"
        )
        if not self.schema_path.is_file():
            raise FileNotFoundError(
                f"alignment response schema not found: {self.schema_path.name}"
            )
        self.schema = json.loads(self.schema_path.read_text(encoding="utf-8"))
        self.validator = Draft202012Validator(self.schema)
        self.relation_validator = Draft202012Validator(
            self.schema["properties"]["relations"]["items"]
        )
        self.unresolved_validator = Draft202012Validator(
            self.schema["properties"]["unresolved"]["items"]
        )

    @staticmethod
    def _extract_json(text: str) -> tuple[dict[str, Any] | None, str | None]:
        value = text.strip()
        if not value:
            return None, "empty response"
        if value.startswith("```"):
            lines = value.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            value = "\n".join(lines).strip()
        start = value.find("{")
        end = value.rfind("}")
        if start < 0 or end < start:
            return None, "response does not contain a JSON object"
        try:
            payload = json.loads(value[start : end + 1])
        except json.JSONDecodeError as exc:
            return None, f"invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}"
        if not isinstance(payload, dict):
            return None, "response JSON root is not an object"
        return payload, None

    def validate(self, response_text: str, task: dict[str, Any]) -> dict[str, Any]:
        errors: list[str] = []
        warnings: list[str] = []
        payload, parse_error = self._extract_json(response_text)
        if parse_error or payload is None:
            return {
                "valid": False,
                "errors": [parse_error or "invalid JSON"],
                "warnings": [],
                "relations": [],
                "unresolved": [],
                "notes": [],
            }
        schema_errors = sorted(
            self.validator.iter_errors(payload), key=lambda item: list(item.path)
        )
        for item in schema_errors[:50]:
            errors.append(
                "schema: " + "/".join(str(part) for part in item.path) + ": " + item.message
            )
        if errors:
            return {
                "valid": False,
                "errors": errors,
                "warnings": warnings,
                "relations": [],
                "unresolved": [],
                "notes": [],
            }

        candidate_ids = set(task.get("candidate_alignment_ids", []))
        source_ids = {
            str(item["paragraph_id"]) for item in task.get("source_paragraphs", [])
        }
        target_ids = {
            str(item["paragraph_id"]) for item in task.get("target_paragraphs", [])
        }
        source_order = {
            str(item["paragraph_id"]): index
            for index, item in enumerate(task.get("source_paragraphs", []))
        }
        target_order = {
            str(item["paragraph_id"]): index
            for index, item in enumerate(task.get("target_paragraphs", []))
        }
        seen_source: set[str] = set()
        seen_target: set[str] = set()
        seen_alignment: set[str] = set()
        last_source = -1
        last_target = -1
        relations: list[dict[str, Any]] = []
        for item in payload["relations"]:
            alignment_id = str(item["alignment_id"])
            if alignment_id not in candidate_ids:
                errors.append(f"unknown candidate alignment_id: {alignment_id}")
            if alignment_id in seen_alignment:
                errors.append(f"duplicate alignment_id: {alignment_id}")
            seen_alignment.add(alignment_id)
            status = str(item["status"])
            source_group = [str(value) for value in item["source_paragraph_ids"]]
            target_group = [str(value) for value in item["target_paragraph_ids"]]
            if status == "UNRESOLVED":
                if source_group or target_group:
                    errors.append(f"{alignment_id}: UNRESOLVED must not contain paragraph IDs")
            else:
                if not source_group or not target_group:
                    errors.append(f"{alignment_id}: resolved relation needs both sides")
            for paragraph_id in source_group:
                if paragraph_id not in source_ids:
                    errors.append(f"{alignment_id}: source paragraph outside task: {paragraph_id}")
                    continue
                if paragraph_id in seen_source:
                    errors.append(f"source paragraph used more than once: {paragraph_id}")
                seen_source.add(paragraph_id)
                position = source_order[paragraph_id]
                if position < last_source:
                    errors.append(f"{alignment_id}: source paragraph order regressed")
                last_source = max(last_source, position)
            for paragraph_id in target_group:
                if paragraph_id not in target_ids:
                    errors.append(f"{alignment_id}: target paragraph outside task: {paragraph_id}")
                    continue
                if paragraph_id in seen_target:
                    errors.append(f"target paragraph used more than once: {paragraph_id}")
                seen_target.add(paragraph_id)
                position = target_order[paragraph_id]
                if position < last_target:
                    errors.append(f"{alignment_id}: target paragraph order regressed")
                last_target = max(last_target, position)
            relations.append(
                {
                    "alignment_id": alignment_id,
                    "source_paragraph_ids": source_group,
                    "target_paragraph_ids": target_group,
                    "status": status,
                    "confidence": float(item["confidence"]),
                    "rationale": str(item.get("rationale", "")),
                }
            )

        unresolved: list[dict[str, Any]] = []
        for item in payload["unresolved"]:
            alignment_id = str(item["alignment_id"])
            if alignment_id not in candidate_ids:
                errors.append(f"unknown unresolved alignment_id: {alignment_id}")
            if alignment_id in seen_alignment:
                errors.append(f"alignment_id appears twice: {alignment_id}")
            seen_alignment.add(alignment_id)
            unresolved.append(
                {"alignment_id": alignment_id, "reason": str(item["reason"])}
            )

        missing = sorted(candidate_ids - seen_alignment)
        if missing:
            warnings.append(f"model did not address candidates: {missing}")
            for alignment_id in missing:
                unresolved.append(
                    {
                        "alignment_id": alignment_id,
                        "reason": "model response did not address this candidate",
                    }
                )

        return {
            "valid": not errors,
            "errors": errors,
            "warnings": warnings,
            "relations": relations,
            "unresolved": unresolved,
            "notes": [str(item) for item in payload.get("notes", [])],
        }

    def validate_partial(
        self, response_text: str, task: dict[str, Any]
    ) -> dict[str, Any]:
        """Validate each suggestion independently and keep every valid one.

        Invalid suggestions are recorded with their own reason and never
        discard the other suggestions in the same response.
        """

        payload, parse_error = self._extract_json(response_text)
        if parse_error or payload is None:
            return {
                "valid": False,
                "partial": False,
                "errors": [parse_error or "invalid JSON"],
                "warnings": [],
                "relations": [],
                "unresolved": [],
                "rejected": [],
                "notes": [],
            }
        if not isinstance(payload.get("relations"), list) or not isinstance(
            payload.get("unresolved"), list
        ):
            return {
                "valid": False,
                "partial": False,
                "errors": ["schema: relations and unresolved must be arrays"],
                "warnings": [],
                "relations": [],
                "unresolved": [],
                "rejected": [],
                "notes": [],
            }
        raw_notes = payload.get("notes", [])
        if not isinstance(raw_notes, list):
            return {
                "valid": False,
                "partial": False,
                "errors": ["schema: notes must be an array"],
                "warnings": [],
                "relations": [],
                "unresolved": [],
                "rejected": [],
                "notes": [],
            }

        candidate_ids = set(task.get("candidate_alignment_ids", []))
        source_ids = {
            str(item["paragraph_id"]) for item in task.get("source_paragraphs", [])
        }
        target_ids = {
            str(item["paragraph_id"]) for item in task.get("target_paragraphs", [])
        }
        source_order = {
            str(item["paragraph_id"]): index
            for index, item in enumerate(task.get("source_paragraphs", []))
        }
        target_order = {
            str(item["paragraph_id"]): index
            for index, item in enumerate(task.get("target_paragraphs", []))
        }
        warnings: list[str] = []
        rejected: list[dict[str, Any]] = []
        relations: list[dict[str, Any]] = []
        unresolved: list[dict[str, Any]] = []
        seen_source: set[str] = set()
        seen_target: set[str] = set()
        seen_alignment: set[str] = set()
        rejected_reasons: dict[str, str] = {}
        last_source = -1
        last_target = -1

        def reject(index: int, kind: str, alignment_id: Any, errors: list[str]) -> None:
            rejected.append(
                {
                    "index": index,
                    "kind": kind,
                    "alignment_id": alignment_id,
                    "errors": errors,
                }
            )
            if alignment_id is not None:
                rejected_reasons.setdefault(str(alignment_id), "; ".join(errors[:3]))

        for index, item in enumerate(payload["relations"]):
            if not isinstance(item, dict):
                reject(index, "relation", None, ["relation is not an object"])
                continue
            alignment_id = str(item.get("alignment_id", ""))
            item_errors = [
                f"schema: {'/'.join(str(part) for part in error.path)}: {error.message}"
                for error in sorted(
                    self.relation_validator.iter_errors(item),
                    key=lambda error: list(error.path),
                )
            ]
            if alignment_id not in candidate_ids:
                item_errors.append(f"unknown candidate alignment_id: {alignment_id}")
            if alignment_id in seen_alignment:
                item_errors.append(f"duplicate alignment_id: {alignment_id}")
            status = str(item.get("status", ""))
            source_group = [str(value) for value in item.get("source_paragraph_ids", [])]
            target_group = [str(value) for value in item.get("target_paragraph_ids", [])]
            if status == "UNRESOLVED":
                if source_group or target_group:
                    item_errors.append(
                        f"{alignment_id}: UNRESOLVED must not contain paragraph IDs"
                    )
            elif not source_group or not target_group:
                item_errors.append(f"{alignment_id}: resolved relation needs both sides")

            local_sources = [pid for pid in source_group if pid in source_ids]
            local_targets = [pid for pid in target_group if pid in target_ids]
            for paragraph_id in source_group:
                if paragraph_id not in source_ids:
                    item_errors.append(
                        f"{alignment_id}: source paragraph outside task: {paragraph_id}"
                    )
                elif paragraph_id in seen_source:
                    item_errors.append(
                        f"source paragraph used more than once: {paragraph_id}"
                    )
            for paragraph_id in target_group:
                if paragraph_id not in target_ids:
                    item_errors.append(
                        f"{alignment_id}: target paragraph outside task: {paragraph_id}"
                    )
                elif paragraph_id in seen_target:
                    item_errors.append(
                        f"target paragraph used more than once: {paragraph_id}"
                    )
            if local_sources and min(source_order[pid] for pid in local_sources) < last_source:
                item_errors.append(f"{alignment_id}: source paragraph order regressed")
            if local_targets and min(target_order[pid] for pid in local_targets) < last_target:
                item_errors.append(f"{alignment_id}: target paragraph order regressed")
            if item_errors:
                reject(index, "relation", alignment_id, item_errors)
                continue

            seen_alignment.add(alignment_id)
            seen_source.update(source_group)
            seen_target.update(target_group)
            if local_sources:
                last_source = max(last_source, max(source_order[pid] for pid in local_sources))
            if local_targets:
                last_target = max(last_target, max(target_order[pid] for pid in local_targets))
            relations.append(
                {
                    "alignment_id": alignment_id,
                    "source_paragraph_ids": source_group,
                    "target_paragraph_ids": target_group,
                    "status": status,
                    "confidence": float(item["confidence"]),
                    "rationale": str(item.get("rationale", "")),
                }
            )

        for index, item in enumerate(payload["unresolved"]):
            if not isinstance(item, dict):
                reject(index, "unresolved", None, ["unresolved entry is not an object"])
                continue
            alignment_id = str(item.get("alignment_id", ""))
            item_errors = [
                f"schema: {'/'.join(str(part) for part in error.path)}: {error.message}"
                for error in sorted(
                    self.unresolved_validator.iter_errors(item),
                    key=lambda error: list(error.path),
                )
            ]
            if alignment_id not in candidate_ids:
                item_errors.append(f"unknown unresolved alignment_id: {alignment_id}")
            if alignment_id in seen_alignment:
                item_errors.append(f"alignment_id appears twice: {alignment_id}")
            if item_errors:
                reject(index, "unresolved", alignment_id, item_errors)
                continue
            seen_alignment.add(alignment_id)
            unresolved.append(
                {"alignment_id": alignment_id, "reason": str(item["reason"])}
            )

        missing = sorted(candidate_ids - seen_alignment)
        if missing:
            warnings.append(f"model did not address candidates: {missing}")
            for alignment_id in missing:
                reason = "model response did not address this candidate"
                if alignment_id in rejected_reasons:
                    reason = f"candidate suggestion rejected: {rejected_reasons[alignment_id]}"
                unresolved.append({"alignment_id": alignment_id, "reason": reason})

        valid = bool(relations or unresolved)
        partial = bool(rejected) and valid
        errors = []
        if not valid:
            for item in rejected:
                errors.extend(
                    f"{item.get('alignment_id') or item.get('index')}: {message}"
                    for message in item.get("errors", [])
                )
            if not errors:
                errors.append("response did not contain any usable relation")
        return {
            "valid": valid,
            "partial": partial,
            "errors": errors,
            "warnings": warnings,
            "relations": relations,
            "unresolved": unresolved,
            "rejected": rejected,
            "notes": [str(item) for item in raw_notes],
        }


class AiAlignmentService:
    def __init__(
        self,
        config: RuntimeConfig,
        projects: ProjectService,
        extraction: ExtractionService,
        providers: ProviderService,
        prompts: PromptRegistry,
        app_config: AppConfig,
        *,
        validator: AlignmentResponseValidator | None = None,
        alignment_editor: AlignmentEditorService | None = None,
        max_concurrency: int = MAX_CONCURRENCY,
    ) -> None:
        self.config = config
        self.projects = projects
        self.extraction = extraction
        self.providers = providers
        self.prompts = prompts
        self.app_config = app_config
        self.validator = validator or AlignmentResponseValidator(app_config)
        self.alignment_editor = alignment_editor or AlignmentEditorService(
            config, projects, extraction, app_config
        )
        self.max_concurrency = max(
            MIN_CONCURRENCY, min(MAX_CONCURRENCY, int(max_concurrency))
        )
        self._lock = threading.Condition()
        self._task_lock = threading.RLock()
        self._queue: queue.Queue[tuple[str, str, str, str, str, int] | None] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._active: set[tuple[str, str]] = set()
        self._queued: set[tuple[str, str]] = set()
        self._cancelled: set[str] = set()
        self._effective_concurrency = DEFAULT_CONCURRENCY
        self._peak_active = 0
        self._throttle_until = 0.0

    # ---------------------------------------------------------------- paths
    def _ai_dir(self, project_id: str) -> Path:
        return ensure_dir(self.config.project_alignment_dir(project_id) / "ai")

    def _plan_path(self, project_id: str) -> Path:
        return self._ai_dir(project_id) / "plan.json"

    def _tasks_dir(self, project_id: str) -> Path:
        return ensure_dir(self._ai_dir(project_id) / "tasks")

    def _task_path(self, project_id: str, task_id: str) -> Path:
        return self._tasks_dir(project_id) / f"{task_id}.json"

    def _raw_path(self, project_id: str, task_id: str) -> Path:
        return ensure_dir(self._ai_dir(project_id) / "responses") / f"{task_id}.raw.json"

    def _validated_path(self, project_id: str, task_id: str) -> Path:
        return ensure_dir(self._ai_dir(project_id) / "validated") / f"{task_id}.json"

    def _attempt_root(self, project_id: str, task_id: str) -> Path:
        return ensure_dir(self._ai_dir(project_id) / "attempts" / task_id)

    def _attempt_dir(self, project_id: str, task_id: str, attempt: int) -> Path:
        return ensure_dir(self._attempt_root(project_id, task_id) / f"attempt{attempt:03d}")

    def _preview_dir(self, project_id: str, task_id: str) -> Path:
        return ensure_dir(self._ai_dir(project_id) / "previews" / task_id)

    def _preview_path(self, project_id: str, task_id: str, attempt: int) -> Path:
        return self._preview_dir(project_id, task_id) / f"attempt{attempt:03d}.preview.json"

    def _snapshot_context(self, project_id: str) -> dict[str, Any]:
        alignment_dir = self.config.project_alignment_dir(project_id)
        chapters_path = alignment_dir / "chapters.json"
        alignment_sha256 = None
        if chapters_path.is_file():
            alignment_sha256 = hashlib.sha256(chapters_path.read_bytes()).hexdigest()
        overlay_version = 0
        manual_path = alignment_dir / "overlay" / "manual.json"
        if manual_path.is_file():
            try:
                manual = read_json(manual_path)
                overlay_version = int(manual.get("version") or manual.get("overlay_version") or 0)
            except (OSError, ValueError, TypeError):
                overlay_version = 0
        versions: dict[str, Any] = {"source": None, "target": None}
        set_id = None
        with ProjectDatabase(self.config.project_db_path(project_id)) as db:
            for side in ("source", "target"):
                version = db.get_active_extraction_version(project_id, side)
                if version:
                    versions[side] = {
                        "version_id": version.get("version_id"),
                        "version_number": version.get("version_number"),
                        "result_sha256": version.get("result_sha256"),
                    }
            state = db.get_extraction_state(project_id, "source")
            set_id = (state or {}).get("active_set_id")
        return {
            "source_version": versions["source"],
            "target_version": versions["target"],
            "extraction_set_id": set_id,
            "alignment_sha256": alignment_sha256,
            "overlay_version": overlay_version,
        }

    @staticmethod
    def _snapshot_mismatch(
        saved: dict[str, Any] | None, current: dict[str, Any]
    ) -> str | None:
        if not saved:
            return None
        for key in (
            "alignment_sha256",
            "extraction_set_id",
            "overlay_version",
        ):
            if saved.get(key) != current.get(key):
                return f"{key} changed"
        for side in ("source", "target"):
            saved_version = (saved.get(f"{side}_version") or {}).get("version_id")
            current_version = (current.get(f"{side}_version") or {}).get("version_id")
            if saved_version != current_version:
                return f"{side} extraction version changed"
        return None

    def _record_attempt(
        self,
        project_id: str,
        task_id: str,
        attempt: int,
        *,
        status: str,
        provider_id: str,
        model: str | None,
        content: str | None = None,
        usage: Any = None,
        raw_response: Any = None,
        latency_ms: float | None = None,
        error: Any = None,
        validation: dict[str, Any] | None = None,
        prompt_sha256: str | None = None,
        http_status: int | None = None,
        request_started_at: str | None = None,
        attempt_type: str = "ORIGINAL",
        parent_attempt_id: str | None = None,
        preview_path: str | None = None,
        finish_reason: str | None = None,
        error_code: str | None = None,
        truncated: bool = False,
        streaming: bool = False,
        first_token_ms: float | None = None,
    ) -> dict[str, Any]:
        """Persist one provider attempt without overwriting earlier attempts."""

        attempt_dir = self._attempt_dir(project_id, task_id, attempt)
        saved_at = utc_now()
        usage_payload = usage.model_dump() if hasattr(usage, "model_dump") else usage
        usage_payload = usage_payload if isinstance(usage_payload, dict) else None
        choice = {}
        if isinstance(raw_response, dict):
            choices = raw_response.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                choice = choices[0]
        message = choice.get("message") if isinstance(choice, dict) else {}
        content_text = content if isinstance(content, str) else ""
        reasoning = message.get("reasoning_content") if isinstance(message, dict) else ""
        finish_reason = finish_reason or (
            choice.get("finish_reason") if isinstance(choice, dict) else None
        )
        error_summary = None
        if error is not None:
            error_summary = json.dumps(error, ensure_ascii=False)[:2000] if not isinstance(error, str) else error[:2000]
        response_payload = {
            "task_id": task_id,
            "attempt": attempt,
            "provider_id": provider_id,
            "model": model,
            "content": content if content is not None else None,
            "usage": usage_payload,
            "raw_response": raw_response,
            "latency_ms": latency_ms,
            "error": error if not isinstance(error, str) else {"message": error},
            "request_started_at": request_started_at,
            "response_saved_at": saved_at,
            "saved_at": saved_at,
            "prompt_sha256": prompt_sha256,
        }
        atomic_write_json(attempt_dir / "response.json", response_payload)
        meta = {
            "task_id": task_id,
            "attempt": attempt,
            "attempt_id": f"{task_id}:attempt{attempt:03d}",
            "parent_attempt_id": parent_attempt_id,
            "attempt_type": attempt_type,
            "status": status,
            "provider_id": provider_id,
            "model": model,
            "http_status": http_status,
            "finish_reason": finish_reason,
            "content_length": len(content_text),
            "content_bytes": len(content_text.encode("utf-8")),
            "reasoning_length": len(reasoning) if isinstance(reasoning, str) else 0,
            "usage": usage_payload,
            "usage_available": bool((usage_payload or {}).get("usage_available", False)),
            "streaming": streaming,
            "first_token_ms": first_token_ms,
            "truncated": truncated or finish_reason == "length",
            "error_code": error_code,
            "validation_status": (validation or {}).get("status")
            if validation and validation.get("status")
            else ("VALIDATED" if validation and validation.get("valid") else ("INVALID" if validation else None)),
            "validation_errors": (validation or {}).get("errors", []) if validation else [],
            "validation_warnings": (validation or {}).get("warnings", []) if validation else [],
            "rejected_suggestion_count": len((validation or {}).get("rejected", []))
            if validation
            else 0,
            "accepted_relation_count": len((validation or {}).get("relations", []))
            if validation
            else 0,
            "error_summary": error_summary,
            "response_path": str(attempt_dir / "response.json"),
            "preview_path": preview_path,
            "prompt_sha256": prompt_sha256,
            "request_started_at": request_started_at,
            "response_saved_at": saved_at,
            "saved_at": saved_at,
        }
        atomic_write_json(attempt_dir / "meta.json", meta)
        with self._task_lock:
            task = self._load_task(project_id, task_id)
            attempts = [
                item for item in task.get("attempts", []) if int(item.get("attempt", 0)) != attempt
            ]
            attempts.append(meta)
            task["attempts"] = sorted(attempts, key=lambda item: int(item.get("attempt", 0)))
            task["last_attempt_path"] = str(attempt_dir)
            atomic_write_json(self._task_path(project_id, task_id), task)
        return meta

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _paragraph_card(paragraph: dict[str, Any]) -> dict[str, Any]:
        return {
            "paragraph_id": paragraph["paragraph_id"],
            "chapter_id": paragraph.get("chapter_id"),
            "node_type": paragraph.get("node_type"),
            "ordinal": paragraph.get("ordinal"),
            "text": paragraph.get("normalized_text", paragraph.get("raw_text", "")),
        }

    @staticmethod
    def _is_candidate(group: dict[str, Any], threshold: float) -> bool:
        return (
            str(group.get("status")) in AI_CANDIDATE_STATUSES
            or len(group.get("source_paragraph_ids", [])) > 1
            or len(group.get("target_paragraph_ids", [])) > 1
            or float(group.get("confidence", 0.0)) < threshold
        )

    @staticmethod
    def _candidate_characters(
        candidate: dict[str, Any],
        source_paragraphs: dict[str, dict[str, Any]],
        target_paragraphs: dict[str, dict[str, Any]],
    ) -> int:
        return sum(
            len((source_paragraphs.get(pid) or {}).get("normalized_text", ""))
            for pid in candidate.get("source_paragraph_ids", [])
        ) + sum(
            len((target_paragraphs.get(pid) or {}).get("normalized_text", ""))
            for pid in candidate.get("target_paragraph_ids", [])
        )

    @classmethod
    def _plan_candidate_windows(
        cls,
        candidates: list[dict[str, Any]],
        source_paragraphs: dict[str, dict[str, Any]],
        target_paragraphs: dict[str, dict[str, Any]],
        *,
        groups_per_window: int,
        max_candidate_characters: int,
    ) -> list[tuple[list[dict[str, Any]], str, int]]:
        """Small structural batches; complex relations become singleton tasks."""

        windows: list[tuple[list[dict[str, Any]], str, int]] = []
        current: list[dict[str, Any]] = []
        current_chars = 0

        def flush(mode: str) -> None:
            nonlocal current, current_chars
            if current:
                windows.append((current, mode, current_chars))
                current = []
                current_chars = 0

        for candidate in candidates:
            characters = cls._candidate_characters(
                candidate, source_paragraphs, target_paragraphs
            )
            complex_group = (
                len(candidate.get("source_paragraph_ids", [])) > 1
                or len(candidate.get("target_paragraph_ids", [])) > 1
                or characters >= max_candidate_characters
            )
            if complex_group:
                flush("SMALL_BATCH")
                windows.append(([candidate], "SINGLETON_COMPLEX", characters))
                continue
            if current and (
                len(current) >= groups_per_window
                or current_chars + characters > max_candidate_characters
            ):
                flush("SMALL_BATCH")
            current.append(candidate)
            current_chars += characters
        flush("SMALL_BATCH")
        return windows

    def _load_plan(self, project_id: str) -> dict[str, Any] | None:
        path = self._plan_path(project_id)
        return read_json(path) if path.is_file() else None

    def _load_task(self, project_id: str, task_id: str) -> dict[str, Any]:
        path = self._task_path(project_id, task_id)
        with self._task_lock:
            if not path.is_file():
                raise AiAlignmentError(f"AI alignment task not found: {task_id}")
            return read_json(path)

    def _save_task(self, project_id: str, task: dict[str, Any]) -> None:
        with self._task_lock:
            atomic_write_json(self._task_path(project_id, task["task_id"]), task)

    def _set_status(self, project_id: str, task_id: str, status: str, **fields: Any) -> None:
        with self._task_lock:
            task = self._load_task(project_id, task_id)
            task["status"] = status
            task.update(fields)
            if status in {TASK_RUNNING, TASK_QUEUED}:
                task["process_id"] = os.getpid()
            self._save_task(project_id, task)

    def recover(self, project_id: str) -> None:
        """Mark tasks left running by a previous process as interruptible."""

        plans = [
            (self._load_plan(project_id), self._plan_path(project_id)),
            (self._load_scope_plan(project_id), self._scope_plan_path(project_id)),
        ]
        for plan, path in plans:
            if not plan:
                continue
            changed = False
            for item in plan.get("tasks", []):
                key = (project_id, item["task_id"])
                if key in self._active or key in self._queued:
                    continue
                task = self._load_task(project_id, item["task_id"])
                if task.get("status") in {
                    TASK_RUNNING,
                    TASK_QUEUED,
                    TASK_STREAMING,
                    TASK_VALIDATING,
                }:
                    if task.get("process_id") == os.getpid():
                        continue
                    task["status"] = TASK_INTERRUPTED
                    task["error"] = "interrupted by service restart"
                    self._save_task(project_id, task)
                    changed = True
            if changed:
                plan["updated_at"] = utc_now()
                atomic_write_json(path, plan)

    # ---------------------------------------------------------------- planning
    def plan(
        self,
        project_id: str,
        provider_id: str,
        *,
        prompt_id: str = "translation_audit.alignment",
        prompt_version: str = "1.0.0",
        max_task_tokens: int | None = None,
        confidence_threshold: float = 0.62,
        groups_per_window: int = 2,
        max_candidate_characters: int = 2_500,
    ) -> dict[str, Any]:
        if groups_per_window < 1:
            raise AiAlignmentError("groups_per_window must be positive")
        if max_candidate_characters < 200:
            raise AiAlignmentError("max_candidate_characters must be at least 200")
        self.projects.get_project(project_id)
        provider = self.providers.get(provider_id)
        project = self.projects.get_project(project_id)
        alignment_dir = self.config.project_alignment_dir(project_id)
        chapters_path = alignment_dir / "chapters.json"
        if not chapters_path.is_file():
            raise AiAlignmentError("run rule alignment before planning AI tasks")
        index = read_json(chapters_path)
        snapshot = self._snapshot_context(project_id)
        source_payload = self.extraction.load_extracted(project_id, "source")
        target_payload = self.extraction.load_extracted(project_id, "target")
        source_paragraphs = {
            str(item["paragraph_id"]): item
            for chapter in source_payload.get("chapters", [])
            for item in chapter.get("paragraphs", [])
        }
        target_paragraphs = {
            str(item["paragraph_id"]): item
            for chapter in target_payload.get("chapters", [])
            for item in chapter.get("paragraphs", [])
        }
        source_order = {
            str(item["paragraph_id"]): position
            for position, item in enumerate(source_paragraphs.values())
        }
        target_order = {
            str(item["paragraph_id"]): position
            for position, item in enumerate(target_paragraphs.values())
        }
        source_ids_by_chapter = {
            str(chapter["chapter_id"]): [
                str(item["paragraph_id"]) for item in chapter.get("paragraphs", [])
            ]
            for chapter in source_payload.get("chapters", [])
        }
        target_ids_by_chapter = {
            str(chapter["chapter_id"]): [
                str(item["paragraph_id"]) for item in chapter.get("paragraphs", [])
            ]
            for chapter in target_payload.get("chapters", [])
        }
        source_positions = {
            paragraph_id: (chapter_id, index)
            for chapter_id, ids in source_ids_by_chapter.items()
            for index, paragraph_id in enumerate(ids)
        }
        target_positions = {
            paragraph_id: (chapter_id, index)
            for chapter_id, ids in target_ids_by_chapter.items()
            for index, paragraph_id in enumerate(ids)
        }

        tasks: list[dict[str, Any]] = []
        for group in index.get("groups", []):
            chapter_id = group["chapter_id"]
            if not group.get("source_chapter_ids") or not group.get("target_chapter_ids"):
                continue
            paragraph_path = alignment_dir / "paragraphs" / f"{chapter_id}.json"
            if not paragraph_path.is_file():
                continue
            alignment = read_json(paragraph_path)
            candidates = [
                item
                for item in alignment.get("groups", [])
                if self._is_candidate(item, confidence_threshold)
            ]
            if not candidates:
                continue
            candidate_source_ids = [
                pid for item in candidates for pid in item["source_paragraph_ids"]
            ]
            candidate_target_ids = [
                pid for item in candidates for pid in item["target_paragraph_ids"]
            ]
            context_source_ids: list[str] = []
            context_target_ids: list[str] = []
            for item in candidates:
                for pid in item["source_paragraph_ids"]:
                    position = source_positions.get(pid)
                    if position is None:
                        continue
                    paragraph_chapter_id, paragraph_index = position
                    ids = source_ids_by_chapter.get(paragraph_chapter_id, [])
                    if paragraph_index > 0:
                        context_source_ids.append(ids[paragraph_index - 1])
                    if paragraph_index + 1 < len(ids):
                        context_source_ids.append(ids[paragraph_index + 1])
                for pid in item["target_paragraph_ids"]:
                    position = target_positions.get(pid)
                    if position is None:
                        continue
                    paragraph_chapter_id, paragraph_index = position
                    ids = target_ids_by_chapter.get(paragraph_chapter_id, [])
                    if paragraph_index > 0:
                        context_target_ids.append(ids[paragraph_index - 1])
                    if paragraph_index + 1 < len(ids):
                        context_target_ids.append(ids[paragraph_index + 1])
            source_ids = list(dict.fromkeys(candidate_source_ids))
            target_ids = list(dict.fromkeys(candidate_target_ids))
            context_source_ids = [
                pid for pid in dict.fromkeys(context_source_ids) if pid not in source_ids
            ][:6]
            context_target_ids = [
                pid for pid in dict.fromkeys(context_target_ids) if pid not in target_ids
            ][:6]

            # Small structural batches. Complex or long relations are always
            # isolated so one Candidate Group cannot truncate its neighbours.
            planned_windows = self._plan_candidate_windows(
                candidates,
                source_paragraphs,
                target_paragraphs,
                groups_per_window=groups_per_window,
                max_candidate_characters=max_candidate_characters,
            )
            if not planned_windows:
                continue

            for window_index, (window, grouping_mode, window_characters) in enumerate(
                planned_windows, start=1
            ):
                window_source_ids = list(
                    dict.fromkeys(pid for item in window for pid in item["source_paragraph_ids"])
                )
                window_target_ids = list(
                    dict.fromkeys(pid for item in window for pid in item["target_paragraph_ids"])
                )
                task_id = (
                    f"AIALIGN_{chapter_id}"
                    if len(planned_windows) == 1
                    else f"AIALIGN_{chapter_id}_W{window_index:03d}"
                )
                task_input = {
                    "schema_version": "1.0.0",
                    "task_id": task_id,
                    "project_id": project_id,
                    "project_name": project["name"],
                    "chapter_id": chapter_id,
                    "source_chapter_ids": list(group["source_chapter_ids"]),
                    "target_chapter_ids": list(group["target_chapter_ids"]),
                    "source_language": project.get("source_language") or "en",
                    "target_language": project.get("target_language") or "zh-CN",
                    "provider_id": provider_id,
                    "model": provider["model"],
                    "prompt_id": prompt_id,
                    "prompt_version": prompt_version,
                    "confidence_threshold": confidence_threshold,
                    "snapshot": snapshot,
                    "structural_window": {
                        "planner": "STRUCTURAL_GROUPS_V2",
                        "group_count": len(window),
                        "groups_per_window": groups_per_window,
                        "max_candidate_characters": max_candidate_characters,
                        "grouping_mode": grouping_mode,
                        "candidate_characters": window_characters,
                        "admission": "DIAGNOSTIC_ONLY",
                    },
                    "candidate_alignment_ids": [
                        item["alignment_id"] for item in window
                    ],
                    "candidate_groups": [
                        {
                            "alignment_id": item["alignment_id"],
                            "source_paragraph_ids": list(item["source_paragraph_ids"]),
                            "target_paragraph_ids": list(item["target_paragraph_ids"]),
                            "status": item["status"],
                            "confidence": item["confidence"],
                            "method": item.get("method"),
                        }
                        for item in window
                    ],
                    "source_paragraphs": [
                        self._paragraph_card(source_paragraphs[pid])
                        for pid in window_source_ids
                        if pid in source_paragraphs
                    ],
                    "target_paragraphs": [
                        self._paragraph_card(target_paragraphs[pid])
                        for pid in window_target_ids
                        if pid in target_paragraphs
                    ],
                    "context_source_paragraphs": [
                        self._paragraph_card(source_paragraphs[pid])
                        for pid in context_source_ids
                        if pid in source_paragraphs
                    ],
                    "context_target_paragraphs": [
                        self._paragraph_card(target_paragraphs[pid])
                        for pid in context_target_ids
                        if pid in target_paragraphs
                    ],
                }
                estimated = (
                    sum(
                        estimate_tokens(item["text"])
                        for item in task_input["source_paragraphs"]
                        + task_input["target_paragraphs"]
                        + task_input["context_source_paragraphs"]
                        + task_input["context_target_paragraphs"]
                    )
                    + 1200
                )
                task = {
                    "task_id": task_id,
                    "chapter_id": chapter_id,
                    "status": TASK_PENDING,
                    "attempt": 0,
                    "estimated_input_tokens": estimated,
                    "candidate_group_count": len(window),
                    "candidate_alignment_ids": list(
                        task_input["candidate_alignment_ids"]
                    ),
                    "parent_task_id": None,
                    "replan_depth": 0,
                    "source_paragraph_count": len(task_input["source_paragraphs"]),
                    "target_paragraph_count": len(task_input["target_paragraphs"]),
                    "provider_id": provider_id,
                    "model": provider["model"],
                    "prompt_id": prompt_id,
                    "prompt_version": prompt_version,
                    "created_at": utc_now(),
                    "started_at": None,
                    "finished_at": None,
                    "error": None,
                    "usage": None,
                    "raw_path": None,
                    "result_path": None,
                    "input": task_input,
                }
                self._save_task(project_id, task)
                tasks.append(task)

        plan = {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "generated_at": utc_now(),
            "updated_at": utc_now(),
            "provider_id": provider_id,
            "model": provider["model"],
            "prompt_id": prompt_id,
            "prompt_version": prompt_version,
            "confidence_threshold": confidence_threshold,
            "snapshot": snapshot,
            "planner": {
                "engine": "STRUCTURAL_GROUPS_V2",
                "groups_per_window": groups_per_window,
                "max_candidate_characters": max_candidate_characters,
                "complex_group_mode": "SINGLETON",
                "admission": "DIAGNOSTIC_ONLY",
                "max_task_tokens_deprecated": max_task_tokens,
            },
            "task_count": len(tasks),
            "estimated_input_tokens": sum(
                task["estimated_input_tokens"] for task in tasks
            ),
            "candidate_group_count": sum(
                task["candidate_group_count"] for task in tasks
            ),
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "chapter_id": task["chapter_id"],
                    "status": task["status"],
                    "estimated_input_tokens": task["estimated_input_tokens"],
                    "candidate_group_count": task["candidate_group_count"],
                }
                for task in tasks
            ],
        }
        atomic_write_json(self._plan_path(project_id), plan)
        log_event(
            "INFO",
            "alignment.ai.planned",
            "AI alignment tasks planned",
            project_id=project_id,
            stage="alignment",
            provider_id=provider_id,
            model=provider["model"],
            details={
                "task_count": plan["task_count"],
                "candidate_group_count": plan["candidate_group_count"],
                "estimated_input_tokens": plan["estimated_input_tokens"],
            },
        )
        return plan

    # ---------------------------------------------------------------- scoped re-align
    def _scope_plan_path(self, project_id: str) -> Path:
        return self._ai_dir(project_id) / "scope_plan.json"

    def _load_scope_plan(self, project_id: str) -> dict[str, Any] | None:
        path = self._scope_plan_path(project_id)
        return read_json(path) if path.is_file() else None

    @staticmethod
    def _dedupe_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for card in cards:
            paragraph_id = card.get("paragraph_id")
            if paragraph_id and paragraph_id not in seen:
                seen.add(paragraph_id)
                result.append(card)
        return result

    def plan_scope(
        self,
        project_id: str,
        provider_id: str,
        *,
        chapter_ids: list[str] | None = None,
        alignment_ids: list[str] | None = None,
        source_paragraph_ids: list[str] | None = None,
        target_paragraph_ids: list[str] | None = None,
        include_unresolved: bool = False,
        include_low_confidence: bool = False,
        confidence_threshold: float = 0.62,
        max_candidates_per_task: int = 2,
        prompt_id: str = "translation_audit.alignment",
        prompt_version: str = "1.0.0",
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        provider = self.providers.get(provider_id)
        project = self.projects.get_project(project_id)
        snapshot = self._snapshot_context(project_id)
        base_view = self.alignment_editor.view(project_id, chapter_id=None, limit=1)
        all_chapters = [item["chapter_id"] for item in base_view["chapters"]]
        selected_chapters = list(chapter_ids or all_chapters)
        wanted = set(alignment_ids or [])
        source_filter = set(source_paragraph_ids or [])
        target_filter = set(target_paragraph_ids or [])
        tasks: list[dict[str, Any]] = []
        for chapter_id in selected_chapters:
            view = self.alignment_editor.view(project_id, chapter_id, limit=500)
            relations = view["relations"]
            candidates: list[dict[str, Any]] = []
            for relation in relations:
                if relation["locked"]:
                    continue
                if wanted and relation["alignment_id"] not in wanted:
                    continue
                if source_filter and not (
                    set(relation["source_paragraph_ids"]) & source_filter
                ):
                    continue
                if target_filter and not (
                    set(relation["target_paragraph_ids"]) & target_filter
                ):
                    continue
                if include_unresolved and relation["status"] != "UNRESOLVED":
                    continue
                if include_low_confidence and float(relation["confidence"]) >= confidence_threshold:
                    continue
                candidates.append(relation)
            locked = [relation for relation in relations if relation["locked"]]
            if not candidates:
                continue
            for index in range(0, len(candidates), max_candidates_per_task):
                chunk = candidates[index : index + max_candidates_per_task]
                task_id = (
                    f"AIREALIGN_{chapter_id}_W"
                    f"{index // max_candidates_per_task + 1:03d}"
                )
                source_cards = self._dedupe_cards(
                    [
                        card
                        for relation in [*chunk, *locked]
                        for card in relation["source_paragraphs"]
                    ]
                )
                target_cards = self._dedupe_cards(
                    [
                        card
                        for relation in [*chunk, *locked]
                        for card in relation["target_paragraphs"]
                    ]
                )
                task_input = {
                    "schema_version": "1.0.0",
                    "task_id": task_id,
                    "project_id": project_id,
                    "project_name": project["name"],
                    "chapter_id": chapter_id,
                    "source_chapter_ids": view["chapter"]["source_chapter_ids"],
                    "target_chapter_ids": view["chapter"]["target_chapter_ids"],
                    "source_language": project.get("source_language") or "en",
                    "target_language": project.get("target_language") or "zh-CN",
                    "provider_id": provider_id,
                    "model": provider["model"],
                    "prompt_id": prompt_id,
                    "prompt_version": prompt_version,
                    "mode": "REALIGN_SCOPE",
                    "snapshot": snapshot,
                    "structural_window": {
                        "planner": "STRUCTURAL_GROUPS_V2",
                        "group_count": len(chunk),
                        "groups_per_window": max_candidates_per_task,
                        "grouping_mode": "SCOPE_BATCH",
                        "admission": "DIAGNOSTIC_ONLY",
                    },
                    "scope": {
                        "chapter_ids": [chapter_id],
                        "alignment_ids": [
                            relation["alignment_id"] for relation in chunk
                        ],
                        "source_paragraph_ids": sorted(source_filter),
                        "target_paragraph_ids": sorted(target_filter),
                        "include_unresolved": include_unresolved,
                        "include_low_confidence": include_low_confidence,
                        "confidence_threshold": confidence_threshold,
                    },
                    "candidate_alignment_ids": [
                        relation["alignment_id"] for relation in chunk
                    ],
                    "candidate_groups": [
                        {
                            "alignment_id": relation["alignment_id"],
                            "source_paragraph_ids": list(
                                relation["source_paragraph_ids"]
                            ),
                            "target_paragraph_ids": list(
                                relation["target_paragraph_ids"]
                            ),
                            "status": relation["status"],
                            "confidence": relation["confidence"],
                            "method": relation["method"],
                        }
                        for relation in chunk
                    ],
                    "locked_relations": [
                        {
                            "alignment_id": relation["alignment_id"],
                            "source_paragraph_ids": list(
                                relation["source_paragraph_ids"]
                            ),
                            "target_paragraph_ids": list(
                                relation["target_paragraph_ids"]
                            ),
                            "status": relation["status"],
                            "confidence": relation["confidence"],
                        }
                        for relation in locked
                    ],
                    "source_paragraphs": source_cards,
                    "target_paragraphs": target_cards,
                    "context_source_paragraphs": [],
                    "context_target_paragraphs": [],
                }
                estimated = (
                    sum(
                        estimate_tokens(card["text"])
                        for card in source_cards + target_cards
                    )
                    + 1200
                )
                task = {
                    "task_id": task_id,
                    "chapter_id": chapter_id,
                    "status": TASK_PENDING,
                    "attempt": 0,
                    "estimated_input_tokens": estimated,
                    "candidate_group_count": len(chunk),
                    "source_paragraph_count": len(source_cards),
                    "target_paragraph_count": len(target_cards),
                    "provider_id": provider_id,
                    "model": provider["model"],
                    "prompt_id": prompt_id,
                    "prompt_version": prompt_version,
                    "created_at": utc_now(),
                    "started_at": None,
                    "finished_at": None,
                    "error": None,
                    "usage": None,
                    "raw_path": None,
                    "result_path": None,
                    "mode": "REALIGN_SCOPE",
                    "input": task_input,
                }
                self._save_task(project_id, task)
                tasks.append(task)
        plan = {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "generated_at": utc_now(),
            "updated_at": utc_now(),
            "provider_id": provider_id,
            "model": provider["model"],
            "prompt_id": prompt_id,
            "prompt_version": prompt_version,
            "mode": "REALIGN_SCOPE",
            "task_count": len(tasks),
            "candidate_group_count": sum(
                task["candidate_group_count"] for task in tasks
            ),
            "estimated_input_tokens": sum(
                task["estimated_input_tokens"] for task in tasks
            ),
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "chapter_id": task["chapter_id"],
                    "status": task["status"],
                    "estimated_input_tokens": task["estimated_input_tokens"],
                    "candidate_group_count": task["candidate_group_count"],
                }
                for task in tasks
            ],
        }
        atomic_write_json(self._scope_plan_path(project_id), plan)
        log_event(
            "INFO",
            "alignment.ai.realign.planned",
            "Scoped AI re-alignment planned",
            project_id=project_id,
            stage="alignment",
            provider_id=provider_id,
            model=provider["model"],
            details={
                "task_count": plan["task_count"],
                "candidate_group_count": plan["candidate_group_count"],
                "estimated_input_tokens": plan["estimated_input_tokens"],
            },
        )
        return plan

    def run_scope(
        self,
        project_id: str,
        provider_id: str,
        *,
        task_ids: list[str] | None = None,
        prompt_id: str = "translation_audit.alignment",
        prompt_version: str = "1.0.0",
        max_attempts: int = 2,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> dict[str, Any]:
        effective_concurrency = min(
            self.max_concurrency, validate_concurrency(concurrency)
        )
        self.projects.get_project(project_id)
        self.recover(project_id)
        plan = self._load_scope_plan(project_id)
        if not plan:
            raise AiAlignmentError("plan a scoped AI re-alignment first")
        selected = task_ids or [
            item["task_id"]
            for item in plan.get("tasks", [])
            if item.get("status") in {TASK_PENDING, TASK_FAILED, TASK_INTERRUPTED}
        ]
        plan["last_concurrency"] = effective_concurrency
        plan["updated_at"] = utc_now()
        atomic_write_json(
            self._scope_plan_path(project_id)
            if plan.get("mode") == "REALIGN_SCOPE"
            else self._plan_path(project_id),
            plan,
        )
        self._ensure_workers(effective_concurrency)
        for task_id in selected:
            task = self._load_task(project_id, task_id)
            if task.get("status") in {
                TASK_SUCCEEDED,
                TASK_PARTIALLY_COMPLETED,
                TASK_CANCELLED,
            }:
                continue
            self._set_status(project_id, task_id, TASK_QUEUED)
            self._queued.add((project_id, task_id))
            self._queue.put(
                (
                    project_id,
                    task_id,
                    provider_id,
                    prompt_id,
                    prompt_version,
                    max(1, max_attempts),
                )
            )
        log_event(
            "INFO",
            "alignment.ai.realign.started",
            "Scoped AI re-alignment started",
            project_id=project_id,
            stage="alignment",
            provider_id=provider_id,
            details={"task_ids": selected},
        )
        return self.scope_status(project_id)

    def scope_status(self, project_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        self.recover(project_id)
        plan = self._load_scope_plan(project_id)
        if not plan:
            return {
                "project_id": project_id,
                "status": "NOT_PLANNED",
                "task_count": 0,
                "tasks": [],
                "usage": {"usage_available": False},
            }
        tasks = [self._load_task(project_id, item["task_id"]) for item in plan["tasks"]]
        counts: dict[str, int] = {}
        for task in tasks:
            counts[task["status"]] = counts.get(task["status"], 0) + 1
        input_tokens = sum(
            int((task.get("usage") or {}).get("input_tokens") or 0) for task in tasks
        )
        output_tokens = sum(
            int((task.get("usage") or {}).get("output_tokens") or 0) for task in tasks
        )
        total_tokens = sum(
            int((task.get("usage") or {}).get("total_tokens") or 0) for task in tasks
        )
        if (
            counts.get(TASK_RUNNING)
            or counts.get(TASK_QUEUED)
            or counts.get(TASK_STREAMING)
            or counts.get(TASK_VALIDATING)
        ):
            status = "RUNNING"
        elif counts.get(TASK_FAILED):
            status = (
                "PARTIAL_FAILURE"
                if counts.get(TASK_SUCCEEDED) or counts.get(TASK_PARTIALLY_COMPLETED)
                else "FAILED"
            )
        elif counts.get(TASK_NEEDS_REPLAN):
            status = (
                "PARTIAL_FAILURE"
                if counts.get(TASK_SUCCEEDED) or counts.get(TASK_PARTIALLY_COMPLETED)
                else "NEEDS_REPLAN"
            )
        elif counts.get(TASK_PARTIALLY_COMPLETED):
            status = "PARTIAL_SUCCESS"
        elif tasks and all(task["status"] == TASK_SUCCEEDED for task in tasks):
            status = "SUCCEEDED"
        elif counts.get(TASK_STALE) and not (
            counts.get(TASK_SUCCEEDED) or counts.get(TASK_PARTIALLY_COMPLETED)
        ):
            status = "STALE"
        elif counts.get(TASK_CANCELLED):
            status = "CANCELLED"
        elif counts.get(TASK_INTERRUPTED):
            status = "INTERRUPTED"
        else:
            status = "PENDING"
        return {
            "project_id": project_id,
            "status": status,
            "mode": "REALIGN_SCOPE",
            "provider_id": plan.get("provider_id"),
            "model": plan.get("model"),
            "prompt_id": plan.get("prompt_id"),
            "prompt_version": plan.get("prompt_version"),
            "task_count": len(tasks),
            "estimated_input_tokens": plan.get("estimated_input_tokens", 0),
            "candidate_group_count": plan.get("candidate_group_count", 0),
            "saved_suggestion_count": sum(
                int(task.get("accepted_relation_count") or 0) for task in tasks
            ),
            "snapshot": plan.get("snapshot"),
            "planner": plan.get("planner"),
            "effective_concurrency": stored_concurrency(
                plan.get("last_concurrency"), default=DEFAULT_CONCURRENCY
            ),
            "current_concurrency": len(self._active),
            "peak_concurrency": self._peak_active,
            "counts": counts,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
                "usage_available": any(
                    bool((task.get("usage") or {}).get("usage_available"))
                    for task in tasks
                ),
                "cost_estimate": None,
            },
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "chapter_id": task["chapter_id"],
                    "status": task["status"],
                    "attempt": task.get("attempt", 0),
                    "estimated_input_tokens": task.get("estimated_input_tokens", 0),
                    "candidate_group_count": task.get("candidate_group_count", 0),
                    "candidate_alignment_ids": task.get("candidate_alignment_ids")
                    or list(
                        (task.get("input") or {}).get("candidate_alignment_ids")
                        or []
                    ),
                    "structural_window": (task.get("input") or {}).get(
                        "structural_window"
                    ),
                    "parent_task_id": task.get("parent_task_id"),
                    "replan_depth": task.get("replan_depth", 0),
                    "process_id": task.get("process_id"),
                    "started_at": task.get("started_at"),
                    "finished_at": task.get("finished_at"),
                    "error": task.get("error"),
                    "error_code": task.get("error_code"),
                    "finish_reason": task.get("finish_reason"),
                    "truncated": task.get("truncated", False),
                    "streaming": task.get("streaming", False),
                    "first_token_ms": task.get("first_token_ms"),
                    "preview_path": task.get("preview_path"),
                    "accepted_relation_count": task.get("accepted_relation_count", 0),
                    "rejected_suggestion_count": task.get(
                        "rejected_suggestion_count", 0
                    ),
                    "attempts": task.get("attempts", []),
                    "usage": task.get("usage"),
                    "result_path": task.get("result_path"),
                }
                for task in tasks
            ],
        }

    def suggestions(self, project_id: str, task_id: str) -> dict[str, Any]:
        task = self._load_task(project_id, task_id)
        path = self._validated_path(project_id, task_id)
        if not path.is_file():
            return {
                "task_id": task_id,
                "chapter_id": task.get("chapter_id"),
                "status": task.get("status"),
                "relations": [],
                "unresolved": [],
                "usage": task.get("usage"),
            }
        payload = read_json(path)
        return {
            "task_id": task_id,
            "chapter_id": payload.get("chapter_id"),
            "status": task.get("status"),
            "model": payload.get("model"),
            "prompt_id": payload.get("prompt_id"),
            "prompt_version": payload.get("prompt_version"),
            "relations": payload.get("relations", []),
            "unresolved": payload.get("unresolved", []),
            "notes": payload.get("notes", []),
            "usage": payload.get("usage"),
            "validated_at": payload.get("validated_at"),
        }

    def accept_scope(
        self, project_id: str, task_id: str, alignment_ids: list[str] | None = None
    ) -> dict[str, Any]:
        result = self.alignment_editor.accept_suggestions(
            project_id, task_id, alignment_ids
        )
        log_event(
            "INFO",
            "alignment.ai.suggestions.accepted",
            "AI alignment suggestions accepted",
            project_id=project_id,
            task_id=task_id,
            stage="alignment",
            details={
                "accepted": result.get("accepted"),
                "skipped": result.get("skipped"),
                "conflicts": result.get("conflicts"),
            },
        )
        return result

    def reject_scope(
        self, project_id: str, task_id: str, alignment_ids: list[str] | None = None
    ) -> dict[str, Any]:
        result = self.alignment_editor.reject_suggestions(
            project_id, task_id, alignment_ids
        )
        log_event(
            "INFO",
            "alignment.ai.suggestions.rejected",
            "AI alignment suggestions rejected",
            project_id=project_id,
            task_id=task_id,
            stage="alignment",
            details={"rejected": result.get("rejected")},
        )
        return result

    # ---------------------------------------------------------------- execution
    def _ensure_workers(self, concurrency: int) -> None:
        desired = min(self.max_concurrency, validate_concurrency(concurrency))
        with self._lock:
            self._effective_concurrency = desired
            self._stop.clear()
            alive = [thread for thread in self._threads if thread.is_alive()]
            self._threads = alive
            while len(alive) < desired:
                thread = threading.Thread(
                    target=self._loop,
                    name=f"ai-alignment-worker-{len(alive) + 1}",
                    daemon=True,
                )
                thread.start()
                alive.append(thread)
            self._threads = alive

    def _claim_task(self, project_id: str, task_id: str) -> dict[str, Any] | None:
        """Atomically claim one queued task so two workers cannot run it."""

        with self._task_lock:
            task = self._load_task(project_id, task_id)
            if task.get("status") not in {TASK_QUEUED, TASK_PENDING}:
                return None
            task["status"] = TASK_RUNNING
            task["process_id"] = os.getpid()
            task["started_at"] = utc_now()
            task["error"] = None
            atomic_write_json(self._task_path(project_id, task_id), task)
            return task

    def _loop(self) -> None:
        while not self._stop.is_set():
            item = self._queue.get()
            try:
                if item is None:
                    return
                project_id, task_id, provider_id, prompt_id, prompt_version, max_attempts = item
                self._queued.discard((project_id, task_id))
                if project_id in self._cancelled:
                    self._set_status(project_id, task_id, TASK_CANCELLED)
                    continue
                with self._lock:
                    while (
                        not self._stop.is_set()
                        and len(self._active) >= self._effective_concurrency
                    ):
                        self._lock.wait(timeout=0.5)
                    if self._stop.is_set():
                        return
                task = self._claim_task(project_id, task_id)
                if task is None:
                    continue
                with self._lock:
                    self._active.add((project_id, task_id))
                    self._peak_active = max(self._peak_active, len(self._active))
                try:
                    self._execute(project_id, task, provider_id, prompt_id, prompt_version)
                except Exception as exc:
                    # Reload the task: _execute persists the incremented attempt.
                    latest = self._load_task(project_id, task_id)
                    attempt = int(latest.get("attempt", 0))
                    error_code = getattr(exc, "code", None) or getattr(
                        exc, "error_code", None
                    )
                    if isinstance(exc, ProviderRateLimitError):
                        self._apply_rate_limit(exc, attempt)
                    if isinstance(exc, AiAlignmentStaleError):
                        self._set_status(
                            project_id,
                            task_id,
                            TASK_NEEDS_REPLAN,
                            error=str(exc),
                            error_code="ALIGNMENT_SNAPSHOT_STALE",
                            finished_at=utc_now(),
                        )
                        continue
                    if isinstance(exc, ProviderOutputTruncatedError):
                        replanned = self._replan_truncated_task(
                            project_id,
                            latest,
                            provider_id=provider_id,
                            prompt_id=prompt_id,
                            prompt_version=prompt_version,
                            max_attempts=max_attempts,
                        )
                        if replanned:
                            for child_id in replanned:
                                self._queued.add((project_id, child_id))
                                self._queue.put(
                                    (
                                        project_id,
                                        child_id,
                                        provider_id,
                                        prompt_id,
                                        prompt_version,
                                        max_attempts,
                                    )
                                )
                            log_event(
                                "WARNING",
                                "alignment.ai.task.replanned",
                                "Truncated alignment task split into smaller tasks",
                                project_id=project_id,
                                task_id=task_id,
                                stage="alignment",
                                details={"children": replanned},
                            )
                            continue
                        self._set_status(
                            project_id,
                            task_id,
                            TASK_NEEDS_REPLAN,
                            error=f"{type(exc).__name__}: {exc}",
                            error_code=error_code,
                            finished_at=utc_now(),
                        )
                        continue
                    if attempt < max_attempts and project_id not in self._cancelled:
                        delay = self._retry_delay(exc, attempt)
                        self._set_status(
                            project_id,
                            task_id,
                            TASK_QUEUED,
                            error=f"{type(exc).__name__}: {exc}",
                            error_code=error_code,
                        )
                        log_event(
                            "WARNING",
                            "alignment.ai.task.retrying",
                            "AI alignment task failed; retrying",
                            project_id=project_id,
                            task_id=task_id,
                            stage="alignment",
                            error_type=type(exc).__name__,
                            retry_count=attempt,
                            details={"delay_seconds": delay},
                        )
                        time.sleep(delay)
                        self._queue.put(item)
                    else:
                        self._set_status(
                            project_id,
                            task_id,
                            TASK_FAILED,
                            error=f"{type(exc).__name__}: {exc}",
                            error_code=error_code,
                            finished_at=utc_now(),
                        )
                        log_event(
                            "ERROR",
                            "alignment.ai.task.failed",
                            "AI alignment task failed",
                            project_id=project_id,
                            task_id=task_id,
                            stage="alignment",
                            error_type=type(exc).__name__,
                            retry_count=attempt,
                        )
                finally:
                    with self._lock:
                        self._active.discard((project_id, task_id))
                        self._lock.notify_all()
            finally:
                self._queue.task_done()
                with self._lock:
                    self._lock.notify_all()

    def _retry_delay(self, exc: Exception, attempt: int) -> float:
        retry_after = None
        details = getattr(exc, "details", None)
        if isinstance(details, dict):
            retry_after = details.get("retry_after") or details.get("retry_after_seconds")
        try:
            if retry_after is not None:
                return max(0.0, min(60.0, float(retry_after)))
        except (TypeError, ValueError):
            pass
        return min(30.0, 2.0 ** max(1, attempt))

    def _apply_rate_limit(self, exc: Exception, attempt: int) -> None:
        delay = self._retry_delay(exc, attempt)
        with self._lock:
            self._throttle_until = max(self._throttle_until, time.time() + delay)

    def _wait_for_provider_slot(self) -> None:
        while True:
            with self._lock:
                remaining = self._throttle_until - time.time()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 1.0))

    def _replan_truncated_task(
        self,
        project_id: str,
        task: dict[str, Any],
        *,
        provider_id: str,
        prompt_id: str,
        prompt_version: str,
        max_attempts: int,
    ) -> list[str]:
        if int(task.get("candidate_group_count") or 0) <= 1:
            return []
        if int(task.get("replan_depth") or 0) >= 2:
            return []
        groups = list(task.get("input", {}).get("candidate_groups") or [])
        if len(groups) <= 1:
            return []
        parent_id = task["task_id"]
        plan = self._load_plan(project_id)
        if plan is None:
            return []
        plan_tasks = list(plan.get("tasks") or [])
        existing = {item.get("task_id") for item in plan_tasks}
        children: list[str] = []
        for index, candidate in enumerate(groups, start=1):
            child_id = f"{parent_id}_G{index:02d}"
            if child_id in existing:
                continue
            child_input = json.loads(json.dumps(task["input"]))
            child_input["task_id"] = child_id
            child_input["candidate_alignment_ids"] = [candidate["alignment_id"]]
            child_input["candidate_groups"] = [candidate]
            wanted_source = set(candidate.get("source_paragraph_ids") or [])
            wanted_target = set(candidate.get("target_paragraph_ids") or [])
            child_input["source_paragraphs"] = [
                item
                for item in child_input.get("source_paragraphs", [])
                if item.get("paragraph_id") in wanted_source
            ]
            child_input["target_paragraphs"] = [
                item
                for item in child_input.get("target_paragraphs", [])
                if item.get("paragraph_id") in wanted_target
            ]
            child_input["structural_window"] = {
                **(child_input.get("structural_window") or {}),
                "grouping_mode": "SINGLETON_REPLAN",
                "group_count": 1,
                "parent_task_id": parent_id,
            }
            child = {
                **{
                    key: task.get(key)
                    for key in (
                        "chapter_id",
                        "provider_id",
                        "model",
                        "prompt_id",
                        "prompt_version",
                        "created_at",
                    )
                },
                "task_id": child_id,
                "status": TASK_PENDING,
                "attempt": 0,
                "candidate_group_count": 1,
                "candidate_alignment_ids": [candidate["alignment_id"]],
                "parent_task_id": parent_id,
                "replan_depth": int(task.get("replan_depth") or 0) + 1,
                "source_paragraph_count": len(child_input["source_paragraphs"]),
                "target_paragraph_count": len(child_input["target_paragraphs"]),
                "estimated_input_tokens": task.get("estimated_input_tokens"),
                "started_at": None,
                "finished_at": None,
                "error": None,
                "usage": None,
                "raw_path": None,
                "result_path": None,
                "input": child_input,
            }
            child["provider_id"] = provider_id
            child["prompt_id"] = prompt_id
            child["prompt_version"] = prompt_version
            self._save_task(project_id, child)
            plan_tasks.append(
                {
                    "task_id": child_id,
                    "chapter_id": child["chapter_id"],
                    "status": TASK_PENDING,
                    "estimated_input_tokens": child["estimated_input_tokens"],
                    "candidate_group_count": 1,
                    "parent_task_id": parent_id,
                    "replan_depth": child["replan_depth"],
                }
            )
            children.append(child_id)
        if children:
            plan["tasks"] = plan_tasks
            plan["updated_at"] = utc_now()
            plan["replanned_tasks"] = int(plan.get("replanned_tasks") or 0) + len(children)
            atomic_write_json(self._plan_path(project_id), plan)
            self._set_status(
                project_id,
                parent_id,
                TASK_NEEDS_REPLAN,
                error="OUTPUT_TRUNCATED: task split into singleton candidate groups",
                error_code="OUTPUT_TRUNCATED",
                finished_at=utc_now(),
            )
        return children

    def _execute(
        self,
        project_id: str,
        task: dict[str, Any],
        provider_id: str,
        prompt_id: str,
        prompt_version: str,
    ) -> None:
        task_id = task["task_id"]
        attempt = int(task.get("attempt", 0)) + 1
        task = self._load_task(project_id, task_id)
        current_snapshot = self._snapshot_context(project_id)
        mismatch = self._snapshot_mismatch(
            task.get("input", {}).get("snapshot"), current_snapshot
        )
        if mismatch:
            self._set_status(
                project_id,
                task_id,
                TASK_NEEDS_REPLAN,
                error=f"STALE_SNAPSHOT: {mismatch}",
                error_code="ALIGNMENT_SNAPSHOT_STALE",
                finished_at=utc_now(),
            )
            raise AiAlignmentStaleError(f"alignment snapshot is stale: {mismatch}")

        self._set_status(
            project_id,
            task_id,
            TASK_RUNNING,
            attempt=attempt,
            started_at=utc_now(),
            error=None,
            error_code=None,
        )
        task = self._load_task(project_id, task_id)
        rendered = self.prompts.render(
            prompt_id,
            {"task_json": json.dumps(task["input"], ensure_ascii=False, indent=2)},
            version=prompt_version,
        )
        messages = [
            {"role": "system", "content": rendered.content},
            {"role": "user", "content": "Return the required JSON object now."},
        ]
        provider = self.providers.build_provider(provider_id)
        supports_stream = bool(getattr(provider, "streaming_supported", False))
        preview_path = self._preview_path(project_id, task_id, attempt)
        preview = AlignmentPreviewWriter(
            preview_path,
            task_id=task_id,
            attempt=attempt,
            streaming=supports_stream,
        )
        started = time.perf_counter()
        request_started_at = utc_now()
        log_event(
            "INFO",
            "provider.request.started",
            "Provider request started",
            project_id=project_id,
            task_id=task_id,
            stage="provider",
            provider_id=provider_id,
            model=task.get("model"),
            chapter_id=task.get("chapter_id"),
            details={"streaming": supports_stream},
        )
        chunks: list[str] = []
        first_delta = [True]

        def on_delta(text: str) -> None:
            if not text:
                return
            chunks.append(text)
            preview.mark_first_token()
            if first_delta[0]:
                first_delta[0] = False
                self._set_status(
                    project_id,
                    task_id,
                    TASK_STREAMING,
                    first_token_at=preview.first_token_at,
                    first_token_ms=preview.first_token_ms,
                )
            preview.update(
                "".join(chunks),
                phase="STREAMING",
                complete=False,
                extra={"preview_path": str(preview_path)},
            )

        try:
            self._wait_for_provider_slot()
            if supports_stream:
                result = provider.stream_chat(
                    messages,
                    response_format="json",
                    on_delta=on_delta,
                )
                preview.update(
                    result.content or "",
                    phase="PROVIDER_COMPLETE",
                    complete=False,
                    extra={
                        "finish_reason": getattr(result, "finish_reason", None),
                        "truncated": bool(getattr(result, "truncated", False)),
                    },
                    force=True,
                )
            else:
                result = provider.chat(messages, response_format="json")
                preview.update(
                    result.content or "",
                    phase="NON_STREAMING",
                    complete=False,
                    extra={"non_streaming": True},
                    force=True,
                )
        except ProviderError as exc:
            context = provider_error_context(exc)
            error_code = getattr(exc, "code", "PROVIDER_ERROR")
            preview.update(
                "".join(chunks),
                phase="FAILED",
                complete=True,
                extra={
                    "error_code": error_code,
                    "error_type": type(exc).__name__,
                    "error_message": str(exc),
                },
                force=True,
            )
            error_path = self._raw_path(project_id, task_id).with_name(
                f"{task_id}.error.json"
            )
            atomic_write_json(
                error_path,
                {
                    "task_id": task_id,
                    "project_id": project_id,
                    "chapter_id": task.get("chapter_id"),
                    "provider_id": provider_id,
                    "model": task.get("model"),
                    "error_type": type(exc).__name__,
                    "code": error_code,
                    "message": str(exc),
                    "attempt": attempt,
                    "streaming": supports_stream,
                    "first_token_ms": preview.first_token_ms,
                    "sanitized_response": context,
                    "saved_at": utc_now(),
                },
            )
            log_event(
                "ERROR",
                "provider.request.failed",
                "Provider request failed",
                project_id=project_id,
                task_id=task_id,
                stage="provider",
                provider_id=provider_id,
                model=task.get("model"),
                chapter_id=task.get("chapter_id"),
                error_type=type(exc).__name__,
                retry_count=max(0, attempt - 1),
                details={
                    "code": error_code,
                    "message": str(exc),
                    "streaming": supports_stream,
                    "sanitized_response": context,
                },
            )
            self._record_attempt(
                project_id,
                task_id,
                attempt,
                status="FAILED",
                provider_id=provider_id,
                model=task.get("model"),
                usage=context.get("usage") if isinstance(context, dict) else None,
                raw_response=context.get("raw_response") if isinstance(context, dict) else None,
                error=context,
                prompt_sha256=rendered.content_sha256,
                request_started_at=request_started_at,
                preview_path=str(preview_path),
                finish_reason=(context.get("finish_reason") if isinstance(context, dict) else None),
                error_code=error_code,
                truncated=error_code == "OUTPUT_TRUNCATED",
                streaming=supports_stream,
                first_token_ms=preview.first_token_ms,
            )
            raise
        else:
            duration_ms = (time.perf_counter() - started) * 1000
            log_event(
                "INFO",
                "provider.request.completed",
                "Provider request completed",
                project_id=project_id,
                task_id=task_id,
                stage="provider",
                provider_id=provider_id,
                model=result.model,
                chapter_id=task.get("chapter_id"),
                duration_ms=round(duration_ms, 2),
                details={
                    "usage": result.usage.model_dump(),
                    "usage_available": result.usage.usage_available,
                    "streaming": supports_stream,
                    "first_token_ms": preview.first_token_ms,
                },
            )
            if project_id in self._cancelled:
                preview.update(
                    result.content or "",
                    phase="CANCELLED",
                    complete=True,
                    extra={"cancelled_after_provider_response": True},
                    force=True,
                )
                self._record_attempt(
                    project_id,
                    task_id,
                    attempt,
                    status="CANCELLED",
                    provider_id=provider_id,
                    model=result.model,
                    content=result.content,
                    usage=result.usage,
                    raw_response=result.raw_response,
                    latency_ms=result.latency_ms,
                    prompt_sha256=rendered.content_sha256,
                    http_status=200,
                    request_started_at=request_started_at,
                    preview_path=str(preview_path),
                    finish_reason=getattr(result, "finish_reason", None),
                    truncated=bool(getattr(result, "truncated", False)),
                    streaming=supports_stream,
                    first_token_ms=preview.first_token_ms,
                )
                self._set_status(
                    project_id,
                    task_id,
                    TASK_CANCELLED,
                    finished_at=utc_now(),
                    error="cancelled after provider response",
                    preview_path=str(preview_path),
                    usage=result.usage.model_dump(),
                )
                return
            raw_path = self._raw_path(project_id, task_id)
            atomic_write_json(
                raw_path,
                {
                    "task_id": task_id,
                    "provider_id": provider_id,
                    "model": result.model,
                    "content": result.content,
                    "usage": result.usage.model_dump(),
                    "latency_ms": result.latency_ms,
                    "raw_response": result.raw_response,
                    "finish_reason": getattr(result, "finish_reason", None),
                    "truncated": bool(getattr(result, "truncated", False)),
                    "streaming": supports_stream,
                    "first_token_ms": preview.first_token_ms,
                    "attempt": attempt,
                    "prompt_sha256": rendered.content_sha256,
                },
            )
            self._set_status(project_id, task_id, TASK_VALIDATING)
            validation = self.validator.validate_partial(result.content or "", task["input"])
            partial = bool(validation.get("partial"))
            truncated = bool(getattr(result, "truncated", False))
            if truncated and validation.get("valid") and (
                validation.get("relations") or validation.get("unresolved")
            ):
                validation["warnings"] = list(validation.get("warnings") or []) + [
                    {
                        "code": "OUTPUT_TRUNCATED_SALVAGED",
                        "message": "provider output was truncated but a complete JSON result was validated",
                        "remaining_work": "INCOMPLETE_REQUIRES_REPLAN",
                        "finish_reason": getattr(result, "finish_reason", None),
                    }
                ]
                partial = True
            if truncated and not validation.get("valid"):
                preview.update(
                    result.content or "",
                    phase="OUTPUT_TRUNCATED",
                    complete=True,
                    extra={
                        "finish_reason": getattr(result, "finish_reason", None),
                        "truncated": True,
                    },
                    force=True,
                )
                self._record_attempt(
                    project_id,
                    task_id,
                    attempt,
                    status="INVALID",
                    provider_id=provider_id,
                    model=result.model,
                    content=result.content,
                    usage=result.usage,
                    raw_response=result.raw_response,
                    latency_ms=result.latency_ms,
                    validation=validation,
                    prompt_sha256=rendered.content_sha256,
                    http_status=200,
                    request_started_at=request_started_at,
                    preview_path=str(preview_path),
                    finish_reason=getattr(result, "finish_reason", None),
                    error_code="OUTPUT_TRUNCATED",
                    truncated=True,
                    streaming=supports_stream,
                    first_token_ms=preview.first_token_ms,
                )
                raise ProviderOutputTruncatedError(
                    "alignment output was truncated before a complete JSON result",
                    details={
                        "usage": result.usage.model_dump(),
                        "finish_reason": getattr(result, "finish_reason", None),
                        "content_length": len(result.content or ""),
                        "truncated": True,
                    },
                )
            self._record_attempt(
                project_id,
                task_id,
                attempt,
                status=(
                    "PARTIALLY_COMPLETED"
                    if partial
                    else ("VALIDATED" if validation["valid"] else "INVALID")
                ),
                provider_id=provider_id,
                model=result.model,
                content=result.content,
                usage=result.usage,
                raw_response=result.raw_response,
                latency_ms=result.latency_ms,
                validation=validation,
                prompt_sha256=rendered.content_sha256,
                http_status=200,
                request_started_at=request_started_at,
                preview_path=str(preview_path),
                finish_reason=getattr(result, "finish_reason", None),
                truncated=truncated,
                streaming=supports_stream,
                first_token_ms=preview.first_token_ms,
            )
            if not validation["valid"]:
                validation_codes = " ".join(
                    str(item.get("code") or "") for item in validation.get("errors", [])
                )
                error_code = (
                    "SCHEMA_VALIDATION_FAILURE"
                    if "schema" in validation_codes.lower()
                    or "json" in validation_codes.lower()
                    else "SEMANTIC_VALIDATION_FAILURE"
                )
                preview.update(
                    result.content or "",
                    phase="VALIDATION_FAILED",
                    complete=True,
                    extra={"error_code": error_code},
                    force=True,
                )
                raise AiAlignmentValidationError(
                    "alignment response failed validation: "
                    + "; ".join(validation["errors"][:5]),
                    error_code=error_code,
                )
            result_path = self._validated_path(project_id, task_id)
            atomic_write_json(
                result_path,
                {
                    "task_id": task_id,
                    "project_id": project_id,
                    "chapter_id": task["chapter_id"],
                    "provider_id": provider_id,
                    "model": result.model,
                    "prompt_id": prompt_id,
                    "prompt_version": prompt_version,
                    "prompt_sha256": rendered.content_sha256,
                    "relations": validation["relations"],
                    "unresolved": validation["unresolved"],
                    "notes": validation["notes"],
                    "warnings": validation["warnings"],
                    "rejected_suggestions": validation.get("rejected", []),
                    "partial": partial,
                    "finish_reason": getattr(result, "finish_reason", None),
                    "truncated": truncated,
                    "streaming": supports_stream,
                    "usage": result.usage.model_dump(),
                    "validated_at": utc_now(),
                },
            )
            preview.update(
                result.content or "",
                phase="COMPLETED",
                complete=True,
                extra={
                    "finish_reason": getattr(result, "finish_reason", None),
                    "validated_relations": len(validation["relations"]),
                    "unresolved": len(validation["unresolved"]),
                },
                force=True,
            )
            self._set_status(
                project_id,
                task_id,
                TASK_PARTIALLY_COMPLETED if partial else TASK_SUCCEEDED,
                finished_at=utc_now(),
                usage=result.usage.model_dump(),
                raw_path=str(raw_path),
                result_path=str(result_path),
                preview_path=str(preview_path),
                accepted_relation_count=len(validation["relations"]),
                rejected_suggestion_count=len(validation.get("rejected", [])),
                finish_reason=getattr(result, "finish_reason", None),
                truncated=truncated,
                streaming=supports_stream,
                error=None,
                error_code=None,
            )
            log_event(
                "INFO",
                "alignment.ai.task.succeeded",
                "AI alignment task succeeded",
                project_id=project_id,
                task_id=task_id,
                stage="alignment",
                provider_id=provider_id,
                model=result.model,
                chapter_id=task.get("chapter_id"),
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                details={
                    "usage": result.usage.model_dump(),
                    "streaming": supports_stream,
                    "partial": partial,
                    "truncated": truncated,
                },
            )
        finally:
            close = getattr(provider, "close", None)
            if callable(close):
                close()

    def run(
        self,
        project_id: str,
        provider_id: str,
        *,
        task_ids: list[str] | None = None,
        prompt_id: str = "translation_audit.alignment",
        prompt_version: str = "1.0.0",
        max_attempts: int = 2,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> dict[str, Any]:
        effective_concurrency = min(
            self.max_concurrency, validate_concurrency(concurrency)
        )
        self.projects.get_project(project_id)
        self.recover(project_id)
        plan = self._load_plan(project_id)
        if not plan:
            raise AiAlignmentError("plan AI alignment tasks before running them")
        if project_id in self._cancelled:
            self._cancelled.discard(project_id)
        selected = task_ids or [
            item["task_id"]
            for item in plan.get("tasks", [])
            if item.get("status") in {TASK_PENDING, TASK_FAILED, TASK_INTERRUPTED}
        ]
        plan["last_concurrency"] = effective_concurrency
        plan["updated_at"] = utc_now()
        atomic_write_json(
            self._scope_plan_path(project_id)
            if plan.get("mode") == "REALIGN_SCOPE"
            else self._plan_path(project_id),
            plan,
        )
        self._ensure_workers(effective_concurrency)
        for task_id in selected:
            task = self._load_task(project_id, task_id)
            if task.get("status") in {
                TASK_SUCCEEDED,
                TASK_PARTIALLY_COMPLETED,
                TASK_CANCELLED,
            }:
                continue
            self._set_status(project_id, task_id, TASK_QUEUED)
            self._queued.add((project_id, task_id))
            self._queue.put(
                (project_id, task_id, provider_id, prompt_id, prompt_version, max(1, max_attempts))
            )
        log_event(
            "INFO",
            "alignment.ai.run.started",
            "AI alignment run started",
            project_id=project_id,
            stage="alignment",
            provider_id=provider_id,
            details={"task_ids": selected},
        )
        return self.status(project_id)

    def retry(
        self,
        project_id: str,
        task_id: str,
        provider_id: str,
        *,
        prompt_id: str = "translation_audit.alignment",
        prompt_version: str = "1.0.0",
        max_attempts: int = 2,
        concurrency: int = DEFAULT_CONCURRENCY,
    ) -> dict[str, Any]:
        validate_concurrency(concurrency)
        task = self._load_task(project_id, task_id)
        if task.get("status") in {TASK_RUNNING, TASK_STREAMING, TASK_VALIDATING}:
            raise AiAlignmentError("task is currently running")
        self._set_status(
            project_id, task_id, TASK_PENDING, error=None, error_code=None
        )
        return self.run(
            project_id,
            provider_id,
            task_ids=[task_id],
            prompt_id=prompt_id,
            prompt_version=prompt_version,
            max_attempts=max_attempts,
            concurrency=concurrency,
        )

    def cancel(self, project_id: str) -> dict[str, Any]:
        self._cancelled.add(project_id)
        plan = self._load_plan(project_id)
        if plan:
            for item in plan.get("tasks", []):
                task = self._load_task(project_id, item["task_id"])
                if task.get("status") in {TASK_PENDING, TASK_QUEUED, TASK_INTERRUPTED}:
                    task["status"] = TASK_CANCELLED
                    self._save_task(project_id, task)
        log_event(
            "WARNING",
            "alignment.ai.cancelled",
            "AI alignment run cancelled",
            project_id=project_id,
            stage="alignment",
        )
        return self.status(project_id)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            threads = list(self._threads)
            self._lock.notify_all()
        for _ in threads:
            self._queue.put(None)
        for thread in threads:
            thread.join(timeout=10)
        self._threads = []

    # ---------------------------------------------------------------- status
    def status(self, project_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        self.recover(project_id)
        plan = self._load_plan(project_id)
        if not plan:
            return {
                "project_id": project_id,
                "status": "NOT_PLANNED",
                "task_count": 0,
                "tasks": [],
                "usage": {"usage_available": False},
            }
        tasks = [self._load_task(project_id, item["task_id"]) for item in plan["tasks"]]
        counts: dict[str, int] = {}
        for task in tasks:
            counts[task["status"]] = counts.get(task["status"], 0) + 1
        input_tokens = sum(
            int((task.get("usage") or {}).get("input_tokens") or 0) for task in tasks
        )
        output_tokens = sum(
            int((task.get("usage") or {}).get("output_tokens") or 0) for task in tasks
        )
        total_tokens = sum(
            int((task.get("usage") or {}).get("total_tokens") or 0) for task in tasks
        )
        costs = [
            float((task.get("usage") or {}).get("cost_estimate"))
            for task in tasks
            if (task.get("usage") or {}).get("cost_estimate") is not None
        ]
        if (
            counts.get(TASK_RUNNING)
            or counts.get(TASK_QUEUED)
            or counts.get(TASK_STREAMING)
            or counts.get(TASK_VALIDATING)
        ):
            status = "RUNNING"
        elif counts.get(TASK_FAILED):
            status = (
                "PARTIAL_FAILURE"
                if counts.get(TASK_SUCCEEDED) or counts.get(TASK_PARTIALLY_COMPLETED)
                else "FAILED"
            )
        elif counts.get(TASK_NEEDS_REPLAN):
            status = (
                "PARTIAL_FAILURE"
                if counts.get(TASK_SUCCEEDED) or counts.get(TASK_PARTIALLY_COMPLETED)
                else "NEEDS_REPLAN"
            )
        elif counts.get(TASK_PARTIALLY_COMPLETED):
            status = "PARTIAL_SUCCESS"
        elif tasks and all(task["status"] == TASK_SUCCEEDED for task in tasks):
            status = "SUCCEEDED"
        elif counts.get(TASK_STALE) and not (
            counts.get(TASK_SUCCEEDED) or counts.get(TASK_PARTIALLY_COMPLETED)
        ):
            status = "STALE"
        elif counts.get(TASK_CANCELLED):
            status = "CANCELLED"
        elif counts.get(TASK_INTERRUPTED):
            status = "INTERRUPTED"
        else:
            status = "PENDING"
        return {
            "project_id": project_id,
            "status": status,
            "provider_id": plan.get("provider_id"),
            "model": plan.get("model"),
            "prompt_id": plan.get("prompt_id"),
            "prompt_version": plan.get("prompt_version"),
            "task_count": len(tasks),
            "estimated_input_tokens": plan.get("estimated_input_tokens", 0),
            "candidate_group_count": plan.get("candidate_group_count", 0),
            "saved_suggestion_count": sum(
                int(task.get("accepted_relation_count") or 0) for task in tasks
            ),
            "snapshot": plan.get("snapshot"),
            "planner": plan.get("planner"),
            "effective_concurrency": stored_concurrency(
                plan.get("last_concurrency"), default=DEFAULT_CONCURRENCY
            ),
            "current_concurrency": len(self._active),
            "peak_concurrency": self._peak_active,
            "counts": counts,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
                "usage_available": any(
                    bool((task.get("usage") or {}).get("usage_available")) for task in tasks
                ),
                "cost_estimate": sum(costs) if costs else None,
            },
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "chapter_id": task["chapter_id"],
                    "status": task["status"],
                    "attempt": task.get("attempt", 0),
                    "estimated_input_tokens": task.get("estimated_input_tokens", 0),
                    "candidate_group_count": task.get("candidate_group_count", 0),
                    "candidate_alignment_ids": task.get("candidate_alignment_ids")
                    or list(
                        (task.get("input") or {}).get("candidate_alignment_ids")
                        or []
                    ),
                    "structural_window": (task.get("input") or {}).get(
                        "structural_window"
                    ),
                    "parent_task_id": task.get("parent_task_id"),
                    "replan_depth": task.get("replan_depth", 0),
                    "process_id": task.get("process_id"),
                    "started_at": task.get("started_at"),
                    "finished_at": task.get("finished_at"),
                    "error": task.get("error"),
                    "error_code": task.get("error_code"),
                    "finish_reason": task.get("finish_reason"),
                    "truncated": task.get("truncated", False),
                    "streaming": task.get("streaming", False),
                    "first_token_ms": task.get("first_token_ms"),
                    "preview_path": task.get("preview_path"),
                    "accepted_relation_count": task.get("accepted_relation_count", 0),
                    "rejected_suggestion_count": task.get(
                        "rejected_suggestion_count", 0
                    ),
                    "attempts": task.get("attempts", []),
                    "usage": task.get("usage"),
                    "result_path": task.get("result_path"),
                }
                for task in tasks
            ],
        }

    def monitor(
        self, project_id: str, task_id: str | None = None
    ) -> dict[str, Any]:
        state = self.status(project_id)
        selected_id = task_id
        if selected_id is None:
            selected_id = next(
                (
                    item["task_id"]
                    for item in state.get("tasks", [])
                    if item.get("status")
                    in {
                        TASK_STREAMING,
                        TASK_VALIDATING,
                        TASK_RUNNING,
                        TASK_NEEDS_REPLAN,
                    }
                ),
                None,
            )
        selected = self.monitor_task(project_id, selected_id) if selected_id else None
        return {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "status": state.get("status"),
            "counts": state.get("counts", {}),
            "task_count": state.get("task_count", 0),
            "candidate_group_count": state.get("candidate_group_count", 0),
            "saved_suggestion_count": state.get("saved_suggestion_count", 0),
            "effective_concurrency": state.get("effective_concurrency", DEFAULT_CONCURRENCY),
            "current_concurrency": state.get("current_concurrency", 0),
            "peak_concurrency": state.get("peak_concurrency", 0),
            "planner": state.get("planner"),
            "snapshot": state.get("snapshot"),
            "usage": state.get("usage"),
            "tasks": state.get("tasks", []),
            "selected_task": selected,
            "server_time": utc_now(),
        }

    def monitor_task(self, project_id: str, task_id: str) -> dict[str, Any]:
        task = self._load_task(project_id, task_id)
        attempts = []
        for meta in task.get("attempts", []):
            attempt_number = int(meta.get("attempt") or 0)
            preview_path = Path(
                meta.get("preview_path")
                or self._preview_path(project_id, task_id, attempt_number)
            )
            preview = None
            if preview_path.is_file():
                try:
                    payload = read_json(preview_path)
                    preview = {
                        "phase": payload.get("phase"),
                        "content": payload.get("content", ""),
                        "content_length": payload.get("content_length", 0),
                        "complete": payload.get("complete", False),
                        "streaming": payload.get("streaming", False),
                        "first_token_at": payload.get("first_token_at"),
                        "first_token_ms": payload.get("first_token_ms"),
                        "updated_at": payload.get("updated_at"),
                    }
                except (OSError, ValueError):
                    preview = None
            attempt = dict(meta)
            attempt["preview"] = preview
            attempts.append(attempt)
        validated_path = self._validated_path(project_id, task_id)
        validated = read_json(validated_path) if validated_path.is_file() else None
        relations = {}
        unresolved = {}
        rejected = {}
        if validated:
            relations = {
                item["alignment_id"]: item
                for item in validated.get("relations", [])
                if isinstance(item, dict) and item.get("alignment_id")
            }
            unresolved = {
                item["alignment_id"]: item
                for item in validated.get("unresolved", [])
                if isinstance(item, dict) and item.get("alignment_id")
            }
            rejected = {
                str(item.get("alignment_id")): item
                for item in validated.get("rejected_suggestions", [])
                if isinstance(item, dict) and item.get("alignment_id")
            }
        candidate_rows = []
        for candidate in (task.get("input") or {}).get("candidate_groups", []):
            alignment_id = candidate.get("alignment_id")
            relation = relations.get(alignment_id)
            if relation:
                suggestion_status = "SUGGESTION_AVAILABLE"
            elif alignment_id in unresolved:
                suggestion_status = "UNRESOLVED"
            elif alignment_id in rejected:
                suggestion_status = "REJECTED"
            else:
                suggestion_status = "NOT_ADDRESSED"
            candidate_rows.append(
                {
                    **candidate,
                    "suggestion_status": suggestion_status,
                    "ai_relation": relation,
                    "unresolved": unresolved.get(alignment_id),
                    "rejection": rejected.get(alignment_id),
                }
            )
        return {
            "task": {
                key: task.get(key)
                for key in (
                    "task_id",
                    "chapter_id",
                    "provider_id",
                    "model",
                    "status",
                    "attempt",
                    "candidate_group_count",
                    "parent_task_id",
                    "replan_depth",
                    "started_at",
                    "finished_at",
                    "error",
                    "error_code",
                    "finish_reason",
                    "truncated",
                    "streaming",
                    "first_token_ms",
                    "usage",
                    "preview_path",
                    "result_path",
                    "accepted_relation_count",
                    "rejected_suggestion_count",
                    "structural_window",
                )
            },
            "candidate_groups": candidate_rows,
            "attempts": attempts,
            "validated": {
                "relations": list(relations.values()),
                "unresolved": list(unresolved.values()),
                "rejected_suggestions": list(rejected.values()),
                "warnings": (validated or {}).get("warnings", []),
                "partial": (validated or {}).get("partial", False),
            },
            "suggestion_count": len(relations),
            "unresolved_count": len(unresolved),
            "rejected_count": len(rejected),
            "server_time": utc_now(),
        }

    def final_alignment(self, project_id: str) -> dict[str, Any]:
        """Overlay validated AI decisions on the rule alignment for display."""

        self.projects.get_project(project_id)
        alignment_dir = self.config.project_alignment_dir(project_id)
        chapters_path = alignment_dir / "chapters.json"
        if not chapters_path.is_file():
            raise AiAlignmentError("rule alignment is not available")
        index = read_json(chapters_path)
        plan = self._load_plan(project_id)
        overlays: dict[str, dict[str, Any]] = {}
        if plan:
            for item in plan.get("tasks", []):
                task = self._load_task(project_id, item["task_id"])
                if task.get("status") not in {
                    TASK_SUCCEEDED,
                    TASK_PARTIALLY_COMPLETED,
                }:
                    continue
                path = self._validated_path(project_id, task["task_id"])
                if not path.is_file():
                    continue
                validated = read_json(path)
                for relation in validated.get("relations", []):
                    overlays[relation["alignment_id"]] = {
                        **relation,
                        "ai_task_id": task["task_id"],
                        "model": validated.get("model"),
                        "prompt_id": validated.get("prompt_id"),
                        "prompt_version": validated.get("prompt_version"),
                    }
        chapters = []
        for group in index.get("groups", []):
            chapter_id = group["chapter_id"]
            paragraph_path = alignment_dir / "paragraphs" / f"{chapter_id}.json"
            if not paragraph_path.is_file():
                chapters.append({**group, "paragraphs": []})
                continue
            alignment = read_json(paragraph_path)
            groups = []
            for item in alignment.get("groups", []):
                overlay = overlays.get(item["alignment_id"])
                groups.append(
                    {
                        **item,
                        "ai_alignment": overlay,
                        "final_status": (
                            overlay["status"] if overlay else item["status"]
                        ),
                        "final_confidence": (
                            overlay["confidence"] if overlay else item["confidence"]
                        ),
                        "final_method": (
                            "AI_ASSISTED" if overlay else item["method"]
                        ),
                    }
                )
            chapters.append(
                {
                    **group,
                    "paragraphs": groups,
                    "ai_resolved_groups": sum(
                        1 for item in groups if item.get("ai_alignment")
                    ),
                }
            )
        payload = {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "generated_at": utc_now(),
            "source": "RULE_ALIGNMENT_WITH_AI_OVERLAY",
            "ai_task_count": len(plan.get("tasks", [])) if plan else 0,
            "ai_resolved_group_count": len(overlays),
            "chapters": chapters,
        }
        atomic_write_json(alignment_dir / "final_alignment.json", payload)
        return payload


__all__ = [
    "AiAlignmentError",
    "AiAlignmentService",
    "AlignmentResponseValidator",
]
