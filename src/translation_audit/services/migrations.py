"""Additive SQLite schemas and migration runner for Stage 10."""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

APP_MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS projects (
            project_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            project_dir TEXT NOT NULL,
            status TEXT NOT NULL,
            source_language TEXT,
            target_language TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_used_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_projects_updated
            ON projects(updated_at DESC);
        """,
    ),
    (
        2,
        """
        CREATE TABLE IF NOT EXISTS providers (
            provider_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            provider_type TEXT NOT NULL,
            base_url TEXT NOT NULL,
            model TEXT NOT NULL,
            temperature REAL NOT NULL,
            top_p REAL,
            max_output_tokens INTEGER NOT NULL,
            timeout_seconds REAL NOT NULL,
            input_cost_per_million REAL,
            output_cost_per_million REAL,
            credential_ref TEXT,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_test_at TEXT,
            last_test_status TEXT,
            last_test_message TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_providers_updated
            ON providers(updated_at DESC);
        """,
    ),
    (
        3,
        """
        ALTER TABLE providers ADD COLUMN provider_kind TEXT NOT NULL DEFAULT 'CUSTOM_OPENAI';
        ALTER TABLE providers ADD COLUMN protocol TEXT NOT NULL DEFAULT 'OPENAI_CHAT';
        ALTER TABLE providers ADD COLUMN session_id TEXT;
        ALTER TABLE providers ADD COLUMN model_metadata_json TEXT NOT NULL DEFAULT '{}';
        CREATE INDEX IF NOT EXISTS idx_providers_kind
            ON providers(provider_kind, updated_at DESC);
        """,
    ),
]

PROJECT_MIGRATIONS: list[tuple[int, str]] = [    (
        1,
        """
        CREATE TABLE IF NOT EXISTS project_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS files (
            side TEXT PRIMARY KEY CHECK (side IN ('source', 'target')),
            original_filename TEXT NOT NULL,
            stored_filename TEXT NOT NULL,
            format TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            encoding TEXT,
            imported_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS extraction (
            side TEXT PRIMARY KEY CHECK (side IN ('source', 'target')),
            status TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chapters (
            chapter_id TEXT PRIMARY KEY,
            side TEXT NOT NULL CHECK (side IN ('source', 'target')),
            ordinal INTEGER NOT NULL,
            title TEXT NOT NULL,
            source_files_json TEXT NOT NULL,
            spine_indices_json TEXT NOT NULL,
            paragraph_count INTEGER NOT NULL,
            node_type_counts_json TEXT NOT NULL,
            detection_method TEXT NOT NULL,
            confidence REAL,
            text_sha256 TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_chapters_side_ordinal
            ON chapters(side, ordinal);
        CREATE TABLE IF NOT EXISTS paragraphs (
            paragraph_id TEXT PRIMARY KEY,
            chapter_id TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('source', 'target')),
            ordinal INTEGER NOT NULL,
            node_type TEXT NOT NULL,
            text_preview TEXT NOT NULL,
            text_sha256 TEXT NOT NULL,
            char_start INTEGER,
            char_end INTEGER,
            locator_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_paragraphs_chapter_ordinal
            ON paragraphs(chapter_id, ordinal);
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            manifest_json TEXT NOT NULL
        );
        """,
    ),
    (
        2,
        """
        CREATE TABLE IF NOT EXISTS audit_runs (
            run_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            chapter_id TEXT NOT NULL,
            source_chapter_id TEXT NOT NULL,
            target_chapter_id TEXT NOT NULL,
            status TEXT NOT NULL,
            provider_id TEXT NOT NULL,
            provider_name TEXT NOT NULL,
            provider_type TEXT NOT NULL,
            model TEXT NOT NULL,
            prompt_id TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            prompt_sha256 TEXT NOT NULL,
            input_hash TEXT NOT NULL,
            task_count INTEGER NOT NULL,
            succeeded_tasks INTEGER NOT NULL DEFAULT 0,
            failed_tasks INTEGER NOT NULL DEFAULT 0,
            validation_failures INTEGER NOT NULL DEFAULT 0,
            issue_count INTEGER NOT NULL DEFAULT 0,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            cost_estimate_json TEXT NOT NULL,
            config_json TEXT NOT NULL,
            manifest_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            updated_at TEXT NOT NULL,
            error_message TEXT,
            report_path TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_audit_runs_project_updated
            ON audit_runs(project_id, updated_at DESC);
        CREATE TABLE IF NOT EXISTS run_tasks (
            task_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            chapter_id TEXT NOT NULL,
            window_id TEXT NOT NULL,
            status TEXT NOT NULL,
            attempt INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 2,
            source_paragraph_ids_json TEXT NOT NULL,
            target_paragraph_ids_json TEXT NOT NULL,
            alignment_refs_json TEXT NOT NULL,
            input_json TEXT NOT NULL,
            input_hash TEXT NOT NULL,
            prompt_id TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            prompt_sha256 TEXT NOT NULL,
            rendered_prompt_sha256 TEXT,
            request_json TEXT,
            response_path TEXT,
            response_sha256 TEXT,
            validated_path TEXT,
            validation_json TEXT,
            error_message TEXT,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            provider_model TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_run_tasks_run_status
            ON run_tasks(run_id, status);
        CREATE TABLE IF NOT EXISTS run_issues (
            run_id TEXT NOT NULL,
            issue_id TEXT NOT NULL,
            chapter_id TEXT NOT NULL,
            severity INTEGER NOT NULL,
            confidence REAL NOT NULL,
            category TEXT NOT NULL,
            issue_json TEXT NOT NULL,
            PRIMARY KEY (run_id, issue_id)
        );
        CREATE INDEX IF NOT EXISTS idx_run_issues_run_severity
            ON run_issues(run_id, severity DESC);
        CREATE TABLE IF NOT EXISTS run_events (
            event_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            task_id TEXT,
            event_type TEXT NOT NULL,
            message TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_run_events_run_created
            ON run_events(run_id, created_at);
        """,
    ),
    (
        3,
        """
        CREATE TABLE IF NOT EXISTS extraction_versions (
            version_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('source', 'target')),
            version_number INTEGER NOT NULL,
            status TEXT NOT NULL,
            parser_version TEXT NOT NULL,
            extraction_schema_version TEXT NOT NULL,
            source_file_sha256 TEXT NOT NULL,
            result_sha256 TEXT,
            statistics_json TEXT NOT NULL DEFAULT '{}',
            error_summary TEXT,
            artifact_dir TEXT NOT NULL,
            created_at TEXT NOT NULL,
            activated_at TEXT,
            superseded_at TEXT,
            UNIQUE(project_id, side, version_number)
        );
        CREATE INDEX IF NOT EXISTS idx_extraction_versions_project_side
            ON extraction_versions(project_id, side, version_number DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS uq_extraction_versions_active
            ON extraction_versions(project_id, side) WHERE status = 'ACTIVE';
        CREATE TABLE IF NOT EXISTS project_extraction_state (
            project_id TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('source', 'target')),
            active_version_id TEXT,
            active_set_id TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (project_id, side)
        );
        CREATE TABLE IF NOT EXISTS extraction_sets (
            set_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            source_version_id TEXT NOT NULL,
            target_version_id TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            activated_at TEXT,
            superseded_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_extraction_sets_project
            ON extraction_sets(project_id, created_at DESC);
        """,
    ),
]

# Stage 16F-pre Phase C tables are deliberately not part of PROJECT_MIGRATIONS.
# They are applied only by the anomaly-window service, which is scoped to the
# authorized isolated project, so the original project database is never altered.
PHASE_C_MIGRATIONS: list[tuple[int, str]] = [
    (
        100,
        """
        CREATE TABLE IF NOT EXISTS s16f_scan_records (
            scan_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            semantic_snapshot_hash TEXT NOT NULL,
            input_digest TEXT NOT NULL,
            scanner_version TEXT NOT NULL,
            rule_set_version TEXT NOT NULL,
            overlay_version INTEGER NOT NULL,
            extraction_set_id TEXT NOT NULL,
            source_extraction_version_id TEXT NOT NULL,
            target_extraction_version_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            anomaly_count INTEGER NOT NULL,
            scan_status TEXT NOT NULL,
            source_scan_path TEXT,
            source_scan_sha256 TEXT,
            source_snapshot_path TEXT,
            source_snapshot_sha256 TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE(project_id, snapshot_id, input_digest, scanner_version, rule_set_version)
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_scans_project
            ON s16f_scan_records(project_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS s16f_anomaly_records (
            scan_id TEXT NOT NULL,
            anomaly_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            chapter_mapping_id TEXT,
            chapter_id TEXT,
            anomaly_type TEXT NOT NULL,
            severity_class TEXT NOT NULL,
            classification TEXT NOT NULL,
            confidence REAL NOT NULL,
            related_alignment_ids_json TEXT NOT NULL,
            source_paragraph_ids_json TEXT NOT NULL,
            target_paragraph_ids_json TEXT NOT NULL,
            left_context_ids_json TEXT NOT NULL,
            right_context_ids_json TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            context_reference_json TEXT NOT NULL,
            protected_manual_relations_json TEXT NOT NULL,
            lifecycle_status TEXT NOT NULL DEFAULT 'NEW',
            manual_protected INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(scan_id, anomaly_id),
            FOREIGN KEY(scan_id) REFERENCES s16f_scan_records(scan_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_anomaly_snapshot
            ON s16f_anomaly_records(project_id, snapshot_id, anomaly_id);
        CREATE INDEX IF NOT EXISTS idx_s16f_anomaly_filters
            ON s16f_anomaly_records(scan_id, chapter_id, classification, lifecycle_status);

        CREATE TABLE IF NOT EXISTS s16f_anomaly_windows (
            window_id TEXT PRIMARY KEY,
            scan_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            chapter_mapping_id TEXT,
            chapter_id TEXT,
            member_anomaly_ids_json TEXT NOT NULL,
            source_paragraph_range_json TEXT NOT NULL,
            target_paragraph_range_json TEXT NOT NULL,
            related_alignment_ids_json TEXT NOT NULL,
            context_window_json TEXT NOT NULL,
            primary_anomaly_type TEXT NOT NULL,
            classification TEXT NOT NULL,
            lifecycle_status TEXT NOT NULL DEFAULT 'NEW',
            protected_manual_relations_json TEXT NOT NULL,
            grouping_version TEXT NOT NULL,
            group_fingerprint TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(scan_id, group_fingerprint),
            FOREIGN KEY(scan_id) REFERENCES s16f_scan_records(scan_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_windows_filters
            ON s16f_anomaly_windows(project_id, snapshot_id, chapter_id, classification, lifecycle_status);

        CREATE TABLE IF NOT EXISTS s16f_anomaly_window_members (
            window_id TEXT NOT NULL,
            scan_id TEXT NOT NULL,
            anomaly_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            role TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(window_id, anomaly_id),
            FOREIGN KEY(window_id) REFERENCES s16f_anomaly_windows(window_id) ON DELETE CASCADE,
            FOREIGN KEY(scan_id, anomaly_id) REFERENCES s16f_anomaly_records(scan_id, anomaly_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_window_members_anomaly
            ON s16f_anomaly_window_members(scan_id, anomaly_id);

        CREATE TABLE IF NOT EXISTS s16f_lifecycle_events (
            event_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            window_id TEXT,
            from_status TEXT,
            to_status TEXT NOT NULL,
            actor_type TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_lifecycle_entity
            ON s16f_lifecycle_events(project_id, entity_type, entity_id, created_at);

        CREATE TABLE IF NOT EXISTS s16f_scan_changes (
            change_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            scan_id TEXT NOT NULL,
            previous_scan_id TEXT,
            anomaly_id TEXT NOT NULL,
            change_type TEXT NOT NULL,
            details_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(scan_id) REFERENCES s16f_scan_records(scan_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_scan_changes_scan
            ON s16f_scan_changes(scan_id, change_type);
        """,
    ),
]


PHASE_D_MIGRATIONS: list[tuple[int, str]] = [
    (
        101,
        """
        CREATE TABLE IF NOT EXISTS s16f_recovery_tasks (
            task_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            window_id TEXT NOT NULL,
            scan_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            semantic_snapshot_hash TEXT NOT NULL,
            input_digest TEXT NOT NULL,
            extraction_set_id TEXT NOT NULL,
            source_extraction_version_id TEXT NOT NULL,
            target_extraction_version_id TEXT NOT NULL,
            overlay_version INTEGER NOT NULL,
            chapter_id TEXT,
            chapter_mapping_id TEXT,
            search_level TEXT NOT NULL,
            search_strategy_version TEXT NOT NULL,
            prompt_id TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            prompt_sha256 TEXT NOT NULL DEFAULT '',
            provider_id TEXT NOT NULL,
            model_id TEXT NOT NULL,
            task_status TEXT NOT NULL,
            is_test_fixture INTEGER NOT NULL DEFAULT 0,
            parent_task_id TEXT,
            budget_json TEXT NOT NULL,
            input_context_json TEXT NOT NULL,
            input_hash TEXT NOT NULL,
            candidate_summary_json TEXT NOT NULL,
            error_message TEXT,
            escalation_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT,
            UNIQUE(project_id, window_id, snapshot_id, search_level,
                   search_strategy_version, prompt_version, provider_id, model_id,
                   is_test_fixture)
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_recovery_tasks_project
            ON s16f_recovery_tasks(project_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_s16f_recovery_tasks_window
            ON s16f_recovery_tasks(window_id, search_level);

        CREATE TABLE IF NOT EXISTS s16f_recovery_attempts (
            attempt_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            attempt_number INTEGER NOT NULL,
            provider_id TEXT NOT NULL,
            model_id TEXT NOT NULL,
            request_timestamp TEXT NOT NULL,
            response_timestamp TEXT,
            http_status INTEGER,
            finish_reason TEXT,
            raw_response_json TEXT,
            content TEXT,
            usage_json TEXT NOT NULL DEFAULT '{}',
            usage_available INTEGER NOT NULL DEFAULT 0,
            validation_status TEXT NOT NULL,
            validation_errors_json TEXT NOT NULL DEFAULT '[]',
            error_summary TEXT,
            is_test_fixture INTEGER NOT NULL DEFAULT 0,
            attempt_path TEXT,
            response_path TEXT,
            UNIQUE(task_id, attempt_number),
            FOREIGN KEY(task_id) REFERENCES s16f_recovery_tasks(task_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_recovery_attempts_task
            ON s16f_recovery_attempts(task_id, attempt_number);

        CREATE TABLE IF NOT EXISTS s16f_recovery_suggestions (
            suggestion_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            window_id TEXT NOT NULL,
            attempt_id TEXT NOT NULL,
            hypothesis_type TEXT NOT NULL,
            suggestion_json TEXT NOT NULL,
            schema_valid INTEGER NOT NULL,
            program_valid INTEGER NOT NULL,
            validation_errors_json TEXT NOT NULL DEFAULT '[]',
            warnings_json TEXT NOT NULL DEFAULT '[]',
            structural_validity TEXT NOT NULL,
            semantic_confidence REAL NOT NULL,
            status TEXT NOT NULL,
            is_test_fixture INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(task_id) REFERENCES s16f_recovery_tasks(task_id) ON DELETE CASCADE,
            FOREIGN KEY(attempt_id) REFERENCES s16f_recovery_attempts(attempt_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_recovery_suggestions_task
            ON s16f_recovery_suggestions(task_id, status);

        CREATE TABLE IF NOT EXISTS s16f_recovery_candidates (
            candidate_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            window_id TEXT NOT NULL,
            direction TEXT NOT NULL,
            rank INTEGER NOT NULL,
            source_ids_json TEXT NOT NULL,
            target_ids_json TEXT NOT NULL,
            score REAL NOT NULL,
            basis_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(task_id, direction, rank),
            FOREIGN KEY(task_id) REFERENCES s16f_recovery_tasks(task_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_recovery_candidates_task
            ON s16f_recovery_candidates(task_id, direction, rank);
        """,
    ),
]


PHASE_E_MIGRATIONS: list[tuple[int, str]] = [
    (
        102,
        """
        CREATE TABLE IF NOT EXISTS s16f_recovery_changesets (
            changeset_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            semantic_snapshot_hash TEXT NOT NULL,
            input_digest TEXT NOT NULL,
            scan_id TEXT,
            window_id TEXT,
            recovery_search_task_id TEXT,
            suggestion_id TEXT NOT NULL,
            source_extraction_version_id TEXT NOT NULL,
            target_extraction_version_id TEXT NOT NULL,
            extraction_set_id TEXT NOT NULL,
            chapter_id TEXT NOT NULL,
            chapter_mapping_id TEXT,
            change_type TEXT NOT NULL,
            expected_overlay_version INTEGER NOT NULL,
            changes_json TEXT NOT NULL,
            affected_paragraph_ids_json TEXT NOT NULL,
            affected_alignment_ids_json TEXT NOT NULL,
            validation_result_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL,
            reason TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            is_test_fixture INTEGER NOT NULL DEFAULT 0,
            approved_by TEXT,
            applied_by TEXT,
            undone_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            validated_at TEXT,
            approved_at TEXT,
            applied_at TEXT,
            undone_at TEXT,
            apply_record_json TEXT NOT NULL DEFAULT '{}',
            undo_record_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE(project_id, suggestion_id, fingerprint)
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_changesets_project
            ON s16f_recovery_changesets(project_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_s16f_changesets_status
            ON s16f_recovery_changesets(project_id, status, chapter_id);

        CREATE TABLE IF NOT EXISTS s16f_changeset_events (
            event_id TEXT PRIMARY KEY,
            changeset_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            from_status TEXT,
            to_status TEXT NOT NULL,
            actor_type TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(changeset_id) REFERENCES s16f_recovery_changesets(changeset_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_changeset_events
            ON s16f_changeset_events(changeset_id, created_at);

        CREATE TABLE IF NOT EXISTS s16f_changeset_operations (
            operation_id TEXT PRIMARY KEY,
            changeset_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            operation_type TEXT NOT NULL,
            overlay_version_before INTEGER NOT NULL,
            overlay_version_after INTEGER NOT NULL,
            overlay_sha256_before TEXT,
            overlay_sha256_after TEXT,
            before_overlay_exists INTEGER NOT NULL,
            before_overlay_json TEXT NOT NULL,
            after_overlay_json TEXT NOT NULL,
            scan_json TEXT NOT NULL DEFAULT '{}',
            actor_type TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            undo_of_operation_id TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(changeset_id) REFERENCES s16f_recovery_changesets(changeset_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_changeset_operations
            ON s16f_changeset_operations(changeset_id, created_at);

        CREATE TABLE IF NOT EXISTS s16f_changeset_conflicts (
            conflict_id TEXT PRIMARY KEY,
            changeset_id TEXT NOT NULL,
            other_changeset_id TEXT,
            conflict_type TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(changeset_id) REFERENCES s16f_recovery_changesets(changeset_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_changeset_conflicts
            ON s16f_changeset_conflicts(changeset_id, created_at);
        """,
    ),
]


PHASE_G_MIGRATIONS: list[tuple[int, str]] = [
    (
        103,
        """
        CREATE TABLE IF NOT EXISTS s16f_suggestion_reviews (
            review_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            suggestion_id TEXT NOT NULL,
            action TEXT NOT NULL,
            reason TEXT NOT NULL,
            actor_type TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            original_suggestion_json TEXT NOT NULL,
            revised_suggestion_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_s16f_suggestion_reviews
            ON s16f_suggestion_reviews(project_id, task_id, suggestion_id, created_at);
        """,
    ),
]


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


_MIGRATION_LOCKS: dict[str, threading.RLock] = {}
_MIGRATION_LOCKS_GUARD = threading.Lock()


def migration_lock_for_path(path: str | Path) -> threading.RLock:
    """Return the process-wide migration lock for one database file."""

    key = os.path.normcase(os.path.abspath(os.fspath(path)))
    with _MIGRATION_LOCKS_GUARD:
        lock = _MIGRATION_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _MIGRATION_LOCKS[key] = lock
        return lock


def _migration_lock(connection: sqlite3.Connection) -> threading.RLock:
    """Serialize migration checks per database file across threads/instances.

    Each ProjectDatabase/AppDatabase instance owns a per-thread SQLite
    connection, but multiple instances can point at the same database file and
    open/migrate it concurrently (for example a read request opening a project
    database while the creating request is still applying its first
    migration). The registry lock covers only the short migration section, not
    normal queries.
    """

    path = ""
    try:
        rows = connection.execute("PRAGMA database_list").fetchall()
        for row in rows:
            if str(row[1]) == "main":
                path = str(row[2] or "")
                break
    except sqlite3.Error:
        path = ""
    if path:
        return migration_lock_for_path(path)
    with _MIGRATION_LOCKS_GUARD:
        lock = _MIGRATION_LOCKS.get(f"connection:{id(connection)}")
        if lock is None:
            lock = threading.RLock()
            _MIGRATION_LOCKS[f"connection:{id(connection)}"] = lock
        return lock


def apply_migrations(
    connection: sqlite3.Connection,
    migrations: Iterable[tuple[int, str]],
    label: str,
) -> None:
    with _migration_lock(connection):
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        applied = {
            int(row[0])
            for row in connection.execute("SELECT version FROM schema_migrations").fetchall()
        }
        for version, sql in migrations:
            if version in applied:
                continue
            statements = [item.strip() for item in sql.split(";") if item.strip()]
            try:
                with connection:
                    for statement in statements:
                        connection.execute(statement)
                    connection.execute(
                        "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                        (version, _now()),
                    )
            except sqlite3.Error as exc:
                raise RuntimeError(f"{label} migration {version} failed: {exc}") from exc


__all__ = [
    "APP_MIGRATIONS",
    "PROJECT_MIGRATIONS",
    "PHASE_C_MIGRATIONS",
    "PHASE_D_MIGRATIONS",
    "PHASE_E_MIGRATIONS",
    "PHASE_G_MIGRATIONS",
    "apply_migrations",
]
