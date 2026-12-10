"""AI Provider abstractions and protocol adapters.

Adapters are deliberately narrow but explicit about protocol:
- OPENAI_CHAT: Chat Completions
- OPENAI_RESPONSES: Responses API
- ANTHROPIC_MESSAGES: Anthropic Messages
- GEMINI_GENERATE_CONTENT: Google Gemini generateContent
"""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from typing import Any

import httpx

from .errors import (
    ProviderAuthError,
    ProviderConfigError,
    ProviderConnectionError,
    ProviderEmptyContentError,
    ProviderOutputTruncatedError,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderTimeoutError,
)
from .models import ModelConfig, ProviderConfig, ProviderTestResult, ProviderUsage


class AIProvider(ABC):
    streaming_supported = False

    @abstractmethod
    def chat(self, messages: list[dict[str, str]], *, response_format: str | None = None) -> Any:
        """Return a provider result with content, model, usage and raw response."""

    @abstractmethod
    def test_connection(self) -> ProviderTestResult:
        """Perform a real connection/model check."""

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: str | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> Any:
        """Non-streaming fallback: emit the complete content once."""

        result = self.chat(messages, response_format=response_format)
        if on_delta is not None and isinstance(result.content, str) and result.content:
            on_delta(result.content)
        return result

    def list_models(self) -> list[dict[str, Any]]:
        raise ProviderConfigError("this provider does not expose a model discovery API")

    def get_usage(self) -> dict[str, Any]:
        raise ProviderConfigError("this provider does not expose a usage endpoint")


class ProviderResult:
    def __init__(
        self,
        *,
        content: str,
        model: str | None,
        usage: ProviderUsage,
        raw_response: dict[str, Any],
        latency_ms: float,
        finish_reason: str | None = None,
        reasoning_content: str | None = None,
        http_status: int | None = None,
        raw_id: str | None = None,
        truncated: bool = False,
    ) -> None:
        self.content = content
        self.model = model
        self.usage = usage
        self.raw_response = raw_response
        self.latency_ms = latency_ms
        self.finish_reason = finish_reason
        self.reasoning_content = reasoning_content
        self.http_status = http_status
        self.raw_id = raw_id
        self.truncated = truncated or finish_reason == "length"


def _safe_error_message(response: httpx.Response, api_key: str = "") -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                message = str(error.get("message") or error.get("type") or "provider error")
            elif isinstance(error, str):
                message = error
            else:
                message = f"provider returned HTTP {response.status_code}"
            return message.replace(api_key, "<redacted>")[:500]
    except Exception:
        pass
    return f"provider returned HTTP {response.status_code}"


def _raise_http_error(response: httpx.Response, api_key: str = "") -> None:
    message = _safe_error_message(response, api_key)
    raw_body = response.text[:8000] if response.text else ""
    if api_key:
        raw_body = raw_body.replace(api_key, "<redacted>")
    details = {"http_status": response.status_code, "raw_body": raw_body}
    retry_after = response.headers.get("retry-after")
    if retry_after:
        try:
            details["retry_after_seconds"] = max(0.0, float(retry_after))
        except ValueError:
            details["retry_after"] = retry_after[:120]
    if response.status_code in {401, 403}:
        raise ProviderAuthError(message, details=details)
    if response.status_code == 429:
        raise ProviderRateLimitError(message, details=details)
    if response.status_code >= 500:
        raise ProviderConnectionError(message, details=details)
    raise ProviderResponseError(message, details=details)


def _request_error(exc: httpx.HTTPError, *, timeout_message: str, connection_prefix: str):
    if isinstance(exc, httpx.TimeoutException):
        return ProviderTimeoutError(timeout_message)
    return ProviderConnectionError(f"{connection_prefix}: {type(exc).__name__}")


