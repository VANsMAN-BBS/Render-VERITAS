"""SQLite task index and JSON status records.

SQLite is an internal convenience only. Agent-facing files are JSON and never
require database access. JSON status files are written atomically and remain
human-readable.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from ..config import Project, utc_now
from ..models.task import ChapterStatus, TaskRecord
from ..utils.paths import atomic_write_json, ensure_dir, read_json

LOGGER = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chapters (
    chapter_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    source_chapter_ids TEXT NOT NULL,
    target_chapter_ids TEXT NOT NULL,
    status TEXT NOT NULL,
    package_status TEXT NOT NULL,
    validation_status TEXT NOT NULL,
    verification_status TEXT NOT NULL,
    report_status TEXT NOT NULL,
    input_sha256 TEXT,
    result_sha256 TEXT,
    error TEXT,
    metadata_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
"""


class StateError(RuntimeError):
    """Raised for invalid state transitions or corrupt state files."""


class StateManager:
    """Persistent state store scoped to one imported book."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        ensure_dir(self.db_path.parent)
        self._connection = sqlite3.connect(str(self.db_path), timeout=30.0)
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    def __enter__(self) -> "StateManager":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    def upsert(self, record: TaskRecord, *, event_detail: str | None = None) -> None:
        if record.status not in ChapterStatus.ALL:
            raise StateError(f"invalid status: {record.status}")
        self._connection.execute(
            """
            INSERT INTO chapters (
                chapter_id, task_id, source_chapter_ids, target_chapter_ids,
                status, package_status, validation_status, verification_status,
                report_status, input_sha256, result_sha256, error,
                metadata_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chapter_id) DO UPDATE SET
                task_id=excluded.task_id,
                source_chapter_ids=excluded.source_chapter_ids,
                target_chapter_ids=excluded.target_chapter_ids,
                status=excluded.status,
                package_status=excluded.package_status,
                validation_status=excluded.validation_status,
                verification_status=excluded.verification_status,
                report_status=excluded.report_status,
                input_sha256=excluded.input_sha256,
                result_sha256=excluded.result_sha256,
                error=excluded.error,
                metadata_json=excluded.metadata_json,
                updated_at=excluded.updated_at
            """,
            (
                record.chapter_id,
                record.task_id,
                json.dumps(record.source_chapter_ids, ensure_ascii=False),
                json.dumps(record.target_chapter_ids, ensure_ascii=False),
                record.status,
                record.package_status,
                record.validation_status,
                record.verification_status,
                record.report_status,
                record.input_sha256,
                record.result_sha256,
                record.error,
                json.dumps(record.metadata, ensure_ascii=False),
                record.updated_at,
            ),
        )
        self._connection.execute(
            "INSERT INTO events(chapter_id, task_id, status, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                record.chapter_id,
                record.task_id,
                record.status,
                event_detail,
                record.updated_at or utc_now(),
            ),
        )
        self._connection.commit()

    def get(self, chapter_id: str) -> TaskRecord | None:
        row = self._connection.execute(
            "SELECT * FROM chapters WHERE chapter_id = ?", (chapter_id,)
        ).fetchone()
        return _row_to_record(row) if row else None

    def list(self) -> list[TaskRecord]:
        rows = self._connection.execute(
            "SELECT * FROM chapters ORDER BY chapter_id"
        ).fetchall()
        return [_row_to_record(row) for row in rows]

    def counts(self) -> dict[str, int]:
        rows = self._connection.execute(
            "SELECT status, COUNT(*) AS count FROM chapters GROUP BY status"
        ).fetchall()
        result = {status: 0 for status in sorted(ChapterStatus.ALL)}
        for row in rows:
            result[str(row["status"])] = int(row["count"])
        return result

    def events(self, chapter_id: str) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            "SELECT status, detail, created_at FROM events WHERE chapter_id = ? ORDER BY id",
            (chapter_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def _row_to_record(row: sqlite3.Row) -> TaskRecord:
    return TaskRecord(
        chapter_id=row["chapter_id"],
        task_id=row["task_id"],
        source_chapter_ids=json.loads(row["source_chapter_ids"]),
        target_chapter_ids=json.loads(row["target_chapter_ids"]),
        status=row["status"],
        package_status=row["package_status"],
        validation_status=row["validation_status"],
        verification_status=row["verification_status"],
        report_status=row["report_status"],
        input_sha256=row["input_sha256"],
        result_sha256=row["result_sha256"],
        error=row["error"],
        metadata=json.loads(row["metadata_json"] or "{}"),
        updated_at=row["updated_at"],
    )


def status_path(project: Project, chapter_id: str) -> Path:
    return project.path.task_file(chapter_id, "status.json")


def load_status_file(project: Project, chapter_id: str) -> TaskRecord | None:
    path = status_path(project, chapter_id)
    if not path.exists():
        return None
    try:
        data = read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise StateError(f"corrupt status file {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise StateError(f"status file root is not an object: {path}")
    return TaskRecord(
        chapter_id=str(data["chapter_id"]),
        task_id=str(data["task_id"]),
        source_chapter_ids=list(data.get("source_chapter_ids", [])),
        target_chapter_ids=list(data.get("target_chapter_ids", [])),
        status=str(data.get("status", ChapterStatus.PENDING)),
        package_status=str(data.get("package_status", "NOT_BUILT")),
        validation_status=str(data.get("validation_status", "NOT_RUN")),
        verification_status=str(data.get("verification_status", "NOT_REQUIRED")),
        report_status=str(data.get("report_status", "NOT_GENERATED")),
        input_sha256=data.get("input_sha256"),
        result_sha256=data.get("result_sha256"),
        error=data.get("error"),
        metadata=dict(data.get("metadata", {})),
        updated_at=str(data.get("updated_at", "")),
        history=list(data.get("history", [])),
    )


def write_status_file(project: Project, record: TaskRecord) -> None:
    payload = {
        "schema_version": "1.0.0",
        **record.to_dict(),
    }
    atomic_write_json(status_path(project, record.chapter_id), payload)
