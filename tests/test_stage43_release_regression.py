"""Stage 43: release-blocking regression checks found by packaged smoke tests."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from translation_audit.services.migrations import PROJECT_MIGRATIONS
from translation_audit.services.storage import ProjectDatabase


def test_concurrent_first_open_of_same_project_database_serializes_migrations(
    tmp_path: Path,
) -> None:
    """Concurrent requests may open a just-created project DB at the same time.

    Each ProjectDatabase instance uses its own connection, but migration
    accounting is per database file; concurrent first opens must not race on
    the schema_migrations primary key.
    """

    for round_index in range(3):
        path = tmp_path / f"project_race_{round_index}.db"
        worker_count = 12
        barrier = threading.Barrier(worker_count, timeout=20)
        errors: list[tuple[str, str]] = []
        results: list[dict[str, str | None]] = []
        lock = threading.Lock()

        def worker(index: int) -> None:
            db: ProjectDatabase | None = None
            try:
                barrier.wait()
                db = ProjectDatabase(path)
                db.set_meta(f"worker_{index}", str(index))
                with lock:
                    results.append(
                        {
                            "worker": db.get_meta(f"worker_{index}"),
                            "schema_version": db.get_meta("schema_version"),
                        }
                    )
            except Exception as exc:  # pragma: no cover - assertion below reports details
                with lock:
                    errors.append((type(exc).__name__, str(exc)))
            finally:
                if db is not None:
                    db.close()

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(worker_count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        assert not errors, errors
        assert len(results) == worker_count
        with ProjectDatabase(path) as db:
            rows = db.connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
            versions = [int(row[0]) for row in rows]
            assert versions == sorted(version for version, _ in PROJECT_MIGRATIONS)
            assert db.connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            for index in range(worker_count):
                assert db.get_meta(f"worker_{index}") == str(index)


def test_concurrent_opens_of_existing_project_database_do_not_fail(tmp_path: Path) -> None:
    path = tmp_path / "project_existing.db"
    with ProjectDatabase(path) as db:
        db.set_meta("project_id", "PRJ_STAGE43_CONCURRENT")
        db.set_meta("schema_version", "1")

    worker_count = 16
    barrier = threading.Barrier(worker_count, timeout=20)
    errors: list[tuple[str, str]] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        try:
            barrier.wait()
            with ProjectDatabase(path) as db:
                assert db.get_meta("project_id") == "PRJ_STAGE43_CONCURRENT"
                assert db.get_files() == []
                assert db.list_runs() == []
                assert db.connection.execute("SELECT 1").fetchone()[0] == 1
        except Exception as exc:
            with lock:
                errors.append((type(exc).__name__, str(exc)))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(worker_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not errors, errors
    connection = sqlite3.connect(str(path))
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        connection.close()