def _iter_sse_payloads(response: httpx.Response) -> Iterator[dict[str, Any]]:
    """Yield JSON objects from an SSE response, ignoring comments/invalid lines."""

    data_lines: list[str] = []
    saw_valid = False

    def decode() -> Iterator[dict[str, Any]]:
        nonlocal saw_valid
        if not data_lines:
            return
        data = "\n".join(data_lines).strip()
        data_lines.clear()
        if not data or data == "[DONE]":
            return
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            return
        if isinstance(payload, dict):
            saw_valid = True
            yield payload

    for line in response.iter_lines():
        if line == "":
            yield from decode()
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif line.startswith(":"):
            continue
    yield from decode()
    if not saw_valid:
        raise ProviderResponseError("stream contained no valid SSE JSON events")


class OpenAICompatibleProvider(AIProvider):
    """OpenAI-compatible Chat Completions adapter."""

    streaming_supported = True

    def __init__(
        self,
        config: ProviderConfig,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self._api_key = api_key
        self._client = client or httpx.Client(
            timeout=config.model_config_data.timeout_seconds,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    @property
    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        kind = self.config.provider_kind.upper()
        if kind == "OPENCODE_GO":
            headers["User-Agent"] = "translation-audit/0.2"
            headers["x-opencode-session"] = self.config.session_id or "translation-audit-session"
        if kind == "OPENROUTER":
            headers["HTTP-Referer"] = "http://127.0.0.1"
            headers["X-Title"] = "Translation Audit"
        return headers

    def _endpoint(self, suffix: str) -> str:
        base = self.config.base_url.rstrip("/")
        if base.endswith(suffix):
            return base
        return f"{base}{suffix}"

    def _chat_body(self, messages: list[dict[str, str]], response_format: str | None) -> dict[str, Any]:
        model_config = self.config.model_config_data
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": model_config.temperature,
            "max_tokens": model_config.max_output_tokens,
        }
        if model_config.top_p is not None:
            body["top_p"] = model_config.top_p
        if response_format == "json":
            body["response_format"] = {"type": "json_object"}
        return body

    def chat(
        self, messages: list[dict[str, str]], *, response_format: str | None = None
    ) -> ProviderResult:
        body = self._chat_body(messages, response_format)
        started = time.perf_counter()
        try:
            response = self._client.post(
                self._endpoint("/chat/completions"), headers=self._headers, json=body
            )
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="provider request timed out",
                connection_prefix="provider request failed",
            ) from exc
        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code >= 400:
            _raise_http_error(response, self._api_key)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderResponseError("provider response was not JSON") from exc
        if not isinstance(payload, dict):
            raise ProviderResponseError("provider response root was not an object")
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderResponseError(
                "provider response has no choices",
                details={"http_status": response.status_code},
            )
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice, dict) else {}
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(
                str(part.get("text", "")) if isinstance(part, dict) else str(part)
                for part in content
            )
        finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None
        reasoning_content = (
            message.get("reasoning_content") if isinstance(message, dict) else None
        )
        if not isinstance(reasoning_content, str):
            reasoning_content = ""
        if not isinstance(content, str) or not content.strip():
            details = {
                "raw_response": payload,
                "http_status": response.status_code,
                "finish_reason": finish_reason,
                "model": payload.get("model") or self.config.model,
                "usage": payload.get("usage"),
                "raw_usage": payload.get("usage"),
                "content_length": len(content) if isinstance(content, str) else 0,
                "reasoning_length": len(reasoning_content),
                "truncated": finish_reason == "length",
            }
            if finish_reason == "length":
                details["truncation_cause"] = (
                    "REASONING_ONLY_OUTPUT_LIMIT"
                    if reasoning_content
                    else "EMPTY_VISIBLE_OUTPUT_LIMIT"
                )
                raise ProviderOutputTruncatedError(
                    "model output was truncated at the token limit before content was returned",
                    details=details,
                )
            if reasoning_content:
                details["truncation_cause"] = "REASONING_ONLY_OUTPUT_LIMIT"
                raise ProviderEmptyContentError(
                    "model returned reasoning content but no final content",
                    details=details,
                )
            raise ProviderResponseError(
                "provider response has empty message content",
                details=details,
            )
        usage = ProviderUsage.from_openai_usage(payload.get("usage"), self.config.model_config_data)
        return ProviderResult(
            content=content,
            model=payload.get("model") or self.config.model,
            usage=usage,
            raw_response=payload,
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            reasoning_content=reasoning_content,
            http_status=response.status_code,
            raw_id=payload.get("id"),
            truncated=finish_reason == "length",
        )

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: str | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> ProviderResult:
        body = self._chat_body(messages, response_format)
        body["stream"] = True
        body["stream_options"] = {"include_usage": True}
        started = time.perf_counter()
        content_parts: list[str] = []
        reasoning_length = 0
        usage_payload: dict[str, Any] | None = None
        finish_reason: str | None = None
        raw_id: str | None = None
        model: str | None = None
        http_status: int | None = None
        event_count = 0
        try:
            with self._client.stream(
                "POST",
                self._endpoint("/chat/completions"),
                headers={**self._headers, "Accept": "text/event-stream"},
                json=body,
            ) as response:
                http_status = response.status_code
                if response.status_code >= 400:
                    response.read()
                    _raise_http_error(response, self._api_key)
                for payload in _iter_sse_payloads(response):
                    event_count += 1
                    error = payload.get("error")
                    if isinstance(error, dict):
                        raise ProviderResponseError(
                            str(error.get("message") or error.get("type") or "provider stream error")
                        )
                    if payload.get("id"):
                        raw_id = str(payload["id"])
                    if payload.get("model"):
                        model = str(payload["model"])
                    if isinstance(payload.get("usage"), dict):
                        usage_payload = payload["usage"]
                    choices = payload.get("choices")
                    if not isinstance(choices, list):
                        continue
                    for choice in choices:
                        if not isinstance(choice, dict):
                            continue
                        delta = choice.get("delta") or choice.get("message") or {}
                        if not isinstance(delta, dict):
                            continue
                        text = delta.get("content")
                        if isinstance(text, list):
                            text = "".join(
                                str(part.get("text", "")) if isinstance(part, dict) else str(part)
                                for part in text
                            )
                        if isinstance(text, str) and text:
                            content_parts.append(text)
                            if on_delta is not None:
                                on_delta(text)
                        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                        if isinstance(reasoning, str):
                            reasoning_length += len(reasoning)
                        if choice.get("finish_reason"):
                            finish_reason = str(choice["finish_reason"])
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="provider stream request timed out",
                connection_prefix="provider stream request failed",
            ) from exc
        latency_ms = (time.perf_counter() - started) * 1000
        content = "".join(content_parts)
        usage = ProviderUsage.from_openai_usage(
            usage_payload, self.config.model_config_data
        )
        if not content.strip():
            details = {
                "http_status": http_status,
                "finish_reason": finish_reason,
                "model": model or self.config.model,
                "usage": usage_payload,
                "raw_usage": usage_payload,
                "normalized_usage": usage.model_dump(),
                "content_length": 0,
                "reasoning_length": reasoning_length,
                "truncated": finish_reason == "length"
                or bool(
                    usage.reasoning_usage_available
                    and (usage.reasoning_tokens or 0)
                    >= self.config.model_config_data.max_output_tokens
                ),
                "stream_event_count": event_count,
            }
            if details["truncated"]:
                reasoning_tokens = usage.reasoning_tokens or 0
                if reasoning_length or reasoning_tokens:
                    details["truncation_cause"] = "REASONING_ONLY_OUTPUT_LIMIT"
                else:
                    details["truncation_cause"] = "EMPTY_VISIBLE_OUTPUT_LIMIT"
                if finish_reason is None:
                    details["finish_reason"] = "length"
                raise ProviderOutputTruncatedError(
                    "model output was truncated at the token limit before content was returned"
                    f" ({details['truncation_cause']})",
                    details=details,
                )
            if reasoning_length:
                raise ProviderEmptyContentError(
                    "model returned reasoning content but no final content",
                    details=details,
                )
            raise ProviderResponseError("provider stream returned empty message content", details=details)
        usage = ProviderUsage.from_openai_usage(
            usage_payload, self.config.model_config_data
        )
        normalized_raw = {
            "id": raw_id,
            "object": "chat.completion.stream",
            "model": model or self.config.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": finish_reason,
                }
            ],
            "usage": usage_payload,
            "stream": {
                "event_count": event_count,
                "reasoning_length": reasoning_length,
            },
        }
        return ProviderResult(
            content=content,
            model=model or self.config.model,
            usage=usage,
            raw_response=normalized_raw,
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            reasoning_content=None,
            http_status=http_status,
            raw_id=raw_id,
            truncated=finish_reason == "length",
        )

    def list_models(self) -> list[dict[str, Any]]:
        try:
            response = self._client.get(self._endpoint("/models"), headers=self._headers)
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="model discovery timed out",
                connection_prefix="model discovery failed",
            ) from exc
        if response.status_code >= 400:
            _raise_http_error(response, self._api_key)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderResponseError("model list was not JSON") from exc
        items = payload.get("data", payload if isinstance(payload, list) else []) if isinstance(payload, dict) else payload
        result: list[dict[str, Any]] = []
        for item in items or []:
            if isinstance(item, str):
                result.append({"model_id": item, "source": "DISCOVERY"})
            elif isinstance(item, dict):
                model_id = item.get("id") or item.get("name")
                if model_id:
                    result.append(
                        {
                            "model_id": str(model_id),
                            "display_name": item.get("display_name") or item.get("name"),
                            "context_window": item.get("context_length") or item.get("context_window"),
                            "max_output_tokens": item.get("max_output_tokens"),
                            "capabilities": {"structured_json": "UNKNOWN", "tool_calls": "UNKNOWN"},
                            "source": "DISCOVERY",
                        }
                    )
        return result

    def test_connection(self) -> ProviderTestResult:
        started = time.perf_counter()
        try:
            response = self._client.get(self._endpoint("/models"), headers=self._headers)
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="provider connection test timed out",
                connection_prefix="provider connection test failed",
            ) from exc
        if response.status_code == 200:
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            models = []
            if isinstance(payload, dict):
                for item in payload.get("data", []) or []:
                    if isinstance(item, dict) and item.get("id"):
                        models.append(str(item["id"]))
            return ProviderTestResult(
                ok=True,
                message="models endpoint reachable",
                model=self.config.model,
                latency_ms=(time.perf_counter() - started) * 1000,
                models_available=models[:200],
            )
        if response.status_code not in {404, 405}:
            _raise_http_error(response, self._api_key)
        result = self.chat(
            [{"role": "user", "content": "Reply with OK only."}],
            response_format=None,
        )
        return ProviderTestResult(
            ok=True,
            message="chat completion endpoint reachable",
            model=result.model,
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    def get_usage(self) -> dict[str, Any]:
        if self.config.provider_kind.upper() != "OPENCODE_GO":
            raise ProviderConfigError("usage endpoint is only declared for OpenCode Go")
        try:
            response = self._client.get(self._endpoint("/usage"), headers=self._headers)
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="usage request timed out",
                connection_prefix="usage request failed",
            ) from exc
        if response.status_code >= 400:
            _raise_http_error(response, self._api_key)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderResponseError("usage response was not JSON") from exc
        return payload if isinstance(payload, dict) else {"usage": payload}


