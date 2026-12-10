"""Phase E recovery changeset and safe apply routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..dependencies import get_container, require_token
from ..schemas import (
    RecoveryChangesetCreateRequest,
    RecoveryChangesetDecisionRequest,
)

router = APIRouter(
    prefix="/api/projects/{project_id}",
    tags=["recovery-changesets"],
    dependencies=[Depends(require_token)],
)


@router.get("/recovery-capability")
def get_recovery_capability(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.recovery_changesets.capability(project_id)


@router.post("/recovery-changesets")
def create_recovery_changeset(
    project_id: str,
    payload: RecoveryChangesetCreateRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.create_changeset(
        project_id, payload.model_dump()
    )


@router.get("/recovery-changesets")
def list_recovery_changesets(
    project_id: str,
    request: Request,
    status: str | None = Query(default=None),
    chapter_id: str | None = Query(default=None),
    window_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.list_changesets(
        project_id,
        status=status,
        chapter_id=chapter_id,
        window_id=window_id,
        limit=limit,
        offset=offset,
    )


@router.get("/recovery-changesets/{changeset_id}")
def get_recovery_changeset(
    project_id: str,
    changeset_id: str,
    request: Request,
    include_context: bool = Query(default=True),
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.get_changeset(
        project_id, changeset_id, include_context=include_context
    )


@router.post("/recovery-changesets/{changeset_id}/validate")
def validate_recovery_changeset(
    project_id: str, changeset_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.validate_changeset(
        project_id, changeset_id
    )


@router.post("/recovery-changesets/{changeset_id}/approve")
def approve_recovery_changeset(
    project_id: str,
    changeset_id: str,
    payload: RecoveryChangesetDecisionRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.approve_changeset(
        project_id,
        changeset_id,
        actor_id=payload.actor_id,
        reason=payload.reason,
    )


@router.post("/recovery-changesets/{changeset_id}/apply")
def apply_recovery_changeset(
    project_id: str,
    changeset_id: str,
    payload: RecoveryChangesetDecisionRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.apply_changeset(
        project_id,
        changeset_id,
        authorized=payload.authorized,
        actor_id=payload.actor_id,
        reason=payload.reason,
    )


@router.post("/recovery-changesets/{changeset_id}/undo")
def undo_recovery_changeset(
    project_id: str,
    changeset_id: str,
    payload: RecoveryChangesetDecisionRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.undo_changeset(
        project_id,
        changeset_id,
        authorized=payload.authorized,
        actor_id=payload.actor_id,
        reason=payload.reason,
    )


@router.post("/recovery-changesets/{changeset_id}/reject")
def reject_recovery_changeset(
    project_id: str,
    changeset_id: str,
    payload: RecoveryChangesetDecisionRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.reject_changeset(
        project_id,
        changeset_id,
        actor_id=payload.actor_id,
        reason=payload.reason,
    )


@router.get("/recovery-changesets/{changeset_id}/export")
def export_recovery_changeset(
    project_id: str, changeset_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.recovery_changesets.export_changeset(
        project_id, changeset_id
    )
