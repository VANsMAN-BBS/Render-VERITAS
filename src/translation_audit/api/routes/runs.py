"""Audit run lifecycle, tasks and report routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import FileResponse

from ..dependencies import get_container, require_token
from ..schemas import RunCreateRequest, RunEstimateRequest, RunEstimateResponse, RunResponse, TaskListResponse
from ...services.diagnostics_service import DiagnosticsService

router = APIRouter(
    prefix="/api/projects/{project_id}/runs",
    tags=["runs"],
    dependencies=[Depends(require_token)],
)


@router.post("", response_model=RunResponse, status_code=status.HTTP_201_CREATED)
def create_run(project_id: str, payload: RunCreateRequest, request: Request) -> RunResponse:
    container = get_container(request)
    run = container.runs.create_run(
        project_id,
        payload.chapter_id,
        payload.provider_id,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
        max_task_tokens=payload.max_task_tokens,
        concurrency=payload.concurrency,
    )
    return RunResponse.model_validate(run)


@router.post("/estimate", response_model=RunEstimateResponse)
def estimate_run(project_id: str, payload: RunEstimateRequest, request: Request) -> RunEstimateResponse:
    container = get_container(request)
    estimate = container.runs.estimate_run(
        project_id,
        payload.chapter_id,
        prompt_id=payload.prompt_id,
        prompt_version=payload.prompt_version,
        max_task_tokens=payload.max_task_tokens,
    )
    return RunEstimateResponse.model_validate(estimate)


@router.get("", response_model=list[RunResponse])
def list_runs(project_id: str, request: Request) -> list[RunResponse]:
    container = get_container(request)
    return [RunResponse.model_validate(item) for item in container.runs.list_runs(project_id)]


@router.get("/{run_id}", response_model=RunResponse)
def get_run(project_id: str, run_id: str, request: Request) -> RunResponse:
    container = get_container(request)
    return RunResponse.model_validate(container.runs.get_run(project_id, run_id))


@router.post("/{run_id}/start", response_model=RunResponse)
def start_run(project_id: str, run_id: str, request: Request) -> RunResponse:
    container = get_container(request)
    return RunResponse.model_validate(container.runs.start(project_id, run_id))


@router.post("/{run_id}/cancel", response_model=RunResponse)
def cancel_run(project_id: str, run_id: str, request: Request) -> RunResponse:
    container = get_container(request)
    return RunResponse.model_validate(container.runs.cancel(project_id, run_id))


@router.post("/{run_id}/resume", response_model=RunResponse)
def resume_run(project_id: str, run_id: str, request: Request) -> RunResponse:
    container = get_container(request)
    return RunResponse.model_validate(container.runs.resume(project_id, run_id))


@router.get("/{run_id}/tasks", response_model=TaskListResponse)
def list_run_tasks(project_id: str, run_id: str, request: Request) -> TaskListResponse:
    container = get_container(request)
    return TaskListResponse.model_validate(
        {"tasks": container.runs.list_tasks(project_id, run_id)}
    )


@router.get("/{run_id}/monitor")
def monitor_run(
    project_id: str,
    run_id: str,
    request: Request,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict:
    container = get_container(request)
    return container.runs.monitor(
        project_id, run_id, after_sequence=after, event_limit=limit
    )


@router.get("/{run_id}/monitor/tasks/{task_id}")
def monitor_task(
    project_id: str, run_id: str, task_id: str, request: Request
) -> dict:
    container = get_container(request)
    return container.runs.monitor_task(project_id, run_id, task_id)


@router.get("/{run_id}/report-dataset")
def get_run_report_dataset(project_id: str, run_id: str, request: Request) -> dict:
    container = get_container(request)
    return container.runs.get_report_dataset(project_id, run_id)


@router.get("/{run_id}/diagnostics.zip")
def download_run_diagnostics(project_id: str, run_id: str, request: Request):
    container = get_container(request)
    target = (
        container.config.project_runs_dir(project_id)
        / run_id
        / "diagnostics"
        / f"{run_id}_diagnostics.zip"
    )
    service = DiagnosticsService(container.config, container.runs)
    path = service.build_run_archive(project_id, run_id, target)
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"{run_id}_diagnostics.zip",
    )


@router.get("/{run_id}/report/{format_name}")
def download_run_report(
    project_id: str, run_id: str, format_name: str, request: Request
):
    container = get_container(request)
    path = container.runs.get_report_file(project_id, run_id, format_name)
    media = "application/json" if format_name == "json" else "text/markdown"
    filename = f"{run_id}_report." + ("json" if format_name == "json" else "md")
    return FileResponse(path, media_type=media, filename=filename)


__all__ = ["router"]
