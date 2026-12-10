"""One-click review batch routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..dependencies import get_container, require_token
from ..schemas import ReviewBatchCreateRequest, ReviewBatchEstimateRequest

router = APIRouter(
    prefix="/api/projects/{project_id}/review-batches",
    tags=["review-batches"],
    dependencies=[Depends(require_token)],
)

global_router = APIRouter(
    prefix="/api/review-batches",
    tags=["review-batches"],
    dependencies=[Depends(require_token)],
)


@global_router.get("")
def list_all_batches(
    request: Request, project_id: str | None = None, phase: str | None = None
) -> list[dict]:
    container = get_container(request)
    return container.review_batches.list_all_batches(
        project_id=project_id, phase=phase
    )


@router.post("")
def create_batch(
    project_id: str, payload: ReviewBatchCreateRequest, request: Request
) -> dict:
    container = get_container(request)
    return container.review_batches.create(
        project_id,
        payload.provider_id,
        chapter_ids=payload.chapter_ids,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
        max_task_tokens=payload.max_task_tokens,
        concurrency=payload.concurrency,
    )


@router.post("/estimate")
def estimate_batch(
    project_id: str, payload: ReviewBatchEstimateRequest, request: Request
) -> dict:
    container = get_container(request)
    return container.review_batches.estimate(
        project_id,
        chapter_ids=payload.chapter_ids,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
        max_task_tokens=payload.max_task_tokens,
    )


@router.get("")
def list_batches(project_id: str, request: Request) -> list[dict]:
    container = get_container(request)
    return container.review_batches.list_batches(project_id)


@router.get("/{batch_id}")
def get_batch(project_id: str, batch_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.review_batches.status(project_id, batch_id)


@router.post("/{batch_id}/start")
def start_batch(project_id: str, batch_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.review_batches.start(project_id, batch_id)


@router.post("/{batch_id}/cancel")
def cancel_batch(project_id: str, batch_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.review_batches.cancel(project_id, batch_id)


@router.post("/{batch_id}/retry")
def retry_batch(project_id: str, batch_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.review_batches.retry(project_id, batch_id)


__all__ = ["global_router", "router"]
