"""Deterministic impact dimensions and severity calibration for audit issues.

The model proposes a severity; this module checks the evidence for specific,
high-impact losses that the prompt's coarse 1-5 rubric tends to under-rate:
an explicit actor or national representative disappears, an action subject is
replaced, responsibility is hidden, a stance is reversed, or a historical fact
is removed.

Rules are deliberately conservative:

* political vocabulary alone never raises severity;
* the flag ``POLITICALLY_SALIENT_CONTENT_LOSS`` requires an omitted political
  actor/entity supported by the evidence;
* automatic calibration never assigns severity 5;
* model confidence is not used as severity;
* no translator motive is inferred.

Every new field is additive and carries a calibration version.  Historical
issues are never rewritten.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .political_semantics import assess_political_integrity

CALIBRATION_VERSION = "IMPACT_CALIBRATION_V1"

OMISSION_SUBTYPES = {
    "MISSED_TRANSLATION",
    "PARTIAL_OMISSION",
    "POLITICAL_OMISSION",
}
REVERSAL_SUBTYPES = {
    "NEGATION_REVERSAL",
    "STANCE_REVERSAL",
    "RESPONSIBILITY_REMOVAL",
    "SUBJECT_REPLACEMENT",
    "AGENCY_REMOVAL",
    "HISTORICAL_REFRAMING",
    "IDEOLOGICAL_SHIFT",
}
POLITICAL_SUBTYPES = {
    "POLITICAL_OMISSION",
    "IDEOLOGICAL_SHIFT",
    "HISTORICAL_REFRAMING",
    "STANCE_SOFTENING",
    "STANCE_REVERSAL",
    "RESPONSIBILITY_REMOVAL",
}

ACTOR_ALIASES: dict[str, tuple[str, ...]] = {
    "chinee": ("chinee", "chinese", "中国", "中方", "中国人", "中国代表", "中国委员"),
    "indian": ("indian", "印度", "印度人", "印度代表", "印度委员"),
    "american": ("american", "美国", "美方", "美国人"),
    "russian": ("russian", "俄国", "俄罗斯", "俄方"),
    "european": ("european", "欧洲", "欧洲人"),
    "asian": ("asian", "亚洲", "亚洲人"),
    "african": ("african", "非洲", "非洲人"),
    "lunar": ("lunar", "月球", "月球人"),
    "earthside": ("earthside", "地球", "地球人"),
    "authority": ("authority", "当局", "政府", "管理局"),
    "government": ("government", "政府", "官方"),
    "chairman": ("chairman", "chair", "主席"),
    "commissioner": ("commissioner", "委员", "专员"),
    "delegate": ("delegate", "代表"),
    "senator": ("senator", "参议员"),
    "president": ("president", "总统", "主席"),
    "minister": ("minister", "部长", "大臣"),
    "professor": ("professor", "prof", "教授"),
    "doctor": ("doctor", "dr.", "医生", "博士"),
    "nurse": ("nurse", "护士"),
    "guard": ("guard", "警卫", "卫兵"),
    "soldier": ("soldier", "士兵", "军人"),
    "engineer": ("engineer", "工程师"),
    "journalist": ("journalist", "reporter", "记者"),
    "witness": ("witness", "证人"),
    "party": ("party", "政党", "党"),
    "committee": ("committee", "委员会"),
    "council": ("council", "理事会", "议会"),
    "federation": ("federation", "联邦"),
}

POLITICAL_ACTORS = {
    "chinee",
    "indian",
    "american",
    "russian",
    "european",
    "asian",
    "african",
    "lunar",
    "earthside",
    "authority",
    "government",
    "chairman",
    "commissioner",
    "delegate",
    "senator",
    "president",
    "minister",
    "party",
    "committee",
    "council",
    "federation",
}

HISTORICAL_TERMS = (
    "history",
    "historical",
    "century",
    "war",
    "treaty",
    "revolution",
    "founding",
    "independence",
    "colony",
    "dynasty",
    "历史",
    "战争",
    "条约",
    "革命",
    "殖民",
    "朝代",
)
IDEOLOGICAL_TERMS = (
    "freedom",
    "democracy",
    "communism",
    "capitalism",
    "ideology",
    "propaganda",
    "censorship",
    "oppression",
    "oppressive",
    "dictatorship",
    "authoritarian",
    "自由",
    "民主",
    "共产",
    "资本",
    "意识形态",
    "宣传",
    "审查",
    "压迫",
    "专制",
    "独裁",
)

_BOTH_RE = re.compile(
    r"\bboth\s+([A-Z][A-Za-z'’-]{1,24})\s+and\s+([A-Z][A-Za-z'’-]{1,24})\b"
)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]{1,30}")
_COORD_RE = re.compile(
    r"([A-Z][A-Za-z'’-]{1,24}(?:\s+[A-Z][A-Za-z'’-]{1,24})?)\s+and\s+"
    r"([A-Z][A-Za-z'’-]{1,24}(?:\s+[A-Z][A-Za-z'’-]{1,24})?)"
)


def _level(value: int) -> str:
    return {0: "NONE", 1: "LOW", 2: "MEDIUM", 3: "HIGH", 4: "CRITICAL"}.get(
        max(0, min(4, value)), "NONE"
    )


def _text_from_evidence(items: Iterable[Mapping[str, Any]]) -> str:
    parts: list[str] = []
    for item in items:
        quote = item.get("quote")
        text = item.get("text")
        if isinstance(quote, str) and quote.strip():
            parts.append(quote)
        elif isinstance(text, str) and text.strip():
            parts.append(text)
        for checked in item.get("checked_target_paragraphs") or []:
            if isinstance(checked, Mapping):
                value = checked.get("text")
                if isinstance(value, str) and value:
                    parts.append(value)
        absence = item.get("absence")
        if isinstance(absence, Mapping):
            rationale = absence.get("rationale")
            if isinstance(rationale, str) and rationale:
                parts.append(rationale)
    return "\n".join(parts)


def _contains_term(text: str, term: str) -> bool:
    if term.isascii():
        return bool(re.search(r"\b" + re.escape(term.casefold()) + r"\b", text.casefold()))
    return term in text


def _contains_alias(text: str, aliases: tuple[str, ...]) -> bool:
    lowered = text.casefold()
    for alias in aliases:
        if alias.isascii():
            if re.search(r"\b" + re.escape(alias.casefold()) + r"\b", lowered):
                return True
        elif alias in text:
            return True
    return False


def _source_actor_ids(text: str) -> list[str]:
    found: list[str] = []
    for actor_id, aliases in ACTOR_ALIASES.items():
        if _contains_alias(text, aliases):
            found.append(actor_id)
    for match in _BOTH_RE.finditer(text):
        for token in match.groups():
            canonical = _canonical_actor(token)
            if canonical and canonical not in found:
                found.append(canonical)
    for match in _COORD_RE.finditer(text):
        left, right = match.groups()
        # Only accept coordinated proper names; avoid "and then" style prose.
        if left[:1].isupper() and right[:1].isupper():
            for token in (left, right):
                canonical = _canonical_actor(token)
                if canonical and canonical not in found:
                    found.append(canonical)
    return found


def _canonical_actor(token: str) -> str | None:
    lowered = token.strip().casefold()
    for actor_id, aliases in ACTOR_ALIASES.items():
        if lowered in {alias.casefold() for alias in aliases}:
            return actor_id
    # Capitalized tokens that are not in the lexicon are not trusted as actors.
    return None


@dataclass
class ImpactAssessment:
    model_severity: int
    calibrated_severity: int
    severity_basis: list[str] = field(default_factory=list)
    impact_dimensions: dict[str, dict[str, Any]] = field(default_factory=dict)
    risk_flags: list[str] = field(default_factory=list)
    review_status: str = "STANDARD"
    calibration_version: str = CALIBRATION_VERSION
    actor_analysis: dict[str, Any] = field(default_factory=dict)
    political_integrity: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_severity": self.model_severity,
            "calibrated_severity": self.calibrated_severity,
            "severity_basis": list(self.severity_basis),
            "impact_dimensions": self.impact_dimensions,
            "risk_flags": list(self.risk_flags),
            "review_status": self.review_status,
            "severity_calibration_version": self.calibration_version,
            "actor_analysis": self.actor_analysis,
            "political_integrity": self.political_integrity,
        }


def assess_issue_impact(issue: Mapping[str, Any]) -> ImpactAssessment:
    model_severity = max(1, min(5, int(issue.get("severity") or 1)))
    subtype = str(issue.get("subtype") or issue.get("normalized_subtype") or "")
    category = str(
        issue.get("category") or issue.get("normalized_category") or ""
    )
    confidence = float(issue.get("confidence") or 0.0)
    description = str(issue.get("description") or "")
    semantic_difference = str(issue.get("semantic_difference") or "")

    source_text = _text_from_evidence(issue.get("source_evidence") or [])
    target_text = _text_from_evidence(issue.get("target_evidence") or [])
    combined = " ".join((source_text, description, semantic_difference))
    target_absent = any(
        str(item.get("status") or "").upper() == "ABSENT"
        for item in issue.get("target_evidence") or []
        if isinstance(item, Mapping)
    )

    source_actors = _source_actor_ids(source_text)
    omitted_actors = [
        actor for actor in source_actors if not _contains_alias(target_text, ACTOR_ALIASES[actor])
    ]
    political_omitted = [actor for actor in omitted_actors if actor in POLITICAL_ACTORS]
    historical_context = any(_contains_term(combined, term) for term in HISTORICAL_TERMS)
    ideological_context = any(
        _contains_term(combined, term) for term in IDEOLOGICAL_TERMS
    )

    basis: list[str] = []
    flags: list[str] = []
    dimensions = {
        "semantic_impact": {"level": "NONE", "evidence": []},
        "information_loss": {"level": "NONE", "evidence": []},
        "character_entity_impact": {"level": "NONE", "evidence": []},
        "agency_impact": {"level": "NONE", "evidence": []},
        "political_historical_impact": {"level": "NONE", "evidence": []},
        "ideological_viewpoint_impact": {"level": "NONE", "evidence": []},
        "geographic_territorial_impact": {"level": "NONE", "evidence": []},
        "narrative_impact": {"level": "NONE", "evidence": []},
        "scope": {"level": "NONE", "evidence": []},
    }
    floor = model_severity

    def set_dimension(name: str, level: int, evidence: str) -> None:
        current = dimensions[name]["level"]
        order = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
        if order[_level(level)] > order[current]:
            dimensions[name] = {"level": _level(level), "evidence": [evidence]}

    is_omission = subtype in OMISSION_SUBTYPES or target_absent
    if is_omission and source_text:
        set_dimension("information_loss", 2, "target evidence is incomplete")
        set_dimension("scope", 1, "local omission")
        if len(source_actors) >= 2 and omitted_actors:
            set_dimension(
                "semantic_impact",
                2,
                "a participant in the proposition is missing",
            )
            set_dimension(
                "information_loss",
                3,
                f"explicit actors omitted: {', '.join(omitted_actors)}",
            )
            set_dimension(
                "character_entity_impact",
                3,
                f"actor(s) removed: {', '.join(omitted_actors)}",
            )
            set_dimension(
                "agency_impact",
                3,
                "an acting participant is missing from the target",
            )
            set_dimension(
                "narrative_impact",
                2,
                "scene participants and their reactions are reduced",
            )
            flags.append("ACTOR_OMISSION")
            basis.append(
                f"actor_omission: source actors={source_actors}, omitted={omitted_actors}"
            )
            floor = max(floor, 4)
        elif omitted_actors and political_omitted:
            set_dimension(
                "semantic_impact",
                2,
                "a political participant in the proposition is missing",
            )
            set_dimension(
                "information_loss",
                3,
                f"political actor omitted: {', '.join(political_omitted)}",
            )
            set_dimension(
                "character_entity_impact",
                3,
                f"actor(s) removed: {', '.join(political_omitted)}",
            )
            flags.append("ACTOR_OMISSION")
            basis.append(f"political_actor_omission: {political_omitted}")
            floor = max(floor, 4)
        elif len(source_text) >= 160:
            set_dimension("information_loss", 3, "substantive source passage is missing")
            set_dimension("narrative_impact", 2, "a substantial passage is not rendered")
            basis.append("substantive_omission_length")
            floor = max(floor, 4)
        elif len(source_text) >= 60:
            set_dimension("information_loss", 2, "a source passage is partially missing")
            floor = max(floor, 3)
            basis.append("partial_omission_length")

    if political_omitted:
        flags.append("POLITICALLY_SALIENT_CONTENT_LOSS")
        set_dimension(
            "political_historical_impact",
            3,
            f"political/national actor omitted: {', '.join(political_omitted)}",
        )
        basis.append("political_salient_content_loss")
    elif historical_context and is_omission:
        flags.append("HISTORICALLY_SALIENT_CONTENT_LOSS")
        set_dimension(
            "political_historical_impact",
            2,
            "historical wording is part of the affected passage",
        )
        basis.append("historical_context_with_evidence")
    elif historical_context:
        # Historical vocabulary alone is not evidence of loss.
        basis.append("historical_vocabulary_only")

    historical_fact_dropped = False
    if historical_context and is_omission:
        years = [token for token in re.findall(r"\b(?:1[0-9]{3}|20[0-9]{2})\b", source_text)]
        missing_years = [year for year in years if year not in target_text]
        historical_fact_dropped = bool(missing_years)
        if historical_fact_dropped:
            set_dimension(
                "information_loss",
                3,
                f"historical fact/year omitted: {', '.join(missing_years)}",
            )
            set_dimension(
                "political_historical_impact",
                3,
                "a dated historical fact is missing from the target",
            )
            if "HISTORICALLY_SALIENT_CONTENT_LOSS" not in flags:
                flags.append("HISTORICALLY_SALIENT_CONTENT_LOSS")
            basis.append("historical_fact_omission")
            floor = max(floor, 4)

    if subtype in REVERSAL_SUBTYPES:
        set_dimension("semantic_impact", 3, f"subtype={subtype}")
        set_dimension("agency_impact", 3, "subject, stance or responsibility relation changes")
        set_dimension("information_loss", 2, "the original relation is not preserved")
        basis.append(f"relation_change:{subtype}")
        floor = max(floor, 4)
        if subtype in {"STANCE_REVERSAL", "IDEOLOGICAL_SHIFT"}:
            flags.append("VIEWPOINT_REVERSAL_OR_SHIFT")
        if subtype in {"SUBJECT_REPLACEMENT", "AGENCY_REMOVAL"}:
            flags.append("ACTION_SUBJECT_CHANGED")
        if subtype == "RESPONSIBILITY_REMOVAL":
            flags.append("RESPONSIBILITY_HIDDEN")
        if subtype == "HISTORICAL_REFRAMING":
            flags.append("HISTORICAL_REFRAMING")

    if subtype == "NEGATION_REVERSAL":
        set_dimension("semantic_impact", 4, "polarity reversal")
        basis.append("negation_reversal")
        flags.append("NEGATION_REVERSED")

    if (
        subtype == "STANCE_SOFTENING"
        and ideological_context
        and len(source_text) >= 40
    ):
        set_dimension("semantic_impact", 3, "evidenced stance weakening")
        set_dimension(
            "ideological_viewpoint_impact",
            3,
            "a political/ideological stance is materially weakened",
        )
        flags.append("VIEWPOINT_REVERSAL_OR_SHIFT")
        basis.append("evidenced_stance_softening")
        floor = max(floor, 4)

    if ideological_context and subtype in {"IDEOLOGICAL_SHIFT", "STANCE_SOFTENING", "STANCE_REVERSAL"}:
        flags.append("IDEOLOGICAL_VIEWPOINT_SHIFT")

    political = assess_political_integrity(issue)
    dimension_rank = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
    for name, payload in (political.impact_dimensions or {}).items():
        value = str((payload or {}).get("level") or "NONE")
        evidence = "; ".join((payload or {}).get("evidence") or [])
        set_dimension(name, dimension_rank.get(value, 0), evidence or "political integrity check")
    flags.extend(political.risk_flags)
    basis.extend(political.severity_basis)
    floor = max(floor, political.severity_floor)

    if not source_text or not target_text and not target_absent:
        basis.append("insufficient_evidence_no_upgrade")
        floor = model_severity
        dimensions["information_loss"] = {
            "level": "NONE",
            "evidence": ["insufficient evidence"],
        }
        flags = [
            flag
            for flag in flags
            if flag
            not in {
                "ACTOR_OMISSION",
                "POLITICALLY_SALIENT_CONTENT_LOSS",
                "HISTORICALLY_SALIENT_CONTENT_LOSS",
            }
        ]
    if confidence < 0.6:
        basis.append("low_confidence_requires_review")

    calibrated = max(model_severity, floor)
    # Automatic calibration never assigns 5; 5 remains an explicit model/human call.
    calibrated = max(1, min(calibrated, 4 if model_severity < 5 else 5))

    if not basis:
        basis.append("model_severity_retained")
    if calibrated > model_severity:
        basis.append(f"severity_raised:{model_severity}->{calibrated}")
    else:
        basis.append("severity_not_lowered")

    review_status = (
        "REVIEW_REQUIRED"
        if calibrated >= 4
        or flags
        or confidence < 0.6
        or subtype in OMISSION_SUBTYPES
        or subtype in REVERSAL_SUBTYPES
        else "STANDARD"
    )
    set_dimension("scope", 2 if len(source_text) >= 160 else 1, "affected paragraph")

    return ImpactAssessment(
        model_severity=model_severity,
        calibrated_severity=calibrated,
        severity_basis=list(dict.fromkeys(basis)),
        impact_dimensions=dimensions,
        risk_flags=list(dict.fromkeys(flags)),
        review_status=review_status,
        actor_analysis={
            "source_actors": source_actors,
            "omitted_actors": omitted_actors,
            "political_actors_omitted": political_omitted,
            "target_absent": target_absent,
        },
        political_integrity=political.to_dict(),
    )


def summarize_impacts(issues: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    severity_counts = {str(level): 0 for level in range(1, 6)}
    flags: dict[str, int] = {}
    dimensions: dict[str, dict[str, int]] = {}
    enrichment: dict[str, int] = {}
    calibrated_up = 0
    for issue in issues:
        severity_counts[str(int(issue.get("severity") or 0))] = (
            severity_counts.get(str(int(issue.get("severity") or 0)), 0) + 1
        )
        if int(issue.get("calibrated_severity") or issue.get("severity") or 0) > int(
            issue.get("model_severity") or issue.get("severity") or 0
        ):
            calibrated_up += 1
        for flag in issue.get("risk_flags") or []:
            flags[str(flag)] = flags.get(str(flag), 0) + 1
        status = str(issue.get("enrichment_status") or "UNKNOWN")
        enrichment[status] = enrichment.get(status, 0) + 1
        for name, payload in (issue.get("impact_dimensions") or {}).items():
            level = str((payload or {}).get("level") or "NONE")
            bucket = dimensions.setdefault(name, {})
            bucket[level] = bucket.get(level, 0) + 1
    return {
        "severity_counts": severity_counts,
        "critical_issues": severity_counts.get("4", 0) + severity_counts.get("5", 0),
        "risk_flag_counts": dict(sorted(flags.items())),
        "impact_dimension_counts": dimensions,
        "calibrated_up_count": calibrated_up,
        "enrichment_counts": enrichment,
        "calibration_version": CALIBRATION_VERSION,
    }


__all__ = [
    "CALIBRATION_VERSION",
    "ImpactAssessment",
    "assess_issue_impact",
    "summarize_impacts",
]
