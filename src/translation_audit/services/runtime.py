"""Runtime configuration and user-data paths for the product services."""

from __future__ import annotations

import logging
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import PRODUCT_VERSION
from ..utils.paths import ensure_dir, safe_child

_PROJECT_ID_RE = re.compile(r"^PRJ_[a-f0-9]{8,32}$")


def _default_data_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "TranslationAudit"
        return Path.home() / "AppData" / "Local" / "TranslationAudit"
    base = os.environ.get("XDG_DATA_HOME")
    if base:
        return Path(base) / "translation-audit"
    return Path.home() / ".local" / "share" / "translation-audit"


def _int_env(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if parsed <= 0:
        raise ValueError(f"{name} must be > 0")
    return parsed


@dataclass
class RuntimeConfig:
    data_dir: Path
    api_token: str
    max_upload_mb: int = 200
    max_extracted_mb: int = 512
    log_level: str = "INFO"
    api_host: str = "127.0.0.1"
    api_port: int = 8010
    stage8_data_dir: Path | None = None
    app_version: str = "0.2.0"
    product_version: str = PRODUCT_VERSION
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(
        cls,
        *,
        data_dir: str | Path | None = None,
        api_token: str | None = None,
        stage8_data_dir: str | Path | None = None,
    ) -> "RuntimeConfig":
        selected = data_dir or os.environ.get("TRANSLATION_AUDIT_DATA_DIR")
        root = Path(selected).expanduser().resolve() if selected else _default_data_dir().resolve()
        token = api_token or os.environ.get("TRANSLATION_AUDIT_API_TOKEN") or secrets.token_urlsafe(32)
        stage8 = stage8_data_dir or os.environ.get("TRANSLATION_AUDIT_STAGE8_DATA_DIR")
        host = os.environ.get("TRANSLATION_AUDIT_API_HOST", "127.0.0.1")
        if host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError(
                "TRANSLATION_AUDIT_API_HOST must be a loopback host "
                "(127.0.0.1, localhost or ::1)"
            )
        return cls(
            data_dir=root,
            api_token=token,
            max_upload_mb=_int_env("TRANSLATION_AUDIT_MAX_UPLOAD_MB", 200),
            max_extracted_mb=_int_env("TRANSLATION_AUDIT_MAX_EXTRACTED_SIZE_MB", 512),
            log_level=os.environ.get("TRANSLATION_AUDIT_LOG_LEVEL", "INFO").upper(),
            api_host=host,
            api_port=_int_env("TRANSLATION_AUDIT_API_PORT", 8010),
            stage8_data_dir=Path(stage8).expanduser().resolve() if stage8 else None,
        )

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def app_db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_extracted_bytes(self) -> int:
        return self.max_extracted_mb * 1024 * 1024

    def ensure(self) -> "RuntimeConfig":
        ensure_dir(self.data_dir)
        ensure_dir(self.projects_dir)
        try:
            ensure_dir(self.logs_dir)
        except OSError as exc:
            # Logging is best-effort: the launcher can fall back to another
            # location or to stderr, and the service must still start.
            logging.getLogger(__name__).warning(
                "logs directory is not writable: %s (%s)", self.logs_dir, exc
            )
        return self

    def project_dir(self, project_id: str) -> Path:
        if not _PROJECT_ID_RE.match(project_id):
            raise ValueError(f"invalid project_id: {project_id!r}")
        return safe_child(self.projects_dir, project_id)

    def project_db_path(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "project.db"

    def project_input_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "input"

    def project_extracted_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "extracted"

    def project_alignment_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "alignment"

    def project_runs_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "runs"

    def project_logs_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "logs"

    def project_cache_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "cache"

    def public_dict(self) -> dict[str, Any]:
        return {
            "data_dir_configured": bool(self.data_dir),
            "max_upload_mb": self.max_upload_mb,
            "max_extracted_mb": self.max_extracted_mb,
            "log_level": self.log_level,
            "api_host": self.api_host,
            "api_port": self.api_port,
            "app_version": self.app_version,
            "report_dataset_configured": self.stage8_data_dir is not None,
        }


__all__ = ["RuntimeConfig"]
