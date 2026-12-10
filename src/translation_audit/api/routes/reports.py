"""Unified report-dataset route backed by historical Stage 7/7.1/8 data."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ...services.errors import ReportDatasetError
from ..dependencies import get_container, require_token

router = APIRouter(
    prefix="/api/projects/{project_id}",
    tags=["reports"],
    dependencies=[Depends(require_token)],
)


@router.get("/report-dataset")
def report_dataset(project_id: str, request: Request) -> dict:
    container = get_container(request)
    # Ensure the project exists before returning a dataset for it.
    container.projects.get_project(project_id)
    if container.report_dataset is None:
        raise ReportDatasetError(
            "no historical report dataset is configured; set "
            "TRANSLATION_AUDIT_STAGE8_DATA_DIR"
        )
    dataset = container.report_dataset.load()
    payload = dataset.model_dump()
    payload.setdefault("metadata", {})["project_id"] = project_id
    return payload