class OpenAIResponsesProvider(OpenAICompatibleProvider):
    """OpenAI Responses API adapter."""

    streaming_supported = True

    def chat(
        self, messages: list[dict[str, str]], *, response_format: str | None = None
    ) -> ProviderResult:
        model_config = self.config.model_config_data
        system = [item["content"] for item in messages if item.get("role") == "system"]
        body: dict[str, Any] = {
            "model": self.config.model,
            "input": "\n\n".join(
                item["content"] for item in messages if item.get("role") != "system"
            ),
            "temperature": model_config.temperature,
            "max_output_tokens": model_config.max_output_tokens,
        }
        if system:
            body["instructions"] = "\n\n".join(system)
        if model_config.top_p is not None:
            body["top_p"] = model_config.top_p
        started = time.perf_counter()
        try:
            response = self._client.post(
                self._endpoint("/responses"), headers=self._headers, json=body
            )
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="provider request timed out",
                connection_prefix="provider request failed",
            ) from exc
        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code >= 400:
            _raise_http_error(response, self._api_key)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderResponseError("provider response was not JSON") from exc
        if not isinstance(payload, dict):
            raise ProviderResponseError("provider response root was not an object")
        content = payload.get("output_text")
        if not isinstance(content, str):
            parts: list[str] = []
            for item in payload.get("output", []) or []:
                if not isinstance(item, dict):
                    continue
                for part in item.get("content", []) or []:
                    if isinstance(part, dict):
                        text = part.get("text") or part.get("output_text")
                        if isinstance(text, str):
                            parts.append(text)
            content = "".join(parts)
        if not content.strip():
            raise ProviderResponseError("provider response has empty output text")
        raw_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else None
        if raw_usage and "input_tokens" not in raw_usage and "prompt_tokens" in raw_usage:
            raw_usage = dict(raw_usage)
        usage = ProviderUsage.from_openai_usage(raw_usage, model_config)
        return ProviderResult(
            content=content,
            model=payload.get("model") or self.config.model,
            usage=usage,
            raw_response=payload,
            latency_ms=latency_ms,
        )

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: str | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> ProviderResult:
        model_config = self.config.model_config_data
        system = [item["content"] for item in messages if item.get("role") == "system"]
        body: dict[str, Any] = {
            "model": self.config.model,
            "input": "\n\n".join(
                item["content"] for item in messages if item.get("role") != "system"
            ),
            "temperature": model_config.temperature,
            "max_output_tokens": model_config.max_output_tokens,
            "stream": True,
        }
        if system:
            body["instructions"] = "\n\n".join(system)
        if model_config.top_p is not None:
            body["top_p"] = model_config.top_p
        started = time.perf_counter()
        content_parts: list[str] = []
        usage_payload: dict[str, Any] | None = None
        response_payload: dict[str, Any] | None = None
        reasoning_length = 0
        http_status: int | None = None
        event_count = 0
        try:
            with self._client.stream(
                "POST",
                self._endpoint("/responses"),
                headers={**self._headers, "Accept": "text/event-stream"},
                json=body,
            ) as response:
                http_status = response.status_code
                if response.status_code >= 400:
                    response.read()
                    _raise_http_error(response, self._api_key)
                for payload in _iter_sse_payloads(response):
                    event_count += 1
                    event_type = str(payload.get("type") or "")
                    if event_type in {"error", "response.failed"}:
                        error = payload.get("error") or payload.get("response") or payload
                        if isinstance(error, dict):
                            message = error.get("message") or error.get("code") or "provider stream error"
                        else:
                            message = str(error)
                        raise ProviderResponseError(str(message))
                    delta = payload.get("delta")
                    if event_type == "response.output_text.delta" and isinstance(delta, str) and delta:
                        content_parts.append(delta)
                        if on_delta is not None:
                            on_delta(delta)
                    elif event_type == "response.output_text.done":
                        text = payload.get("text")
                        if isinstance(text, str) and not content_parts and text:
                            content_parts.append(text)
                            if on_delta is not None:
                                on_delta(text)
                    reasoning = payload.get("reasoning") or payload.get("reasoning_content")
                    if isinstance(reasoning, str):
                        reasoning_length += len(reasoning)
                    response_value = payload.get("response")
                    if isinstance(response_value, dict):
                        response_payload = response_value
                        if isinstance(response_value.get("usage"), dict):
                            usage_payload = response_value["usage"]
                    elif isinstance(payload.get("usage"), dict):
                        usage_payload = payload["usage"]
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="provider stream request timed out",
                connection_prefix="provider stream request failed",
            ) from exc
        latency_ms = (time.perf_counter() - started) * 1000
        content = "".join(content_parts)
        if not content.strip():
            details = {
                "http_status": http_status,
                "usage": usage_payload,
                "content_length": 0,
                "reasoning_length": reasoning_length,
                "stream_event_count": event_count,
            }
            if reasoning_length:
                raise ProviderEmptyContentError(
                    "model returned reasoning content but no final content",
                    details=details,
                )
            raise ProviderResponseError("provider stream returned empty output text", details=details)
        usage = ProviderUsage.from_openai_usage(usage_payload, model_config)
        normalized_raw = {
            "id": (response_payload or {}).get("id"),
            "object": "response.stream",
            "model": (response_payload or {}).get("model") or self.config.model,
            "output_text": content,
            "usage": usage_payload,
            "stream": {
                "event_count": event_count,
                "reasoning_length": reasoning_length,
            },
        }
        return ProviderResult(
            content=content,
            model=normalized_raw["model"],
            usage=usage,
            raw_response=normalized_raw,
            latency_ms=latency_ms,
            http_status=http_status,
            raw_id=normalized_raw["id"],
        )


