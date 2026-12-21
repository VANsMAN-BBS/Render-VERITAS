"""Error classification and bounded retry policy for audit task execution.

Synthetic/offline safety only: this module never calls a Provider.  It keeps
retry decisions deterministic and capped so a malformed model response cannot
loop forever or be mistaken for a permanent failure.
"""

from __future__ import annotations

import os
from typing import Any

from ..providers.errors import (
    ProviderAuthError,
    ProviderConfigError,
    ProviderConnectionError,
    ProviderEmptyContentError,
    ProviderError,
    ProviderNotFoundError,
    ProviderOutputTruncatedError,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderTimeoutError,
)
from .errors import ResponseValidationError, TaskCancelledError

DEFAULT_MAX_ATTEMPTS = 3  # initial attempt + up to 2 automatic retries
MIN_MAX_ATTEMPTS = 1
MAX_MAX_ATTEMPTS = 5

# Stable error categories used in per-attempt records and events.
PROVIDER_TRANSIENT_ERROR = "PROVIDER_TRANSIENT_ERROR"
OUTPUT_PARSE_ERROR = "OUTPUT_PARSE_ERROR"
OUTPUT_SCHEMA_ERROR = "OUTPUT_SCHEMA_ERROR"
OUTPUT_BUSINESS_VALIDATION_ERROR = "OUTPUT_BUSINESS_VALIDATION_ERROR"
OUTPUT_TRUNCATED = "OUTPUT_TRUNCATED"
AUTHENTICATION_ERROR = "AUTHENTICATION_ERROR"
CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
PERMANENT_ERROR = "PERMANENT_ERROR"
CANCELLED_ERROR = "CANCELLED_ERROR"


def _clamp(value: int) -> int:
    return max(MIN_MAX_ATTEMPTS, min(MAX_MAX_ATTEMPTS, int(value)))


def default_max_attempts() -> int:
    """Return the configured total attempt cap (initial + retries).

    ``TRANSLATION_AUDIT_VALIDATION_MAX_ATTEMPTS`` is an optional operator
    setting; ordinary users do not need to configure it.  Invalid values fall
    back to the conservative default instead of blocking imports or runs.
    """

    raw = os.environ.get("TRANSLATION_AUDIT_VALIDATION_MAX_ATTEMPTS")
    if raw is None or not str(raw).strip():
        return DEFAULT_MAX_ATTEMPTS
    try:
        return _clamp(int(str(raw).strip()))
    except (TypeError, ValueError):
        return DEFAULT_MAX_ATTEMPTS


def effective_max_attempts(stored: Any) -> int:
    if stored is None or stored == "":
        return default_max_attempts()
    try:
        return _clamp(int(stored))
    except (TypeError, ValueError):
        return default_max_attempts()


def validation_error_category(details: dict[str, Any] | None) -> str:
    details = details if isinstance(details, dict) else {}
    errors = details.get("errors")
    codes = {
        str(item.get("code"))
        for item in (errors if isinstance(errors, list) else [])
        if isinstance(item, dict)
    }
    stage = str(details.get("failure_stage") or "").lower()
    if stage == "json_parse" or codes & {"INVALID_JSON", "RESPONSE_TOO_LARGE"}:
        return OUTPUT_PARSE_ERROR
    if stage == "schema_validation" or codes & {"SCHEMA_ERROR", "MODEL_SHAPE_ERROR"}:
        return OUTPUT_SCHEMA_ERROR
    return OUTPUT_BUSINESS_VALIDATION_ERROR


