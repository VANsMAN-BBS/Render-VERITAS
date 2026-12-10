"""Rendered-request token budgeting for audit tasks.

The historical planner estimated only paragraph text.  That under-estimated the
final request by roughly an order of magnitude because it ignored the system
prompt, the JSON output contract, alignment metadata, paragraph cards and
message wrapping.  This module estimates the *rendered request* instead and
exposes an explicit, versioned and conservative budget model.

No tokenizer is bundled for every provider, so the estimate is deliberately
marked as an estimate.  Callers must not present it as exact usage.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

TOKEN_ESTIMATOR_VERSION = "rendered-cjk-char-v2"
TOKEN_ESTIMATE_METHOD = "CJK_AWARE_CHAR_HEURISTIC_X_SAFETY_MULTIPLIER"
DEFAULT_SAFETY_MULTIPLIER = 1.5
DEFAULT_SAFETY_MARGIN_TOKENS = 256
DEFAULT_OUTPUT_SAFETY_MARGIN_TOKENS = 512
MESSAGE_WRAPPER_TOKENS = 8
BUDGET_METADATA_ALLOWANCE_TOKENS = 192

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def estimate_text_tokens(text: str) -> int:
    """Raw character heuristic, identical family to the historical estimator."""

    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    other = max(0, len(text) - cjk)
    return max(1, int(math.ceil(cjk + other / 4.0)))


@dataclass(frozen=True)
class TokenEstimate:
    """Conservative estimate for a rendered request."""

    input_tokens: int
    raw_estimate: int
    method: str = TOKEN_ESTIMATE_METHOD
    version: str = TOKEN_ESTIMATOR_VERSION
    exact: bool = False
    safety_multiplier: float = DEFAULT_SAFETY_MULTIPLIER
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "raw_estimate": self.raw_estimate,
            "method": self.method,
            "version": self.version,
            "exact": self.exact,
            "safety_multiplier": self.safety_multiplier,
            "safety_margin_tokens": self.safety_margin_tokens,
            "uncertainty": "CONSERVATIVE_OVER_ESTIMATE" if self.exact is False else "NONE",
        }


def apply_safety(
    raw_tokens: int,
    *,
    safety_multiplier: float = DEFAULT_SAFETY_MULTIPLIER,
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS,
) -> TokenEstimate:
    multiplier = max(1.0, float(safety_multiplier))
    margin = max(0, int(safety_margin_tokens))
    estimated = int(math.ceil(raw_tokens * multiplier)) + margin
    return TokenEstimate(
        input_tokens=estimated,
        raw_estimate=int(raw_tokens),
        safety_multiplier=multiplier,
        safety_margin_tokens=margin,
    )


def estimate_messages_tokens(
    messages: Iterable[dict[str, Any]],
    *,
    response_format: str | None = None,
    safety_multiplier: float = DEFAULT_SAFETY_MULTIPLIER,
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS,
) -> TokenEstimate:
    """Estimate the token footprint of the exact messages sent to a provider."""

    raw = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            raw += estimate_text_tokens(content)
        elif isinstance(content, list):
            raw += estimate_text_tokens(
                json.dumps(content, ensure_ascii=False, separators=(",", ":"))
            )
        raw += MESSAGE_WRAPPER_TOKENS
    if response_format == "json":
        raw += MESSAGE_WRAPPER_TOKENS
    return apply_safety(
        raw,
        safety_multiplier=safety_multiplier,
        safety_margin_tokens=safety_margin_tokens,
    )


@dataclass(frozen=True)
class RenderedPromptEstimator:
    """Estimate a task by reusing the rendered prompt's constant prefix.

    ``base_system_text`` is the prompt rendered with an empty ``task_json``.
    ``task_json`` is the only variable part that changes when a window grows, so
    the estimate is additive and can be recomputed cheaply for every candidate
    window.  The safety multiplier covers the non-linearity of tokenization.
    """

    base_system_text: str
    user_text: str = "Return the required JSON object now."
    response_format: str = "json"
    safety_multiplier: float = DEFAULT_SAFETY_MULTIPLIER
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS

    def estimate(self, task_json: str) -> TokenEstimate:
        raw = (
            estimate_text_tokens(self.base_system_text)
            + estimate_text_tokens(task_json)
            + estimate_text_tokens(self.user_text)
            + MESSAGE_WRAPPER_TOKENS * 2
            + BUDGET_METADATA_ALLOWANCE_TOKENS
        )
        if self.response_format == "json":
            raw += MESSAGE_WRAPPER_TOKENS
        return apply_safety(
            raw,
            safety_multiplier=self.safety_multiplier,
            safety_margin_tokens=self.safety_margin_tokens,
        )


@dataclass
class TaskBudget:
    """Budget model for one task window.

    ``max_task_tokens`` is the *rendered input* budget (not paragraph text).
    The output budget comes from the provider configuration.  A context window
    is only checked when the provider exposes one; otherwise the result is
    explicitly marked ``UNKNOWN`` rather than guessing a model limit.
    """

    input_budget_tokens: int
    output_budget_tokens: int
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS
    output_safety_margin_tokens: int = DEFAULT_OUTPUT_SAFETY_MARGIN_TOKENS
    context_window_tokens: int | None = None
    estimator_version: str = TOKEN_ESTIMATOR_VERSION
    method: str = TOKEN_ESTIMATE_METHOD
    safety_multiplier: float = DEFAULT_SAFETY_MULTIPLIER

    @property
    def reserved_output_tokens(self) -> int:
        return max(0, self.output_budget_tokens) + max(0, self.output_safety_margin_tokens)

    def evaluate(self, estimate: TokenEstimate) -> dict[str, Any]:
        input_ok = estimate.input_tokens <= max(1, self.input_budget_tokens)
        total = estimate.input_tokens + self.reserved_output_tokens
        if self.context_window_tokens:
            context_ok = total <= int(self.context_window_tokens)
            context_check = "CHECKED"
        else:
            context_ok = None
            context_check = "UNKNOWN"
        budget_ok = bool(input_ok and (context_ok is not False))
        if not input_ok:
            status = "INPUT_BUDGET_EXCEEDED"
        elif context_ok is False:
            status = "CONTEXT_BUDGET_EXCEEDED"
        else:
            status = "OK" if context_check == "CHECKED" else "OK_CONTEXT_UNKNOWN"
        return {
            "estimator_version": self.estimator_version,
            "method": self.method,
            "exact": False,
            "safety_multiplier": self.safety_multiplier,
            "input_budget_tokens": self.input_budget_tokens,
            "output_budget_tokens": self.output_budget_tokens,
            "output_safety_margin_tokens": self.output_safety_margin_tokens,
            "safety_margin_tokens": estimate.safety_margin_tokens,
            "reserved_output_tokens": self.reserved_output_tokens,
            "reasoning_budget": "SHARED_WITH_CONTENT_UNKNOWN",
            "reasoning_budget_note": (
                "The adapter cannot request a reasoning-token split; reasoning "
                "and final JSON share max_output_tokens. finish_reason=length is "
                "treated as OUTPUT_TRUNCATED, never repaired or retried."
            ),
            "context_window_tokens": self.context_window_tokens,
            "context_check": context_check,
            "estimated_input_tokens": estimate.input_tokens,
            "estimated_total_tokens": total,
            "budget_ok": budget_ok,
            "budget_status": status,
        }


def build_task_budget(
    *,
    max_task_tokens: int,
    max_output_tokens: int,
    context_window_tokens: int | None = None,
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS,
    output_safety_margin_tokens: int = DEFAULT_OUTPUT_SAFETY_MARGIN_TOKENS,
) -> TaskBudget:
    return TaskBudget(
        input_budget_tokens=max(1, int(max_task_tokens)),
        output_budget_tokens=max(1, int(max_output_tokens)),
        safety_margin_tokens=max(0, int(safety_margin_tokens)),
        output_safety_margin_tokens=max(0, int(output_safety_margin_tokens)),
        context_window_tokens=(
            int(context_window_tokens) if context_window_tokens else None
        ),
    )


__all__ = [
    "BUDGET_METADATA_ALLOWANCE_TOKENS",
    "DEFAULT_OUTPUT_SAFETY_MARGIN_TOKENS",
    "DEFAULT_SAFETY_MARGIN_TOKENS",
    "DEFAULT_SAFETY_MULTIPLIER",
    "MESSAGE_WRAPPER_TOKENS",
    "RenderedPromptEstimator",
    "TOKEN_ESTIMATE_METHOD",
    "TOKEN_ESTIMATOR_VERSION",
    "TaskBudget",
    "TokenEstimate",
    "apply_safety",
    "build_task_budget",
    "estimate_messages_tokens",
    "estimate_text_tokens",
]
