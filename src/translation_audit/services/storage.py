"""SQLite storage for app-level projects and per-project indexes."""

from __future__ import annotations

import json
import sqlite3
import threading
import weakref
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Iterable

from ..utils.paths import ensure_dir
from .errors import StorageCorruptionError, StorageError
from .migrations import (
    APP_MIGRATIONS,
    PROJECT_MIGRATIONS,
    apply_migrations,
    migration_lock_for_path,
)

_SQLITE_BUSY_TIMEOUT_MS = 30_000


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _looks_corrupt(exc: sqlite3.Error) -> bool:
    message = str(exc).lower()
    return "not a database" in message or "malformed" in message or "corrupt" in message


def _configure_connection(connection: sqlite3.Connection) -> None:
    """Apply the PRAGMAs every per-thread connection relies on."""

    connection.row_factory = sqlite3.Row
    # Write transactions acquire SQLite's write lock up front; short-lived
    # contention waits via busy_timeout instead of failing on lock upgrades.
    connection.isolation_level = "IMMEDIATE"
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute(f"PRAGMA busy_timeout={_SQLITE_BUSY_TIMEOUT_MS}")
    mode = connection.execute("PRAGMA journal_mode").fetchone()
    if not mode or str(mode[0]).lower() != "wal":
        connection.execute("PRAGMA journal_mode=WAL")


def _connect(path: Path, *, verify_integrity: bool = True) -> sqlite3.Connection:
    """Open a SQLite connection confined to the calling thread.

    ``check_same_thread`` is intentionally left at the sqlite3 default
    (``True``): each thread owns its own connection and no other thread may
    use or close it. ``timeout`` and ``busy_timeout`` absorb short-lived
    writer contention (SQLite still allows only one writer at a time).
    """

    ensure_dir(path.parent)
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(str(path), timeout=30.0)
        _configure_connection(connection)
    except sqlite3.Error as exc:
        if connection is not None:
            connection.close()
        if _looks_corrupt(exc):
            raise StorageCorruptionError(
                f"database is not readable: {path.name}: {exc}"
            ) from exc
        raise StorageError(f"cannot open database {path.name}: {exc}") from exc
    if verify_integrity:
        try:
            result = connection.execute("PRAGMA quick_check").fetchall()
        except sqlite3.Error as exc:
            connection.close()
            raise StorageCorruptionError(f"database integrity check failed: {exc}") from exc
        if not result or any(str(row[0]).lower() != "ok" for row in result):
            connection.close()
            raise StorageCorruptionError(f"database integrity check failed: {path.name}")
    return connection


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class _ConnectionHandle:
    """Owner-thread handle for one registered SQLite connection."""

    def __init__(
        self,
        owner: "_ThreadLocalDatabase",
        connection: sqlite3.Connection,
    ) -> None:
        self._owner_ref = weakref.ref(owner)
        self.connection = connection
        self.thread_id = threading.get_ident()
        self.thread_name = threading.current_thread().name
        self.closed = False
        self.close_requested = False

    def close_in_owner_thread(self) -> bool:
        if self.closed:
            return False
        if threading.get_ident() != self.thread_id:
            # Never close (or otherwise use) another thread's SQLite handle.
            self.close_requested = True
            return False
        try:
            self.connection.close()
        finally:
            self.closed = True
            owner = self._owner_ref()
            if owner is not None:
                owner._handle_closed(self)
        return True

    def __del__(self) -> None:
        # Thread-local storage releases its values on the owning thread when
        # that thread exits; this is a safety net for short-lived worker
        # threads that never called database.close() themselves.
        try:
            if self.closed or threading.get_ident() != self.thread_id:
                return
            self.close_in_owner_thread()
        except Exception:
            pass