class AnthropicMessagesProvider(AIProvider):
    def __init__(self, config: ProviderConfig, api_key: str, *, transport=None, client=None):
        self.config = config
        self._api_key = api_key
        self._client = client or httpx.Client(
            timeout=config.model_config_data.timeout_seconds, transport=transport
        )

    def close(self) -> None:
        self._client.close()

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _endpoint(self, suffix: str) -> str:
        return f"{self.config.base_url.rstrip('/')}{suffix}"

    def chat(self, messages: list[dict[str, str]], *, response_format: str | None = None):
        system = [item["content"] for item in messages if item.get("role") == "system"]
        converted = [
            {"role": item.get("role", "user"), "content": item.get("content", "")}
            for item in messages
            if item.get("role") != "system"
        ]
        body = {
            "model": self.config.model,
            "max_tokens": self.config.model_config_data.max_output_tokens,
            "temperature": self.config.model_config_data.temperature,
            "messages": converted,
        }
        if system:
            body["system"] = "\n\n".join(system)
        if self.config.model_config_data.top_p is not None:
            body["top_p"] = self.config.model_config_data.top_p
        started = time.perf_counter()
        try:
            response = self._client.post(
                self._endpoint("/messages"), headers=self._headers, json=body
            )
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="provider request timed out",
                connection_prefix="provider request failed",
            ) from exc
        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code >= 400:
            _raise_http_error(response, self._api_key)
        payload = response.json()
        content = "".join(
            str(part.get("text", ""))
            for part in payload.get("content", []) or []
            if isinstance(part, dict)
        )
        if not content.strip():
            raise ProviderResponseError("provider response has empty content")
        usage = ProviderUsage.from_openai_usage(payload.get("usage"), self.config.model_config_data)
        return ProviderResult(
            content=content,
            model=payload.get("model") or self.config.model,
            usage=usage,
            raw_response=payload,
            latency_ms=latency_ms,
        )

    def list_models(self) -> list[dict[str, Any]]:
        response = self._client.get(self._endpoint("/models"), headers=self._headers)
        if response.status_code >= 400:
            _raise_http_error(response, self._api_key)
        payload = response.json()
        return [
            {
                "model_id": str(item["id"]),
                "display_name": item.get("display_name"),
                "source": "DISCOVERY",
                "capabilities": {"structured_json": "UNKNOWN", "tool_calls": "UNKNOWN"},
            }
            for item in payload.get("data", []) or []
            if isinstance(item, dict) and item.get("id")
        ]

    def test_connection(self) -> ProviderTestResult:
        started = time.perf_counter()
        try:
            models = self.list_models()
            return ProviderTestResult(
                ok=True,
                message="models endpoint reachable",
                model=self.config.model,
                latency_ms=(time.perf_counter() - started) * 1000,
                models_available=[item["model_id"] for item in models[:200]],
            )
        except ProviderResponseError:
            result = self.chat([{"role": "user", "content": "Reply OK."}])
            return ProviderTestResult(
                ok=True,
                message="messages endpoint reachable",
                model=result.model,
                latency_ms=(time.perf_counter() - started) * 1000,
            )


