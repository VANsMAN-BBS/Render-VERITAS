"""FastAPI application factory, error envelope and local-only CORS policy."""

from __future__ import annotations

import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from ..config import AppConfig
from ..services.errors import ServiceError, redact_absolute_paths
from ..services.runtime import RuntimeConfig
from .dependencies import ServiceContainer
from .routes import alignment, anomaly_windows, batches, extraction, extraction_versions, health, imports, local_recovery, logs, projects, providers, prompts, recovery_changesets, reports, runs, session
from .security import enforce_write_csrf, validate_origin

LOGGER = logging.getLogger(__name__)


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_absolute_paths(value)
    if isinstance(value, dict):
        return {key: _redact_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    return value


def _error_payload(code: str, message: str, details: dict[str, Any] | None = None) -> dict:
    return {
        "error": {
            "code": code,
            "message": redact_absolute_paths(message),
            "details": _redact_value(details or {}),
        }
    }


def _local_cors_origins() -> list[str]:
    raw = os.environ.get("TRANSLATION_AUDIT_CORS_ORIGINS", "")
    origins: list[str] = []
    for candidate in raw.split(","):
        value = candidate.strip()
        if not value:
            continue
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            LOGGER.warning("ignoring invalid CORS origin")
            continue
        if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            LOGGER.warning("ignoring non-loopback CORS origin: %s", parsed.hostname)
            continue
        origins.append(value.rstrip("/"))
    return origins


def create_app(
    runtime_config: RuntimeConfig | None = None,
    app_config: AppConfig | None = None,
    *,
    credential_store: Any | None = None,
) -> FastAPI:
    """Build the local API application.

    The service container is created on startup and closed on shutdown so
    SQLite handles are released cleanly (important on Windows).
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        container = ServiceContainer.build(
            runtime_config,
            app_config,
            credential_store=credential_store,
        )
        application.state.container = container
        container.start()
        LOGGER.info("local API ready on loopback interface")
        try:
            yield
        finally:
            container.close()

    application = FastAPI(
        title="Translation Audit Local API",
        version=(runtime_config.app_version if runtime_config else "0.1.0"),
        lifespan=lifespan,
    )
    application.state.csrf_token = secrets.token_urlsafe(32)

    @application.middleware("http")
    async def local_security_middleware(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and path not in {"/api/health", "/api/session"}:
            try:
                validate_origin(request)
                if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                    enforce_write_csrf(request)
            except ServiceError as exc:
                return JSONResponse(
                    status_code=exc.status_code,
                    content=_error_payload(exc.code, exc.message, exc.details),
                )
        return await call_next(request)

    origins = _local_cors_origins()
    if origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-Translation-Audit-Token"],
        )

    @application.exception_handler(ServiceError)
    async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(exc.code, exc.message, exc.details),
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = {
            "errors": [
                {
                    "location": [str(part) for part in error.get("loc", ())],
                    "message": str(error.get("msg", "invalid value")),
                    "type": str(error.get("type", "validation_error")),
                }
                for error in exc.errors()
            ]
        }
        return JSONResponse(
            status_code=422,
            content=_error_payload("VALIDATION_ERROR", "request validation failed", details),
        )

    @application.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(
                f"HTTP_{exc.status_code}", str(exc.detail or "request failed")
            ),
        )

    @application.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        # Log only the exception type; full tracebacks may contain local paths.
        LOGGER.error("unhandled API error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content=_error_payload(
                "INTERNAL_ERROR", "an internal error occurred; see local logs"
            ),
        )

    application.include_router(health.router)
    application.include_router(session.router)
    application.include_router(projects.router)
    application.include_router(imports.router)
    application.include_router(extraction.router)
    application.include_router(extraction_versions.router)
    application.include_router(alignment.router)
    application.include_router(anomaly_windows.router)
    application.include_router(local_recovery.router)
    application.include_router(recovery_changesets.router)
    application.include_router(batches.global_router)
    application.include_router(batches.router)
    application.include_router(logs.router)
    application.include_router(reports.router)
    application.include_router(providers.router)
    application.include_router(prompts.router)
    application.include_router(runs.router)

    web_dist = Path(
        os.environ.get(
            "TRANSLATION_AUDIT_WEB_DIST",
            str(Path(__file__).resolve().parents[3] / "apps" / "web" / "dist"),
        )
    )
    index_file = web_dist / "index.html"
    if index_file.is_file():
        assets = web_dist / "assets"
        if assets.is_dir():
            application.mount("/assets", StaticFiles(directory=str(assets)), name="web-assets")

        @application.get("/{path:path}", include_in_schema=False)
        def spa_fallback(path: str):
            if path.startswith("api/") or path == "api":
                return JSONResponse(
                    status_code=404,
                    content=_error_payload("HTTP_404", "API route not found"),
                )
            candidate = web_dist / path
            try:
                candidate.resolve().relative_to(web_dist.resolve())
            except ValueError:
                return JSONResponse(status_code=404, content=_error_payload("HTTP_404", "not found"))
            if path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index_file)

    return application


app = create_app()


__all__ = ["app", "create_app"]