class _ThreadLocalDatabase:
    """Base for SQLite stores that keep one connection per thread."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        # Kept for compatibility with existing write serialization code.
        self._lock = RLock()
        self._lifecycle_lock = RLock()
        self._local = threading.local()
        self._connections: weakref.WeakSet[_ConnectionHandle] = weakref.WeakSet()
        self._created_connections = 0
        self._closed_connections = 0
        self._closed = False

    def _open_new_connection(self) -> sqlite3.Connection:
        raise NotImplementedError

    def _open_handle_locked(self) -> _ConnectionHandle:
        connection = self._open_new_connection()
        try:
            handle = _ConnectionHandle(self, connection)
            self._connections.add(handle)
        except Exception:
            connection.close()
            raise
        self._created_connections += 1
        return handle

    def _handle_closed(self, handle: _ConnectionHandle) -> None:
        with self._lifecycle_lock:
            self._connections.discard(handle)
            self._closed_connections += 1

    def _close_handle(self, handle: _ConnectionHandle) -> bool:
        if handle.closed:
            return False
        if threading.get_ident() != handle.thread_id:
            handle.close_requested = True
            return False
        return handle.close_in_owner_thread()

    @property
    def connection(self) -> sqlite3.Connection:
        handle_to_close: _ConnectionHandle | None = None
        with self._lifecycle_lock:
            handle = getattr(self._local, "handle", None)
            if self._closed:
                if handle is not None:
                    try:
                        del self._local.handle
                    except AttributeError:
                        pass
                    if not handle.closed:
                        handle_to_close = handle
            else:
                if handle is not None and not handle.closed:
                    return handle.connection
                if handle is not None:
                    try:
                        del self._local.handle
                    except AttributeError:
                        pass
                handle = self._open_handle_locked()
                self._local.handle = handle
                return handle.connection
        if handle_to_close is not None:
            self._close_handle(handle_to_close)
        raise sqlite3.ProgrammingError("Cannot operate on a closed database.")

    def close(self) -> None:
        """Close this thread's connection and mark other threads' handles.

        Cross-thread ``Connection.close()`` is forbidden by sqlite3's thread
        affinity check. Connections owned by other live threads are marked
        close-requested; their owner closes them on its next access or when
        the thread exits. This avoids racing an active query from another
        thread. Repeated calls are safe.
        """

        local_handle: _ConnectionHandle | None = None
        with self._lifecycle_lock:
            self._closed = True
            local_handle = getattr(self._local, "handle", None)
            if local_handle is not None:
                try:
                    del self._local.handle
                except AttributeError:
                    pass
            for handle in list(self._connections):
                if handle is not local_handle and not handle.closed:
                    handle.close_requested = True
        if local_handle is not None:
            self._close_handle(local_handle)

    def _connection_stats(self) -> dict[str, int]:
        """Diagnostic snapshot of the per-instance connection registry."""

        with self._lifecycle_lock:
            handles = list(self._connections)
            open_count = sum(1 for item in handles if not item.closed)
            pending = sum(
                1 for item in handles if item.close_requested and not item.closed
            )
            return {
                "created": self._created_connections,
                "closed": self._closed_connections,
                "open": open_count,
                "close_requested": pending,
                "registered": len(handles),
                "closed_flag": int(self._closed),
            }

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


class AppDatabase(_ThreadLocalDatabase):
    """Application-level project registry and settings index."""

    def __init__(self, path: str | Path) -> None:
        super().__init__(path)
        self._bootstrapping = True
        try:
            with migration_lock_for_path(self.path):
                apply_migrations(self.connection, APP_MIGRATIONS, "app")
        except RuntimeError as exc:
            self.close()
            raise StorageError(str(exc)) from exc
        except Exception:
            self.close()
            raise
        finally:
            self._bootstrapping = False

    def _open_new_connection(self) -> sqlite3.Connection:
        return _connect(self.path, verify_integrity=self._bootstrapping)

    def __enter__(self) -> "AppDatabase":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def create_project(
        self,
        *,
        project_id: str,
        name: str,
        project_dir: str,
        source_language: str | None = None,
        target_language: str | None = None,
        status: str = "CREATED",
    ) -> dict[str, Any]:
        now = utc_now()
        with self._lock, self.connection:
            self.connection.execute(
                """
                INSERT INTO projects(
                    project_id, name, project_dir, status, source_language,
                    target_language, created_at, updated_at, last_used_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    name,
                    project_dir,
                    status,
                    source_language,
                    target_language,
                    now,
                    now,
                    now,
                ),
            )
        return self.get_project(project_id)  # type: ignore[return-value]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        return _row(
            self.connection.execute(
                "SELECT * FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
        )

    def list_projects(self) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.connection.execute(
                "SELECT * FROM projects ORDER BY updated_at DESC, project_id"
            ).fetchall()
        ]

    def update_project(self, project_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"name", "status", "source_language", "target_language"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return self.get_project(project_id)
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        values = list(updates.values()) + [project_id]
        with self._lock, self.connection:
            cursor = self.connection.execute(
                f"UPDATE projects SET {assignments} WHERE project_id = ?", values
            )
        if cursor.rowcount == 0:
            return None
        return self.get_project(project_id)

    def touch_project(self, project_id: str) -> None:
        now = utc_now()
        with self._lock, self.connection:
            self.connection.execute(
                "UPDATE projects SET last_used_at = ?, updated_at = ? WHERE project_id = ?",
                (now, now, project_id),
            )

    def delete_project(self, project_id: str) -> bool:
        with self._lock, self.connection:
            cursor = self.connection.execute(
                "DELETE FROM projects WHERE project_id = ?", (project_id,)
            )
        return cursor.rowcount > 0

    def count(self) -> int:
        return int(self.connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0])


