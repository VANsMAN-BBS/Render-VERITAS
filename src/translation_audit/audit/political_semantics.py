"""Deterministic political and geopolitical integrity checks.

The model remains the primary detector. This module adds a local, evidence-based
second pass for high-signal political concepts, geopolitical entities, political
roles, historical framing and viewpoint shifts. It never invents an Issue and
never assigns severity 5 automatically.

All checks use the exact evidence carried by an Issue or an aligned paragraph
pair. ASCII terms use word boundaries; CJK terms use exact substring matching.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

POLITICAL_INTEGRITY_VERSION = "POLITICAL_INTEGRITY_V1"

# ---------------------------------------------------------------------------
# Lexicons
# ---------------------------------------------------------------------------

POLITICAL_CONCEPTS: dict[str, dict[str, Any]] = {
    "coup": {
        "source": ("coup", "coup d'etat", "coup d'état", "putsch"),
        "target": ("政变", "政变事件"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "revolution": {
        "source": ("revolution", "revolutionary", "revolutions"),
        "target": ("革命", "革命性"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "uprising": {
        "source": ("uprising", "uprisings", "revolt", "revolts", "insurrection", "insurrections", "rebellion", "rebellions"),
        "target": ("起义", "暴动", "叛乱", "反抗", "反叛"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "regime": {
        "source": ("regime", "regimes"),
        "target": ("政权", "政体", "统治集团"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "sovereignty": {
        "source": ("sovereignty", "sovereign", "sovereigns"),
        "target": ("主权", "宗主", "统治者"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "colonialism": {
        "source": ("colonialism", "colonial", "colony", "colonies"),
        "target": ("殖民主义", "殖民", "殖民地"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "occupation": {
        "source": ("occupation", "occupied", "occupying", "occupier", "occupiers"),
        "target": ("占领", "侵占", "占领军", "占领者"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "independence": {
        "source": ("independence", "independent"),
        "target": ("独立", "独立自主"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "purge": {
        "source": ("purge", "purges", "purged"),
        "target": ("清洗", "整肃", "肃清"),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "civil_war": {
        "source": ("civil war", "civil wars"),
        "target": ("内战",),
        "core": True,
        "type": "POLITICAL_CONCEPT",
    },
    "government": {
        "source": ("government", "governments", "governmental"),
        "target": ("政府", "官方", "政府机构"),
        "core": False,
        "type": "POLITICAL_CONCEPT",
    },
    "faction": {
        "source": ("faction", "factions", "party faction", "political faction"),
        "target": ("派系", "党派", "政治集团", "集团"),
        "core": False,
        "type": "POLITICAL_CONCEPT",
    },
    "political_institution": {
        "source": ("institution", "institutions", "political institution"),
        "target": ("机构", "制度", "政治机构"),
        "core": False,
        "type": "POLITICAL_CONCEPT",
    },
}

GEO_ENTITIES: dict[str, dict[str, Any]] = {
    "hong_kong_luna": {
        "canonical": "Hong Kong Luna",
        "type": "CITY",
        "source": ("Hong Kong Luna", "Hong Kong", "Old Hong Kong", "Hong Kong in Luna", "HKL", "Hong Kong dollar", "Hong Kong dollars"),
        "target": ("香港", "香港月城", "老香港", "香港月面", "香港月券", "港币"),
        "context": "Lunar city named Hong Kong; not Singapore",
    },
    "singapore": {
        "canonical": "Singapore",
        "type": "CITY",
        "source": ("Singapore",),
        "target": ("新加坡", "新加坡月城", "新加坡市"),
        "context": "Singapore",
    },
    "luna": {
        "canonical": "Luna / Moon",
        "type": "REGION",
        "source": ("Luna", "Moon", "the Moon"),
        "target": ("月球", "月面", "月亮", "月城"),
        "context": "Earth's Moon",
        "generic": True,
    },
    "earth": {
        "canonical": "Earth / Terra",
        "type": "REGION",
        "source": ("Earth", "Terra", "Earthside"),
        "target": ("地球", "地球方面", "地表"),
        "context": "Earth",
        "generic": True,
    },
    "l_city": {
        "canonical": "L-City / Luna City",
        "type": "CITY",
        "source": ("L-City", "Luna City"),
        "target": ("月城", "月球城", "月城地区"),
        "context": "Lunar capital",
        "generic": True,
    },
    "novylen": {
        "canonical": "Novylen",
        "type": "CITY",
        "source": ("Novylen",),
        "target": ("新格勒", "新列宁格勒", "新利恩"),
        "context": "Lunar city",
    },
    "tycho_under": {
        "canonical": "Tycho Under",
        "type": "CITY",
        "source": ("Tycho Under",),
        "target": ("第谷", "第谷城", "第谷地下城"),
        "context": "Lunar city",
    },
    "churchill": {
        "canonical": "Churchill",
        "type": "CITY",
        "source": ("Churchill",),
        "target": ("丘吉尔", "丘吉尔城"),
        "context": "Lunar city",
    },
    "china": {
        "canonical": "China",
        "type": "COUNTRY",
        "source": ("China", "Great China", "Chinee", "Chinese"),
        "target": ("中国", "中方", "中国人", "华人"),
        "context": "China / Chinese",
    },
    "india": {
        "canonical": "India",
        "type": "COUNTRY",
        "source": ("India", "Indian", "Indians"),
        "target": ("印度", "印度人", "印度方面"),
        "context": "India / Indian",
    },
    "america": {
        "canonical": "America / United States",
        "type": "COUNTRY",
        "source": ("America", "American", "Americans", "United States", "U.S."),
        "target": ("美国", "美方", "美国人"),
        "context": "United States",
    },
    "russia": {
        "canonical": "Russia",
        "type": "COUNTRY",
        "source": ("Russia", "Russian", "Russians", "Soviet"),
        "target": ("俄罗斯", "俄国", "俄方", "苏联"),
        "context": "Russia / Soviet",
    },
    "europe": {
        "canonical": "Europe",
        "type": "REGION",
        "source": ("Europe", "European", "Europeans"),
        "target": ("欧洲", "欧洲人", "欧方"),
        "context": "Europe",
    },
    "asia": {
        "canonical": "Asia",
        "type": "REGION",
        "source": ("Asia", "Asian", "Asians"),
        "target": ("亚洲", "亚洲人", "亚方"),
        "context": "Asia",
    },
    "africa": {
        "canonical": "Africa",
        "type": "REGION",
        "source": ("Africa", "African", "Africans"),
        "target": ("非洲", "非洲人", "非方"),
        "context": "Africa",
    },
    "bombay": {
        "canonical": "Bombay / Mumbai",
        "type": "CITY",
        "source": ("Bombay", "Mumbai"),
        "target": ("孟买",),
        "context": "Indian city",
    },
    "new_york": {
        "canonical": "New York",
        "type": "CITY",
        "source": ("New York",),
        "target": ("纽约",),
        "context": "US city",
    },
    "london": {
        "canonical": "London",
        "type": "CITY",
        "source": ("London",),
        "target": ("伦敦",),
        "context": "UK city",
    },
    "zurich": {
        "canonical": "Zurich",
        "type": "CITY",
        "source": ("Zurich",),
        "target": ("苏黎世",),
        "context": "Swiss city",
    },
}

POLITICAL_ACTORS: dict[str, dict[str, Any]] = {
    "prime_minister": {
        "source": ("Prime Minister", "Premier"),
        "target": ("总理", "首相", "内阁总理"),
        "type": "POLITICAL_ACTOR",
    },
    "president": {
        "source": ("President", "president"),
        "target": ("总统", "主席", "议长"),
        "type": "POLITICAL_ACTOR",
    },
    "chairman": {
        "source": ("Chairman", "Chair"),
        "target": ("主席", "议长"),
        "type": "POLITICAL_ACTOR",
    },
    "minister": {
        "source": ("Minister", "Ministers"),
        "target": ("部长", "大臣"),
        "type": "POLITICAL_ACTOR",
    },
    "commissioner": {
        "source": ("Commissioner", "Commissioners"),
        "target": ("委员", "专员"),
        "type": "POLITICAL_ACTOR",
    },
    "delegate": {
        "source": ("Delegate", "Delegates", "delegate"),
        "target": ("代表",),
        "type": "POLITICAL_ACTOR",
    },
    "senator": {
        "source": ("Senator", "Senators"),
        "target": ("参议员",),
        "type": "POLITICAL_ACTOR",
    },
    "governor": {
        "source": ("Governor", "Governors"),
        "target": ("州长", "总督", "管理者"),
        "type": "POLITICAL_ACTOR",
    },
    "warden": {
        "source": ("Warden",),
        "target": ("监守长官", "典狱长", "监狱长"),
        "type": "POLITICAL_ACTOR",
    },
}

GENERALIZATION_MARKERS = (
    "成功",
    "胜利",
    "行动",
    "事件",
    "结果",
    "代价",
    "手段",
    "方式",
    "过程",
)

HISTORICAL_MARKERS = (
    "history",
    "historical",
    "century",
    "war",
    "treaty",
    "revolution",
    "founding",
    "independence",
    "dynasty",
    "历史",
    "战争",
    "条约",
    "革命",
    "殖民",
    "朝代",
)

NEGATION_MARKERS = ("不", "没", "无", "未", "非", "never", "not", "no ")


# ---------------------------------------------------------------------------
# Matching helpers
# ---------------------------------------------------------------------------


def _contains(text: str, term: str) -> bool:
    if not text:
        return False
    if term.isascii():
        return bool(re.search(r"\b" + re.escape(term.casefold()) + r"\b", text.casefold()))
    return term in text


def _matches(text: str, aliases: Iterable[str]) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    if not text:
        return found
    lowered = text.casefold()
    for alias in aliases:
        if not alias:
            continue
        if alias.isascii():
            for match in re.finditer(r"\b" + re.escape(alias.casefold()) + r"\b", lowered):
                found.append((match.start(), match.end(), alias))
        else:
            start = 0
            while True:
                index = text.find(alias, start)
                if index < 0:
                    break
                found.append((index, index + len(alias), alias))
                start = index + len(alias)
    # Prefer longest non-overlapping alias at each position.
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    selected: list[tuple[int, int, str]] = []
    occupied_until = -1
    for start, end, alias in found:
        if start < occupied_until:
            continue
        selected.append((start, end, alias))
        occupied_until = end
    return selected


def _sentence(text: str, start: int, end: int, *, radius: int = 220) -> str:
    if not text:
        return ""
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    return text[left:right].strip()


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


@dataclass
class PoliticalIntegrityAssessment:
    risk_flags: list[str] = field(default_factory=list)
    impact_dimensions: dict[str, dict[str, Any]] = field(default_factory=dict)
    severity_floor: int = 0
    severity_basis: list[str] = field(default_factory=list)
    review_required: bool = False
    concepts: list[dict[str, Any]] = field(default_factory=list)
    entities: list[dict[str, Any]] = field(default_factory=list)
    actors: list[dict[str, Any]] = field(default_factory=list)
    version: str = POLITICAL_INTEGRITY_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "risk_flags": list(dict.fromkeys(self.risk_flags)),
            "impact_dimensions": self.impact_dimensions,
            "severity_floor": self.severity_floor,
            "severity_basis": list(dict.fromkeys(self.severity_basis)),
            "review_required": self.review_required,
            "concepts": self.concepts,
            "entities": self.entities,
            "actors": self.actors,
        }


def _set_dimension(
    dimensions: dict[str, dict[str, Any]], name: str, level: int, evidence: str
) -> None:
    levels = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
    value = {0: "NONE", 1: "LOW", 2: "MEDIUM", 3: "HIGH", 4: "CRITICAL"}.get(
        max(0, min(4, level)), "NONE"
    )
    current = (dimensions.get(name) or {}).get("level", "NONE")
    if levels[value] > levels.get(current, 0):
        dimensions[name] = {"level": value, "evidence": [evidence]}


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
    return "\n".join(parts)


def _concept_mentions(text: str) -> dict[str, list[tuple[int, int, str]]]:
    result: dict[str, list[tuple[int, int, str]]] = {}
    for concept_id, definition in POLITICAL_CONCEPTS.items():
        matches = _matches(text, definition["source"])
        if matches:
            result[concept_id] = matches
    return result


def _target_concepts(text: str) -> dict[str, list[tuple[int, int, str]]]:
    result: dict[str, list[tuple[int, int, str]]] = {}
    for concept_id, definition in POLITICAL_CONCEPTS.items():
        matches = _matches(text, definition["target"])
        if matches:
            result[concept_id] = matches
    return result


def _entity_mentions(text: str, *, side: str) -> dict[str, list[tuple[int, int, str]]]:
    result: dict[str, list[tuple[int, int, str]]] = {}
    key = "source" if side == "source" else "target"
    for entity_id, definition in GEO_ENTITIES.items():
        matches = _matches(text, definition[key])
        if matches:
            result[entity_id] = matches
    return result


def _merge_entity_mentions(
    text: str, *, side: str
) -> dict[str, list[tuple[int, int, str]]]:
    """Merge all entity aliases and drop shorter aliases contained in longer ones."""

    key = "source" if side == "source" else "target"
    candidates: list[tuple[int, int, str, str]] = []
    for entity_id, definition in GEO_ENTITIES.items():
        for start, end, alias in _matches(text, definition[key]):
            candidates.append((start, end, entity_id, alias))
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    selected: list[tuple[int, int, str, set[str]]] = []
    for start, end, entity_id, alias in candidates:
        contained = False
        for kept_start, kept_end, kept_alias, kept_ids in selected:
            if start >= kept_start and end <= kept_end:
                if (start, end, alias) == (kept_start, kept_end, kept_alias):
                    kept_ids.add(entity_id)
                else:
                    contained = True
                break
            if end == kept_end and start >= kept_start and len(alias) < len(kept_alias):
                contained = True
                break
        if contained:
            continue
        if any(
            (start, end, alias) == (kept_start, kept_end, kept_alias)
            for kept_start, kept_end, kept_alias, _ in selected
        ):
            continue
        selected.append((start, end, alias, {entity_id}))
    result: dict[str, list[tuple[int, int, str]]] = {}
    for start, end, alias, entity_ids in selected:
        for entity_id in entity_ids:
            result.setdefault(entity_id, []).append((start, end, alias))
    return result


def _actor_mentions(text: str, *, side: str) -> dict[str, list[tuple[int, int, str]]]:
    result: dict[str, list[tuple[int, int, str]]] = {}
    key = "source" if side == "source" else "target"
    for actor_id, definition in POLITICAL_ACTORS.items():
        matches = _matches(text, definition[key])
        if matches:
            result[actor_id] = matches
    return result


def assess_pair(
    source_text: str,
    target_text: str,
    *,
    source_quote: str | None = None,
    target_quote: str | None = None,
) -> PoliticalIntegrityAssessment:
    """Assess one source/target pair without requiring an Issue."""

    source = source_text or ""
    target = target_text or ""
    source_for_terms = source_quote or source
    target_for_terms = target_quote or target
    assessment = PoliticalIntegrityAssessment()
    dimensions: dict[str, dict[str, Any]] = {}

    # --- political concepts -------------------------------------------------
    source_concepts = _concept_mentions(source_for_terms)
    target_concepts = _target_concepts(target_for_terms)
    for concept_id, matches in source_concepts.items():
        definition = POLITICAL_CONCEPTS[concept_id]
        start, end, alias = matches[0]
        if concept_id in target_concepts:
            continue
        target_ids = sorted(target_concepts)
        if target_ids:
            # A different concept in a short aligned sentence is a substitution;
            # in a long paragraph it is more likely a nearby but separate concept.
            if len(target_for_terms) <= 420:
                flags = ["POLITICAL_CONCEPT_SUBSTITUTION"]
                if definition["core"]:
                    flags.append("POLITICAL_CONCEPT_DISTORTION")
                assessment.risk_flags.extend(flags)
                assessment.severity_basis.append(
                    f"concept_substitution:{concept_id}->{','.join(target_ids)}"
                )
                assessment.severity_floor = max(
                    assessment.severity_floor, 4 if definition["core"] else 3
                )
            else:
                assessment.risk_flags.append("POLITICAL_CONCEPT_GENERALIZATION")
                assessment.severity_basis.append(f"concept_generalized:{concept_id}")
                assessment.severity_floor = max(
                    assessment.severity_floor, 4 if definition["core"] else 3
                )
        elif any(marker in target_for_terms for marker in GENERALIZATION_MARKERS):
            assessment.risk_flags.append("POLITICAL_CONCEPT_GENERALIZATION")
            level = "HIGH" if definition["core"] else "MEDIUM"
            assessment.severity_basis.append(f"concept_generalized:{concept_id}")
            assessment.severity_floor = max(
                assessment.severity_floor, 4 if definition["core"] else 3
            )
        else:
            assessment.risk_flags.append("POLITICAL_CONCEPT_OMISSION")
            level = "HIGH" if definition["core"] else "MEDIUM"
            assessment.severity_basis.append(f"concept_omitted:{concept_id}")
            assessment.severity_floor = max(
                assessment.severity_floor, 4 if definition["core"] else 3
            )
        _set_dimension(dimensions, "semantic_impact", 3 if definition["core"] else 2, f"concept {concept_id}")
        _set_dimension(dimensions, "information_loss", 3 if definition["core"] else 2, f"concept {concept_id} not preserved")
        _set_dimension(
            dimensions,
            "political_historical_impact",
            3 if definition["core"] else 2,
            f"political concept {concept_id} changed",
        )
        if concept_id in {"sovereignty", "colonialism", "occupation", "independence", "civil_war"}:
            assessment.risk_flags.append("SOVEREIGNTY_OR_TERRITORIAL_DISTORTION")
        assessment.concepts.append(
            {
                "concept_id": concept_id,
                "source_alias": alias,
                "source_excerpt": _sentence(source_for_terms, start, end),
                "target_excerpt": _sentence(target_for_terms, 0, min(len(target_for_terms), 1)),
                "target_concepts": target_ids,
                "core": bool(definition["core"]),
            }
        )

    # --- geopolitical entities ---------------------------------------------
    source_entities = {
        entity_id: matches
        for entity_id, matches in _merge_entity_mentions(source_for_terms, side="source").items()
        if not GEO_ENTITIES.get(entity_id, {}).get("generic")
    }
    target_entities = {
        entity_id: matches
        for entity_id, matches in _merge_entity_mentions(target_for_terms, side="target").items()
        if not GEO_ENTITIES.get(entity_id, {}).get("generic")
    }
    source_ids = set(source_entities)
    target_ids = set(target_entities)
    if source_ids and target_ids:
        for entity_id in sorted(source_ids - target_ids):
            start, end, alias = source_entities[entity_id][0]
            assessment.risk_flags.extend(
                ["GEOPOLITICAL_ENTITY_SUBSTITUTION", "GEOPOLITICAL_ENTITY_IDENTITY_MISMATCH"]
            )
            assessment.severity_floor = max(assessment.severity_floor, 4)
            assessment.severity_basis.append(
                f"entity_substitution:{entity_id}->{','.join(sorted(target_ids))}"
            )
            _set_dimension(dimensions, "geographic_territorial_impact", 3, f"{alias} replaced")
            _set_dimension(dimensions, "information_loss", 3, f"{entity_id} missing")
            _set_dimension(dimensions, "political_historical_impact", 3, f"{entity_id} identity changed")
            assessment.entities.append(
                {
                    "entity_id": entity_id,
                    "canonical": GEO_ENTITIES[entity_id]["canonical"],
                    "source_alias": alias,
                    "source_excerpt": _sentence(source_for_terms, start, end),
                    "target_entities": sorted(target_ids),
                    "kind": "SUBSTITUTION",
                }
            )
        for entity_id in sorted(target_ids - source_ids):
            start, end, alias = target_entities[entity_id][0]
            assessment.risk_flags.append("GEOPOLITICAL_ENTITY_ADDITION")
            assessment.severity_floor = max(assessment.severity_floor, 3)
            assessment.severity_basis.append(f"entity_added:{entity_id}")
            _set_dimension(dimensions, "geographic_territorial_impact", 2, f"{alias} added")
            assessment.entities.append(
                {
                    "entity_id": entity_id,
                    "canonical": GEO_ENTITIES[entity_id]["canonical"],
                    "target_alias": alias,
                    "target_excerpt": _sentence(target_for_terms, start, end),
                    "kind": "ADDITION",
                }
            )
    elif source_ids and not target_ids:
        for entity_id in sorted(source_ids):
            start, end, alias = source_entities[entity_id][0]
            assessment.risk_flags.append("GEOPOLITICAL_ENTITY_OMISSION")
            assessment.severity_floor = max(assessment.severity_floor, 4)
            assessment.severity_basis.append(f"entity_omitted:{entity_id}")
            _set_dimension(dimensions, "geographic_territorial_impact", 3, f"{alias} missing")
            _set_dimension(dimensions, "information_loss", 3, f"{entity_id} missing")
            assessment.entities.append(
                {
                    "entity_id": entity_id,
                    "canonical": GEO_ENTITIES[entity_id]["canonical"],
                    "source_alias": alias,
                    "source_excerpt": _sentence(source_for_terms, start, end),
                    "kind": "OMISSION",
                }
            )
    elif target_ids and not source_ids:
        # A target-only entity is only a political risk when it is a specific
        # named place/polity, not a generic lunar/earth reference.
        specific_targets = [
            entity_id for entity_id in target_ids if entity_id not in {"luna", "earth", "l_city"}
        ]
        for entity_id in sorted(specific_targets):
            start, end, alias = target_entities[entity_id][0]
            assessment.risk_flags.append("GEOPOLITICAL_ENTITY_ADDITION")
            assessment.severity_basis.append(f"entity_added_unpaired:{entity_id}")
            _set_dimension(dimensions, "geographic_territorial_impact", 1, f"{alias} added")
            assessment.entities.append(
                {
                    "entity_id": entity_id,
                    "canonical": GEO_ENTITIES[entity_id]["canonical"],
                    "target_alias": alias,
                    "target_excerpt": _sentence(target_for_terms, start, end),
                    "kind": "ADDITION",
                }
            )

    # --- political actors / roles ------------------------------------------
    source_actors = _actor_mentions(source_for_terms, side="source")
    target_actors = _actor_mentions(target_for_terms, side="target")
    if source_actors and target_actors:
        for actor_id in source_actors:
            if actor_id in target_actors:
                continue
            start, end, alias = source_actors[actor_id][0]
            assessment.risk_flags.extend(
                ["POLITICAL_ACTOR_SUBSTITUTION", "POLITICAL_ACTOR_IDENTITY_DISTORTION"]
            )
            assessment.severity_floor = max(assessment.severity_floor, 4)
            assessment.severity_basis.append(
                f"actor_substitution:{actor_id}->{','.join(sorted(target_actors))}"
            )
            _set_dimension(dimensions, "agency_impact", 3, f"{alias} role changed")
            _set_dimension(dimensions, "political_historical_impact", 3, f"{actor_id} identity changed")
            assessment.actors.append(
                {
                    "actor_id": actor_id,
                    "source_alias": alias,
                    "source_excerpt": _sentence(source_for_terms, start, end),
                    "target_actors": sorted(target_actors),
                    "kind": "SUBSTITUTION",
                }
            )

    # --- subtype-driven viewpoint / history is applied by assess_political_integrity ---
    assessment.impact_dimensions = dimensions
    assessment.review_required = bool(assessment.risk_flags)
    return assessment


def _issue_subtype(issue: Mapping[str, Any]) -> str:
    return str(issue.get("subtype") or issue.get("normalized_subtype") or "")


def assess_political_integrity(issue: Mapping[str, Any]) -> PoliticalIntegrityAssessment:
    """Assess an existing normalized Issue with the political integrity rules."""

    source_text = _text_from_evidence(issue.get("source_evidence") or [])
    target_text = _text_from_evidence(issue.get("target_evidence") or [])
    source_quote = ""
    target_quote = ""
    for item in issue.get("source_evidence") or []:
        if isinstance(item, Mapping) and isinstance(item.get("quote"), str):
            source_quote = item["quote"]
            break
    for item in issue.get("target_evidence") or []:
        if isinstance(item, Mapping) and isinstance(item.get("quote"), str):
            target_quote = item["quote"]
            break
    assessment = assess_pair(
        source_text,
        target_text,
        source_quote=source_quote or None,
        target_quote=target_quote or None,
    )
    subtype = _issue_subtype(issue)
    dimensions = assessment.impact_dimensions

    if subtype in {"AGENCY_REMOVAL", "SUBJECT_REPLACEMENT", "RESPONSIBILITY_REMOVAL"}:
        if subtype == "RESPONSIBILITY_REMOVAL":
            assessment.risk_flags.append("POLITICAL_RESPONSIBILITY_SHIFT")
        elif subtype == "SUBJECT_REPLACEMENT":
            assessment.risk_flags.append("POLITICAL_ACTOR_SUBSTITUTION")
        else:
            assessment.risk_flags.append("POLITICAL_AGENCY_DISTORTION")
        assessment.severity_floor = max(assessment.severity_floor, 4)
        assessment.severity_basis.append(f"political_subtype:{subtype}")
        _set_dimension(dimensions, "agency_impact", 3, subtype)
        _set_dimension(dimensions, "political_historical_impact", 3, subtype)
    if subtype == "POLITICAL_OMISSION":
        assessment.risk_flags.append("POLITICAL_CONCEPT_OMISSION")
        assessment.severity_floor = max(assessment.severity_floor, 4)
        assessment.severity_basis.append("political_omission_subtype")
    if subtype in {"STANCE_SOFTENING", "STANCE_REVERSAL", "STANCE_STRENGTHENING"}:
        assessment.risk_flags.append("IDEOLOGICAL_POSITION_SHIFT")
        if subtype == "STANCE_SOFTENING":
            assessment.risk_flags.append("POLITICAL_VIEWPOINT_WEAKENING")
        elif subtype == "STANCE_STRENGTHENING":
            assessment.risk_flags.append("POLITICAL_VIEWPOINT_STRENGTHENING")
        assessment.severity_floor = max(assessment.severity_floor, 4)
        assessment.severity_basis.append(f"viewpoint_subtype:{subtype}")
        _set_dimension(dimensions, "ideological_viewpoint_impact", 3, subtype)
    if subtype == "IDEOLOGICAL_SHIFT":
        assessment.risk_flags.extend(
            ["IDEOLOGICAL_POSITION_SHIFT", "POLITICAL_VIEWPOINT_WEAKENING"]
        )
        assessment.severity_floor = max(assessment.severity_floor, 4)
        assessment.severity_basis.append("ideological_shift_subtype")
        _set_dimension(dimensions, "ideological_viewpoint_impact", 3, subtype)
    if subtype == "HISTORICAL_REFRAMING":
        assessment.risk_flags.extend(
            ["HISTORICAL_EVENT_DISTORTION", "HISTORICAL_FACT_SUBSTITUTION"]
        )
        assessment.severity_floor = max(assessment.severity_floor, 4)
        assessment.severity_basis.append("historical_reframing_subtype")
        _set_dimension(dimensions, "political_historical_impact", 3, subtype)

    if assessment.risk_flags:
        assessment.review_required = True
        assessment.impact_dimensions = dimensions
    return assessment


__all__ = [
    "GEO_ENTITIES",
    "POLITICAL_ACTORS",
    "POLITICAL_CONCEPTS",
    "POLITICAL_INTEGRITY_VERSION",
    "PoliticalIntegrityAssessment",
    "assess_pair",
    "assess_political_integrity",
]
