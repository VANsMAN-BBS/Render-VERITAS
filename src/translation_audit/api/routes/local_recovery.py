"""Phase D local recovery search routes (fixture-only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..dependencies import get_container, require_token
from ..schemas import (
    RecoveryRealRunRequest,
    RecoverySuggestionReviewRequest,
    RecoveryTaskCreateRequest,
    RecoveryTaskRunRequest,
)

router = APIRouter(
    prefix="/api/projects/{project_id}",
    tags=["local-recovery"],
    dependencies=[Depends(require_token)],
)


@router.post("/recovery-tasks")
def create_recovery_task(
    project_id: str, payload: RecoveryTaskCreateRequest, request: Request
) -> dict:
    container = get_container(request)
    return container.local_recovery.create_task(
        project_id,
        payload.window_id,
        payload.search_level,
        provider_id=payload.provider_id,
        model_id=payload.model_id,
        escalation_reason=payload.escalation_reason,
        is_test_fixture=payload.is_test_fixture,
        parent_task_id=payload.parent_task_id,
        max_attempts=payload.max_attempts,
        max_output_tokens=payload.max_output_tokens,
    )


@router.get("/recovery-tasks")
def list_recovery_tasks(
    project_id: str,
    request: Request,
    window_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    search_level: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    return container.local_recovery.list_tasks(
        project_id,
        window_id=window_id,
        status=status,
        search_level=search_level,
        limit=limit,
        offset=offset,
    )


@router.get("/recovery-tasks/{task_id}")
def get_recovery_task(
    project_id: str,
    task_id: str,
    request: Request,
    include_context: bool = Query(default=False),
) -> dict:
    container = get_container(request)
    return container.local_recovery.get_task(
        project_id, task_id, include_context=include_context
    )


@router.post("/recovery-tasks/{task_id}/run")
def run_recovery_task(
    project_id: str,
    task_id: str,
    payload: RecoveryTaskRunRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.local_recovery.run_task(
        project_id,
        task_id,
        fixture_response=payload.fixture_response,
        fixture_scenario=payload.fixture_scenario,
    )


@router.post("/recovery-tasks/{task_id}/run-real")
def run_real_recovery_task(
    project_id: str,
    task_id: str,
    payload: RecoveryRealRunRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.local_recovery.run_real_task(
        project_id,
        task_id,
        authorized=payload.authorized,
        actor_id=payload.actor_id,
        reason=payload.reason,
    )


@router.post("/recovery-tasks/{task_id}/cancel")
def cancel_recovery_task(
    project_id: str, task_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.local_recovery.cancel_task(project_id, task_id)


@router.get("/recovery-tasks/{task_id}/suggestions/{suggestion_id}")
def get_recovery_suggestion(
    project_id: str, task_id: str, suggestion_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.local_recovery.get_suggestion(
        project_id, task_id, suggestion_id
    )


@router.get("/recovery-tasks/{task_id}/reviews")
def list_recovery_reviews(
    project_id: str, task_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.local_recovery.list_suggestion_reviews(project_id, task_id)


@router.post("/recovery-tasks/{task_id}/suggestions/{suggestion_id}/review")
def review_recovery_suggestion(
    project_id: str,
    task_id: str,
    suggestion_id: str,
    payload: RecoverySuggestionReviewRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.local_recovery.review_suggestion(
        project_id,
        task_id,
        suggestion_id,
        action=payload.action,
        reason=payload.reason,
        revised_suggestion=payload.revised_suggestion,
        actor_id=payload.actor_id,
    )


@router.get("/recovery-tasks/{task_id}/candidates")
def list_recovery_candidates(
    project_id: str, task_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.local_recovery.list_candidates(project_id, task_id)


@router.get("/recovery-tasks/{task_id}/attempts")
def list_recovery_attempts(
    project_id: str, task_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.local_recovery.list_attempts(project_id, task_id)


@router.get("/recovery-tasks/{task_id}/suggestions")
def list_recovery_suggestions(
    project_id: str, task_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.local_recovery.list_suggestions(project_id, task_id)


@router.get("/recovery-tasks/{task_id}/export")
def export_recovery_task(
    project_id: str, task_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.local_recovery.export_task(project_id, task_id)


@router.post("/recovery-search/context")
def preview_recovery_context(
    project_id: str,
    request: Request,
    window_id: str = Query(min_length=1),
    search_level: str = Query(default="L1", min_length=1, max_length=8),
    escalation_reason: str | None = Query(default=None),
) -> dict:
    container = get_container(request)
    return container.local_recovery.preview_context(
        project_id,
        window_id,
        search_level,
        escalation_reason=escalation_reason,
    )
