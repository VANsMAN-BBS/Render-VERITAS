"""Shared concurrency bounds for alignment and audit execution."""

from __future__ import annotations

from typing import Any

DEFAULT_CONCURRENCY = 4
MIN_CONCURRENCY = 1
MAX_CONCURRENCY = 8


class ConcurrencyValidationError(ValueError):
    """Raised when an explicit concurrency value is outside the supported range."""


def validate_concurrency(
    value: Any,
    *,
    default: int = DEFAULT_CONCURRENCY,
    field: str = "concurrency",
) -> int:
    """Validate an explicit caller-supplied concurrency value.

    API schemas also enforce this range with strict integer validation. Keeping
    the same check in the service layer prevents callers that bypass the HTTP
    API from exceeding the execution limit.
    """

    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConcurrencyValidationError(
            f"{field} must be an integer between {MIN_CONCURRENCY} and {MAX_CONCURRENCY}"
        )
    if value < MIN_CONCURRENCY or value > MAX_CONCURRENCY:
        raise ConcurrencyValidationError(
            f"{field} must be between {MIN_CONCURRENCY} and {MAX_CONCURRENCY}"
        )
    return value


def stored_concurrency(
    value: Any,
    *,
    default: int = DEFAULT_CONCURRENCY,
    field: str = "concurrency",
) -> int:
    """Resolve a persisted configuration value without corrupting old records.

    Missing or unreadable legacy values use the default. Values retained from
    older configurations are preserved when valid and clamped to the current
    supported range when they are outside it (for example an old value above 8).
    """

    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    if parsed < MIN_CONCURRENCY:
        return MIN_CONCURRENCY
    if parsed > MAX_CONCURRENCY:
        return MAX_CONCURRENCY
    return parsed


__all__ = [
    "DEFAULT_CONCURRENCY",
    "MAX_CONCURRENCY",
    "MIN_CONCURRENCY",
    "ConcurrencyValidationError",
    "stored_concurrency",
    "validate_concurrency",
]
