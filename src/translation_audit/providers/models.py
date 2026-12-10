"""Provider configuration models and usage records."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    max_output_tokens: int = Field(default=4096, ge=1, le=1_000_000)
    timeout_seconds: float = Field(default=120.0, gt=0.0, le=3600.0)
    input_cost_per_million: float | None = Field(default=None, ge=0.0)
    output_cost_per_million: float | None = Field(default=None, ge=0.0)


class ProviderConfig(BaseModel):
    """Safe provider configuration. It never contains an API key."""

    model_config = ConfigDict(extra="forbid")

    provider_id: str
    name: str
    provider_type: str = "OPENAI_COMPATIBLE"
    provider_kind: str = "CUSTOM_OPENAI"
    protocol: str = "OPENAI_CHAT"
    base_url: str
    model: str
    model_config_data: ModelConfig = Field(default_factory=ModelConfig)
    credential_ref: str | None = None
    session_id: str | None = None
    enabled: bool = True

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url must be an http(s) URL")
        return value.rstrip("/")


class ProviderCreateConfig(BaseModel):
    """Input for creating a provider; api_key is accepted but never returned."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    provider_type: str = "OPENAI_COMPATIBLE"
    provider_kind: str = "CUSTOM_OPENAI"
    protocol: str = "OPENAI_CHAT"
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=200)
    api_key: str = Field(min_length=1, max_length=10_000)
    session_id: str | None = Field(default=None, max_length=200)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    max_output_tokens: int = Field(default=4096, ge=1, le=1_000_000)
    timeout_seconds: float = Field(default=120.0, gt=0.0, le=3600.0)
    input_cost_per_million: float | None = Field(default=None, ge=0.0)
    output_cost_per_million: float | None = Field(default=None, ge=0.0)
    enabled: bool = True

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url must be an http(s) URL")
        return value.rstrip("/")


class ProviderUpdateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    provider_type: str | None = None
    provider_kind: str | None = None
    protocol: str | None = None
    base_url: str | None = Field(default=None, min_length=1, max_length=500)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    api_key: str | None = Field(default=None, min_length=1, max_length=10_000)
    session_id: str | None = Field(default=None, max_length=200)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=3600.0)
    input_cost_per_million: float | None = Field(default=None, ge=0.0)
    output_cost_per_million: float | None = Field(default=None, ge=0.0)
    enabled: bool | None = None

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url must be an http(s) URL")
        return value.rstrip("/")


class ProviderUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None
    reasoning_usage_available: bool = False
    cached_usage_available: bool = False
    usage_available: bool = False
    cost_estimate: float | None = None
    cost_currency: str = "USD"
    cost_basis: str = "UNKNOWN"

    @classmethod
    def from_openai_usage(
        cls,
        usage: dict[str, Any] | None,
        model_config: ModelConfig | None = None,
    ) -> "ProviderUsage":
        if not isinstance(usage, dict):
            return cls()
        if usage.get("usage_available") is False:
            return cls()
        token_keys = {
            "prompt_tokens",
            "input_tokens",
            "completion_tokens",
            "output_tokens",
            "total_tokens",
        }
        if not any(key in usage for key in token_keys):
            # An empty/unknown usage object means the provider did not return usage.
            return cls()
        input_tokens = int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0)
        output_tokens = int(
            usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
        )
        total = int(usage.get("total_tokens", input_tokens + output_tokens) or 0)
        reasoning_tokens: int | None = None
        reasoning_available = False
        reasoning_details = usage.get("completion_tokens_details")
        if isinstance(reasoning_details, dict) and "reasoning_tokens" in reasoning_details:
            reasoning_tokens = int(reasoning_details.get("reasoning_tokens") or 0)
            reasoning_available = True
        cached_tokens: int | None = None
        cached_available = False
        prompt_details = usage.get("prompt_tokens_details")
        if isinstance(prompt_details, dict) and "cached_tokens" in prompt_details:
            cached_tokens = int(prompt_details.get("cached_tokens") or 0)
            cached_available = True
        cost = None
        basis = "UNKNOWN"
        if model_config is not None:
            input_price = model_config.input_cost_per_million
            output_price = model_config.output_cost_per_million
            if input_price is not None or output_price is not None:
                cost = (
                    (input_tokens / 1_000_000) * (input_price or 0.0)
                    + (output_tokens / 1_000_000) * (output_price or 0.0)
                )
                basis = "PROVIDER_USAGE_WITH_CONFIGURED_PRICE"
        return cls(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total,
            reasoning_tokens=reasoning_tokens,
            cached_tokens=cached_tokens,
            reasoning_usage_available=reasoning_available,
            cached_usage_available=cached_available,
            usage_available=True,
            cost_estimate=round(cost, 8) if cost is not None else None,
            cost_basis=basis,
        )


class ProviderTestResult(BaseModel):
    ok: bool
    message: str
    model: str | None = None
    latency_ms: float | None = None
    models_available: list[str] = Field(default_factory=list)


class ProviderModelInfo(BaseModel):
    model_id: str
    display_name: str | None = None
    protocols: list[str] = Field(default_factory=list)
    context_window: int | None = None
    max_output_tokens: int | None = None
    capabilities: dict[str, str] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    source: str = "CATALOG"


class ProviderPreset(BaseModel):
    preset_id: str
    name: str
    provider_kind: str
    description: str = ""
    base_url: str
    default_protocol: str
    protocols: list[str] = Field(default_factory=list)
    model_discovery: bool = True
    editable_base_url: bool = True
    requires_api_key: bool = True
    docs_url: str | None = None
    catalog_version: str = ""
    models: list[ProviderModelInfo] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ProviderUsageMeter(BaseModel):
    status: str
    percent: int = 0
    resets_at: str | None = None


class ProviderUsageReport(BaseModel):
    usage: dict[str, ProviderUsageMeter] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)


__all__ = [
    "ModelConfig",
    "ProviderConfig",
    "ProviderCreateConfig",
    "ProviderModelInfo",
    "ProviderPreset",
    "ProviderTestResult",
    "ProviderUpdateConfig",
    "ProviderUsage",
    "ProviderUsageMeter",
    "ProviderUsageReport",
]
