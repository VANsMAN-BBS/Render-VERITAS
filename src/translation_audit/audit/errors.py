"""Audit-domain errors."""

from __future__ import annotations

from ..services.errors import ServiceError


class AuditError(ServiceError):
    code = "AUDIT_ERROR"
    status_code = 400


class TaskBuildError(AuditError):
    code = "TASK_BUILD_FAILED"


class RunNotFoundError(AuditError):
    code = "RUN_NOT_FOUND"
    status_code = 404


class TaskNotFoundError(AuditError):
    code = "TASK_NOT_FOUND"
    status_code = 404


class RunStateError(AuditError):
    code = "RUN_STATE_ERROR"
    status_code = 409


class ResponseValidationError(AuditError):
    code = "MODEL_RESPONSE_INVALID"
    status_code = 422


class PlanRebuildRequiredError(AuditError):
    """A historical task plan is unsafe to resume with the current planner."""

    code = "PLAN_REQUIRES_REBUILD"
    status_code = 409


class TaskCancelledError(AuditError):
    """The user cancelled the run while a provider request was in flight."""

    code = "TASK_CANCELLED"
    status_code = 409


__all__ = [
    "AuditError",
    "TaskBuildError",
    "RunNotFoundError",
    "TaskNotFoundError",
    "RunStateError",
    "ResponseValidationError",
    "PlanRebuildRequiredError",
    "TaskCancelledError",
]
