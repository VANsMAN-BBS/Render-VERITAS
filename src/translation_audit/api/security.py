"""Loopback origin and CSRF protections for the browser UI."""

from __future__ import annotations

import os
import secrets
from urllib.parse import urlparse

from fastapi import Request

from ..services.errors import ServiceError


class LocalSecurityError(ServiceError):
    code = "LOCAL_SECURITY_REJECTED"
    status_code = 403


def _trusted_origins() -> set[str]:
    values = {
        "http://127.0.0.1:8010",
        "http://localhost:8010",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    }
    raw = os.environ.get("TRANSLATION_AUDIT_CORS_ORIGINS", "")
    for item in raw.split(","):
        value = item.strip().rstrip("/")
        if not value:
            continue
        parsed = urlparse(value)
        if parsed.scheme in {"http", "https"} and parsed.hostname in {
            "127.0.0.1",
            "localhost",
            "::1",
        }:
            values.add(value)
    return values


def origin_from_request(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin:
        return origin.rstrip("/")
    referer = request.headers.get("referer")
    if referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.hostname:
            return f"{parsed.scheme}://{parsed.netloc}"
    return None


def validate_origin(request: Request) -> str | None:
    origin = origin_from_request(request)
    if origin is None:
        # CLI/test clients do not send Origin. Browser callers do.
        return None
    if origin not in _trusted_origins():
        raise LocalSecurityError("origin is not a trusted local application origin")
    return origin


def csrf_token_for(request: Request) -> str:
    token = getattr(request.app.state, "csrf_token", None)
    if not token:
        token = secrets.token_urlsafe(32)
        request.app.state.csrf_token = token
    return token


def enforce_write_csrf(request: Request) -> None:
    origin = validate_origin(request)
    if origin is None:
        return
    supplied = request.headers.get("x-translation-audit-csrf")
    expected = getattr(request.app.state, "csrf_token", None)
    if not supplied or not expected or not secrets.compare_digest(supplied, expected):
        raise LocalSecurityError("missing or invalid CSRF token")


class RateLimiter:
    """Small in-process limiter for sensitive local write/test endpoints."""

    def __init__(self, max_calls: int = 20, window_seconds: float = 60.0) -> None:
        self.max_calls = max_calls
        self.window_seconds = window_seconds
        self._calls: dict[str, list[float]] = {}

    def check(self, key: str) -> None:
        import time

        now = time.monotonic()
        calls = [value for value in self._calls.get(key, []) if now - value < self.window_seconds]
        if len(calls) >= self.max_calls:
            self._calls[key] = calls
            raise LocalSecurityError("too many requests; wait before retrying")
        calls.append(now)
        self._calls[key] = calls


# App-level limiter used by provider write/test routes.
PROVIDER_RATE_LIMITER = RateLimiter(max_calls=30, window_seconds=60.0)


__all__ = [
    "LocalSecurityError",
    "PROVIDER_RATE_LIMITER",
    "RateLimiter",
    "csrf_token_for",
    "enforce_write_csrf",
    "origin_from_request",
    "validate_origin",
]
