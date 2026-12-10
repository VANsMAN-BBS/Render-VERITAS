"""Extraction version lifecycle routes."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query, Request

from ..dependencies import get_container, require_token

router = APIRouter(
    prefix="/api/projects/{project_id}/extraction",
    tags=["extraction-versions"],
    dependencies=[Depends(require_token)],
)


@router.get("/versions")
def list_versions(
    project_id: str,
    request: Request,
    side: str | None = Query(default=None),
) -> dict:
    return get_container(request).extraction_versions.list_versions(project_id, side)


@router.get("/versions/{version_id}")
def get_version(project_id: str, version_id: str, request: Request) -> dict:
    return get_container(request).extraction_versions.get_version(project_id, version_id)


@router.post("/versions")
def create_version(
    project_id: str,
    request: Request,
    payload: dict = Body(...),
) -> dict:
    side = str(payload.get("side") or "")
    return get_container(request).extraction_versions.create_version(project_id, side)


@router.post("/versions/{version_id}/validate")
def validate_version(project_id: str, version_id: str, request: Request) -> dict:
    return get_container(request).extraction_versions.validate_version(project_id, version_id)


@router.post("/versions/{version_id}/activate")
def activate_version(project_id: str, version_id: str, request: Request) -> dict:
    container = get_container(request)
    version = container.extraction_versions.get_version(project_id, version_id)
    return container.extraction_versions.activate_version(
        project_id, version["side"], version_id
    )


@router.post("/versions/{version_id}/rollback")
def rollback_version(project_id: str, version_id: str, request: Request) -> dict:
    container = get_container(request)
    version = container.extraction_versions.get_version(project_id, version_id)
    return container.extraction_versions.rollback(project_id, version["side"], version_id)


@router.post("/activate-set")
def activate_set(project_id: str, request: Request, payload: dict = Body(...)) -> dict:
    return get_container(request).extraction_versions.activate_set(
        project_id,
        str(payload.get("source_version_id") or ""),
        str(payload.get("target_version_id") or ""),
    )


@router.get("/active")
def active(project_id: str, request: Request) -> dict:
    return get_container(request).extraction_versions.active(project_id)
