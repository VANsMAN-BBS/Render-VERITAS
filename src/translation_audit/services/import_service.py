"""Safe file import service for EPUB and TXT project inputs."""

from __future__ import annotations

import os
import shutil
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..epub.container import EpubArchive, EpubLimits, read_container
from ..epub.opf_parser import parse_opf
from ..txt.reader import TxtError, read_text_file
from ..utils.hashing import sha256_file
from ..utils.paths import ensure_dir
from .event_log import log_event
from .errors import (
    FileTooLargeError,
    FileValidationError,
    ProjectNotFoundError,
    UnsupportedFormatError,
    redact_absolute_paths,
)
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import ProjectDatabase, utc_now

ALLOWED_FORMATS = {".epub": "EPUB", ".txt": "TXT"}


class ImportService:
    def __init__(
        self,
        config: RuntimeConfig,
        project_service: ProjectService,
        app_config: AppConfig | None = None,
    ) -> None:
        self.config = config
        self.projects = project_service
        self.app_config = app_config or AppConfig.load()

    def _project_db(self, project_id: str) -> ProjectDatabase:
        return ProjectDatabase(self.config.project_db_path(project_id))

    def _epub_limits(self) -> EpubLimits:
        base = EpubLimits.from_mapping(self.app_config.get("epub.limits", {}))
        return replace(
            base,
            max_file_bytes=min(base.max_file_bytes, self.config.max_upload_bytes),
            max_total_bytes=min(base.max_total_bytes, self.config.max_extracted_bytes),
        )

    def _validate_epub(self, path: Path) -> None:
        try:
            with EpubArchive(path, self._epub_limits()) as archive:
                container = read_container(archive)
                package = parse_opf(archive, container.opf_path)
                if not package.spine:
                    raise FileValidationError("EPUB has no readable spine")
        except FileValidationError:
            raise
        except Exception as exc:
            raise FileValidationError(
                f"invalid EPUB: {redact_absolute_paths(str(exc))}"
            ) from exc

    def _validate_txt(self, path: Path, encoding: str | None) -> str:
        try:
            decoded = read_text_file(
                path, encoding=encoding, max_bytes=self.config.max_extracted_bytes
            )
            return decoded.encoding
        except TxtError as exc:
            raise FileValidationError(f"invalid TXT: {exc}") from exc

    def import_file(
        self,
        project_id: str,
        side: str,
        source_path: str | Path,
        *,
        original_filename: str | None = None,
        encoding: str | None = None,
    ) -> dict[str, Any]:
        if side not in {"source", "target"}:
            raise FileValidationError("side must be 'source' or 'target'")
        self.projects.get_project(project_id)
        source = Path(source_path)
        if not source.is_file():
            raise FileValidationError("uploaded file is missing")
        name = Path(original_filename or source.name).name
        if not name or "\x00" in name:
            raise FileValidationError("invalid original filename")
        suffix = Path(name).suffix.lower()
        if suffix not in ALLOWED_FORMATS:
            raise UnsupportedFormatError(
                f"unsupported file format {suffix or '(none)'}; expected .epub or .txt"
            )
        size = source.stat().st_size
        if size <= 0:
            raise FileValidationError("file is empty")
        if size > self.config.max_upload_bytes:
            raise FileTooLargeError(
                f"file size {size} exceeds upload limit {self.config.max_upload_bytes}"
            )
        fmt = ALLOWED_FORMATS[suffix]
        log_event(
            "INFO",
            "import.started",
            f"Importing {side} file",
            project_id=project_id,
            stage="import",
            details={"side": side, "filename": name, "size_bytes": size, "format": fmt},
        )
        input_dir = self.config.project_input_dir(project_id)
        ensure_dir(input_dir)
        stored_filename = f"{side}{suffix}"
        target = input_dir / stored_filename
        candidate = input_dir / f".{stored_filename}.{uuid.uuid4().hex}.tmp"
        try:
            shutil.copyfile(source, candidate)
            if fmt == "EPUB":
                self._validate_epub(candidate)
                file_encoding = None
            else:
                file_encoding = self._validate_txt(candidate, encoding)
            digest = sha256_file(candidate)
            old = None
            with self._project_db(project_id) as db:
                old = db.get_file(side)
            os.replace(candidate, target)
            if old and old.get("stored_filename") and old["stored_filename"] != stored_filename:
                old_path = input_dir / old["stored_filename"]
                if old_path.exists():
                    old_path.unlink()
        except FileValidationError:
            candidate.unlink(missing_ok=True)
            log_event(
                "ERROR",
                "import.failed",
                f"Import validation failed for {side}",
                project_id=project_id,
                stage="import",
                error_type="FileValidationError",
            )
            raise
        except OSError as exc:
            candidate.unlink(missing_ok=True)
            log_event(
                "ERROR",
                "import.failed",
                f"Import storage failed for {side}",
                project_id=project_id,
                stage="import",
                error_type=type(exc).__name__,
            )
            raise FileValidationError(
                f"cannot store imported file: {redact_absolute_paths(str(exc))}"
            ) from exc
        record = {
            "side": side,
            "original_filename": name,
            "stored_filename": stored_filename,
            "format": fmt,
            "sha256": digest,
            "size_bytes": size,
            "encoding": file_encoding,
            "imported_at": utc_now(),
        }
        with self._project_db(project_id) as db:
            db.upsert_file(side, record)
            db.set_meta(f"{side}_format", fmt)
        self.projects.refresh_status(project_id)
        log_event(
            "INFO",
            "import.completed",
            f"Imported {side} file",
            project_id=project_id,
            stage="import",
            details={"side": side, "sha256": digest, "size_bytes": size, "format": fmt},
        )
        return record

    def get_files(self, project_id: str) -> list[dict[str, Any]]:
        self.projects.get_project(project_id)
        with self._project_db(project_id) as db:
            return db.get_files()

    def get_file(self, project_id: str, side: str) -> dict[str, Any]:
        if side not in {"source", "target"}:
            raise FileValidationError("side must be 'source' or 'target'")
        files = self.get_files(project_id)
        for item in files:
            if item["side"] == side:
                return item
        raise ProjectNotFoundError(f"no {side} file imported for project {project_id}")


__all__ = ["ImportService"]
