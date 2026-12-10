"""Product service layer for single-book local projects.

This package is intentionally independent of FastAPI. The HTTP API in
``translation_audit.api`` is a thin adapter around these services.
"""

from .errors import (
    AuthenticationError,
    ExtractionError,
    FileTooLargeError,
    FileValidationError,
    InvalidProjectError,
    ProjectAlreadyExistsError,
    ProjectNotFoundError,
    ReportDatasetError,
    ServiceError,
    StorageCorruptionError,
    StorageError,
    TextDecodingError,
    UnsupportedFormatError,
)
from .extraction_service import ExtractionService
from .import_service import ImportService
from .project_service import ProjectService
from .report_dataset_service import ReportDataset, ReportDatasetService, ReportIssue
from .runtime import RuntimeConfig

__all__ = [
    "AuthenticationError",
    "ExtractionError",
    "ExtractionService",
    "FileTooLargeError",
    "FileValidationError",
    "ImportService",
    "InvalidProjectError",
    "ProjectAlreadyExistsError",
    "ProjectNotFoundError",
    "ProjectService",
    "ReportDataset",
    "ReportDatasetError",
    "ReportDatasetService",
    "ReportIssue",
    "RuntimeConfig",
    "ServiceError",
    "StorageCorruptionError",
    "StorageError",
    "TextDecodingError",
    "UnsupportedFormatError",
]
