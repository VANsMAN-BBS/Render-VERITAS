"""Visible-output risk estimation and structural window planning.

The provider completion budget is shared by reasoning and the final JSON.  A
window that looks fine by input tokens can still be truncated because the model
spends most of ``max_output_tokens`` on reasoning.  This module estimates the
visible JSON demand and reserves reasoning headroom before a request is sent.

All values are conservative estimates, never provider-measured probabilities.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

OUTPUT_RISK_VERSION = "VISIBLE_OUTPUT_RISK_V1"

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "max_visible_output_tokens": 5200,
    "reasoning_base_tokens": 2500,
    "reasoning_tokens_per_group": 1400,
    "reasoning_max_tokens": 14500,
    "schema_overhead_tokens": 900,
    "tokens_per_issue": 420,
    "issue_density_per_group": 1.0,
    "issue_density_per_1000_source_chars": 1.2,
    "max_issue_estimate": 40,
    "safety_multiplier": 1.25,
    "output_safety_margin_tokens": 512,
    "max_output_utilization": 0.85,
    "min_groups_per_window": 1,
    "max_groups_per_window": 8,
}


def load_output_risk_settings(app_config: Any | None) -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    if app_config is not None and hasattr(app_config, "get"):
        configured = app_config.get("audit.output_risk", {}) or {}
        if isinstance(configured, Mapping):
            settings.update({str(key): value for key, value in configured.items()})
    return settings


def load_recovery_settings(app_config: Any | None) -> dict[str, Any]:
    settings: dict[str, Any] = {
        "enabled": True,
        "max_depth": 1,
        "max_subtasks_per_task": 2,
        "max_subtasks_per_run": 12,
    }
    if app_config is not None and hasattr(app_config, "get"):
        configured = app_config.get("audit.recovery", {}) or {}
        if isinstance(configured, Mapping):
            settings.update({str(key): value for key, value in configured.items()})
    return settings


def _as_int(settings: Mapping[str, Any], key: str, default: int) -> int:
    try:
        return int(settings.get(key, default))
    except (TypeError, ValueError):
        return default


def _as_float(settings: Mapping[str, Any], key: str, default: float) -> float:
    try:
        return float(settings.get(key, default))
    except (TypeError, ValueError):
        return default


def _card_text(card: Mapping[str, Any] | None) -> str:
    if not isinstance(card, Mapping):
        return ""
    value = card.get("text")
    if not isinstance(value, str) or not value:
        value = card.get("raw_text") or ""
    return value if isinstance(value, str) else ""


def estimate_output_risk(
    groups: Sequence[Mapping[str, Any]],
    source_paragraphs: Mapping[str, Mapping[str, Any]],
    target_paragraphs: Mapping[str, Mapping[str, Any]],
    *,
    max_output_tokens: int,
    settings: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    settings = settings or DEFAULT_SETTINGS
    group_count = len(groups)
    source_chars = 0
    target_chars = 0
    for group in groups:
        for pid in group.get("source_paragraph_ids") or []:
            source_chars += len(_card_text(source_paragraphs.get(pid)))
        for pid in group.get("target_paragraph_ids") or []:
            target_chars += len(_card_text(target_paragraphs.get(pid)))

    density_groups = _as_float(settings, "issue_density_per_group", 1.0)
    density_chars = _as_float(settings, "issue_density_per_1000_source_chars", 1.2)
    max_issues = _as_int(settings, "max_issue_estimate", 40)
    expected_issues = int(
        round(max(0.0, group_count * density_groups + source_chars / 1000.0 * density_chars))
    )
    expected_issues = max(0, min(max_issues, expected_issues))

    schema_overhead = _as_int(settings, "schema_overhead_tokens", 900)
    tokens_per_issue = _as_int(settings, "tokens_per_issue", 420)
    multiplier = max(1.0, _as_float(settings, "safety_multiplier", 1.25))
    visible_tokens = int(
        round((schema_overhead + expected_issues * tokens_per_issue) * multiplier)
    )

    reasoning_base = _as_int(settings, "reasoning_base_tokens", 2500)
    reasoning_per_group = _as_int(settings, "reasoning_tokens_per_group", 1400)
    reasoning_max = _as_int(settings, "reasoning_max_tokens", 14500)
    reasoning_tokens = min(
        reasoning_max, reasoning_base + group_count * reasoning_per_group
    )

    safety_margin = _as_int(settings, "output_safety_margin_tokens", 512)
    required = visible_tokens + reasoning_tokens + safety_margin
    max_output = max(1, int(max_output_tokens))
    utilization = required / max_output
    max_visible = _as_int(settings, "max_visible_output_tokens", 5200)
    threshold = _as_float(settings, "max_output_utilization", 0.85)

    reasons: list[str] = []
    if visible_tokens > max_visible:
        reasons.append(f"visible_tokens={visible_tokens} > max_visible={max_visible}")
    if utilization > 1.0:
        reasons.append(f"estimated_total={required} exceeds max_output={max_output}")
    if utilization > threshold:
        reasons.append(
            f"estimated_utilization={utilization:.3f} > threshold={threshold:.3f}"
        )
    if utilization > 1.0:
        risk_level = "EXCEEDS"
    elif utilization > 0.92 or visible_tokens > max_visible:
        risk_level = "HIGH"
    elif utilization > threshold:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    return {
        "version": OUTPUT_RISK_VERSION,
        "group_count": group_count,
        "source_characters": source_chars,
        "target_characters": target_chars,
        "expected_issue_count": expected_issues,
        "visible_output_tokens_estimate": visible_tokens,
        "reasoning_tokens_reserve": reasoning_tokens,
        "output_safety_margin_tokens": safety_margin,
        "estimated_total_completion_tokens": required,
        "max_output_tokens": max_output,
        "estimated_utilization": round(utilization, 6),
        "risk_level": risk_level,
        "reasons": reasons,
        "estimate_exact": False,
    }


def plan_group_windows(
    groups: Sequence[Mapping[str, Any]],
    source_paragraphs: Mapping[str, Mapping[str, Any]],
    target_paragraphs: Mapping[str, Mapping[str, Any]],
    *,
    max_output_tokens: int,
    groups_per_window: int,
    settings: Mapping[str, Any] | None = None,
) -> tuple[list[list[dict[str, Any]]], list[dict[str, Any]]]:
    """Split complete alignment groups using input and output risk.

    Boundaries always fall between alignment groups.  A single group that is
    itself over the risk budget is kept intact and marked ``OVERSIZE_GROUP``;
    it is never split at a paragraph boundary here.
    """

    settings = settings or DEFAULT_SETTINGS
    values = [dict(item) for item in groups]
    if not values:
        return [], []
    enabled = bool(settings.get("enabled", True))
    # A completion cap below this threshold cannot carry the audit JSON plus a
    # meaningful reasoning reserve; keep the legacy fixed window and mark the
    # risk instead of over-splitting into unusable single-group requests.
    if max_output_tokens < 8192:
        enabled = False
    min_groups = max(1, _as_int(settings, "min_groups_per_window", 1))
    max_groups = max(
        min_groups,
        min(int(groups_per_window), _as_int(settings, "max_groups_per_window", 8)),
    )
    threshold = _as_float(settings, "max_output_utilization", 0.85)

    windows: list[list[dict[str, Any]]] = []
    plans: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    current_risk: dict[str, Any] | None = None

    def flush(reason: str) -> None:
        nonlocal current, current_risk
        if not current:
            return
        risk = current_risk or estimate_output_risk(
            current,
            source_paragraphs,
            target_paragraphs,
            max_output_tokens=max_output_tokens,
            settings=settings,
        )
        risk = dict(risk)
        risk["split_reason_detail"] = reason
        risk["split_reason"] = (
            "SINGLE_WINDOW" if reason == "SINGLE_WINDOW" else "STRUCTURAL_GROUP_WINDOW"
        )
        windows.append(current)
        plans.append(risk)
        current = []
        current_risk = None

    for group in values:
        if len(current) >= max_groups:
            flush("GROUP_LIMIT")
        candidate = current + [group]
        risk = estimate_output_risk(
            candidate,
            source_paragraphs,
            target_paragraphs,
            max_output_tokens=max_output_tokens,
            settings=settings,
        )
        if enabled and current and risk["estimated_utilization"] > threshold:
            flush("OUTPUT_RISK_BOUNDARY")
            candidate = [group]
            risk = estimate_output_risk(
                candidate,
                source_paragraphs,
                target_paragraphs,
                max_output_tokens=max_output_tokens,
                settings=settings,
            )
        if enabled and not current and risk["estimated_utilization"] > 1.0:
            risk = dict(risk)
            risk["risk_level"] = "EXCEEDS"
            risk["oversize_group"] = True
        current = candidate
        current_risk = risk
    flush("END_OF_GROUPS" if len(windows) else "SINGLE_WINDOW")
    if len(windows) == 1:
        plans[0]["split_reason"] = "SINGLE_WINDOW"
        plans[0]["split_reason_detail"] = "SINGLE_WINDOW"
    return windows, plans


__all__ = [
    "DEFAULT_SETTINGS",
    "OUTPUT_RISK_VERSION",
    "estimate_output_risk",
    "load_output_risk_settings",
    "load_recovery_settings",
    "plan_group_windows",
]
