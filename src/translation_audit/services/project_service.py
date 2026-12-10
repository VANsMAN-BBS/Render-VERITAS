"""Project lifecycle service for single-book local projects."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

from ..utils.paths import atomic_write_json, ensure_dir
from .errors import InvalidProjectError, ProjectNotFoundError
from .runtime import RuntimeConfig
from .storage import AppDatabase, ProjectDatabase, utc_now


class ProjectService:
    def __init__(self, config: RuntimeConfig) -> None:
        self.config = config.ensure()
        self.app_db = AppDatabase(config.app_db_path)

    def close(self) -> None:
        self.app_db.close()

    def __enter__(self) -> "ProjectService":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _project_db(self, project_id: str) -> ProjectDatabase:
        return ProjectDatabase(self.config.project_db_path(project_id))

    def _ensure_dir_layout(self, project_id: str) -> Path:
        root = self.config.project_dir(project_id)
        for sub in ("input", "extracted", "alignment", "runs", "logs", "cache"):
            ensure_dir(root / sub)
        return root

    def create_project(
        self,
        name: str,
        *,
        source_language: str | None = None,
        target_language: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(name, str):
            raise InvalidProjectError("project name must be a string")
        cleaned = name.strip()
        if not cleaned:
            raise InvalidProjectError("project name must not be empty")
        if len(cleaned) > 200:
            raise InvalidProjectError("project name is too long")
        project_id = "PRJ_" + uuid.uuid4().hex[:12]
        root = self._ensure_dir_layout(project_id)
        relative_dir = str(Path("projects") / project_id)
        self.app_db.create_project(
            project_id=project_id,
            name=cleaned,
            project_dir=relative_dir,
            source_language=source_language,
            target_language=target_language,
            status="CREATED",
        )
        with self._project_db(project_id) as db:
            db.set_meta("project_id", project_id)
            db.set_meta("schema_version", "1")
            db.set_meta("created_at", utc_now())
        self.snapshot(project_id)
        return self.get_project(project_id)

    def get_project(self, project_id: str) -> dict[str, Any]:
        row = self.app_db.get_project(project_id)
        if row is None:
            raise ProjectNotFoundError(f"project not found: {project_id}")
        root = self.config.project_dir(project_id)
        if not root.exists():
            raise ProjectNotFoundError(f"project directory missing: {project_id}")
        files: list[dict[str, Any]] = []
        extraction: dict[str, Any] = {}
        runs: list[dict[str, Any]] = []
        db_path = self.config.project_db_path(project_id)
        if db_path.exists():
            with self._project_db(project_id) as db:
                files = db.get_files()
                for side in ("source", "target"):
                    item = db.get_extraction(side)
                    if item:
                        extraction[side] = item
                runs = db.list_runs()
        return {
            "project_id": row["project_id"],
            "name": row["name"],
            "status": row["status"],
            "source_language": row["source_language"],
            "target_language": row["target_language"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_used_at": row["last_used_at"],
            "files": files,
            "extraction": extraction,
            "runs": runs,
        }

    def list_projects(self) -> list[dict[str, Any]]:
        return [self.get_project(row["project_id"]) for row in self.app_db.list_projects()]

    def update_project(self, project_id: str, **fields: Any) -> dict[str, Any]:
        if self.app_db.get_project(project_id) is None:
            raise ProjectNotFoundError(f"project not found: {project_id}")
        if "name" in fields:
            value = fields["name"]
            if not isinstance(value, str):
                raise InvalidProjectError("project name must be a string")
            cleaned = value.strip()
            if not cleaned:
                raise InvalidProjectError("project name must not be empty")
            if len(cleaned) > 200:
                raise InvalidProjectError("project name is too long")
            fields["name"] = cleaned
        self.app_db.update_project(project_id, **fields)
        self.snapshot(project_id)
        return self.get_project(project_id)

    def touch(self, project_id: str) -> None:
        self.app_db.touch_project(project_id)

    def delete_project(self, project_id: str) -> None:
        row = self.app_db.get_project(project_id)
        if row is None:
            raise ProjectNotFoundError(f"project not found: {project_id}")
        root = self.config.project_dir(project_id)
        # Only project data is removed; the user's original imported file is outside this tree.
        if root.exists():
            shutil.rmtree(root)
        self.app_db.delete_project(project_id)

    def snapshot(self, project_id: str) -> None:
        payload = self.get_project(project_id)
        target = self.config.project_dir(project_id) / "project.json"
        atomic_write_json(target, payload)

    def refresh_status(self, project_id: str) -> str:
        with self._project_db(project_id) as db:
            files = {item["side"] for item in db.get_files()}
            extracted = {
                side
                for side in ("source", "target")
                if (item := db.get_extraction(side)) and item["status"] == "EXTRACTED"
            }
        if {"source", "target"} <= extracted:
            status = "EXTRACTED"
        elif {"source", "target"} <= files:
            status = "FILES_IMPORTED"
        elif files:
            status = "PARTIALLY_IMPORTED"
        else:
            status = "CREATED"
        self.app_db.update_project(project_id, status=status)
        self.app_db.touch_project(project_id)
        self.snapshot(project_id)
        return status


__all__ = ["ProjectService"]
