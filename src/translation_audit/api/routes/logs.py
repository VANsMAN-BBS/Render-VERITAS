"""Structured event log routes, exports and diagnostic packages."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, Response

from ..dependencies import get_container, require_token
from ...services.event_log import export_csv, export_jsonl, query_events, write_diagnostic_package

router = APIRouter(
    prefix="/api/logs",
    tags=["logs"],
    dependencies=[Depends(require_token)],
)


@router.get("/events")
def list_events(
    project_id: str | None = Query(default=None),
    level: str | None = Query(default=None),
    task_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return query_events(
        project_id=project_id,
        level=level,
        task_id=task_id,
        run_id=run_id,
        stage=stage,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/export/jsonl")
def export_events_jsonl(
    project_id: str | None = Query(default=None),
    level: str | None = Query(default=None),
    task_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> Response:
    content = export_jsonl(
        project_id=project_id, level=level, task_id=task_id, run_id=run_id, stage=stage, q=q
    )
    return Response(
        content=content,
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": 'attachment; filename="translation-audit-events.jsonl"'
        },
    )


@router.get("/export/csv")
def export_events_csv(
    project_id: str | None = Query(default=None),
    level: str | None = Query(default=None),
    task_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> Response:
    content = export_csv(
        project_id=project_id, level=level, task_id=task_id, run_id=run_id, stage=stage, q=q
    )
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="translation-audit-events.csv"'
        },
    )


@router.get("/diagnostic")
def diagnostic_package(
    request: Request,
    project_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
) -> FileResponse:
    container = get_container(request)
    task_summary: dict = {}
    provider_summary: dict = {}
    run_dir = None
    if project_id and run_id:
        run = container.runs.get_run(project_id, run_id)
        tasks = container.runs.list_tasks(project_id, run_id)
        task_summary = {"run": run, "tasks": tasks}
        provider_summary = {
            key: run.get(key)
            for key in (
                "provider_id",
                "provider_name",
                "model",
                "prompt_id",
                "prompt_version",
                "task_count",
                "succeeded_tasks",
                "failed_tasks",
                "validation_failures",
                "input_tokens",
                "output_tokens",
            )
        }
        run_dir = container.config.project_runs_dir(project_id) / run_id
    elif project_id:
        project = container.projects.get_project(project_id)
        task_summary = {
            "project": {
                "project_id": project_id,
                "name": project.get("name"),
                "status": project.get("status"),
            },
            "runs": project.get("runs", []),
        }
    destination = (
        container.config.data_dir
        / "logs"
        / "exports"
        / f"diagnostic_{project_id or 'global'}_{run_id or 'all'}.zip"
    )
    write_diagnostic_package(
        destination,
        project_id=project_id,
        run_id=run_id,
        app_version=container.config.app_version,
        task_summary=task_summary,
        provider_summary=provider_summary,
        run_dir=run_dir,
    )
    return FileResponse(
        destination, media_type="application/zip", filename=destination.name
    )


__all__ = ["router"]
