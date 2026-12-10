"""Stage 11 provider adapter, credential and provider-service tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

from translation_audit.providers.credentials import (
    MemoryCredentialStore,
    WindowsDPAPICredentialStore,
)
from translation_audit.providers.errors import ProviderAuthError
from translation_audit.providers.models import (
    ModelConfig,
    ProviderConfig,
    ProviderCreateConfig,
    ProviderUpdateConfig,
    ProviderUsage,
)
from translation_audit.providers.openai_compatible import OpenAICompatibleProvider
from translation_audit.providers.service import ProviderService
from translation_audit.services.project_service import ProjectService
from translation_audit.services.runtime import RuntimeConfig


def _config() -> ProviderConfig:
    return ProviderConfig(
        provider_id="PRV_TEST",
        name="Test Provider",
        base_url="https://provider.example/v1",
        model="test-model",
        model_config_data=ModelConfig(
            temperature=0.1,
            top_p=0.9,
            max_output_tokens=256,
            timeout_seconds=10,
            input_cost_per_million=1.0,
            output_cost_per_million=2.0,
        ),
    )


def test_openai_adapter_chat_usage_and_request_shape() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer sk-test"
        body = json.loads(request.content)
        assert body["model"] == "test-model"
        assert body["temperature"] == 0.1
        assert body["top_p"] == 0.9
        assert body["max_tokens"] == 256
        assert body["response_format"] == {"type": "json_object"}
        return httpx.Response(
            200,
            json={
                "model": "test-model-2026",
                "choices": [{"message": {"content": '{"issues": []}'}}],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 500,
                    "total_tokens": 1500,
                },
            },
        )

    provider = OpenAICompatibleProvider(
        _config(), "sk-test", transport=httpx.MockTransport(handler)
    )
    try:
        result = provider.chat([{"role": "user", "content": "x"}], response_format="json")
    finally:
        provider.close()
    assert result.content == '{"issues": []}'
    assert result.model == "test-model-2026"
    assert result.usage.input_tokens == 1000
    assert result.usage.output_tokens == 500
    assert result.usage.total_tokens == 1500
    assert result.usage.usage_available is True
    assert result.usage.cost_estimate == pytest.approx(0.002)


def test_openai_adapter_auth_error_does_not_leak_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401, json={"error": {"message": "invalid API key"}}
        )

    provider = OpenAICompatibleProvider(
        _config(), "sk-super-secret", transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(ProviderAuthError) as excinfo:
            provider.chat([{"role": "user", "content": "x"}])
    finally:
        provider.close()
    assert "sk-super-secret" not in str(excinfo.value)


def test_openai_adapter_connection_test_models_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": "test-model"}]})

    provider = OpenAICompatibleProvider(
        _config(), "sk-test", transport=httpx.MockTransport(handler)
    )
    try:
        result = provider.test_connection()
    finally:
        provider.close()
    assert result.ok is True
    assert result.models_available == ["test-model"]


def test_provider_usage_does_not_invent_usage() -> None:
    usage = ProviderUsage.from_openai_usage(None)
    assert usage.usage_available is False
    assert usage.input_tokens == 0
    assert usage.cost_estimate is None


def test_memory_credential_store_roundtrip() -> None:
    store = MemoryCredentialStore()
    store.set_secret("provider:x", "secret")
    assert store.has_secret("provider:x")
    assert store.get_secret("provider:x") == "secret"
    store.delete_secret("provider:x")
    assert not store.has_secret("provider:x")


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI only")
def test_windows_dpapi_credential_store_roundtrip(tmp_path: Path) -> None:
    store = WindowsDPAPICredentialStore(tmp_path)
    store.set_secret("provider:test", "sk-secret-value")
    assert store.get_secret("provider:test") == "sk-secret-value"
    raw = next((tmp_path / "credentials").glob("*.bin")).read_bytes()
    assert b"sk-secret-value" not in raw
    store.delete_secret("provider:test")
    assert not store.has_secret("provider:test")


def test_provider_service_crud_never_returns_or_stores_plaintext_key(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path / "data", api_token="test")
    with ProjectService(config) as projects:
        service = ProviderService(
            projects.app_db,
            config.data_dir,
            credentials=MemoryCredentialStore(),
        )
        created = service.create(
            ProviderCreateConfig(
                name="Provider A",
                base_url="https://provider.example/v1/",
                model="model-a",
                api_key="sk-plaintext-must-not-appear",
                temperature=0.3,
                top_p=0.95,
                max_output_tokens=512,
            )
        )
        provider_id = created["provider_id"]
        assert created["has_api_key"] is True
        assert "sk-plaintext-must-not-appear" not in json.dumps(created)
        assert "api_key" not in created
        listing = service.list()
        assert listing[0]["provider_id"] == provider_id
        assert "sk-plaintext-must-not-appear" not in json.dumps(listing)
        raw_db = config.app_db_path.read_bytes()
        assert b"sk-plaintext-must-not-appear" not in raw_db

        updated = service.update(
            provider_id,
            ProviderUpdateConfig(name="Provider B", temperature=0.7),
        )
        assert updated["name"] == "Provider B"
        assert updated["temperature"] == 0.7
        service.delete(provider_id)
        with pytest.raises(Exception):
            service.get(provider_id)
