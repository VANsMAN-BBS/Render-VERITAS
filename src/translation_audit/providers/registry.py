"""Provider registry for adapter selection."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class ProviderRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, Callable[..., Any]] = {}

    def register(self, provider_type: str, factory: Callable[..., Any]) -> None:
        self._factories[provider_type.upper()] = factory

    def create(self, provider_type: str, **kwargs: Any) -> Any:
        key = provider_type.upper()
        if key not in self._factories:
            raise ValueError(f"unsupported provider type: {provider_type}")
        return self._factories[key](**kwargs)

    def supported_types(self) -> list[str]:
        return sorted(self._factories)


__all__ = ["ProviderRegistry"]
