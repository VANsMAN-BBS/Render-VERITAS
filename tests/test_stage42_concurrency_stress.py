"""Stage 42: real-SQLite concurrent read/write and transaction stress test.

Uses only an isolated temporary database. No mocks; every operation goes
through a real AppDatabase connection. Writes persist actual rows, and the
final database is checked with PRAGMA integrity_check/foreign_key_check.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import tempfile
import threading
import time
import traceback
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from translation_audit.services.storage import AppDatabase, utc_now

_REPO_ROOT = Path(__file__).resolve().parents[1]


class _ForceRollback(Exception):
    pass


def _insert_raw_project(connection: sqlite3.Connection, project_id: str, name: str) -> None:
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


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, math.ceil(len(sorted_values) * fraction) - 1))
    return sorted_values[index]


def test_stage42_concurrent_read_write_transaction_stress(tmp_path: Path) -> None:
    duration = float(os.environ.get("STAGE42_STRESS_SECONDS", "30"))
    db_path = tmp_path / "stage42_stress.db"
    db = AppDatabase(db_path)

    seed_ids = [f"PRJ_S42_SEED_{index:03d}" for index in range(40)]
    seed_names = {pid: f"Seed Project {index}" for index, pid in enumerate(seed_ids)}
    updater_ids = ["PRJ_S42_UPD_0", "PRJ_S42_UPD_1"]
    churn_id = "PRJ_S42_CHURN"

    for pid in seed_ids:
        db.create_project(
            project_id=pid,
            name=seed_names[pid],
            project_dir=f"projects/{pid}",
            status="CREATED",
        )
    for pid in updater_ids:
        db.create_project(
            project_id=pid,
            name="updater:0",
            project_dir=f"projects/{pid}",
            status="CREATED",
        )
    db.create_project(
        project_id=churn_id,
        name="churn:initial",
        project_dir=f"projects/{churn_id}",
        status="CREATED",
    )

    read_thread_count = 16
    writer_thread_count = 4
    updater_thread_count = 2
    rollback_thread_count = 1
    churn_thread_count = 1
    total_worker_threads = (
        read_thread_count
        + writer_thread_count
        + updater_thread_count
        + rollback_thread_count
        + churn_thread_count
    )

    stop = threading.Event()
    errors: list[dict[str, Any]] = []
    errors_lock = threading.Lock()
    latencies_lock = threading.Lock()
    read_latencies: list[list[float]] = [[] for _ in range(read_thread_count)]
    reader_counts = [0] * read_thread_count
    writer_counts = [0] * writer_thread_count
    updater_counts = [0] * updater_thread_count
    updater_last_names: dict[int, str] = {}
    churn_stats = {"deletes": 0, "creates": 0}
    rollback_stats = {"count": 0}
    write_latencies: list[list[float]] = [[] for _ in range(10)]
    operational_errors = 0
    database_locked_errors = 0
    index_errors = 0

    def record_error(kind: str, exc: BaseException) -> None:
        nonlocal operational_errors, database_locked_errors, index_errors
        with errors_lock:
            if kind == "IndexError":
                index_errors += 1
            if isinstance(exc, sqlite3.OperationalError):
                operational_errors += 1
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    database_locked_errors += 1
            errors.append(
                {
                    "kind": kind,
                    "type": type(exc).__name__,
                    "message": str(exc),
                    "thread": threading.current_thread().name,
                    "time_monotonic": time.monotonic(),
                    "traceback": traceback.format_exc(limit=8),
                }
            )

    def reader(index: int) -> None:
        local: list[float] = []
        seed_id = seed_ids[index % len(seed_ids)]
        seed_name = seed_names[seed_id]
        missing_id = f"PRJ_S42_MISSING_{index}"
        iteration = 0
        try:
            while not stop.is_set():
                iteration += 1
                started = time.perf_counter()
                project = db.get_project(seed_id)
                local.append(time.perf_counter() - started)
                if project is None or project["name"] != seed_name:
                    raise AssertionError(f"get_project wrong result: {project!r}")

                started = time.perf_counter()
                missing = db.get_project(missing_id)
                local.append(time.perf_counter() - started)
                if missing is not None:
                    raise AssertionError(f"missing project returned {missing!r}")

                started = time.perf_counter()
                row = db.connection.execute(
                    "SELECT * FROM projects WHERE project_id = ?", (seed_id,)
                ).fetchone()
                local.append(time.perf_counter() - started)
                if row is None or row["name"] != seed_name:
                    raise AssertionError(f"single-row select wrong result: {row!r}")

                started = time.perf_counter()
                many = db.connection.execute(
                    "SELECT project_id FROM projects ORDER BY project_id LIMIT 25"
                ).fetchall()
                local.append(time.perf_counter() - started)
                if len(many) != 25:
                    raise AssertionError(f"multi-row select returned {len(many)} rows")

                started = time.perf_counter()
                empty = db.connection.execute(
                    "SELECT * FROM projects WHERE status = ?", ("NO_SUCH_STATUS_S42",)
                ).fetchall()
                local.append(time.perf_counter() - started)
                if empty:
                    raise AssertionError(f"empty query returned rows: {empty!r}")

                reader_counts[index] += 5
                if iteration % 5 == 0:
                    started = time.perf_counter()
                    projects = db.list_projects()
                    local.append(time.perf_counter() - started)
                    if len(projects) < 40:
                        raise AssertionError(f"list_projects returned only {len(projects)} rows")
                    reader_counts[index] += 1
                # Paced so the mixed workload stays continuous for the full
                # duration without flooding the WAL or starving writers.
                time.sleep(0.02)
        except Exception as exc:
            record_error("reader", exc)
        finally:
            read_latencies[index] = local

    def writer(index: int) -> None:
        local: list[float] = []
        sequence = 0
        try:
            while not stop.is_set():
                pid = f"PRJ_S42_WRITER_{index}_{sequence:06d}"
                name = f"Writer {index}-{sequence}"
                started = time.perf_counter()
                created = db.create_project(
                    project_id=pid,
                    name=name,
                    project_dir=f"projects/{pid}",
                    status="CREATED",
                )
                local.append(time.perf_counter() - started)
                if created.get("project_id") != pid or created.get("name") != name:
                    raise AssertionError(f"create_project wrong result: {created!r}")
                sequence += 1
                writer_counts[index] = sequence
                time.sleep(0.05)
        except Exception as exc:
            record_error("writer", exc)
        finally:
            write_latencies[index] = local

    def updater(index: int) -> None:
        local: list[float] = []
        pid = updater_ids[index]
        sequence = 0
        try:
            while not stop.is_set():
                sequence += 1
                name = f"updater:{index}:{sequence}"
                status = "ALIGNED" if sequence % 2 == 0 else "CREATED"
                started = time.perf_counter()
                updated = db.update_project(pid, name=name, status=status)
                local.append(time.perf_counter() - started)
                if updated is None or updated["name"] != name or updated["status"] != status:
                    raise AssertionError(f"update_project wrong result: {updated!r}")
                updater_counts[index] = sequence
                updater_last_names[index] = name
                time.sleep(0.03)
        except Exception as exc:
            record_error("updater", exc)
        finally:
            write_latencies[4 + index] = local

    def churn() -> None:
        local: list[float] = []
        try:
            while not stop.is_set():
                started = time.perf_counter()
                deleted = db.delete_project(churn_id)
                local.append(time.perf_counter() - started)
                if not deleted:
                    raise AssertionError("churn delete should have deleted the record")
                churn_stats["deletes"] += 1
                started = time.perf_counter()
                created = db.create_project(
                    project_id=churn_id,
                    name="churn:recreated",
                    project_dir=f"projects/{churn_id}",
                    status="CREATED",
                )
                local.append(time.perf_counter() - started)
                if created.get("project_id") != churn_id or created.get("name") != "churn:recreated":
                    raise AssertionError(f"churn create wrong result: {created!r}")
                churn_stats["creates"] += 1
                time.sleep(0.05)
        except Exception as exc:
            record_error("churn", exc)
        finally:
            write_latencies[6] = local

    def rollback_worker() -> None:
        local: list[float] = []
        sequence = 0
        try:
            while not stop.is_set():
                sequence += 1
                pid = f"PRJ_S42_RB_{sequence:07d}"
                started = time.perf_counter()
                try:
                    with db.connection:
                        _insert_raw_project(db.connection, pid, "rollback-only")
                        raise _ForceRollback("intentional transaction rollback")
                except _ForceRollback:
                    rollback_stats["count"] += 1
                    local.append(time.perf_counter() - started)
                time.sleep(0.03)
        except Exception as exc:
            record_error("rollback", exc)
        finally:
            write_latencies[7] = local

    threads: list[threading.Thread] = []
    for index in range(read_thread_count):
        threads.append(threading.Thread(target=reader, args=(index,), name=f"s42-reader-{index}"))
    for index in range(writer_thread_count):
        threads.append(threading.Thread(target=writer, args=(index,), name=f"s42-writer-{index}"))
    for index in range(updater_thread_count):
        threads.append(threading.Thread(target=updater, args=(index,), name=f"s42-updater-{index}"))
    threads.append(threading.Thread(target=churn, name="s42-churn"))
    threads.append(threading.Thread(target=rollback_worker, name="s42-rollback"))

    started_at = time.monotonic()
    for thread in threads:
        thread.start()

    # Run for at least 30 seconds and guarantee each reader performed at least
    # 500 queries (16 readers x 500 = 8,000 minimum reads).
    while True:
        if errors:
            stop.set()
            break
        elapsed = time.monotonic() - started_at
        if elapsed >= duration and min(reader_counts) >= 600:
            break
        time.sleep(0.05)
    stop.set()
    for thread in threads:
        thread.join()
    elapsed = time.monotonic() - started_at

    # Validate the isolated database using fresh queries on the main connection.
    writer_total = sum(writer_counts)
    updater_total = sum(updater_counts)
    writer_rows = db.connection.execute(
        "SELECT COUNT(*) FROM projects WHERE project_id LIKE 'PRJ_S42_WRITER_%'"
    ).fetchone()[0]
    rollback_rows = db.connection.execute(
        "SELECT COUNT(*) FROM projects WHERE project_id LIKE 'PRJ_S42_RB_%'"
    ).fetchone()[0]
    total_rows = db.connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
    distinct_rows = db.connection.execute(
        "SELECT COUNT(DISTINCT project_id) FROM projects"
    ).fetchone()[0]
    non_null_bad = db.connection.execute(
        "SELECT COUNT(*) FROM projects WHERE project_id IS NULL OR name IS NULL "
        "OR status IS NULL OR created_at IS NULL OR updated_at IS NULL"
    ).fetchone()[0]
    integrity_rows = db.connection.execute("PRAGMA integrity_check").fetchall()
    foreign_key_rows = db.connection.execute("PRAGMA foreign_key_check").fetchall()

    seeded_ok = all(
        (row := db.get_project(pid)) is not None and row["name"] == seed_names[pid]
        for pid in seed_ids
    )
    updater_ok = all(
        (row := db.get_project(pid)) is not None
        and row["name"] == updater_last_names.get(index)
        for index, pid in enumerate(updater_ids)
    )
    churn_row = db.get_project(churn_id)
    expected_total = len(seed_ids) + len(updater_ids) + 1 + writer_total
    integrity_ok = (
        bool(integrity_rows)
        and all(str(row[0]).lower() == "ok" for row in integrity_rows)
        and not foreign_key_rows
    )

    all_read_latencies = [value for group in read_latencies for value in group]
    sorted_read_latencies = sorted(all_read_latencies)
    all_write_latencies = [value for group in write_latencies for value in group]
    sorted_write_latencies = sorted(all_write_latencies)

    stats_before_close = db._connection_stats()
    db.close()
    stats_after_close = db._connection_stats()
    connection_leak_ok = (
        stats_before_close["open"] == 1
        and stats_before_close["created"] == total_worker_threads + 1
        and stats_before_close["closed"] == total_worker_threads
        and stats_after_close["open"] == 0
        and stats_after_close["registered"] == 0
        and stats_after_close["closed"] == stats_after_close["created"]
    )

    total_reads = sum(reader_counts)
    churn_writes = churn_stats["deletes"] + churn_stats["creates"]
    total_writes = writer_total + updater_total + churn_writes
    success_transactions = total_writes
    metrics = {
        "duration_seconds": round(elapsed, 3),
        "worker_threads": total_worker_threads,
        "read_threads": read_thread_count,
        "writer_threads": writer_thread_count,
        "updater_threads": updater_thread_count,
        "churn_threads": churn_thread_count,
        "rollback_threads": rollback_thread_count,
        "reader_counts": reader_counts,
        "reader_min_queries": min(reader_counts),
        "total_reads": total_reads,
        "writer_counts": writer_counts,
        "writer_total": writer_total,
        "updater_counts": updater_counts,
        "updater_total": updater_total,
        "churn_deletes": churn_stats["deletes"],
        "churn_creates": churn_stats["creates"],
        "total_writes": total_writes,
        "success_transactions": success_transactions,
        "rollback_transactions": rollback_stats["count"],
        "index_errors": index_errors,
        "operational_errors": operational_errors,
        "database_locked_errors": database_locked_errors,
        "error_count": len(errors),
        "errors": errors[:10],
        "integrity_check": "ok" if integrity_ok else "FAIL",
        "integrity_rows": [list(row) for row in integrity_rows],
        "foreign_key_violations": len(foreign_key_rows),
        "total_rows": total_rows,
        "distinct_primary_keys": distinct_rows,
        "expected_total_rows": expected_total,
        "non_null_field_violations": non_null_bad,
        "writer_rows_in_db": writer_rows,
        "rollback_rows_in_db": rollback_rows,
        "seed_rows_valid": seeded_ok,
        "updater_rows_valid": updater_ok,
        "churn_row_present": churn_row is not None,
        "read_avg_ms": round((sum(all_read_latencies) / len(all_read_latencies)) * 1000, 4)
        if all_read_latencies
        else 0.0,
        "read_p95_ms": round(_percentile(sorted_read_latencies, 0.95) * 1000, 4),
        "read_max_ms": round((sorted_read_latencies[-1] if sorted_read_latencies else 0.0) * 1000, 4),
        "write_avg_ms": round((sum(all_write_latencies) / len(all_write_latencies)) * 1000, 4)
        if all_write_latencies
        else 0.0,
        "write_p95_ms": round(_percentile(sorted_write_latencies, 0.95) * 1000, 4),
        "write_max_ms": round((sorted_write_latencies[-1] if sorted_write_latencies else 0.0) * 1000, 4),
        "connection_stats_before_close": stats_before_close,
        "connection_stats_after_close": stats_after_close,
        "connection_leak_check": "PASS" if connection_leak_ok else "FAIL",
        "sqlite_version": sqlite3.sqlite_version,
    }

    output_dir = _REPO_ROOT / "artifacts" / "stage42"
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "stage42_stress_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    assert elapsed >= duration
    assert total_worker_threads == 24
    assert min(reader_counts) >= 500
    assert total_reads >= 8000
    assert errors == [], errors[:3]
    assert index_errors == 0
    assert operational_errors == 0
    assert database_locked_errors == 0
    assert integrity_ok
    assert total_rows == expected_total, (total_rows, expected_total)
    assert distinct_rows == total_rows
    assert non_null_bad == 0
    assert writer_rows == writer_total
    assert rollback_rows == 0
    assert seeded_ok
    assert updater_ok
    assert churn_row is not None
    assert connection_leak_ok
    assert stats_before_close["close_requested"] == 0
    assert all(count > 0 for count in writer_counts)
    assert all(count > 0 for count in updater_counts)
    assert churn_stats["deletes"] == churn_stats["creates"] > 0
    assert rollback_stats["count"] > 0
    assert all(value >= 0 for value in [metrics["read_avg_ms"], metrics["read_p95_ms"]])
