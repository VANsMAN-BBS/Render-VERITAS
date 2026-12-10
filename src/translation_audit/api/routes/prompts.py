"""Prompt registry read routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..dependencies import get_container, require_token
from ..schemas import PromptResponse

router = APIRouter(
    prefix="/api/prompts",
    tags=["prompts"],
    dependencies=[Depends(require_token)],
)


@router.get("", response_model=list[PromptResponse])
def list_prompts(request: Request) -> list[PromptResponse]:
    container = get_container(request)
    return [
        PromptResponse.model_validate(item.to_dict())
        for item in container.prompts.list()
    ]


@router.get("/{prompt_id}", response_model=PromptResponse)
def get_prompt(
    prompt_id: str,
    request: Request,
    version: str | None = Query(default=None),
) -> PromptResponse:
    container = get_container(request)
    definition = container.prompts.get(prompt_id, version)
    return PromptResponse.model_validate(definition.to_dict(include_content=True))


__all__ = ["router"]
