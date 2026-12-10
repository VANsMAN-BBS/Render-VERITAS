"""Typed service-layer errors with stable API codes."""

from __future__ import annotations

import re
from typing import Any


_ABSOLUTE_PATH_PATTERNS = (
    re.compile(r"[A-Za-z]:\\(?:[^\\\s'\"]+\\)*[^\\\s'\"]*"),
    re.compile(r"[A-Za-z]:/(?:[^/\s'\"]+/)*[^/\s'\"]*"),
    re.compile(r"(?<![A-Za-z0-9:/])/(?:[^/\s'\"]+/)+[^/\s'\"]*"),
)


def redact_absolute_paths(message: str) -> str:
    """Replace absolute filesystem paths with a stable placeholder."""

    value = message
    for pattern in _ABSOLUTE_PATH_PATTERNS:
        value = pattern.sub("<path>", value)
    return value


class ServiceError(Exception):
    code = "SERVICE_ERROR"
    status_code = 500

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ProjectNotFoundError(ServiceError):
    code = "PROJECT_NOT_FOUND"
    status_code = 404


class ProjectAlreadyExistsError(ServiceError):
    code = "PROJECT_ALREADY_EXISTS"
    status_code = 409


class InvalidProjectError(ServiceError):
    code = "INVALID_PROJECT"
    status_code = 400


class FileValidationError(ServiceError):
    code = "INVALID_FILE"
    status_code = 400


class UnsupportedFormatError(ServiceError):
    code = "UNSUPPORTED_FORMAT"
    status_code = 415


class FileTooLargeError(ServiceError):
    code = "FILE_TOO_LARGE"
    status_code = 413


class TextDecodingError(ServiceError):
    code = "TEXT_DECODING_FAILED"
    status_code = 400


class ExtractionError(ServiceError):
    code = "EXTRACTION_FAILED"
    status_code = 422


class StorageError(ServiceError):
    code = "STORAGE_ERROR"
    status_code = 500


class StorageCorruptionError(StorageError):
    code = "STORAGE_CORRUPTED"
    status_code = 500


class ReportDatasetError(ServiceError):
    code = "REPORT_DATASET_ERROR"
    status_code = 409


class AuthenticationError(ServiceError):
    code = "UNAUTHORIZED"
    status_code = 401


__all__ = [
    "ServiceError",
    "ProjectNotFoundError",
    "ProjectAlreadyExistsError",
    "InvalidProjectError",
    "FileValidationError",
    "UnsupportedFormatError",
    "FileTooLargeError",
    "TextDecodingError",
    "ExtractionError",
    "StorageError",
    "StorageCorruptionError",
    "ReportDatasetError",
    "AuthenticationError",
    "redact_absolute_paths",
]
