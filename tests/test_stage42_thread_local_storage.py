"""Stage 42: thread-local SQLite connection lifecycle, isolation and transaction tests."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from translation_audit.services import storage
from translation_audit.services.errors import StorageCorruptionError, StorageError
from translation_audit.services.storage import AppDatabase, ProjectDatabase, utc_now


def _seed_project(db: AppDatabase, project_id: str = "PRJ_SEED", name: str = "Seed") -> None:
    db.create_project(
        project_id=project_id,
        name=name,
        project_dir=f"projects/{project_id}",
        status="CREATED",
    )


def _pragma(connection: sqlite3.Connection, name: str):
    return connection.execute(f"PRAGMA {name}").fetchone()[0]


def _insert_project_sql(connection: sqlite3.Connection, project_id: str, name: str) -> None:
    now = utc_now()
    connection.execute(
        """
        INSERT INTO projects(
            project_id, name, project_dir, status, source_language,
            target_language, created_at, updated_at, last_used_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            project_id,
            name,
            f"projects/{project_id}",
            "CREATED",
            None,
            None,
            now,
            now,
            now,
        ),
    )


def test_connection_defaults_enable_thread_affinity_timeout_and_pragmas(tmp_path: Path) -> None:
    path = tmp_path / "app.db"
    db = AppDatabase(path)
    try:
        connection = db.connection
        assert isinstance(connection, sqlite3.Connection)
        assert connection.row_factory is sqlite3.Row
        assert connection.isolation_level == "IMMEDIATE"
        assert _pragma(connection, "foreign_keys") == 1
        assert _pragma(connection, "busy_timeout") == 30000
        assert str(_pragma(connection, "journal_mode")).lower() == "wal"
        expected_path = str(path.resolve()).replace("\\", "/").lower()
        databases = connection.execute("PRAGMA database_list").fetchall()
        main_file = next(row[2] for row in databases if row[1] == "main")
        assert str(Path(main_file).resolve()).replace("\\", "/").lower() == expected_path
        # sqlite3 default thread ownership is active: this main-thread
        # connection cannot be used from a worker thread.
        seen: list[str] = []

        def try_cross_thread() -> None:
            try:
                connection.execute("SELECT 1").fetchone()
            except sqlite3.ProgrammingError as exc:
                seen.append(str(exc))

        thread = threading.Thread(target=try_cross_thread)
        thread.start()
        thread.join()
        assert seen and "same thread" in seen[0].lower()
        stats = db._connection_stats()
        assert stats["created"] == 1
        assert stats["closed"] == 0
        assert stats["open"] == 1
    finally:
        db.close()
    assert db._connection_stats()["open"] == 0


