"""Provider configuration and connection-test routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status

from ...providers.models import ProviderCreateConfig, ProviderUpdateConfig
from ..dependencies import get_container, require_token
from ..security import PROVIDER_RATE_LIMITER
from ..schemas import (
    ProviderDeleteResponse,
    ProviderModelsResponse,
    ProviderPresetsResponse,
    ProviderResponse,
    ProviderTestResponse,
    ProviderUsageResponse,
)

router = APIRouter(
    prefix="/api/providers",
    tags=["providers"],
    dependencies=[Depends(require_token)],
)


def _limit(request: Request) -> None:
    PROVIDER_RATE_LIMITER.check(request.client.host if request.client else "local")


@router.get("/presets", response_model=ProviderPresetsResponse)
def provider_presets(request: Request) -> ProviderPresetsResponse:
    container = get_container(request)
    return ProviderPresetsResponse.model_validate(container.providers.presets())


@router.get("", response_model=list[ProviderResponse])
def list_providers(request: Request) -> list[ProviderResponse]:
    container = get_container(request)
    return [ProviderResponse.model_validate(item) for item in container.providers.list()]


@router.get("/{provider_id}", response_model=ProviderResponse)
def get_provider(provider_id: str, request: Request) -> ProviderResponse:
    container = get_container(request)
    return ProviderResponse.model_validate(container.providers.get(provider_id))


@router.get("/{provider_id}/models", response_model=ProviderModelsResponse)
def list_provider_models(provider_id: str, request: Request) -> ProviderModelsResponse:
    container = get_container(request)
    return ProviderModelsResponse.model_validate(container.providers.list_models(provider_id))


@router.get("/{provider_id}/usage", response_model=ProviderUsageResponse)
def provider_usage(provider_id: str, request: Request) -> ProviderUsageResponse:
    container = get_container(request)
    return ProviderUsageResponse.model_validate(container.providers.usage(provider_id))


@router.post("", response_model=ProviderResponse, status_code=status.HTTP_201_CREATED)
def create_provider(payload: ProviderCreateConfig, request: Request) -> ProviderResponse:
    _limit(request)
    container = get_container(request)
    return ProviderResponse.model_validate(container.providers.create(payload))


@router.patch("/{provider_id}", response_model=ProviderResponse)
def update_provider(
    provider_id: str, payload: ProviderUpdateConfig, request: Request
) -> ProviderResponse:
    _limit(request)
    container = get_container(request)
    return ProviderResponse.model_validate(container.providers.update(provider_id, payload))


@router.delete("/{provider_id}", response_model=ProviderDeleteResponse)
def delete_provider(provider_id: str, request: Request) -> ProviderDeleteResponse:
    _limit(request)
    container = get_container(request)
    container.providers.delete(provider_id)
    return ProviderDeleteResponse(deleted=True, provider_id=provider_id)


@router.post("/{provider_id}/test", response_model=ProviderTestResponse)
def test_provider(provider_id: str, request: Request) -> ProviderTestResponse:
    _limit(request)
    container = get_container(request)
    result = container.providers.test(provider_id)
    return ProviderTestResponse.model_validate(result.model_dump())


__all__ = ["router"]
