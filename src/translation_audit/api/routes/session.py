"""Browser session bootstrap for the local UI.

The token and CSRF secret are held only in memory by the frontend. The API key
is never part of this exchange.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from ..dependencies import get_container
from ..security import csrf_token_for, validate_origin

router = APIRouter(tags=["session"])


@router.get("/api/session")
def session(request: Request) -> dict:
    validate_origin(request)
    container = get_container(request)
    return {
        "token": container.config.api_token,
        "csrf_token": csrf_token_for(request),
        "api_version": container.config.app_version,
        "origin_protection": "loopback-origin+csrf",
    }


__all__ = ["router"]