@pytest.mark.parametrize("thread_count", [1, 2, 4, 8, 16, 32])
def test_connection_is_created_once_per_thread_and_reused(
    tmp_path: Path, thread_count: int
) -> None:
    path = tmp_path / f"app_{thread_count}.db"
    db = AppDatabase(path)
    _seed_project(db, "PRJ_SEED", "Seed Project")
    main_connection = db.connection
    results: dict[int, dict[str, object]] = {}
    kept_connections: list[sqlite3.Connection] = []
    lock = threading.Lock()
    barrier = threading.Barrier(thread_count, timeout=20)

    def worker(index: int) -> None:
        barrier.wait()
        first = db.connection
        second = db.connection
        project = db.get_project("PRJ_SEED")
        files = db.connection.execute("PRAGMA database_list").fetchall()
        main_file = next(row[2] for row in files if row[1] == "main")
        with lock:
            kept_connections.append(first)
            results[index] = {
                "same_object": first is second,
                "first_id": id(first),
                "same_as_main": first is main_connection,
                "name": project["name"] if project else None,
                "path": str(Path(main_file).resolve()).replace("\\", "/").lower(),
            }

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(thread_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    expected_path = str(path.resolve()).replace("\\", "/").lower()
    assert len(results) == thread_count
    assert all(item["same_object"] is True for item in results.values())
    assert all(item["same_as_main"] is False for item in results.values())
    assert all(item["name"] == "Seed Project" for item in results.values())
    assert all(item["path"] == expected_path for item in results.values())
    assert len({item["first_id"] for item in results.values()}) == thread_count
    assert len(kept_connections) == thread_count

    # Each worker thread's connection was closed on its owning thread when the
    # thread-local handle was released; no leaked handles remain.
    stats = db._connection_stats()
    assert stats == {
        "created": thread_count + 1,
        "closed": thread_count,
        "open": 1,
        "close_requested": 0,
        "registered": 1,
        "closed_flag": 0,
    }
    for connection in kept_connections:
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    db.close()
    assert db._connection_stats() == {
        "created": thread_count + 1,
        "closed": thread_count + 1,
        "open": 0,
        "close_requested": 0,
        "registered": 0,
        "closed_flag": 1,
    }
    # Close is idempotent.
    db.close()
    assert db._connection_stats()["closed"] == thread_count + 1
    with pytest.raises(sqlite3.ProgrammingError):
        _ = db.connection


def test_project_database_also_uses_thread_local_connections(tmp_path: Path) -> None:
    path = tmp_path / "project.db"
    with ProjectDatabase(path) as db:
        db.set_meta("owner", "main")
        results: list[dict[str, object]] = []

        def worker(index: int) -> None:
            db.set_meta(f"worker_{index}", str(index))
            first = db.connection
            second = db.connection
            results.append(
                {
                    "same": first is second,
                    "is_main": first is main_connection,
                    "all_foreign_keys": _pragma(first, "foreign_keys"),
                    "busy_timeout": _pragma(first, "busy_timeout"),
                    "mode": str(_pragma(first, "journal_mode")).lower(),
                }
            )
            results[-1]["get"] = db.get_meta(f"worker_{index}")

        main_connection = db.connection
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(results) == 8
        assert all(item["same"] for item in results)
        assert all(not item["is_main"] for item in results)
        assert all(item["all_foreign_keys"] == 1 for item in results)
        assert all(item["busy_timeout"] == 30000 for item in results)
        assert all(item["mode"] == "wal" for item in results)
        assert all(item["get"] == str(i) for i, item in enumerate(results))
        stats = db._connection_stats()
        assert stats["created"] == 9
        assert stats["closed"] == 8
        assert stats["open"] == 1

    assert db._connection_stats()["open"] == 0
    with pytest.raises(sqlite3.ProgrammingError):
        _ = db.connection
    with ProjectDatabase(path) as reopened:
        assert reopened.get_meta("owner") == "main"
        for index in range(8):
            assert reopened.get_meta(f"worker_{index}") == str(index)


def test_cross_thread_use_and_close_are_rejected_while_owner_is_alive(tmp_path: Path) -> None:
    db = AppDatabase(tmp_path / "app.db")
    _seed_project(db)
    worker_connection: list[sqlite3.Connection] = []
    ready = threading.Event()
    release = threading.Event()
    worker_ok: list[bool] = []

    def worker() -> None:
        connection = db.connection
        assert db.get_project("PRJ_SEED") is not None
        worker_connection.append(connection)
        ready.set()
        release.wait(timeout=10)
        # Main-thread attempts must not have closed or broken this handle.
        assert connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
        worker_ok.append(True)

    thread = threading.Thread(target=worker)
    thread.start()
    assert ready.wait(timeout=10)
    raw = worker_connection[0]
    with pytest.raises(sqlite3.ProgrammingError) as use_error:
        raw.execute("SELECT 1")
    assert "same thread" in str(use_error.value).lower()
    with pytest.raises(sqlite3.ProgrammingError) as close_error:
        raw.close()
    assert "same thread" in str(close_error.value).lower()
    release.set()
    thread.join()
    assert worker_ok == [True]
    assert db._connection_stats()["open"] == 1  # main handle only
    db.close()


def test_close_marks_other_threads_pending_then_owner_closes_without_racing(
    tmp_path: Path,
) -> None:
    db = AppDatabase(tmp_path / "app.db")
    _seed_project(db)
    ready = threading.Event()
    release = threading.Event()
    worker_result: dict[str, object] = {}

    def worker() -> None:
        raw = db.connection
        assert db.get_project("PRJ_SEED")["name"] == "Seed"
        ready.set()
        release.wait(timeout=10)
        # db.close() ran on another thread: it must not have closed this
        # connection behind the owner thread's back.
        worker_result["raw_alive_after_main_close"] = (
            raw.execute("SELECT 1").fetchone()[0] == 1
        )
        try:
            db.connection
        except sqlite3.ProgrammingError as exc:
            worker_result["after_close_error"] = str(exc)
        else:
            worker_result["after_close_error"] = None

    thread = threading.Thread(target=worker)
    thread.start()
    assert ready.wait(timeout=10)
    # Do not race an active owner operation; test explicitly controls timing.
    # Worker is parked on `release`; main close must mark it pending instead
    # of closing the worker-owned SQLite connection from the wrong thread.
    db.close()
    mid_stats = db._connection_stats()
    assert mid_stats["closed"] == 1  # main-thread connection closed locally
    assert mid_stats["open"] == 1
    assert mid_stats["close_requested"] >= 1
    release.set()
    thread.join()
    assert worker_result["raw_alive_after_main_close"] is True
    assert worker_result["after_close_error"] == "Cannot operate on a closed database."
    final_stats = db._connection_stats()
    assert final_stats["open"] == 0
    assert final_stats["closed"] == final_stats["created"] == 2
    assert final_stats["registered"] == 0
    # Re-close while no handles remain is a safe no-op.
    db.close()
    assert db._connection_stats()["closed"] == 2


def test_initialization_failure_does_not_leave_half_open_connections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"this is definitely not a sqlite database file")
    with pytest.raises(StorageCorruptionError):
        AppDatabase(corrupt)
    corrupt.unlink()  # succeeds on Windows only if no SQLite handle leaked
    assert not corrupt.exists()

    corrupt_project = tmp_path / "project_corrupt.db"
    corrupt_project.write_bytes(b"not a database")
    with pytest.raises(StorageCorruptionError):
        ProjectDatabase(corrupt_project)
    corrupt_project.unlink()

    created: list[sqlite3.Connection] = []
    real_connect = storage._connect

    def tracing_connect(path: Path, *, verify_integrity: bool = True) -> sqlite3.Connection:
        connection = real_connect(path, verify_integrity=verify_integrity)
        created.append(connection)
        return connection

    def failing_migrations(*args, **kwargs):
        raise RuntimeError("synthetic migration failure")

    monkeypatch.setattr(storage, "_connect", tracing_connect)
    monkeypatch.setattr(storage, "apply_migrations", failing_migrations)
    with pytest.raises(StorageError, match="synthetic migration failure"):
        AppDatabase(tmp_path / "migration_fail_app.db")
    with pytest.raises(StorageError, match="synthetic migration failure"):
        ProjectDatabase(tmp_path / "migration_fail_project.db")
    assert len(created) == 2
    for connection in created:
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")


