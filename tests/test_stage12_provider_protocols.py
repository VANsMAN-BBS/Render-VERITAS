"""Stage 12 protocol, preset and OpenCode Go adapter tests."""

from __future__ import annotations

import json

import httpx

from translation_audit.providers.catalog import ProviderCatalog
from translation_audit.providers.models import ModelConfig, ProviderConfig
from translation_audit.providers.openai_compatible import (
    AnthropicMessagesProvider,
    GeminiGenerateContentProvider,
    OpenAICompatibleProvider,
    OpenAIResponsesProvider,
)


def _config(
    *,
    protocol: str,
    kind: str = "CUSTOM_OPENAI",
    base_url: str = "https://provider.example/v1",
    model: str = "test-model",
    session_id: str | None = None,
) -> ProviderConfig:
    return ProviderConfig(
        provider_id="PRV_TEST",
        name="Test",
        provider_type="OPENAI_COMPATIBLE",
        provider_kind=kind,
        protocol=protocol,
        base_url=base_url,
        model=model,
        model_config_data=ModelConfig(max_output_tokens=128, timeout_seconds=10),
        session_id=session_id,
    )


def test_catalog_has_opencode_go_and_protocol_capabilities() -> None:
    catalog = ProviderCatalog()
    preset = catalog.get("OPENCODE_GO")
    assert catalog.presets[0].preset_id == "OPENCODE_GO"
    assert preset.base_url == "https://opencode.ai/inference/go/v1"
    assert "OPENAI_CHAT" in preset.protocols
    assert "OPENAI_RESPONSES" in preset.protocols
    assert preset.models
    assert catalog.catalog_version


def test_opencode_go_chat_headers_and_session() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/inference/go/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer go-key"
        assert request.headers["x-opencode-session"] == "stable-session"
        assert request.headers["user-agent"] == "translation-audit/0.2"
        return httpx.Response(200, json={"model": "go-model", "choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}})

    provider = OpenAICompatibleProvider(
        _config(protocol="OPENAI_CHAT", kind="OPENCODE_GO", base_url="https://opencode.ai/inference/go/v1", session_id="stable-session"),
        "go-key",
        transport=httpx.MockTransport(handler),
    )
    result = provider.chat([{"role": "user", "content": "x"}])
    provider.close()
    assert result.content == "OK"
    assert result.usage.input_tokens == 2


def test_responses_api_adapter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/responses"
        body = json.loads(request.content)
        assert body["input"] == "hello"
        assert body["instructions"] == "system"
        return httpx.Response(200, json={"model": "resp-model", "output_text": "OK", "usage": {"input_tokens": 4, "output_tokens": 2, "total_tokens": 6}})

    provider = OpenAIResponsesProvider(
        _config(protocol="OPENAI_RESPONSES"),
        "sk-test",
        transport=httpx.MockTransport(handler),
    )
    result = provider.chat([{"role": "system", "content": "system"}, {"role": "user", "content": "hello"}])
    provider.close()
    assert result.content == "OK"
    assert result.usage.input_tokens == 4


def test_anthropic_messages_adapter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "anthropic-key"
        assert request.headers["anthropic-version"] == "2023-06-01"
        return httpx.Response(200, json={"model": "claude-test", "content": [{"type": "text", "text": "OK"}], "usage": {"input_tokens": 3, "output_tokens": 1}})

    provider = AnthropicMessagesProvider(
        _config(protocol="ANTHROPIC_MESSAGES", kind="ANTHROPIC", base_url="https://api.anthropic.com/v1", model="claude-test"),
        "anthropic-key",
        transport=httpx.MockTransport(handler),
    )
    result = provider.chat([{"role": "user", "content": "hello"}])
    provider.close()
    assert result.content == "OK"
    assert result.usage.input_tokens == 3


def test_gemini_adapter_uses_header_not_query_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1beta/models/gemini-test:generateContent"
        assert "key=" not in str(request.url)
        assert request.headers["x-goog-api-key"] == "gemini-key"
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "OK"}]}}],
                "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2, "totalTokenCount": 5},
            },
        )

    provider = GeminiGenerateContentProvider(
        _config(protocol="GEMINI_GENERATE_CONTENT", kind="GEMINI", base_url="https://generativelanguage.googleapis.com/v1beta", model="gemini-test"),
        "gemini-key",
        transport=httpx.MockTransport(handler),
    )
    result = provider.chat([{"role": "user", "content": "hello"}], response_format="json")
    provider.close()
    assert result.content == "OK"
    assert result.usage.total_tokens == 5