class GeminiGenerateContentProvider(AIProvider):
    def __init__(self, config: ProviderConfig, api_key: str, *, transport=None, client=None):
        self.config = config
        self._api_key = api_key
        self._client = client or httpx.Client(
            timeout=config.model_config_data.timeout_seconds, transport=transport
        )

    def close(self) -> None:
        self._client.close()

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _endpoint(self, suffix: str) -> str:
        return f"{self.config.base_url.rstrip('/')}{suffix}"

    def chat(self, messages: list[dict[str, str]], *, response_format: str | None = None):
        system = [item["content"] for item in messages if item.get("role") == "system"]
        contents = [
            {
                "role": "model" if item.get("role") == "assistant" else "user",
                "parts": [{"text": item.get("content", "")}],
            }
            for item in messages
            if item.get("role") != "system"
        ]
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": self.config.model_config_data.temperature,
                "maxOutputTokens": self.config.model_config_data.max_output_tokens,
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system)}]}
        if self.config.model_config_data.top_p is not None:
            body["generationConfig"]["topP"] = self.config.model_config_data.top_p
        if response_format == "json":
            body["generationConfig"]["responseMimeType"] = "application/json"
        started = time.perf_counter()
        try:
            response = self._client.post(
                self._endpoint(f"/models/{self.config.model}:generateContent"),
                headers=self._headers,
                json=body,
            )
        except httpx.HTTPError as exc:
            raise _request_error(
                exc,
                timeout_message="provider request timed out",
                connection_prefix="provider request failed",
            ) from exc
        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code >= 400:
            _raise_http_error(response, self._api_key)
        payload = response.json()
        candidates = payload.get("candidates", []) if isinstance(payload, dict) else []
        content = ""
        if candidates and isinstance(candidates[0], dict):
            content = "".join(
                str(part.get("text", ""))
                for part in (candidates[0].get("content", {}) or {}).get("parts", [])
                if isinstance(part, dict)
            )
        if not content.strip():
            raise ProviderResponseError("provider response has empty content")
        metadata = payload.get("usageMetadata", {}) if isinstance(payload, dict) else {}
        usage = ProviderUsage(
            input_tokens=int(metadata.get("promptTokenCount", 0) or 0),
            output_tokens=int(metadata.get("candidatesTokenCount", 0) or 0),
            total_tokens=int(metadata.get("totalTokenCount", 0) or 0),
            usage_available=bool(metadata),
            cost_basis="UNKNOWN",
        )
        return ProviderResult(
            content=content,
            model=self.config.model,
            usage=usage,
            raw_response=payload,
            latency_ms=latency_ms,
        )

    def list_models(self) -> list[dict[str, Any]]:
        response = self._client.get(self._endpoint("/models"), headers=self._headers)
        if response.status_code >= 400:
            _raise_http_error(response, self._api_key)
        payload = response.json()
        result = []
        for item in payload.get("models", []) or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", ""))
            model_id = name.split("/")[-1] if name else ""
            if model_id:
                result.append(
                    {
                        "model_id": model_id,
                        "display_name": item.get("displayName"),
                        "context_window": item.get("inputTokenLimit"),
                        "max_output_tokens": item.get("outputTokenLimit"),
                        "capabilities": {"structured_json": "UNKNOWN", "tool_calls": "UNKNOWN"},
                        "source": "DISCOVERY",
                    }
                )
        return result

    def test_connection(self) -> ProviderTestResult:
        started = time.perf_counter()
        try:
            models = self.list_models()
            return ProviderTestResult(
                ok=True,
                message="models endpoint reachable",
                model=self.config.model,
                latency_ms=(time.perf_counter() - started) * 1000,
                models_available=[item["model_id"] for item in models[:200]],
            )
        except ProviderResponseError:
            result = self.chat([{"role": "user", "content": "Reply OK."}])
            return ProviderTestResult(
                ok=True,
                message="generateContent endpoint reachable",
                model=result.model,
                latency_ms=(time.perf_counter() - started) * 1000,
            )


__all__ = [
    "AIProvider",
    "AnthropicMessagesProvider",
    "GeminiGenerateContentProvider",
    "OpenAICompatibleProvider",
    "OpenAIResponsesProvider",
    "ProviderResult",
]
