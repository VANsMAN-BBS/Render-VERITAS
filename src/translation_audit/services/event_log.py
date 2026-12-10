"""Structured JSONL event log for workflow diagnostics.

Events are written under ``<data_dir>/logs/events.jsonl``. Logging is
best-effort: an unwritable log never fails a workflow. Sensitive keys and
long text are redacted before writing.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
_SENSITIVE_MARKERS = (
    "key",
    "token",
    "secret",
    "authorization",
    "credential",
    "password",
    "csrf",
    "session",
)
_MAX_TEXT = 1000
_MAX_FILE_BYTES = 10 * 1024 * 1024
_KEEP_FILES = 5

_lock = threading.RLock()
_data_dir: Path | None = None
_log_path: Path | None = None


def configure_event_log(data_dir: str | Path) -> Path | None:
    global _data_dir, _log_path
    _data_dir = Path(data_dir)
    try:
        logs = _data_dir / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        _log_path = logs / "events.jsonl"
    except OSError as exc:
        _log_path = None
        print(f"[event-log] unavailable: {type(exc).__name__}", file=sys.stderr)
    return _log_path


def event_log_path() -> Path | None:
    return _log_path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _redact(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        return {str(k): _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(item, key) for item in value]
    if isinstance(value, str):
        if any(marker in key.lower() for marker in _SENSITIVE_MARKERS):
            return "[redacted]"
        return value if len(value) <= _MAX_TEXT else value[:_MAX_TEXT] + "...[truncated]"
    return value


def _rotate_if_needed() -> None:
    if _log_path is None or not _log_path.is_file():
        return
    try:
        if _log_path.stat().st_size < _MAX_FILE_BYTES:
            return
        for index in range(_KEEP_FILES - 1, 0, -1):
            source = _log_path.with_name(f"events.{index}.jsonl")
            target = _log_path.with_name(f"events.{index + 1}.jsonl")
            if source.is_file():
                os.replace(source, target)
        os.replace(_log_path, _log_path.with_name("events.1.jsonl"))
    except OSError:
        return


def log_event(
    level: str,
    event_type: str,
    message: str,
    *,
    project_id: str | None = None,
    task_id: str | None = None,
    run_id: str | None = None,
    stage: str | None = None,
    details: Any = None,
    correlation_id: str | None = None,
    provider_id: str | None = None,
    model: str | None = None,
    chapter_id: str | None = None,
    duration_ms: float | None = None,
    error_type: str | None = None,
    retry_count: int | None = None,
) -> None:
    if _log_path is None:
        return
    event: dict[str, Any] = {
        "timestamp": _now(),
        "level": level.upper() if level.upper() in _LEVELS else "INFO",
        "event_type": event_type,
        "message": str(message)[:_MAX_TEXT],
    }
    for key, value in (
        ("project_id", project_id),
        ("task_id", task_id),
        ("run_id", run_id),
        ("stage", stage),
        ("correlation_id", correlation_id),
        ("provider_id", provider_id),
        ("model", model),
        ("chapter_id", chapter_id),
        ("duration_ms", duration_ms),
        ("error_type", error_type),
        ("retry_count", retry_count),
    ):
        if value is not None:
            event[key] = value
    if details is not None:
        event["details"] = _redact(details)
    try:
        with _lock:
            _rotate_if_needed()
            with _log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"[event-log] write failed: {type(exc).__name__}", file=sys.stderr)


def _event_files() -> list[Path]:
    if _log_path is None:
        return []
    files = sorted(
        _log_path.parent.glob("events*.jsonl"),
        key=lambda path: (path.name != "events.jsonl", path.name),
    )
    return files


def _read_events() -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for path in _event_files():
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict):
                        events.append(item)
        except OSError:
            continue
    return events


def query_events(
    *,
    level: str | None = None,
    project_id: str | None = None,
    task_id: str | None = None,
    run_id: str | None = None,
    stage: str | None = None,
    q: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    minimum = _LEVELS.get((level or "").upper(), 0)
    needle = (q or "").strip().lower()
    filtered: list[dict[str, Any]] = []
    for event in _read_events():
        if minimum and _LEVELS.get(str(event.get("level", "INFO")).upper(), 0) < minimum:
            continue
        if project_id and event.get("project_id") != project_id:
            continue
        if task_id and event.get("task_id") != task_id:
            continue
        if run_id and event.get("run_id") != run_id:
            continue
        if stage and event.get("stage") != stage:
            continue
        if needle and needle not in json.dumps(event, ensure_ascii=False).lower():
            continue
        filtered.append(event)
    filtered.sort(key=lambda item: str(item.get("timestamp", "")), reverse=True)
    total = len(filtered)
    start = max(0, offset)
    end = start + max(1, min(limit, 1000))
    return {
        "events": filtered[start:end],
        "total": total,
        "offset": start,
        "limit": end - start,
        "has_more": end < total,
    }


def export_jsonl(**filters: Any) -> bytes:
    result = query_events(limit=100000, offset=0, **filters)
    lines = [json.dumps(event, ensure_ascii=False) for event in reversed(result["events"])]
    return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")


def export_csv(**filters: Any) -> bytes:
    result = query_events(limit=100000, offset=0, **filters)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "timestamp",
            "level",
            "event_type",
            "project_id",
            "task_id",
            "run_id",
            "stage",
            "message",
            "details",
        ]
    )
    for event in reversed(result["events"]):
        writer.writerow(
            [
                event.get("timestamp", ""),
                event.get("level", ""),
                event.get("event_type", ""),
                event.get("project_id", ""),
                event.get("task_id", ""),
                event.get("run_id", ""),
                event.get("stage", ""),
                event.get("message", ""),
                json.dumps(event.get("details", {}), ensure_ascii=False),
            ]
        )
    return buffer.getvalue().encode("utf-8")


def write_diagnostic_package(
    destination: Path,
    *,
    project_id: str | None,
    run_id: str | None,
    app_version: str,
    task_summary: dict[str, Any] | None = None,
    provider_summary: dict[str, Any] | None = None,
    run_dir: Path | None = None,
) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    events = export_jsonl(project_id=project_id, run_id=run_id)
    manifest = {
        "schema_version": "1.0.0",
        "exported_at": _now(),
        "project_id": project_id,
        "run_id": run_id,
        "app_version": app_version,
        "event_count": len(events.splitlines()),
        "redaction": "sensitive keys and long text are redacted; book text is not included",
    }
    artifact_manifest: list[dict[str, Any]] = []
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.writestr("events.jsonl", events)
        archive.writestr(
            "task_summary.json",
            json.dumps(task_summary or {}, ensure_ascii=False, indent=2),
        )
        archive.writestr(
            "provider_summary.json",
            json.dumps(provider_summary or {}, ensure_ascii=False, indent=2),
        )
        if run_dir and run_dir.is_dir():
            for pattern, folder in (
                ("validated/*.json", "validation_results"),
                ("responses/*.json", "provider_responses"),
                ("tasks/*/validation_failed.json", "error_details"),
            ):
                for path in sorted(run_dir.glob(pattern)):
                    if path.is_file():
                        archive.write(path, f"{folder}/{path.name}")
                        artifact_manifest.append(
                            {"path": f"{folder}/{path.name}", "source": path.name}
                        )
        archive.writestr(
            "artifact_manifest.json",
            json.dumps(artifact_manifest, ensure_ascii=False, indent=2),
        )
    return destination


__all__ = [
    "configure_event_log",
    "event_log_path",
    "export_csv",
    "export_jsonl",
    "log_event",
    "query_events",
    "write_diagnostic_package",
]
