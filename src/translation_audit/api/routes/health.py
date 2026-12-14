"""Public health endpoint and runtime diagnostics."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request

from ..dependencies import get_container
from ..schemas import HealthResponse

router = APIRouter(tags=["health"])

# Increment when the running service must be restarted to pick up a repair.
API_BUILD = "stage26-audit-resilience-v1"
SERVICE_STARTED_AT = (
    datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
)


def _data_dir_writable(data_dir: Path) -> bool:
    probe = data_dir / ".health-write-probe"
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


@router.get("/api/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    """Return service readiness. This endpoint is intentionally unauthenticated."""

    container = get_container(request)
    try:
        project_count = container.projects.app_db.count()
        app_db_ready = True
    except Exception:
        project_count = 0
        app_db_ready = False
    return HealthResponse(
        status="ok" if app_db_ready else "degraded",
        version=container.config.app_version,
        product_version=container.config.product_version,
        data_dir_writable=_data_dir_writable(container.config.data_dir),
        app_db_ready=app_db_ready,
        report_dataset_configured=container.report_dataset is not None,
        project_count=project_count,
        api_build=API_BUILD,
        service_started_at=SERVICE_STARTED_AT,
    )
