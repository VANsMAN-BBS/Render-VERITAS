"""Provider configuration, credential and connection-test service."""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

from ..services.storage import AppDatabase
from .catalog import ProviderCatalog
from .credentials import CredentialStore, default_credential_store
from .errors import (
    ProviderAuthError,
    ProviderConfigError,
    ProviderError,
    ProviderNotFoundError,
)
from .models import (
    ModelConfig,
    ProviderConfig,
    ProviderCreateConfig,
    ProviderModelInfo,
    ProviderTestResult,
    ProviderUpdateConfig,
    ProviderUsageReport,
)
from .openai_compatible import (
    AnthropicMessagesProvider,
    GeminiGenerateContentProvider,
    OpenAICompatibleProvider,
    OpenAIResponsesProvider,
)
from .registry import ProviderRegistry
from .repository import ProviderRepository


def _safe_record(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "provider_id": row["provider_id"],
        "name": row["name"],
        "provider_type": row["provider_type"],
        "provider_kind": row.get("provider_kind", "CUSTOM_OPENAI"),
        "protocol": row.get("protocol", "OPENAI_CHAT"),
        "base_url": row["base_url"],
        "model": row["model"],
        "temperature": row["temperature"],
        "top_p": row["top_p"],
        "max_output_tokens": row["max_output_tokens"],
        "timeout_seconds": row["timeout_seconds"],
        "input_cost_per_million": row["input_cost_per_million"],
        "output_cost_per_million": row["output_cost_per_million"],
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "last_test_at": row["last_test_at"],
        "last_test_status": row["last_test_status"],
        "last_test_message": row["last_test_message"],
    }


