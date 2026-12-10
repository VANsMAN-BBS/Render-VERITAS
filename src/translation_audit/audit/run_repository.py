"""Persistent audit-run repository in the per-project SQLite database."""

from __future__ import annotations

import json
from threading import RLock
from typing import Any

from ..services.storage import ProjectDatabase, utc_now


class RunRepository:
    def __init__(self, db: ProjectDatabase) -> None:
        self.db = db
        self._lock = RLock()

    def __enter__(self) -> "RunRepository":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.db.close()

    def close(self) -> None:
        self.db.close()

    @staticmethod
    def _run_row(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        for key in ("cost_estimate_json", "config_json", "manifest_json"):
            target = key.replace("_json", "")
            item[target] = json.loads(item.pop(key))
        return item

    @staticmethod
    def _task_row(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        for key in (
            "source_paragraph_ids_json",
            "target_paragraph_ids_json",
            "alignment_refs_json",
            "input_json",
            "request_json",
            "validation_json",
        ):
            target = key.replace("_json", "")
            value = item.pop(key)
            item[target] = json.loads(value) if value else None
        return item

    def create_run(self, record: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self._lock, self.db.connection:
            self.db.connection.execute(
                """
                INSERT INTO audit_runs(
                    run_id, project_id, chapter_id, source_chapter_id, target_chapter_id,
                    status, provider_id, provider_name, provider_type, model,
                    prompt_id, prompt_version, prompt_sha256, input_hash, task_count,
                    succeeded_tasks, failed_tasks, validation_failures, issue_count,
                    input_tokens, output_tokens, cost_estimate_json, config_json,
                    manifest_json, created_at, started_at, finished_at, updated_at,
                    error_message, report_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["run_id"],
                    record["project_id"],
                    record["chapter_id"],
                    record["source_chapter_id"],
                    record["target_chapter_id"],
                    record["status"],
                    record["provider_id"],
                    record["provider_name"],
                    record["provider_type"],
                    record["model"],
                    record["prompt_id"],
                    record["prompt_version"],
                    record["prompt_sha256"],
                    record["input_hash"],
                    int(record["task_count"]),
                    int(record.get("succeeded_tasks", 0)),
                    int(record.get("failed_tasks", 0)),
                    int(record.get("validation_failures", 0)),
                    int(record.get("issue_count", 0)),
                    int(record.get("input_tokens", 0)),
                    int(record.get("output_tokens", 0)),
                    json.dumps(record.get("cost_estimate", {}), ensure_ascii=False),
                    json.dumps(record.get("config", {}), ensure_ascii=False),
                    json.dumps(record.get("manifest", {}), ensure_ascii=False),
                    now,
                    record.get("started_at"),
                    record.get("finished_at"),
                    now,
                    record.get("error_message"),
                    record.get("report_path"),
                ),
            )
        return self.get_run(record["run_id"])  # type: ignore[return-value]

    def create_tasks(self, tasks: list[dict[str, Any]]) -> None:
        now = utc_now()
        with self._lock, self.db.connection:
            for task in tasks:
                self.db.connection.execute(
                    """
                    INSERT INTO run_tasks(
                        task_id, run_id, chapter_id, window_id, status, attempt,
                        max_attempts, source_paragraph_ids_json, target_paragraph_ids_json,
                        alignment_refs_json, input_json, input_hash, prompt_id,
                        prompt_version, prompt_sha256, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task["task_id"],
                        task["run_id"],
                        task["chapter_id"],
                        task["window_id"],
                        task["status"],
                        int(task.get("attempt", 0)),
                        int(task.get("max_attempts", 2)),
                        json.dumps(task["source_paragraph_ids"], ensure_ascii=False),
                        json.dumps(task["target_paragraph_ids"], ensure_ascii=False),
                        json.dumps(task["alignment_refs"], ensure_ascii=False),
                        json.dumps(task["input"], ensure_ascii=False),
                        task["input_hash"],
                        task["prompt_id"],
                        task["prompt_version"],
                        task["prompt_sha256"],
                        now,
                        now,
                    ),
                )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self._run_row(
            self.db.connection.execute(
                "SELECT * FROM audit_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        )

    def list_runs(self, project_id: str) -> list[dict[str, Any]]:
        return [
            self._run_row(row)
            for row in self.db.connection.execute(
                "SELECT * FROM audit_runs WHERE project_id = ? "
                "ORDER BY created_at DESC, run_id",
                (project_id,),
            ).fetchall()
        ]

    def list_runs_by_status(self, status: str) -> list[dict[str, Any]]:
        return [
            self._run_row(row)
            for row in self.db.connection.execute(
                "SELECT * FROM audit_runs WHERE status = ? ORDER BY created_at",
                (status,),
            ).fetchall()
        ]

    def update_run(self, run_id: str, fields: dict[str, Any]) -> None:
        allowed = {
            "status",
            "succeeded_tasks",
            "failed_tasks",
            "validation_failures",
            "issue_count",
            "input_tokens",
            "output_tokens",
            "cost_estimate",
            "manifest",
            "started_at",
            "finished_at",
            "error_message",
            "report_path",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in {"cost_estimate", "manifest"}:
                updates[key + "_json"] = json.dumps(value, ensure_ascii=False)
            else:
                updates[key] = value
        if not updates:
            return
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        with self._lock, self.db.connection:
            self.db.connection.execute(
                f"UPDATE audit_runs SET {assignments} WHERE run_id = ?",
                list(updates.values()) + [run_id],
            )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        return self._task_row(
            self.db.connection.execute(
                "SELECT * FROM run_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        )

    def claim_task(self, task_id: str) -> tuple[bool, dict[str, Any] | None]:
        """Atomically move one pending/retrying task to RUNNING and bump attempt."""

        now = utc_now()
        with self._lock, self.db.connection:
            cursor = self.db.connection.execute(
                "UPDATE run_tasks SET status='RUNNING', attempt=attempt+1, "
                "started_at=?, finished_at=NULL, error_message=NULL, updated_at=? "
                "WHERE task_id=? AND status IN ('PENDING','QUEUED','RETRYING')",
                (now, now, task_id),
            )
            claimed = cursor.rowcount == 1
        return claimed, self.get_task(task_id)

    def list_tasks(self, run_id: str) -> list[dict[str, Any]]:
        return [
            self._task_row(row)
            for row in self.db.connection.execute(
                "SELECT * FROM run_tasks WHERE run_id = ? ORDER BY task_id",
                (run_id,),
            ).fetchall()
        ]

    def update_task(self, task_id: str, fields: dict[str, Any]) -> None:
        allowed = {
            "status",
            "attempt",
            "prompt_sha256",
            "rendered_prompt_sha256",
            "request_json",
            "response_path",
            "response_sha256",
            "validated_path",
            "validation_json",
            "error_message",
            "input_tokens",
            "output_tokens",
            "provider_model",
            "started_at",
            "finished_at",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in {"request_json", "validation_json"}:
                updates[key] = json.dumps(value, ensure_ascii=False)
            else:
                updates[key] = value
        if not updates:
            return
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        with self._lock, self.db.connection:
            self.db.connection.execute(
                f"UPDATE run_tasks SET {assignments} WHERE task_id = ?",
                list(updates.values()) + [task_id],
            )

    def add_issue(self, run_id: str, issue: dict[str, Any]) -> None:
        with self._lock, self.db.connection:
            self.db.connection.execute(
                """
                INSERT INTO run_issues(
                    run_id, issue_id, chapter_id, severity, confidence, category,
                    issue_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, issue_id) DO UPDATE SET
                    severity=excluded.severity,
                    confidence=excluded.confidence,
                    category=excluded.category,
                    issue_json=excluded.issue_json
                """,
                (
                    run_id,
                    issue["issue_id"],
                    issue["chapter_id"],
                    int(issue["severity"]),
                    float(issue["confidence"]),
                    issue["normalized_category"],
                    json.dumps(issue, ensure_ascii=False),
                ),
            )

    def count_issues(self, run_id: str) -> int:
        row = self.db.connection.execute(
            "SELECT COUNT(*) FROM run_issues WHERE run_id = ?", (run_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    def list_issues(self, run_id: str) -> list[dict[str, Any]]:
        return [
            json.loads(row[0])
            for row in self.db.connection.execute(
                "SELECT issue_json FROM run_issues WHERE run_id = ? "
                "ORDER BY severity DESC, issue_id",
                (run_id,),
            ).fetchall()
        ]

    def add_event(
        self,
        run_id: str,
        event_type: str,
        message: str,
        *,
        task_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        import secrets

        with self._lock, self.db.connection:
            self.db.connection.execute(
                "INSERT INTO run_events(event_id, run_id, task_id, event_type, "
                "message, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "EVT_" + secrets.token_hex(8),
                    run_id,
                    task_id,
                    event_type,
                    message[:1000],
                    json.dumps(payload or {}, ensure_ascii=False),
                    utc_now(),
                ),
            )

    def list_events(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT rowid AS sequence, * FROM run_events "
            "WHERE run_id = ? AND rowid > ? ORDER BY rowid"
        )
        parameters: list[Any] = [run_id, max(0, int(after_sequence))]
        if limit is not None:
            query += " LIMIT ?"
            parameters.append(max(1, min(int(limit), 2000)))
        rows = self.db.connection.execute(query, parameters).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json"))
            result.append(item)
        return result

    def reset_interrupted_tasks(self, run_id: str) -> int:
        with self._lock, self.db.connection:
            cursor = self.db.connection.execute(
                "UPDATE run_tasks SET status='PENDING', updated_at=? "
                "WHERE run_id = ? AND status IN ('RUNNING','QUEUED','RETRYING')",
                (utc_now(), run_id),
            )
        return cursor.rowcount


__all__ = ["RunRepository"]
