"""Audit run/task models and deterministic token estimation."""

from __future__ import annotations

import math
import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"
    RETRYING = "RETRYING"
    INVALIDATED = "INVALIDATED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    SKIPPED = "SKIPPED"


class RunStatus(str, Enum):
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"


class AuditTask(BaseModel):
    model_config = ConfigDict(extra="allow")

    task_id: str
    run_id: str
    project_id: str
    chapter_id: str
    source_chapter_id: str
    target_chapter_id: str
    window_id: str
    status: str = TaskStatus.PENDING
    source_paragraph_ids: list[str] = Field(default_factory=list)
    target_paragraph_ids: list[str] = Field(default_factory=list)
    alignment_refs: list[dict[str, Any]] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)
    prompt_version: str = "1.1.0"
    input_hash: str
    estimated_input_tokens: int = 0


class ModelIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue_id: str
    category: str
    subtype: str
    severity: int = Field(ge=1, le=5)
    confidence: float = Field(ge=0.0, le=1.0)
    source_evidence: dict[str, Any]
    target_evidence: dict[str, Any]
    description: str
    semantic_difference: str
    suggested_revision: str | None = None
    intent_assessment: dict[str, Any] = Field(default_factory=dict)
    verification: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)


class ModelAuditResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issues: list[ModelIssue] = Field(default_factory=list)
    chapter_summary: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class ValidationErrorItem(BaseModel):
    code: str
    path: str = ""
    message: str


class ValidationResult(BaseModel):
    valid: bool
    partial: bool = False
    errors: list[ValidationErrorItem] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    rejected_issues: list[dict[str, Any]] = Field(default_factory=list)
    issues: list[dict[str, Any]] = Field(default_factory=list)
    chapter_summary: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    other = max(0, len(text) - cjk)
    return max(1, int(math.ceil(cjk + other / 4.0)))


__all__ = [
    "AuditTask",
    "ModelAuditResponse",
    "ModelIssue",
    "RunStatus",
    "TaskStatus",
    "ValidationErrorItem",
    "ValidationResult",
    "estimate_tokens",
]
