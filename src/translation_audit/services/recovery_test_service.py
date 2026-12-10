"""Create and validate an isolated live recovery test project.

The source project is read-only. The new project gets independent files, a
backed-up SQLite database, independent overlay/recovery directories, and no
Phase C/D/E/G history copied from the source.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import sqlite3
from typing import Any

from ..alignment.integrity_scanner import build_project_snapshot
from .errors import ServiceError
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import ProjectDatabase


class RecoveryTestEnvironmentError(ServiceError):
    code = "RECOVERY_TEST_ENVIRONMENT_ERROR"
    status_code = 400


def _sha_json(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def _sha_file(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _extraction_signature(path: pathlib.Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    chapters = []
    for chapter in payload.get("chapters") or []:
        chapters.append(
            {
                "chapter_id": chapter.get("chapter_id"),
                "paragraphs": [
                    {
                        "paragraph_id": paragraph.get("paragraph_id"),
                        "ordinal": paragraph.get("ordinal"),
                        "node_type": paragraph.get("node_type"),
                        "text": paragraph.get("normalized_text")
                        or paragraph.get("raw_text")
                        or "",
                    }
                    for paragraph in chapter.get("paragraphs") or []
                ],
            }
        )
    return {
        "sha256": _sha_json(chapters),
        "chapter_count": len(chapters),
        "paragraph_count": sum(len(chapter["paragraphs"]) for chapter in chapters),
    }


class RecoveryTestEnvironmentService:
    def __init__(
        self,
        runtime: RuntimeConfig,
        projects: ProjectService,
        *,
        source_project_ids: set[str] | None = None,
    ) -> None:
        self.runtime = runtime
        self.projects = projects
        self.source_project_ids = set(source_project_ids or [])

    def _assert_source(self, project_id: str) -> None:
        if self.source_project_ids and project_id not in self.source_project_ids:
            raise RecoveryTestEnvironmentError(
                "test project can only be copied from the authorized source project"
            )
        self.projects.get_project(project_id)

    @staticmethod
    def _copy_db(source: pathlib.Path, target: pathlib.Path) -> None:
        if target.exists():
            target.unlink()
        for suffix in ("-wal", "-shm"):
            candidate = pathlib.Path(str(target) + suffix)
            if candidate.exists():
                candidate.unlink()
        source_connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        target_connection = sqlite3.connect(str(target))
        try:
            source_connection.backup(target_connection)
        finally:
            target_connection.close()
            source_connection.close()

    @staticmethod
    def _clear_recovery_history(db: ProjectDatabase) -> None:
        tables = [
            row[0]
            for row in db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        ]
        with db.connection:
            for table in tables:
                if table.startswith("s16f_"):
                    db.connection.execute(f"DELETE FROM {table}")
            for table in ("audit_runs", "run_tasks", "run_issues"):
                if table in tables:
                    db.connection.execute(f"DELETE FROM {table}")

    def create_from_project(
        self,
        source_project_id: str,
        *,
        name: str,
        actor_id: str = "LOCAL_USER",
    ) -> dict[str, Any]:
        self._assert_source(source_project_id)
        source = self.projects.get_project(source_project_id)
        test_project = self.projects.create_project(
            name,
            source_language=source.get("source_language"),
            target_language=source.get("target_language"),
        )
        test_project_id = test_project["project_id"]
        source_dir = self.runtime.project_dir(source_project_id)
        target_dir = self.runtime.project_dir(test_project_id)

        for relative in ("input", "extracted"):
            source_path = source_dir / relative
            if not source_path.is_dir():
                raise RecoveryTestEnvironmentError(
                    f"source project is missing {relative}"
                )
            shutil.copytree(
                source_path, target_dir / relative, dirs_exist_ok=True
            )
        source_alignment = source_dir / "alignment"
        if not source_alignment.is_dir():
            raise RecoveryTestEnvironmentError("source project is missing alignment")
        shutil.copytree(
            source_alignment,
            target_dir / "alignment",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("ai", "ai_evidence"),
        )

        self._copy_db(
            source_dir / "project.db",
            target_dir / "project.db",
        )
        db = ProjectDatabase(target_dir / "project.db")
        try:
            self._clear_recovery_history(db)
            db.set_meta("project_id", test_project_id)
            db.set_meta("recovery_test_source_project_id", source_project_id)
        finally:
            db.close()

        report = self.validate_isolation(source_project_id, test_project_id)
        report["test_project_id"] = test_project_id
        report["test_project_name"] = name
        report["actor_id"] = actor_id
        return report

    def validate_isolation(
        self, source_project_id: str, test_project_id: str
    ) -> dict[str, Any]:
        self._assert_source(source_project_id)
        self.projects.get_project(test_project_id)
        source_dir = self.runtime.project_dir(source_project_id)
        test_dir = self.runtime.project_dir(test_project_id)
        if source_dir.resolve() == test_dir.resolve():
            raise RecoveryTestEnvironmentError("source and test project paths overlap")
        source_snapshot = build_project_snapshot(self.runtime, source_project_id)
        test_snapshot = build_project_snapshot(self.runtime, test_project_id)
        source_extract = _extraction_signature(
            source_dir / "extracted" / "source.json"
        )
        test_extract = _extraction_signature(
            test_dir / "extracted" / "source.json"
        )
        source_target = _extraction_signature(
            source_dir / "extracted" / "target.json"
        )
        test_target = _extraction_signature(
            test_dir / "extracted" / "target.json"
        )
        source_overlay_path = source_dir / "alignment" / "overlay" / "manual.json"
        test_overlay_path = test_dir / "alignment" / "overlay" / "manual.json"
        overlay_equal = (
            source_overlay_path.is_file()
            and test_overlay_path.is_file()
            and _sha_file(source_overlay_path) == _sha_file(test_overlay_path)
        ) or (not source_overlay_path.exists() and not test_overlay_path.exists())

        source_hashes = {
            str(path.relative_to(source_dir)).replace("\\", "/"): _sha_file(path)
            for path in sorted((source_dir / "alignment").rglob("*"))
            if path.is_file()
            and "ai" not in path.parts
            and "ai_evidence" not in path.parts
        }
        test_hashes = {
            str(path.relative_to(test_dir)).replace("\\", "/"): _sha_file(path)
            for path in sorted((test_dir / "alignment").rglob("*"))
            if path.is_file()
            and "ai" not in path.parts
            and "ai_evidence" not in path.parts
        }
        checks = {
            "source_paragraph_count_equal": source_extract["paragraph_count"]
            == test_extract["paragraph_count"]
            and source_target["paragraph_count"] == test_target["paragraph_count"],
            "source_text_equal": source_extract["sha256"] == test_extract["sha256"],
            "target_text_equal": source_target["sha256"] == test_target["sha256"],
            "extraction_set_hash_equal": (
                source_extract["sha256"],
                source_target["sha256"],
            )
            == (test_extract["sha256"], test_target["sha256"]),
            "semantic_hash_equal": source_snapshot["relation_semantic_hash"]
            == test_snapshot["relation_semantic_hash"],
            "overlay_equal": overlay_equal,
            "overlay_version_equal": int(source_snapshot["overlay_version"])
            == int(test_snapshot["overlay_version"]),
            "alignment_files_equal": source_hashes == test_hashes,
            "different_project_paths": source_dir.resolve() != test_dir.resolve(),
            "source_recovery_data_absent": not any(
                (test_dir / relative).exists()
                for relative in ("recovery_search", "s16f_changesets")
            ),
        }
        return {
            "schema_version": "1.0.0",
            "source_project_id": source_project_id,
            "test_project_id": test_project_id,
            "source_snapshot_id": source_snapshot["snapshot_id"],
            "test_snapshot_id": test_snapshot["snapshot_id"],
            "source_semantic_snapshot_hash": source_snapshot[
                "relation_semantic_hash"
            ],
            "test_semantic_snapshot_hash": test_snapshot["relation_semantic_hash"],
            "source_overlay_version": source_snapshot["overlay_version"],
            "test_overlay_version": test_snapshot["overlay_version"],
            "source_extraction": source_extract,
            "test_extraction": test_extract,
            "source_target_extraction": source_target,
            "test_target_extraction": test_target,
            "source_dir": str(source_dir),
            "test_dir": str(test_dir),
            "checks": checks,
            "verdict": "PASS" if all(checks.values()) else "FAIL",
        }


__all__ = ["RecoveryTestEnvironmentError", "RecoveryTestEnvironmentService"]
