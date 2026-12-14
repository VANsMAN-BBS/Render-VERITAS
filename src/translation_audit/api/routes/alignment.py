"""Rule alignment, AI alignment, visual view and manual calibration routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..dependencies import get_container, require_token
from ..schemas import (
    AiAlignmentPlanRequest,
    AiAlignmentRetryRequest,
    AiAlignmentRunRequest,
    AlignmentManualChangeRequest,
    AlignmentRealignRequest,
    AlignmentRealignRunRequest,
    AlignmentSuggestionActionRequest,
)

router = APIRouter(
    prefix="/api/projects/{project_id}/alignment",
    tags=["alignment"],
    dependencies=[Depends(require_token)],
)


# ------------------------------------------------------------------ rule alignment
@router.post("/run")
def run_rule_alignment(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.rule_alignment.start(project_id)


@router.get("/stats")
def get_alignment_stats(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.rule_alignment.stats(project_id)


@router.get("/paragraphs/{chapter_id}")
def get_paragraph_alignment(project_id: str, chapter_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.alignment.get_paragraph_alignment(project_id, chapter_id)


# ------------------------------------------------------------------ visual view
@router.get("/view")
def alignment_view(
    project_id: str,
    request: Request,
    chapter_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    origin: str | None = Query(default=None),
    q: str | None = Query(default=None),
    unmatched_only: bool = Query(default=False),
    unresolved_only: bool = Query(default=False),
    manual_only: bool = Query(default=False),
    ai_only: bool = Query(default=False),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict:
    container = get_container(request)
    return container.alignment_editor.view(
        project_id,
        chapter_id,
        status=status,
        origin=origin,
        query=q,
        unmatched_only=unmatched_only,
        unresolved_only=unresolved_only,
        manual_only=manual_only,
        ai_only=ai_only,
        offset=offset,
        limit=limit,
    )


# ------------------------------------------------------------------ manual calibration
@router.get("/manual/history")
def manual_history(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.alignment_editor.history(project_id)


@router.post("/manual/change")
def manual_change(
    project_id: str, payload: AlignmentManualChangeRequest, request: Request
) -> dict:
    container = get_container(request)
    return container.alignment_editor.change(project_id, payload.model_dump())


@router.post("/manual/undo")
def manual_undo(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.alignment_editor.undo(project_id)


# ------------------------------------------------------------------ scoped AI re-align
@router.post("/ai/realign")
def plan_realign(
    project_id: str, payload: AlignmentRealignRequest, request: Request
) -> dict:
    container = get_container(request)
    return container.ai_alignment.plan_scope(
        project_id,
        payload.provider_id,
        chapter_ids=payload.chapter_ids,
        alignment_ids=payload.alignment_ids,
        source_paragraph_ids=payload.source_paragraph_ids,
        target_paragraph_ids=payload.target_paragraph_ids,
        include_unresolved=payload.include_unresolved,
        include_low_confidence=payload.include_low_confidence,
        confidence_threshold=payload.confidence_threshold,
        max_candidates_per_task=payload.max_candidates_per_task,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
    )


@router.post("/ai/realign/run")
def run_realign(
    project_id: str, payload: AlignmentRealignRunRequest, request: Request
) -> dict:
    container = get_container(request)
    return container.ai_alignment.run_scope(
        project_id,
        payload.provider_id,
        task_ids=payload.task_ids,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
        max_attempts=payload.max_attempts,
        concurrency=payload.concurrency,
    )


@router.get("/ai/realign/status")
def realign_status(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.ai_alignment.scope_status(project_id)


@router.get("/ai/realign/suggestions/{task_id}")
def realign_suggestions(project_id: str, task_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.ai_alignment.suggestions(project_id, task_id)


@router.post("/ai/realign/suggestions/{task_id}/accept")
def accept_realign_suggestions(
    project_id: str,
    task_id: str,
    payload: AlignmentSuggestionActionRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.ai_alignment.accept_scope(
        project_id, task_id, payload.alignment_ids
    )


@router.post("/ai/realign/suggestions/{task_id}/reject")
def reject_realign_suggestions(
    project_id: str,
    task_id: str,
    payload: AlignmentSuggestionActionRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.ai_alignment.reject_scope(
        project_id, task_id, payload.alignment_ids
    )


# ------------------------------------------------------------------ Stage 13 chapter AI
@router.post("/ai/plan")
def plan_ai_alignment(
    project_id: str, payload: AiAlignmentPlanRequest, request: Request
) -> dict:
    container = get_container(request)
    return container.ai_alignment.plan(
        project_id,
        payload.provider_id,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
        max_task_tokens=payload.max_task_tokens,
        confidence_threshold=payload.confidence_threshold,
        groups_per_window=payload.groups_per_window,
        max_candidate_characters=payload.max_candidate_characters,
    )


@router.post("/ai/run")
def run_ai_alignment(
    project_id: str, payload: AiAlignmentRunRequest, request: Request
) -> dict:
    container = get_container(request)
    return container.ai_alignment.run(
        project_id,
        payload.provider_id,
        task_ids=payload.task_ids,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
        max_attempts=payload.max_attempts,
        concurrency=payload.concurrency,
    )


@router.get("/ai/status")
def ai_alignment_status(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.ai_alignment.status(project_id)


@router.post("/ai/tasks/{task_id}/retry")
def retry_ai_task(
    project_id: str,
    task_id: str,
    payload: AiAlignmentRetryRequest,
    request: Request,
) -> dict:
    container = get_container(request)
    return container.ai_alignment.retry(
        project_id,
        task_id,
        payload.provider_id,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
        max_attempts=payload.max_attempts,
        concurrency=payload.concurrency,
    )


@router.get("/ai/monitor")
def ai_alignment_monitor(
    project_id: str, request: Request, task_id: str | None = None
) -> dict:
    return get_container(request).ai_alignment.monitor(project_id, task_id)


@router.get("/ai/monitor/{task_id}")
def ai_alignment_monitor_task(
    project_id: str, task_id: str, request: Request
) -> dict:
    return get_container(request).ai_alignment.monitor_task(project_id, task_id)


@router.post("/ai/cancel")
def cancel_ai_alignment(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.ai_alignment.cancel(project_id)


@router.get("/ai/final")
def final_alignment(project_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.ai_alignment.final_alignment(project_id)


__all__ = ["router"]