def test_multiple_database_instances_keep_connection_state_isolated(tmp_path: Path) -> None:
    path_a = tmp_path / "shared.db"
    path_b = tmp_path / "other.db"
    first = AppDatabase(path_a)
    second = AppDatabase(path_a)
    third = AppDatabase(path_b)
    try:
        assert first.connection is not second.connection
        assert first.connection is not third.connection
        _seed_project(first, "PRJ_FIRST", "First")
        assert second.get_project("PRJ_FIRST") is not None
        assert third.get_project("PRJ_FIRST") is None
        second.create_project(
            project_id="PRJ_SECOND",
            name="Second",
            project_dir="projects/PRJ_SECOND",
            status="CREATED",
        )
        assert first.get_project("PRJ_SECOND")["name"] == "Second"

        # Closing one instance must not affect other instances' connections.
        first.close()
        assert first._connection_stats()["open"] == 0
        assert second._connection_stats()["open"] == 1
        assert third._connection_stats()["open"] == 1
        assert second.get_project("PRJ_FIRST")["name"] == "First"
        third.create_project(
            project_id="PRJ_THIRD",
            name="Third",
            project_dir="projects/PRJ_THIRD",
            status="CREATED",
        )

        # Thread-local state is per instance, not process-global.
        observed: dict[int, tuple[int, int]] = {}

        def worker() -> None:
            observed[threading.get_ident()] = (
                id(second.connection) if second.get_project("PRJ_FIRST") else 0,
                id(third.connection) if third.get_project("PRJ_THIRD") else 0,
            )

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        assert len(observed) == 1
        conn2, conn3 = next(iter(observed.values()))
        assert conn2 and conn3 and conn2 != conn3
        assert second._connection_stats()["open"] == 1
        assert third._connection_stats()["open"] == 1
    finally:
        first.close()
        second.close()
        third.close()
    assert second._connection_stats()["open"] == 0
    assert third._connection_stats()["open"] == 0


