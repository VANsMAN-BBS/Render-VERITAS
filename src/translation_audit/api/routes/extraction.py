"""Chapter/paragraph extraction routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from starlette.concurrency import run_in_threadpool

from ...services.errors import FileValidationError
from ..dependencies import get_container, require_token
from ..schemas import ExtractionRequest, ExtractionResponse

router = APIRouter(
    prefix="/api/projects/{project_id}",
    tags=["extraction"],
    dependencies=[Depends(require_token)],
)


@router.get("/extraction", response_model=ExtractionResponse)
def get_extraction(
    project_id: str,
    request: Request,
    side: str | None = Query(default=None),
) -> ExtractionResponse:
    container = get_container(request)
    result = container.extraction.get_extraction(project_id, side)
    return ExtractionResponse.model_validate(result)


@router.post("/extraction", response_model=ExtractionResponse)
async def run_extraction(
    project_id: str,
    request: Request,
    payload: ExtractionRequest | None = None,
) -> ExtractionResponse:
    container = get_container(request)
    options = payload or ExtractionRequest()
    result = await run_in_threadpool(
        container.extraction.extract,
        project_id,
        options.side,
        encoding=options.encoding,
        chapter_separator=options.chapter_separator,
        paragraph_separator=options.paragraph_separator,
    )
    return ExtractionResponse.model_validate(result)


@router.get("/paragraphs")
def get_paragraphs(
    project_id: str,
    request: Request,
    side: str = Query(...),
    chapter_id: str | None = Query(default=None),
) -> dict:
    if side not in {"source", "target"}:
        raise FileValidationError("side must be 'source' or 'target'")
    container = get_container(request)
    return {
        "project_id": project_id,
        "side": side,
        "chapter_id": chapter_id,
        "paragraphs": container.extraction.get_paragraphs(project_id, side, chapter_id),
    }


@router.get("/alignment/chapters")
def get_alignment_chapters(project_id: str, request: Request) -> dict:
    container = get_container(request)
    project = container.projects.get_project(project_id)
    groups = container.alignment.list_groups(project_id)
    return {
        "project_id": project_id,
        "project_name": project["name"],
        "groups": groups,
        "alignment_imported": True,
    }