def classify_failure(exc: Exception) -> dict[str, Any]:
    """Classify an execution exception into a retry category and decision input."""

    details = getattr(exc, "details", None)
    details = details if isinstance(details, dict) else {}
    code = str(getattr(exc, "code", "") or "")
    finish_reason = details.get("finish_reason")
    model = details.get("model")

    if isinstance(exc, TaskCancelledError) or code == "TASK_CANCELLED":
        return {
            "category": CANCELLED_ERROR,
            "retryable": False,
            "route": "CANCEL",
            "output_truncated": False,
            "failure_stage": details.get("failure_stage") or "cancelled",
            "failure_code": code or "TASK_CANCELLED",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    if isinstance(exc, ProviderOutputTruncatedError) or code == "OUTPUT_TRUNCATED":
        return {
            "category": OUTPUT_TRUNCATED,
            "retryable": False,
            "route": "RECOVERY_SPLIT",
            "output_truncated": True,
            "failure_stage": details.get("failure_stage") or "output_truncated",
            "failure_code": code or "OUTPUT_TRUNCATED",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    if isinstance(exc, ResponseValidationError):
        category = validation_error_category(details)
        return {
            "category": category,
            "retryable": True,
            "route": "VALIDATION_RETRY",
            "output_truncated": False,
            "failure_stage": details.get("failure_stage") or "validation",
            "failure_code": details.get("failure_code") or code or "MODEL_RESPONSE_INVALID",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    if isinstance(exc, (ProviderAuthError,)) or code == "PROVIDER_AUTHENTICATION_FAILED":
        return {
            "category": AUTHENTICATION_ERROR,
            "retryable": False,
            "route": "STOP",
            "output_truncated": False,
            "failure_stage": details.get("failure_stage") or "provider_auth",
            "failure_code": code or "PROVIDER_AUTHENTICATION_FAILED",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    if isinstance(exc, (ProviderConfigError, ProviderNotFoundError)) or code in {
        "PROVIDER_CONFIG_ERROR",
        "PROVIDER_NOT_FOUND",
    }:
        return {
            "category": CONFIGURATION_ERROR,
            "retryable": False,
            "route": "STOP",
            "output_truncated": False,
            "failure_stage": details.get("failure_stage") or "provider_config",
            "failure_code": code or "PROVIDER_CONFIG_ERROR",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    if isinstance(exc, ProviderEmptyContentError) or code == "MODEL_CONTENT_EMPTY":
        # Empty visible content can be a transient/model output envelope
        # failure; retry it within the same bounded attempt cap.
        return {
            "category": OUTPUT_PARSE_ERROR,
            "retryable": True,
            "route": "VALIDATION_RETRY",
            "output_truncated": details.get("truncated") is True,
            "failure_stage": details.get("failure_stage") or "content_empty",
            "failure_code": code or "MODEL_CONTENT_EMPTY",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    if isinstance(
        exc,
        (ProviderConnectionError, ProviderTimeoutError, ProviderRateLimitError),
    ) or code in {
        "PROVIDER_CONNECTION_FAILED",
        "PROVIDER_TIMEOUT",
        "PROVIDER_RATE_LIMITED",
    }:
        return {
            "category": PROVIDER_TRANSIENT_ERROR,
            "retryable": True,
            "route": "VALIDATION_RETRY",
            "output_truncated": False,
            "failure_stage": details.get("failure_stage")
            or {
                "PROVIDER_TIMEOUT": "provider_timeout",
                "PROVIDER_RATE_LIMITED": "provider_rate_limited",
                "PROVIDER_CONNECTION_FAILED": "provider_connection",
            }.get(code, "provider_error"),
            "failure_code": code or "PROVIDER_CONNECTION_FAILED",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    if isinstance(exc, ProviderResponseError) and not bool(getattr(exc, "retryable", False)):
        return {
            "category": PERMANENT_ERROR,
            "retryable": False,
            "route": "STOP",
            "output_truncated": False,
            "failure_stage": details.get("failure_stage") or "provider_response",
            "failure_code": code or "PROVIDER_RESPONSE_INVALID",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    if isinstance(exc, ProviderError) and bool(getattr(exc, "retryable", False)):
        return {
            "category": PROVIDER_TRANSIENT_ERROR,
            "retryable": True,
            "route": "VALIDATION_RETRY",
            "output_truncated": False,
            "failure_stage": details.get("failure_stage") or "provider_error",
            "failure_code": code or "PROVIDER_ERROR",
            "message": str(exc)[:1000],
            "finish_reason": finish_reason,
            "model": model,
        }

    return {
        "category": PERMANENT_ERROR,
        "retryable": False,
        "route": "STOP",
        "output_truncated": False,
        "failure_stage": details.get("failure_stage") or "task_error",
        "failure_code": code or type(exc).__name__,
        "message": str(exc)[:1000],
        "finish_reason": finish_reason,
        "model": model,
    }


def retry_delay_seconds(attempt: int, *, category: str, details: dict[str, Any] | None = None) -> float:
    details = details if isinstance(details, dict) else {}
    if category in {OUTPUT_PARSE_ERROR, OUTPUT_SCHEMA_ERROR, OUTPUT_BUSINESS_VALIDATION_ERROR}:
        return round(min(0.05 * max(1, attempt), 0.2), 3)
    retry_after = details.get("retry_after_seconds")
    try:
        if retry_after is not None:
            return min(max(float(retry_after), 0.0), 30.0)
    except (TypeError, ValueError):
        pass
    return float(min(2 ** max(1, attempt), 10))


__all__ = [
    "AUTHENTICATION_ERROR",
    "CANCELLED_ERROR",
    "CONFIGURATION_ERROR",
    "DEFAULT_MAX_ATTEMPTS",
    "OUTPUT_BUSINESS_VALIDATION_ERROR",
    "OUTPUT_PARSE_ERROR",
    "OUTPUT_SCHEMA_ERROR",
    "OUTPUT_TRUNCATED",
    "PERMANENT_ERROR",
    "PROVIDER_TRANSIENT_ERROR",
    "classify_failure",
    "default_max_attempts",
    "effective_max_attempts",
    "retry_delay_seconds",
    "validation_error_category",
]