def test_commit_rollback_and_uncommitted_isolation_between_threads(tmp_path: Path) -> None:
    db = AppDatabase(tmp_path / "app.db")
    _seed_project(db)
    try:
        # Rollback on exception in a context-managed transaction.
        with pytest.raises(RuntimeError, match="force rollback"):
            with db.connection:
                _insert_project_sql(db.connection, "PRJ_RB", "Rollback")
                raise RuntimeError("force rollback")
        assert db.get_project("PRJ_RB") is None

        # Commit persists and is visible to a separate thread's connection.
        with db.connection:
            _insert_project_sql(db.connection, "PRJ_OK", "Committed")
        seen: list[str | None] = []

        def read_committed() -> None:
            seen.append(db.get_project("PRJ_OK")["name"])

        thread = threading.Thread(target=read_committed)
        thread.start()
        thread.join()
        assert seen == ["Committed"]

        # A worker's uncommitted write is not visible to another thread and
        # disappears completely when that worker rolls back.
        inserted = threading.Event()
        roll_back = threading.Event()
        write_result: dict[str, object] = {}
        read_result: dict[str, object] = {}

        def writer() -> None:
            try:
                with db.connection:
                    _insert_project_sql(db.connection, "PRJ_PENDING", "Pending")
                    inserted.set()
                    assert roll_back.wait(timeout=10)
                    raise RuntimeError("abort transaction")
            except RuntimeError:
                write_result["rolled_back"] = True

        def reader() -> None:
            assert inserted.wait(timeout=10)
            read_result["during"] = db.get_project("PRJ_PENDING")
            roll_back.set()

        writer_thread = threading.Thread(target=writer)
        reader_thread = threading.Thread(target=reader)
        writer_thread.start()
        reader_thread.start()
        writer_thread.join()
        reader_thread.join()
        assert write_result == {"rolled_back": True}
        assert read_result["during"] is None
        assert db.get_project("PRJ_PENDING") is None
        assert db.get_project("PRJ_SEED")["name"] == "Seed"
    finally:
        db.close()

    # Same rollback/commit guarantees for ProjectDatabase.
    project_path = tmp_path / "project.db"
    with ProjectDatabase(project_path) as project_db:
        with pytest.raises(RuntimeError):
            with project_db.connection:
                project_db.connection.execute(
                    "INSERT INTO project_meta(key, value) VALUES (?, ?)",
                    ("rolled_back", "1"),
                )
                raise RuntimeError("rollback meta")
        assert project_db.get_meta("rolled_back") is None
        with project_db.connection:
            project_db.connection.execute(
                "INSERT INTO project_meta(key, value) VALUES (?, ?)",
                ("committed", "1"),
            )
        assert project_db.get_meta("committed") == "1"


def test_multiple_instances_concurrent_writes_preserve_every_row(tmp_path: Path) -> None:
    path = tmp_path / "multi.db"
    seed_db = AppDatabase(path)
    seed_db.close()

    thread_count = 8
    rows_per_thread = 25
    errors: list[tuple[str, str]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(thread_count, timeout=20)
    instances: list[AppDatabase] = []

    def worker(index: int) -> None:
        db = AppDatabase(path)
        with lock:
            instances.append(db)
        try:
            barrier.wait()
            for seq in range(rows_per_thread):
                project_id = f"PRJ_MULTI_{index:02d}_{seq:03d}"
                try:
                    created = db.create_project(
                        project_id=project_id,
                        name=f"Multi {index}-{seq}",
                        project_dir=f"projects/{project_id}",
                        status="CREATED",
                    )
                    assert created["project_id"] == project_id
                except Exception as exc:  # collected and asserted below
                    with lock:
                        errors.append((type(exc).__name__, str(exc)))
        finally:
            db.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(thread_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(instances) == thread_count
    for instance in instances:
        stats = instance._connection_stats()
        assert stats["open"] == 0
        assert stats["closed"] == stats["created"]

    verify = AppDatabase(path)
    try:
        rows = verify.connection.execute(
            "SELECT project_id, name FROM projects WHERE project_id LIKE 'PRJ_MULTI_%' "
            "ORDER BY project_id"
        ).fetchall()
        expected = thread_count * rows_per_thread
        assert len(rows) == expected
        assert len({row["project_id"] for row in rows}) == expected
        assert verify.connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == expected
        assert verify.connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        verify.close()


def test_concurrent_same_record_updates_using_begin_immediate_do_not_lose_updates(
    tmp_path: Path,
) -> None:
    path = tmp_path / "counter.db"
    seed = AppDatabase(path)
    seed.create_project(
        project_id="PRJ_COUNTER",
        name="counter:0",
        project_dir="projects/PRJ_COUNTER",
        status="CREATED",
    )
    seed.close()

    workers = 8
    increments_per_worker = 25
    total_expected = workers * increments_per_worker
    errors: list[tuple[str, str]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(workers, timeout=20)

    def increment_worker() -> None:
        db = AppDatabase(path)
        try:
            barrier.wait()
            for _ in range(increments_per_worker):
                connection = db.connection
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT name FROM projects WHERE project_id = ?",
                        ("PRJ_COUNTER",),
                    ).fetchone()
                    current = int(str(row["name"]).split(":")[1])
                    connection.execute(
                        "UPDATE projects SET name = ?, updated_at = ? WHERE project_id = ?",
                        (f"counter:{current + 1}", utc_now(), "PRJ_COUNTER"),
                    )
                    connection.commit()
                except Exception as exc:
                    connection.rollback()
                    with lock:
                        errors.append((type(exc).__name__, str(exc)))
                    return
        finally:
            db.close()

    threads = [threading.Thread(target=increment_worker) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    check = AppDatabase(path)
    try:
        final = check.get_project("PRJ_COUNTER")
        assert final is not None
        assert final["name"] == f"counter:{total_expected}"
        assert check.connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        check.close()