class ProviderService:
    def __init__(
        self,
        app_db: AppDatabase,
        data_dir: str | Path,
        *,
        credentials: CredentialStore | None = None,
        registry: ProviderRegistry | None = None,
        catalog: ProviderCatalog | None = None,
    ) -> None:
        self.repository = ProviderRepository(app_db)
        self.credentials = credentials or default_credential_store(data_dir)
        self.catalog = catalog or ProviderCatalog()
        if registry is None:
            self.registry = ProviderRegistry()
            self.registry.register("OPENAI_CHAT", OpenAICompatibleProvider)
            self.registry.register("OPENAI_COMPATIBLE", OpenAICompatibleProvider)
            self.registry.register("OPENAI_RESPONSES", OpenAIResponsesProvider)
            self.registry.register("ANTHROPIC_MESSAGES", AnthropicMessagesProvider)
            self.registry.register("GEMINI_GENERATE_CONTENT", GeminiGenerateContentProvider)
        else:
            self.registry = registry

    def _config_from_row(self, row: dict[str, Any]) -> ProviderConfig:
        return ProviderConfig(
            provider_id=row["provider_id"],
            name=row["name"],
            provider_type=row["provider_type"],
            provider_kind=row.get("provider_kind", "CUSTOM_OPENAI"),
            protocol=row.get("protocol", "OPENAI_CHAT"),
            base_url=row["base_url"],
            model=row["model"],
            model_config_data=ModelConfig(
                temperature=float(row["temperature"]),
                top_p=row["top_p"],
                max_output_tokens=int(row["max_output_tokens"]),
                timeout_seconds=float(row["timeout_seconds"]),
                input_cost_per_million=row["input_cost_per_million"],
                output_cost_per_million=row["output_cost_per_million"],
            ),
            credential_ref=row["credential_ref"],
            session_id=row.get("session_id"),
            enabled=bool(row["enabled"]),
        )

    def create(self, payload: ProviderCreateConfig) -> dict[str, Any]:
        provider_kind = payload.provider_kind.upper()
        protocol = payload.protocol.upper()
        if protocol not in self.registry.supported_types():
            raise ProviderConfigError(f"unsupported protocol: {payload.protocol}")
        provider_id = "PRV_" + secrets.token_hex(6)
        credential_ref = f"provider:{provider_id}"
        session_id = payload.session_id
        if provider_kind == "OPENCODE_GO" and not session_id:
            session_id = "ta-" + secrets.token_hex(16)
        self.credentials.set_secret(credential_ref, payload.api_key)
        try:
            row = self.repository.create(
                {
                    "provider_id": provider_id,
                    "name": payload.name,
                    "provider_type": payload.provider_type,
                    "provider_kind": provider_kind,
                    "protocol": protocol,
                    "base_url": payload.base_url,
                    "model": payload.model,
                    "temperature": payload.temperature,
                    "top_p": payload.top_p,
                    "max_output_tokens": payload.max_output_tokens,
                    "timeout_seconds": payload.timeout_seconds,
                    "input_cost_per_million": payload.input_cost_per_million,
                    "output_cost_per_million": payload.output_cost_per_million,
                    "credential_ref": credential_ref,
                    "session_id": session_id,
                    "model_metadata": {},
                    "enabled": payload.enabled,
                }
            )
        except Exception:
            self.credentials.delete_secret(credential_ref)
            raise
        return self.get(provider_id)

    def get(self, provider_id: str) -> dict[str, Any]:
        row = self.repository.get(provider_id)
        if row is None:
            raise ProviderNotFoundError(f"provider not found: {provider_id}")
        safe = _safe_record(row)
        safe["has_api_key"] = bool(
            row.get("credential_ref")
            and self.credentials.has_secret(str(row["credential_ref"]))
        )
        return safe

    def list(self) -> list[dict[str, Any]]:
        return [
            {
                **_safe_record(row),
                "has_api_key": bool(
                    row.get("credential_ref")
                    and self.credentials.has_secret(str(row["credential_ref"]))
                ),
            }
            for row in self.repository.list()
        ]

    def update(self, provider_id: str, payload: ProviderUpdateConfig) -> dict[str, Any]:
        row = self.repository.get(provider_id)
        if row is None:
            raise ProviderNotFoundError(f"provider not found: {provider_id}")
        fields = payload.model_dump(exclude_unset=True)
        for key in (
            "name",
            "provider_type",
            "provider_kind",
            "protocol",
            "base_url",
            "model",
            "temperature",
            "max_output_tokens",
            "timeout_seconds",
            "enabled",
        ):
            if key in fields and fields[key] is None:
                raise ProviderConfigError(f"{key} must not be null")
        api_key = fields.pop("api_key", None)
        if "provider_kind" in fields and fields["provider_kind"]:
            fields["provider_kind"] = str(fields["provider_kind"]).upper()
        if "protocol" in fields and fields["protocol"]:
            fields["protocol"] = str(fields["protocol"]).upper()
            if fields["protocol"] not in self.registry.supported_types():
                raise ProviderConfigError(f"unsupported protocol: {fields['protocol']}")
        if "provider_type" in fields and fields["provider_type"]:
            fields["provider_type"] = str(fields["provider_type"]).upper()
            if fields["provider_type"] not in self.registry.supported_types():
                # The legacy provider_type may be an adapter/kind label; only
                # reject it when it is clearly a protocol value.
                pass
        if "base_url" in fields and fields["base_url"]:
            fields["base_url"] = str(fields["base_url"]).rstrip("/")
        updated = self.repository.update(provider_id, fields)
        if updated is None:
            raise ProviderNotFoundError(f"provider not found: {provider_id}")
        if api_key is not None:
            ref = row.get("credential_ref") or f"provider:{provider_id}"
            self.credentials.set_secret(ref, api_key)
            self.repository.update(provider_id, {"credential_ref": ref})
        return self.get(provider_id)

    def delete(self, provider_id: str) -> None:
        row = self.repository.get(provider_id)
        if row is None:
            raise ProviderNotFoundError(f"provider not found: {provider_id}")
        self.repository.delete(provider_id)
        if row.get("credential_ref"):
            self.credentials.delete_secret(str(row["credential_ref"]))

    def build_provider(self, provider_id: str):
        row = self.repository.get(provider_id)
        if row is None:
            raise ProviderNotFoundError(f"provider not found: {provider_id}")
        if not row["enabled"]:
            raise ProviderConfigError(f"provider is disabled: {provider_id}")
        config = self._config_from_row(row)
        secret = (
            self.credentials.get_secret(str(row["credential_ref"]))
            if row.get("credential_ref")
            else None
        )
        if not secret:
            raise ProviderAuthError(
                "provider API key is not configured in the secure credential store"
            )
        return self.registry.create(
            config.protocol if config.protocol in self.registry.supported_types() else config.provider_type,
            config=config,
            api_key=secret,
        )

    def presets(self) -> dict[str, Any]:
        return self.catalog.payload()

    def list_models(self, provider_id: str) -> dict[str, Any]:
        row = self.repository.get(provider_id)
        if row is None:
            raise ProviderNotFoundError(f"provider not found: {provider_id}")
        catalog_models = [
            item.model_dump()
            for item in self.catalog.models_for_kind(str(row.get("provider_kind", "CUSTOM_OPENAI")))
        ]
        warning = None
        discovered: list[dict[str, Any]] = []
        try:
            provider = self.build_provider(provider_id)
            try:
                discovered = provider.list_models()
            finally:
                close = getattr(provider, "close", None)
                if callable(close):
                    close()
        except ProviderError as exc:
            warning = exc.message
        except Exception as exc:
            warning = f"model discovery unavailable: {type(exc).__name__}"
        merged: dict[str, dict[str, Any]] = {
            item["model_id"]: item for item in discovered if item.get("model_id")
        }
        for item in catalog_models:
            merged.setdefault(item["model_id"], item)
        models = list(merged.values())
        return {
            "provider_id": provider_id,
            "provider_kind": row.get("provider_kind", "CUSTOM_OPENAI"),
            "protocol": row.get("protocol", "OPENAI_CHAT"),
            "source": "DISCOVERY" if discovered else "CATALOG",
            "catalog_version": self.catalog.catalog_version,
            "models": models,
            "warning": warning,
        }

    def usage(self, provider_id: str) -> ProviderUsageReport:
        provider = self.build_provider(provider_id)
        try:
            payload = provider.get_usage()
        finally:
            close = getattr(provider, "close", None)
            if callable(close):
                close()
        meters: dict[str, Any] = {}
        for key, value in (payload.get("usage", {}) if isinstance(payload, dict) else {}).items():
            if isinstance(value, dict):
                meters[key] = {
                    "status": str(value.get("status", "unknown")),
                    "percent": int(value.get("percent", 0) or 0),
                    "resets_at": value.get("resetsAt") or value.get("resets_at"),
                }
        return ProviderUsageReport(usage=meters, raw=payload if isinstance(payload, dict) else {})

    def test(self, provider_id: str) -> ProviderTestResult:
        provider = self.build_provider(provider_id)
        try:
            try:
                result = provider.test_connection()
            except ProviderError:
                self.repository.set_test_status(provider_id, "FAILED", "connection test failed")
                raise
            self.repository.set_test_status(
                provider_id, "PASS" if result.ok else "FAILED", result.message
            )
            return result
        finally:
            close = getattr(provider, "close", None)
            if callable(close):
                close()


__all__ = ["ProviderService"]
