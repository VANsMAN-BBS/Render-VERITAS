"""Provider exceptions with stable codes and no secret material."""

from __future__ import annotations

from typing import Any

from ..services.errors import ServiceError, redact_absolute_paths


class ProviderError(ServiceError):
    code = "PROVIDER_ERROR"
    status_code = 502
    retryable = True

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(redact_absolute_paths(message), details=details)


class ProviderConfigError(ProviderError):
    code = "PROVIDER_CONFIG_ERROR"
    status_code = 400
    retryable = False


class ProviderAuthError(ProviderError):
    code = "PROVIDER_AUTHENTICATION_FAILED"
    status_code = 401
    retryable = False


class ProviderConnectionError(ProviderError):
    code = "PROVIDER_CONNECTION_FAILED"
    status_code = 502
    retryable = True


class ProviderTimeoutError(ProviderConnectionError):
    code = "PROVIDER_TIMEOUT"
    retryable = True


class ProviderRateLimitError(ProviderConnectionError):
    code = "PROVIDER_RATE_LIMITED"
    retryable = True


class ProviderResponseError(ProviderError):
    code = "PROVIDER_RESPONSE_INVALID"
    status_code = 502
    retryable = False


class ProviderOutputTruncatedError(ProviderResponseError):
    """The provider stopped because the output token budget was exhausted."""

    code = "OUTPUT_TRUNCATED"
    status_code = 422
    retryable = False


class ProviderEmptyContentError(ProviderResponseError):
    """The provider returned a message without usable final content."""

    code = "MODEL_CONTENT_EMPTY"
    status_code = 422
    retryable = False


class ProviderNotFoundError(ProviderError):
    code = "PROVIDER_NOT_FOUND"
    status_code = 404
    retryable = False


def provider_error_context(exc: ProviderError) -> dict[str, Any]:
    """Return sanitized provider failure metadata without credentials or full text.

    The raw response body is intentionally not embedded here.  The executor
    archives the raw body separately so a large reasoning payload cannot leak
    into logs or API error responses.
    """

    details = getattr(exc, "details", {}) or {}
    raw = details.get("raw_response") if isinstance(details, dict) else None
    choice: dict[str, Any] = {}
    if isinstance(raw, dict) and isinstance(raw.get("choices"), list) and raw["choices"]:
        first = raw["choices"][0]
        choice = first if isinstance(first, dict) else {}
    message = choice.get("message") if isinstance(choice, dict) else {}
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        content = "".join(
            str(part.get("text", "")) if isinstance(part, dict) else str(part)
            for part in content
        )
    reasoning = message.get("reasoning_content") if isinstance(message, dict) else None
    usage = (raw.get("usage") if isinstance(raw, dict) else None) or (
        details.get("usage") if isinstance(details, dict) else None
    )
    return {
        "error_code": getattr(exc, "code", "PROVIDER_ERROR"),
        "error_class": type(exc).__name__,
        "error_message": str(exc),
        "retryable": bool(getattr(exc, "retryable", False)),
        "http_status": details.get("http_status") if isinstance(details, dict) else None,
        "finish_reason": (
            details.get("finish_reason")
            if isinstance(details, dict) and details.get("finish_reason") is not None
            else (choice.get("finish_reason") if isinstance(choice, dict) else None)
        ),
        "truncation_cause": details.get("truncation_cause")
        if isinstance(details, dict)
        else None,
        "model": (raw.get("model") if isinstance(raw, dict) else None)
        or (details.get("model") if isinstance(details, dict) else None),
        "raw_id": raw.get("id") if isinstance(raw, dict) else None,
        "usage": usage,
        "reasoning_tokens": (
            ((usage.get("completion_tokens_details") or {}).get("reasoning_tokens"))
            if isinstance(usage, dict)
            else None
        ),
        "cached_tokens": (
            ((usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
            if isinstance(usage, dict)
            else None
        ),
        "message_role": message.get("role") if isinstance(message, dict) else None,
        "content_length": details.get("content_length")
        if isinstance(details, dict)
        else (len(content) if isinstance(content, str) else None),
        "reasoning_length": details.get("reasoning_length")
        if isinstance(details, dict)
        else (len(reasoning) if isinstance(reasoning, str) else None),
        "partial_content_present": bool(isinstance(content, str) and content),
        "truncated": bool(
            isinstance(details, dict)
            and details.get("truncated")
            or (
                isinstance(choice, dict)
                and choice.get("finish_reason") == "length"
            )
        ),
    }


__all__ = [
    "ProviderError",
    "ProviderConfigError",
    "ProviderAuthError",
    "ProviderConnectionError",
    "ProviderTimeoutError",
    "ProviderRateLimitError",
    "ProviderResponseError",
    "ProviderOutputTruncatedError",
    "ProviderEmptyContentError",
    "ProviderNotFoundError",
    "provider_error_context",
]