class ProjectDatabase(_ThreadLocalDatabase):
    """Per-project file, extraction, chapter, paragraph and run index."""

    def __init__(self, path: str | Path) -> None:
        super().__init__(path)
        self._bootstrapping = True
        try:
            with migration_lock_for_path(self.path):
                apply_migrations(self.connection, PROJECT_MIGRATIONS, "project")
        except RuntimeError as exc:
            self.close()
            raise StorageError(str(exc)) from exc
        except Exception:
            self.close()
            raise
        finally:
            self._bootstrapping = False

    def _open_new_connection(self) -> sqlite3.Connection:
        return _connect(self.path, verify_integrity=self._bootstrapping)

    def __enter__(self) -> "ProjectDatabase":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self.connection:
            self.connection.execute(
                "INSERT INTO project_meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_meta(self, key: str) -> str | None:
        row = self.connection.execute(
            "SELECT value FROM project_meta WHERE key = ?", (key,)
        ).fetchone()
        return str(row[0]) if row else None

    def upsert_file(self, side: str, record: dict[str, Any]) -> None:
        with self._lock, self.connection:
            self.connection.execute(
                """
                INSERT INTO files(
                    side, original_filename, stored_filename, format, sha256,
                    size_bytes, encoding, imported_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(side) DO UPDATE SET
                    original_filename=excluded.original_filename,
                    stored_filename=excluded.stored_filename,
                    format=excluded.format,
                    sha256=excluded.sha256,
                    size_bytes=excluded.size_bytes,
                    encoding=excluded.encoding,
                    imported_at=excluded.imported_at
                """,
                (
                    side,
                    record["original_filename"],
                    record["stored_filename"],
                    record["format"],
                    record["sha256"],
                    int(record["size_bytes"]),
                    record.get("encoding"),
                    record["imported_at"],
                ),
            )

    def get_file(self, side: str) -> dict[str, Any] | None:
        return _row(
            self.connection.execute("SELECT * FROM files WHERE side = ?", (side,)).fetchone()
        )

    def get_files(self) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.connection.execute(
                "SELECT * FROM files ORDER BY side"
            ).fetchall()
        ]

    def _replace_extraction_rows(
        self,
        side: str,
        chapter_rows: list[dict[str, Any]],
        paragraph_rows: list[dict[str, Any]],
        summary: dict[str, Any],
        status: str,
        now: str,
    ) -> None:
        """Replace the active projection; caller owns the transaction."""

        self.connection.execute("DELETE FROM paragraphs WHERE side = ?", (side,))
        self.connection.execute("DELETE FROM chapters WHERE side = ?", (side,))
        for chapter in chapter_rows:
            self.connection.execute(
                """
                INSERT INTO chapters(
                    chapter_id, side, ordinal, title, source_files_json,
                    spine_indices_json, paragraph_count, node_type_counts_json,
                    detection_method, confidence, text_sha256, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chapter["chapter_id"],
                    side,
                    int(chapter["ordinal"]),
                    chapter.get("title", ""),
                    json.dumps(chapter.get("source_files", []), ensure_ascii=False),
                    json.dumps(chapter.get("spine_indices", []), ensure_ascii=False),
                    int(chapter.get("paragraph_count", 0)),
                    json.dumps(chapter.get("node_type_counts", {}), ensure_ascii=False),
                    chapter.get("detection_method", "UNKNOWN"),
                    chapter.get("confidence"),
                    chapter.get("text_sha256"),
                    now,
                ),
            )
        for paragraph in paragraph_rows:
            self.connection.execute(
                """
                INSERT INTO paragraphs(
                    paragraph_id, chapter_id, side, ordinal, node_type,
                    text_preview, text_sha256, char_start, char_end,
                    locator_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    paragraph["paragraph_id"],
                    paragraph["chapter_id"],
                    side,
                    int(paragraph["ordinal"]),
                    paragraph["node_type"],
                    paragraph.get("text_preview", "")[:400],
                    paragraph["text_sha256"],
                    paragraph.get("char_start"),
                    paragraph.get("char_end"),
                    json.dumps(paragraph.get("locator", {}), ensure_ascii=False),
                    now,
                ),
            )
        self.connection.execute(
            """
            INSERT INTO extraction(side, status, summary_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(side) DO UPDATE SET
                status=excluded.status,
                summary_json=excluded.summary_json,
                updated_at=excluded.updated_at
            """,
            (side, status, json.dumps(summary, ensure_ascii=False), now),
        )

    def replace_extraction(
        self,
        side: str,
        *,
        chapters: Iterable[dict[str, Any]],
        paragraphs: Iterable[dict[str, Any]],
        summary: dict[str, Any],
        status: str = "EXTRACTED",
    ) -> None:
        now = utc_now()
        with self._lock, self.connection:
            self._replace_extraction_rows(
                side,
                list(chapters),
                list(paragraphs),
                summary,
                status,
                now,
            )

    def get_extraction(self, side: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM extraction WHERE side = ?", (side,)
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["summary"] = json.loads(result.pop("summary_json"))
        return result

    def get_chapters(self, side: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM chapters WHERE side = ? ORDER BY ordinal", (side,)
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["source_files"] = json.loads(item.pop("source_files_json"))
            item["spine_indices"] = json.loads(item.pop("spine_indices_json"))
            item["node_type_counts"] = json.loads(item.pop("node_type_counts_json"))
            result.append(item)
        return result

    def get_paragraphs(self, side: str, chapter_id: str | None = None) -> list[dict[str, Any]]:
        if chapter_id:
            rows = self.connection.execute(
                "SELECT * FROM paragraphs WHERE side = ? AND chapter_id = ? ORDER BY ordinal",
                (side, chapter_id),
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM paragraphs WHERE side = ? ORDER BY chapter_id, ordinal",
                (side,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["locator"] = json.loads(item.pop("locator_json"))
            result.append(item)
        return result

    # --- Extraction versions -------------------------------------------------
    def _decode_extraction_version(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["statistics"] = json.loads(item.pop("statistics_json") or "{}")
        return item

    def create_extraction_version(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self.connection:
            self.connection.execute(
                """
                INSERT INTO extraction_versions(
                    version_id, project_id, side, version_number, status,
                    parser_version, extraction_schema_version, source_file_sha256,
                    result_sha256, statistics_json, error_summary, artifact_dir,
                    created_at, activated_at, superseded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["version_id"],
                    record["project_id"],
                    record["side"],
                    int(record["version_number"]),
                    record["status"],
                    record["parser_version"],
                    record["extraction_schema_version"],
                    record["source_file_sha256"],
                    record.get("result_sha256"),
                    json.dumps(record.get("statistics", {}), ensure_ascii=False),
                    record.get("error_summary"),
                    record["artifact_dir"],
                    record["created_at"],
                    record.get("activated_at"),
                    record.get("superseded_at"),
                ),
            )
        return self.get_extraction_version(record["version_id"])  # type: ignore[return-value]

    def get_extraction_version(self, version_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM extraction_versions WHERE version_id = ?", (version_id,)
        ).fetchone()
        return self._decode_extraction_version(row) if row else None

    def list_extraction_versions(
        self, project_id: str, side: str | None = None
    ) -> list[dict[str, Any]]:
        if side:
            rows = self.connection.execute(
                "SELECT * FROM extraction_versions WHERE project_id = ? AND side = ? "
                "ORDER BY version_number DESC",
                (project_id, side),
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM extraction_versions WHERE project_id = ? "
                "ORDER BY side, version_number DESC",
                (project_id,),
            ).fetchall()
        return [self._decode_extraction_version(row) for row in rows]

    def get_extraction_state(self, project_id: str, side: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM project_extraction_state WHERE project_id = ? AND side = ?",
            (project_id, side),
        ).fetchone()
        return dict(row) if row else None

    def get_active_extraction_version(
        self, project_id: str, side: str
    ) -> dict[str, Any] | None:
        state = self.get_extraction_state(project_id, side)
        if not state or not state.get("active_version_id"):
            return None
        return self.get_extraction_version(state["active_version_id"])

    def set_extraction_state(
        self,
        project_id: str,
        side: str,
        version_id: str,
        *,
        set_id: str | None = None,
    ) -> None:
        now = utc_now()
        with self._lock, self.connection:
            self.connection.execute(
                """
                INSERT INTO project_extraction_state(
                    project_id, side, active_version_id, active_set_id, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id, side) DO UPDATE SET
                    active_version_id=excluded.active_version_id,
                    active_set_id=excluded.active_set_id,
                    updated_at=excluded.updated_at
                """,
                (project_id, side, version_id, set_id, now),
            )

    def set_extraction_version_status(
        self,
        version_id: str,
        status: str,
        *,
        error_summary: str | None = None,
        result_sha256: str | None = None,
        statistics: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self._lock, self.connection:
            current = self.connection.execute(
                "SELECT status FROM extraction_versions WHERE version_id = ?",
                (version_id,),
            ).fetchone()
            if current is None:
                return None
            if status == "ACTIVE":
                self.connection.execute(
                    "UPDATE extraction_versions SET status='ACTIVE', "
                    "activated_at=COALESCE(activated_at, ?), superseded_at=NULL, "
                    "error_summary=?, result_sha256=COALESCE(?, result_sha256), "
                    "statistics_json=COALESCE(?, statistics_json) WHERE version_id=?",
                    (
                        now,
                        error_summary,
                        result_sha256,
                        json.dumps(statistics, ensure_ascii=False) if statistics is not None else None,
                        version_id,
                    ),
                )
            elif status == "SUPERSEDED":
                self.connection.execute(
                    "UPDATE extraction_versions SET status='SUPERSEDED', "
                    "superseded_at=?, error_summary=? WHERE version_id=?",
                    (now, error_summary, version_id),
                )
            else:
                self.connection.execute(
                    "UPDATE extraction_versions SET status=?, error_summary=?, "
                    "result_sha256=COALESCE(?, result_sha256), "
                    "statistics_json=COALESCE(?, statistics_json) WHERE version_id=?",
                    (
                        status,
                        error_summary,
                        result_sha256,
                        json.dumps(statistics, ensure_ascii=False) if statistics is not None else None,
                        version_id,
                    ),
                )
        return self.get_extraction_version(version_id)

    def activate_extraction_versions(
        self,
        project_id: str,
        activations: dict[str, dict[str, Any]],
        *,
        set_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically switch projections and active-version metadata.

        ``activations`` maps side -> {version_id, chapters, paragraphs, summary}.
        """

        now = utc_now()
        with self._lock, self.connection:
            for side, payload in activations.items():
                new_version_id = payload["version_id"]
                state = self.connection.execute(
                    "SELECT active_version_id FROM project_extraction_state "
                    "WHERE project_id = ? AND side = ?",
                    (project_id, side),
                ).fetchone()
                old_version_id = state[0] if state else None
                if old_version_id and old_version_id != new_version_id:
                    self.connection.execute(
                        "UPDATE extraction_versions SET status='SUPERSEDED', "
                        "superseded_at=? WHERE version_id=? AND status='ACTIVE'",
                        (now, old_version_id),
                    )
                self.connection.execute(
                    "UPDATE extraction_versions SET status='ACTIVE', "
                    "activated_at=COALESCE(activated_at, ?), superseded_at=NULL, "
                    "error_summary=NULL WHERE version_id=?",
                    (now, new_version_id),
                )
                self._replace_extraction_rows(
                    side,
                    payload["chapters"],
                    payload["paragraphs"],
                    payload["summary"],
                    "EXTRACTED",
                    now,
                )
                self.connection.execute(
                    """
                    INSERT INTO project_extraction_state(
                        project_id, side, active_version_id, active_set_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(project_id, side) DO UPDATE SET
                        active_version_id=excluded.active_version_id,
                        active_set_id=excluded.active_set_id,
                        updated_at=excluded.updated_at
                    """,
                    (project_id, side, new_version_id, set_id, now),
                )
            if set_id:
                source_version_id = activations["source"]["version_id"]
                target_version_id = activations["target"]["version_id"]
                self.connection.execute(
                    "UPDATE extraction_sets SET status='SUPERSEDED', superseded_at=? "
                    "WHERE project_id = ? AND status='ACTIVE' AND set_id <> ?",
                    (now, project_id, set_id),
                )
                self.connection.execute(
                    """
                    INSERT INTO extraction_sets(
                        set_id, project_id, source_version_id, target_version_id,
                        status, created_at, activated_at, superseded_at
                    ) VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?, NULL)
                    ON CONFLICT(set_id) DO UPDATE SET
                        status='ACTIVE', activated_at=excluded.activated_at,
                        superseded_at=NULL
                    """,
                    (set_id, project_id, source_version_id, target_version_id, now, now),
                )
            else:
                self.connection.execute(
                    "UPDATE project_extraction_state SET active_set_id=NULL, "
                    "updated_at=? WHERE project_id=?",
                    (now, project_id),
                )
        return {
            side: self.get_active_extraction_version(project_id, side)
            for side in activations
        }

    def list_extraction_sets(self, project_id: str) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.connection.execute(
                "SELECT * FROM extraction_sets WHERE project_id = ? "
                "ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        ]

    def upsert_run(self, run_id: str, status: str, manifest: dict[str, Any]) -> None:
        now = utc_now()
        with self._lock, self.connection:
            self.connection.execute(
                """
                INSERT INTO runs(run_id, status, created_at, updated_at, manifest_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status=excluded.status,
                    updated_at=excluded.updated_at,
                    manifest_json=excluded.manifest_json
                """,
                (run_id, status, now, now, json.dumps(manifest, ensure_ascii=False)),
            )

    def list_runs(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM runs ORDER BY created_at DESC, run_id"
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["manifest"] = json.loads(item.pop("manifest_json"))
            result.append(item)
        return result

    def integrity_check(self) -> bool:
        rows = self.connection.execute("PRAGMA quick_check").fetchall()
        return bool(rows) and all(str(row[0]).lower() == "ok" for row in rows)


__all__ = ["AppDatabase", "ProjectDatabase", "utc_now"]
