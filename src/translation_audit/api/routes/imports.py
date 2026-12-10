"""Streaming EPUB/TXT import routes and file metadata queries."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from starlette.concurrency import run_in_threadpool

from ...services.errors import (
    FileTooLargeError,
    FileValidationError,
    UnsupportedFormatError,
    redact_absolute_paths,
)
from ...services.import_service import ALLOWED_FORMATS
from ..dependencies import get_container, require_token
from ..schemas import FileResponse

router = APIRouter(
    prefix="/api/projects/{project_id}",
    tags=["imports"],
    dependencies=[Depends(require_token)],
)

_CHUNK_SIZE = 1024 * 1024


def _safe_name(filename: str | None) -> str:
    if not filename:
        return "upload"
    candidate = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not candidate or "\x00" in candidate:
        raise FileValidationError("invalid upload filename")
    if len(candidate) > 255:
        raise FileValidationError("upload filename is too long")
    return candidate


async def _store_upload(
    upload: UploadFile,
    destination_dir: Path,
    max_bytes: int,
) -> tuple[Path, str]:
    original = _safe_name(upload.filename)
    suffix = Path(original).suffix.lower()
    if suffix not in ALLOWED_FORMATS:
        raise UnsupportedFormatError(
            f"unsupported file format {suffix or '(none)'}; expected .epub or .txt"
        )
    destination_dir.mkdir(parents=True, exist_ok=True)
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=".upload-", suffix=".tmp", dir=destination_dir
        )
    except OSError as exc:
        raise FileValidationError(
            f"cannot stage upload: {redact_absolute_paths(str(exc))}"
        ) from exc
    temp_path = Path(temp_name)
    total = 0
    try:
        with os.fdopen(fd, "wb") as handle:
            while True:
                chunk = await upload.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise FileTooLargeError(
                        f"uploaded file exceeds limit of {max_bytes} bytes"
                    )
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if total == 0:
            raise FileValidationError("uploaded file is empty")
        return temp_path, original
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


async def _import_upload(
    request: Request,
    project_id: str,
    side: str,
    upload: UploadFile,
    encoding: str | None,
) -> FileResponse:
    container = get_container(request)
    # Validate the project before creating any temporary upload directory.
    container.projects.get_project(project_id)
    project_dir = container.config.project_dir(project_id)
    temp_path, original = await _store_upload(
        upload, project_dir / "cache", container.config.max_upload_bytes
    )
    try:
        record = await run_in_threadpool(
            container.imports.import_file,
            project_id,
            side,
            temp_path,
            original_filename=original,
            encoding=encoding,
        )
    finally:
        temp_path.unlink(missing_ok=True)
        await upload.close()
    return FileResponse.model_validate(record)


@router.get("/files", response_model=list[FileResponse])
def list_files(project_id: str, request: Request) -> list[FileResponse]:
    container = get_container(request)
    return [
        FileResponse.model_validate(item)
        for item in container.imports.get_files(project_id)
    ]


@router.post(
    "/imports/source",
    response_model=FileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_source(
    project_id: str,
    request: Request,
    file: UploadFile = File(...),
    encoding: str | None = Form(default=None),
) -> FileResponse:
    return await _import_upload(request, project_id, "source", file, encoding)


@router.post(
    "/imports/target",
    response_model=FileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_target(
    project_id: str,
    request: Request,
    file: UploadFile = File(...),
    encoding: str | None = Form(default=None),
) -> FileResponse:
    return await _import_upload(request, project_id, "target", file, encoding)
