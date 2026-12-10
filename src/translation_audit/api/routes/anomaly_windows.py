"""Phase C anomaly scan and window lifecycle routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..dependencies import get_container, require_token
from ..schemas import AnomalyWindowStatusRequest

router = APIRouter(
    prefix="/api/projects/{project_id}",
    tags=["anomaly-windows"],
    dependencies=[Depends(require_token)],
)


@router.post("/integrity-scans/import")
def import_integrity_scan(
    project_id: str,
    request: Request,
    verify_input: bool = Query(default=True),
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.import_scan(
        project_id, verify_input=verify_input
    )


@router.get("/integrity-scans")
def list_integrity_scans(
    project_id: str,
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.list_scans(
        project_id, limit=limit, offset=offset
    )


@router.get("/integrity-scans/{scan_id}")
def get_integrity_scan(project_id: str, scan_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.anomaly_windows.get_scan(project_id, scan_id)


@router.get("/integrity-scans/{scan_id}/anomalies")
def list_scan_anomalies(
    project_id: str,
    scan_id: str,
    request: Request,
    chapter_id: str | None = Query(default=None),
    classification: str | None = Query(default=None),
    anomaly_type: str | None = Query(default=None),
    lifecycle_status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.list_anomalies(
        project_id,
        scan_id,
        chapter_id=chapter_id,
        classification=classification,
        anomaly_type=anomaly_type,
        lifecycle_status=lifecycle_status,
        limit=limit,
        offset=offset,
    )


@router.get("/integrity-scans/{scan_id}/windows")
def list_scan_windows(
    project_id: str,
    scan_id: str,
    request: Request,
    chapter_id: str | None = Query(default=None),
    classification: str | None = Query(default=None),
    lifecycle_status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.list_windows(
        project_id,
        scan_id=scan_id,
        chapter_id=chapter_id,
        classification=classification,
        lifecycle_status=lifecycle_status,
        limit=limit,
        offset=offset,
    )


@router.post("/integrity-scans/{scan_id}/rebuild-windows")
def rebuild_scan_windows(
    project_id: str, scan_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.rebuild_windows(project_id, scan_id)


@router.get("/integrity-scans/{scan_id}/changes")
def list_scan_changes(
    project_id: str,
    scan_id: str,
    request: Request,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.scan_changes(
        project_id, scan_id, limit=limit, offset=offset
    )


@router.get("/integrity-scans/{scan_id}/export")
def export_integrity_scan(
    project_id: str, scan_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.export_scan(project_id, scan_id)


@router.get("/anomaly-windows")
def list_anomaly_windows(
    project_id: str,
    request: Request,
    scan_id: str | None = Query(default=None),
    snapshot_id: str | None = Query(default=None),
    chapter_id: str | None = Query(default=None),
    classification: str | None = Query(default=None),
    lifecycle_status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.list_windows(
        project_id,
        scan_id=scan_id,
        snapshot_id=snapshot_id,
        chapter_id=chapter_id,
        classification=classification,
        lifecycle_status=lifecycle_status,
        limit=limit,
        offset=offset,
    )


@router.get("/anomaly-windows/{window_id}")
def get_anomaly_window(
    project_id: str, window_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.get_window(project_id, window_id)


@router.patch("/anomaly-windows/{window_id}/status")
def update_anomaly_window_status(
    project_id: str,
    window_id: str,
    payload: AnomalyWindowStatusRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.update_window_status(
        project_id,
        window_id,
        payload.status,
        payload.reason,
        actor_id=payload.actor_id or "LOCAL_USER",
    )


@router.get("/anomaly-windows/{window_id}/history")
def get_anomaly_window_history(
    project_id: str, window_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.window_history(project_id, window_id)


@router.post("/anomaly-windows/{window_id}/revalidate")
def revalidate_anomaly_window(
    project_id: str, window_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.anomaly_windows.revalidate_window(project_id, window_id)
