"""Book project lifecycle routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status

from ...services.errors import InvalidProjectError
from ..dependencies import get_container, require_token
from ..schemas import DeleteResponse, ProjectCreate, ProjectResponse, ProjectUpdate

router = APIRouter(
    prefix="/api/projects",
    tags=["projects"],
    dependencies=[Depends(require_token)],
)


@router.get("", response_model=list[ProjectResponse])
def list_projects(request: Request) -> list[ProjectResponse]:
    container = get_container(request)
    return [ProjectResponse.model_validate(item) for item in container.projects.list_projects()]


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, request: Request) -> ProjectResponse:
    container = get_container(request)
    item = container.projects.create_project(
        payload.name,
        source_language=payload.source_language,
        target_language=payload.target_language,
    )
    return ProjectResponse.model_validate(item)


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: str, request: Request) -> ProjectResponse:
    container = get_container(request)
    return ProjectResponse.model_validate(container.projects.get_project(project_id))


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(project_id: str, payload: ProjectUpdate, request: Request) -> ProjectResponse:
    container = get_container(request)
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise InvalidProjectError("no updatable fields were supplied")
    item = container.projects.update_project(project_id, **fields)
    return ProjectResponse.model_validate(item)


@router.delete("/{project_id}", response_model=DeleteResponse)
def delete_project(project_id: str, request: Request) -> DeleteResponse:
    container = get_container(request)
    container.projects.delete_project(project_id)
    return DeleteResponse(deleted=True, project_id=project_id)
