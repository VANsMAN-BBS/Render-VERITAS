"""Configuration loading and project/workspace management."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .utils.hashing import sha256_file
from .utils.paths import (
    ProjectPaths,
    atomic_copy_file,
    atomic_write_json,
    ensure_dir,
    read_json,
)
from .utils.text import normalize_text

LOGGER = logging.getLogger(__name__)
_BOOK_ID_RE = re.compile(r"^BOOK_[A-Za-z0-9_]{4,80}$")


class ConfigError(RuntimeError):
    """Raised when configuration or project state is invalid."""


class ProjectError(RuntimeError):
    """Raised when a book project cannot be created or loaded."""


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp with a ``Z`` suffix."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _deep_merge(base: dict[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        value = read_json(path)
    except FileNotFoundError as exc:
        raise ConfigError(f"configuration file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid JSON in configuration file {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConfigError(f"configuration root must be an object: {path}")
    return value


def _find_resource_root() -> Path:
    candidates: list[Path] = []
    env_root = os.environ.get("TAUDIT_RESOURCE_ROOT")
    if env_root:
        candidates.append(Path(env_root).expanduser())
    # Editable/source checkout: src/translation_audit/config.py -> repo root.
    candidates.append(Path(__file__).resolve().parents[2])
    candidates.append(Path.cwd())
    # Wheel data-files location used by setuptools.
    candidates.append(Path(sys.prefix) / "share" / "translation_audit")
    for candidate in candidates:
        if (candidate / "config" / "default.json").exists() and (
            candidate / "schemas" / "audit_result.schema.json"
        ).exists():
            return candidate.resolve()
    raise ConfigError(
        "could not locate config/ and schemas/; run from the repository or set "
        "TAUDIT_RESOURCE_ROOT to a directory containing both"
    )


@dataclass
class AppConfig:
    """Resolved application configuration and version metadata."""

    project_root: Path
    config_path: Path
    raw: dict[str, Any]
    versions: dict[str, str]
    severity_rules: dict[str, Any]
    category_rules: dict[str, Any]

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> "AppConfig":
        project_root = _find_resource_root()
        config_dir = project_root / "config"
        default_path = config_dir / "default.json"
        merged = _read_json_object(default_path)

        selected_value = config_path or os.environ.get("TAUDIT_CONFIG")
        selected_path = Path(selected_value).expanduser() if selected_value else default_path
        if not selected_path.is_absolute():
            selected_path = (Path.cwd() / selected_path).resolve()
        if selected_path != default_path:
            merged = _deep_merge(merged, _read_json_object(selected_path))

        versions = _read_json_object(config_dir / "schema_version.json")
        severity = _read_json_object(config_dir / "severity_rules.json")
        categories = _read_json_object(config_dir / "category_rules.json")
        config = cls(
            project_root=project_root,
            config_path=selected_path,
            raw=merged,
            versions=versions,
            severity_rules=severity,
            category_rules=categories,
        )
        config.validate()
        return config

    def validate(self) -> None:
        required_versions = {
            "schema_version",
            "parser_version",
            "extractor_version",
            "alignment_version",
            "task_package_version",
            "validator_version",
            "report_version",
            "config_version",
        }
        missing = sorted(required_versions - set(self.versions))
        if missing:
            raise ConfigError(f"schema_version.json missing keys: {', '.join(missing)}")
        if self.get("processing_mode") != "whole":
            raise ConfigError("processing_mode must be 'whole' in this MVP")
        max_tokens = self.get("task.max_estimated_tokens", 120000)
        if not isinstance(max_tokens, int) or max_tokens < 1000:
            raise ConfigError("task.max_estimated_tokens must be an integer >= 1000")
        audit_types = self.get("coverage.audit_node_types", [])
        if not isinstance(audit_types, list) or not audit_types:
            raise ConfigError("coverage.audit_node_types must be a non-empty list")
        known_categories = set(self.category_rules.get("categories", {}))
        if not known_categories:
            raise ConfigError("category_rules.json contains no categories")

    def get(self, dotted_path: str, default: Any = None) -> Any:
        current: Any = self.raw
        for part in dotted_path.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current

    @property
    def workspace_root(self) -> Path:
        configured = str(self.get("workspace_root", "workspace"))
        path = Path(configured).expanduser()
        if not path.is_absolute():
            source_checkout = (self.project_root / "src" / "translation_audit").exists()
            path = (self.project_root if source_checkout else Path.cwd()) / path
        return path.resolve()

    @property
    def schema_dir(self) -> Path:
        return self.project_root / "schemas"

    @property
    def category_subtypes(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for category, rules in self.category_rules.get("categories", {}).items():
            for subtype in rules.get("subtypes", []):
                result[subtype] = category
        return result

    @property
    def audit_node_types(self) -> set[str]:
        return set(self.get("coverage.audit_node_types", []))

    @property
    def special_node_types(self) -> set[str]:
        return set(self.get("coverage.special_node_types", []))

    @property
    def high_severity_levels(self) -> set[int]:
        values = self.get("review.high_severity", [4, 5])
        return {int(value) for value in values}


@dataclass
class Workspace:
    """A collection of imported book projects beneath one workspace root."""

    root: Path
    active_filename: str = "active_book.json"

    @classmethod
    def from_config(cls, config: AppConfig) -> "Workspace":
        return cls(
            root=config.workspace_root,
            active_filename=str(config.get("active_project_filename", "active_book.json")),
        )

    def initialize(self) -> Path:
        ensure_dir(self.root)
        ensure_dir(self.root / "books")
        return self.root

    @property
    def active_file(self) -> Path:
        return self.root / self.active_filename

    def active_book_id(self) -> str | None:
        if not self.active_file.exists():
            return None
        try:
            payload = read_json(self.active_file)
        except (OSError, json.JSONDecodeError) as exc:
            raise ProjectError(f"cannot read active project pointer: {exc}") from exc
        value = payload.get("book_id") if isinstance(payload, dict) else None
        return str(value) if value else None

    def set_active(self, book_id: str) -> None:
        ensure_dir(self.root)
        atomic_write_json(
            self.active_file,
            {
                "book_id": book_id,
                "updated_at": utc_now(),
            },
        )

    def book_dir(self, book_id: str) -> Path:
        if not _BOOK_ID_RE.match(book_id):
            raise ProjectError(f"invalid book_id: {book_id!r}")
        return self.root / "books" / book_id

    def load_project(self, config: AppConfig, book_id: str | None = None) -> "Project":
        selected = book_id or self.active_book_id()
        if not selected:
            raise ProjectError("no active book; run 'taudit import' first or pass --book")
        path = self.book_dir(selected)
        if not path.exists():
            raise ProjectError(f"book project not found: {path}")
        return Project.load(config, self, selected)


@dataclass
class Project:
    """One imported source/target EPUB pair."""

    config: AppConfig
    workspace: Workspace
    book_id: str
    path: ProjectPaths
    manifest: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def create(
        cls,
        config: AppConfig,
        workspace: Workspace,
        source_epub: str | Path,
        target_epub: str | Path,
        book_id: str | None = None,
    ) -> "Project":
        from .utils.ids import make_book_id

        workspace.initialize()
        source_path = Path(source_epub).expanduser().resolve()
        target_path = Path(target_epub).expanduser().resolve()
        for label, path in (("source", source_path), ("target", target_path)):
            if not path.is_file():
                raise ProjectError(f"{label} EPUB does not exist: {path}")
            if path.suffix.lower() != ".epub":
                raise ProjectError(f"{label} file must have .epub extension: {path}")

        source_hash = sha256_file(source_path)
        target_hash = sha256_file(target_path)
        selected_id = book_id or make_book_id(source_hash, target_hash)
        if not _BOOK_ID_RE.match(selected_id):
            raise ProjectError(f"invalid requested book_id: {selected_id!r}")

        book_dir = workspace.book_dir(selected_id)
        paths = ProjectPaths(book_dir)
        if book_dir.exists() and paths.manifest.exists():
            existing = cls.load(config, workspace, selected_id)
            existing_hashes = {
                "source": existing.manifest.get("source", {}).get("sha256"),
                "target": existing.manifest.get("target", {}).get("sha256"),
            }
            if existing_hashes != {"source": source_hash, "target": target_hash}:
                raise ProjectError(
                    f"book project {selected_id} already exists with different EPUB hashes"
                )
            workspace.set_active(selected_id)
            return existing
        if book_dir.exists() and any(book_dir.iterdir()):
            raise ProjectError(f"book directory already exists and is not a project: {book_dir}")

        ensure_dir(paths.input_dir)
        atomic_copy_file(source_path, paths.source_epub)
        atomic_copy_file(target_path, paths.target_epub)
        if sha256_file(paths.source_epub) != source_hash:
            raise ProjectError("source EPUB copy hash mismatch")
        if sha256_file(paths.target_epub) != target_hash:
            raise ProjectError("target EPUB copy hash mismatch")

        now = utc_now()
        manifest = {
            "schema_version": config.versions["schema_version"],
            "config_version": config.versions["config_version"],
            "book_id": selected_id,
            "created_at": now,
            "updated_at": now,
            "status": "IMPORTED",
            "source": {
                "original_path": str(source_path),
                "stored_path": str(paths.source_epub.relative_to(book_dir)).replace("\\", "/"),
                "sha256": source_hash,
                "size_bytes": source_path.stat().st_size,
            },
            "target": {
                "original_path": str(target_path),
                "stored_path": str(paths.target_epub.relative_to(book_dir)).replace("\\", "/"),
                "sha256": target_hash,
                "size_bytes": target_path.stat().st_size,
            },
            "versions": dict(config.versions),
            "processing_mode": config.get("processing_mode", "whole"),
        }
        atomic_write_json(paths.manifest, manifest)
        workspace.set_active(selected_id)
        return cls(config, workspace, selected_id, paths, manifest)

    @classmethod
    def load(cls, config: AppConfig, workspace: Workspace, book_id: str) -> "Project":
        paths = ProjectPaths(workspace.book_dir(book_id))
        if not paths.manifest.exists():
            raise ProjectError(f"project manifest missing: {paths.manifest}")
        try:
            manifest = read_json(paths.manifest)
        except (OSError, json.JSONDecodeError) as exc:
            raise ProjectError(f"invalid project manifest {paths.manifest}: {exc}") from exc
        if not isinstance(manifest, dict) or manifest.get("book_id") != book_id:
            raise ProjectError(f"project manifest book_id mismatch: {paths.manifest}")
        return cls(config, workspace, book_id, paths, manifest)

    def save_manifest(self) -> None:
        self.manifest["updated_at"] = utc_now()
        atomic_write_json(self.path.manifest, self.manifest)

    def update_status(self, status: str, **extra: Any) -> None:
        self.manifest["status"] = status
        self.manifest.update(extra)
        self.save_manifest()

    def verify_inputs(self) -> None:
        """Verify stored EPUB copies against imported hashes."""

        for side, path in (("source", self.path.source_epub), ("target", self.path.target_epub)):
            expected = self.manifest.get(side, {}).get("sha256")
            if not path.is_file():
                raise ProjectError(f"stored {side} EPUB missing: {path}")
            actual = sha256_file(path)
            if actual != expected:
                raise ProjectError(
                    f"stored {side} EPUB hash mismatch: expected {expected}, got {actual}"
                )

    def set_active(self) -> None:
        self.workspace.set_active(self.book_id)

    @property
    def neutral_title(self) -> str:
        source_title = self.manifest.get("source_title") or "Source"
        target_title = self.manifest.get("target_title") or "Target"
        return normalize_text(f"{source_title} / {target_title}")[:200]
