"""Redacted diagnostic archive for one audit run.

The archive is additive: it never edits the historical run, task, attempt or
response files.  Secrets are removed from both structured JSON and free text.
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any

from ..audit.run_service import RunService
from .runtime import RuntimeConfig

_SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?key|authorization|secret|credential|x-api-key)", re.IGNORECASE
)
_SECRET_VALUE_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9._\-]{8,})"
)


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if _SENSITIVE_KEY_RE.search(str(key)) and not isinstance(item, bool):
                result[key] = "<redacted>"
            else:
                result[key] = _sanitize(item)
        return result
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    if isinstance(value, str):
        return _SECRET_VALUE_RE.sub("<redacted>", value)
    return value


class DiagnosticsService:
    def __init__(self, config: RuntimeConfig, runs: RunService) -> None:
        self.config = config
        self.runs = runs

    def build_run_archive(
        self, project_id: str, run_id: str, target_path: str | Path
    ) -> Path:
        run = self.runs.get_run(project_id, run_id)
        tasks = self.runs.list_tasks(project_id, run_id)
        events = self.runs.list_events(project_id, run_id)
        run_dir = self.config.project_runs_dir(project_id) / run_id
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        summary = {
            "run_id": run["run_id"],
            "project_id": run["project_id"],
            "chapter_id": run["chapter_id"],
            "status": run["status"],
            "model": run.get("model"),
            "provider_id": run.get("provider_id"),
            "prompt_id": run.get("prompt_id"),
            "prompt_version": run.get("prompt_version"),
            "task_count": run.get("task_count"),
            "succeeded_tasks": run.get("succeeded_tasks"),
            "failed_tasks": run.get("failed_tasks"),
            "validation_failures": run.get("validation_failures"),
            "input_tokens": run.get("input_tokens"),
            "output_tokens": run.get("output_tokens"),
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "window_id": task["window_id"],
                    "status": task["status"],
                    "attempt": task.get("attempt"),
                    "input_tokens": task.get("input_tokens"),
                    "output_tokens": task.get("output_tokens"),
                    "failure_stage": task.get("failure_stage"),
                    "failure_code": task.get("failure_code"),
                    "retryable": task.get("retryable"),
                    "cancel_requested": task.get("cancel_requested"),
                }
                for task in tasks
            ],
        }
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            self._write_json(archive, "summary.json", summary)
            self._write_json(archive, "run.json", run)
            self._write_json(archive, "manifest.json", run.get("manifest") or {})
            self._write_json(archive, "events.json", events)
            for task in tasks:
                task_id = task["task_id"]
                self._write_json(
                    archive, f"tasks/{task_id}/input.json", task.get("input") or {}
                )
                self._write_json(
                    archive, f"tasks/{task_id}/request.json", task.get("request") or {}
                )
                prompt_path = run_dir / "tasks" / task_id / "prompt.md"
                if prompt_path.is_file():
                    archive.writestr(
                        f"tasks/{task_id}/prompt.md",
                        _SECRET_VALUE_RE.sub(
                            "<redacted>",
                            prompt_path.read_text(encoding="utf-8", errors="replace"),
                        ),
                    )
            responses_dir = run_dir / "responses"
            if responses_dir.is_dir():
                for path in sorted(responses_dir.glob("*.json")):
                    text = path.read_text(encoding="utf-8", errors="replace")
                    try:
                        payload = _sanitize(json.loads(text))
                        archive.writestr(
                            f"responses/{path.name}",
                            json.dumps(payload, ensure_ascii=False, indent=2),
                        )
                    except ValueError:
                        archive.writestr(
                            f"responses/{path.name}",
                            _SECRET_VALUE_RE.sub("<redacted>", text),
                        )
            report_dir = run_dir / "report"
            if report_dir.is_dir():
                for path in sorted(report_dir.glob("*")):
                    if path.is_file() and path.suffix in {".json", ".md"}:
                        archive.writestr(
                            f"report/{path.name}",
                            _SECRET_VALUE_RE.sub(
                                "<redacted>",
                                path.read_text(encoding="utf-8", errors="replace"),
                            ),
                        )
        return target

    @staticmethod
    def _write_json(archive: zipfile.ZipFile, name: str, payload: Any) -> None:
        archive.writestr(
            name,
            json.dumps(_sanitize(payload), ensure_ascii=False, indent=2),
        )


__all__ = ["DiagnosticsService", "_sanitize"]
