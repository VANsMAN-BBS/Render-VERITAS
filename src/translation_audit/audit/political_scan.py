"""Offline political/geopolitical scans, entity registry and pattern aggregation.

All functions operate on read-only extracted/aligned data and produce candidate
records. They never write to the project database or historical Issues.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .political_semantics import (
    GEO_ENTITIES,
    POLITICAL_CONCEPTS,
    assess_pair,
    _merge_entity_mentions,
)

SCAN_VERSION = "POLITICAL_SCAN_V1"


@dataclass
class PoliticalCandidate:
    candidate_id: str
    chapter_id: str
    alignment_id: str
    source_paragraph_ids: list[str]
    target_paragraph_ids: list[str]
    source_excerpt: str
    target_excerpt: str
    risk_flags: list[str]
    severity_floor: int
    severity_range: list[int]
    confidence: float
    detection_method: str
    review_reason: str
    concepts: list[dict[str, Any]] = field(default_factory=list)
    entities: list[dict[str, Any]] = field(default_factory=list)
    actors: list[dict[str, Any]] = field(default_factory=list)
    issue_id: str | None = None
    dimensions: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "issue_id": self.issue_id,
            "chapter_id": self.chapter_id,
            "alignment_id": self.alignment_id,
            "source_paragraph_ids": list(self.source_paragraph_ids),
            "target_paragraph_ids": list(self.target_paragraph_ids),
            "source_excerpt": self.source_excerpt,
            "target_excerpt": self.target_excerpt,
            "risk_flags": list(dict.fromkeys(self.risk_flags)),
            "severity_floor": self.severity_floor,
            "severity_range": self.severity_range,
            "confidence": round(float(self.confidence), 4),
            "detection_method": self.detection_method,
            "review_reason": self.review_reason,
            "concepts": self.concepts,
            "entities": self.entities,
            "actors": self.actors,
            "dimensions": self.dimensions,
        }


def _id(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def _excerpt(value: str, limit: int = 320) -> str:
    text = " ".join((value or "").split())
    return text[:limit]


def _candidate_from_assessment(
    *,
    chapter_id: str,
    alignment_id: str,
    source_ids: list[str],
    target_ids: list[str],
    source_text: str,
    target_text: str,
    assessment: Any,
    issue_id: str | None = None,
) -> PoliticalCandidate | None:
    if not assessment.risk_flags:
        return None
    source_excerpt = _excerpt(
        (assessment.concepts[0].get("source_excerpt") if assessment.concepts else "")
        or (assessment.entities[0].get("source_excerpt") if assessment.entities else "")
        or source_text
    )
    target_excerpt = _excerpt(
        (assessment.concepts[0].get("target_excerpt") if assessment.concepts else "")
        or (assessment.entities[0].get("target_excerpt") if assessment.entities else "")
        or target_text
    )
    floor = max(0, min(5, int(assessment.severity_floor or 0)))
    severity_range = [floor, floor] if floor >= 4 else [max(2, floor), min(5, floor + 1)]
    confidence = 0.9 if floor >= 4 else 0.72
    key = f"{chapter_id}|{alignment_id}|{source_ids}|{target_ids}|{'|'.join(sorted(assessment.risk_flags))}|{issue_id or ''}"
    return PoliticalCandidate(
        candidate_id=_id("POL", key),
        chapter_id=chapter_id,
        alignment_id=alignment_id,
        source_paragraph_ids=source_ids,
        target_paragraph_ids=target_ids,
        source_excerpt=source_excerpt,
        target_excerpt=target_excerpt,
        risk_flags=list(dict.fromkeys(assessment.risk_flags)),
        severity_floor=floor,
        severity_range=severity_range,
        confidence=confidence,
        detection_method="LEXICON_CONCEPT_ENTITY_ACTOR_V1",
        review_reason=(
            "Political concept/entity/actor evidence requires human confirmation; "
            "the candidate is not a confirmed translation error."
        ),
        concepts=list(assessment.concepts),
        entities=list(assessment.entities),
        actors=list(assessment.actors),
        issue_id=issue_id,
        dimensions=assessment.impact_dimensions,
    )


def scan_alignment_groups(
    chapter_id: str,
    groups: Iterable[Mapping[str, Any]],
    source_paragraphs: Mapping[str, Mapping[str, Any]],
    target_paragraphs: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for group in groups:
        source_ids = list(group.get("source_paragraph_ids") or [])
        target_ids = list(group.get("target_paragraph_ids") or [])
        if not source_ids or not target_ids:
            continue
        source_text = "\n".join(
            str(source_paragraphs[pid].get("normalized_text") or source_paragraphs[pid].get("text") or "")
            for pid in source_ids
            if pid in source_paragraphs
        )
        target_text = "\n".join(
            str(target_paragraphs[pid].get("normalized_text") or target_paragraphs[pid].get("text") or "")
            for pid in target_ids
            if pid in target_paragraphs
        )
        if not source_text or not target_text:
            continue
        assessment = assess_pair(source_text, target_text)
        candidate = _candidate_from_assessment(
            chapter_id=chapter_id,
            alignment_id=str(group.get("alignment_id") or ""),
            source_ids=source_ids,
            target_ids=target_ids,
            source_text=source_text,
            target_text=target_text,
            assessment=assessment,
        )
        if candidate is not None:
            candidates.append(candidate.to_dict())
    return candidates


def build_entity_registry(
    source_paragraphs: Mapping[str, Mapping[str, Any]],
    target_paragraphs: Mapping[str, Mapping[str, Any]],
    *,
    project_id: str,
) -> dict[str, Any]:
    registry: dict[str, dict[str, Any]] = {}
    for entity_id, definition in GEO_ENTITIES.items():
        registry[entity_id] = {
            "entity_id": entity_id,
            "canonical_source_name": definition["canonical"],
            "entity_type": definition["type"],
            "source_aliases": list(definition["source"]),
            "target_aliases": list(definition["target"]),
            "known_translations": list(definition["target"]),
            "context_description": definition.get("context", ""),
            "first_seen_location": None,
            "source_evidence": [],
            "target_evidence": [],
            "occurrence_count_source": 0,
            "occurrence_count_target": 0,
            "confidence": 0.0,
            "review_status": "UNRESOLVED",
            "chapters": [],
        }

    for side, paragraphs, key in (
        ("source", source_paragraphs, "source_evidence"),
        ("target", target_paragraphs, "target_evidence"),
    ):
        for pid, paragraph in paragraphs.items():
            text = str(paragraph.get("normalized_text") or paragraph.get("text") or "")
            if not text:
                continue
            mentions = _merge_entity_mentions(text, side=side)
            for entity_id, matches in mentions.items():
                item = registry[entity_id]
                start, end, alias = matches[0]
                item[f"occurrence_count_{side}"] += len(matches)
                chapter_id = paragraph.get("chapter_id")
                if chapter_id and chapter_id not in item["chapters"]:
                    item["chapters"].append(chapter_id)
                if item["first_seen_location"] is None:
                    item["first_seen_location"] = {
                        "side": side,
                        "paragraph_id": pid,
                        "chapter_id": chapter_id,
                        "alias": alias,
                    }
                evidence = {
                    "side": side,
                    "paragraph_id": pid,
                    "chapter_id": chapter_id,
                    "alias": alias,
                    "excerpt": _excerpt(text[max(0, start - 80) : end + 80], 220),
                }
                if len(item[key]) < 8:
                    item[key].append(evidence)

    entities = []
    for item in registry.values():
        source_count = item["occurrence_count_source"]
        target_count = item["occurrence_count_target"]
        if source_count == 0 and target_count == 0:
            continue
        item["confidence"] = round(min(0.95, 0.45 + 0.05 * min(10, source_count + target_count)), 4)
        item["review_status"] = (
            "OBSERVED_BOTH_SIDES"
            if source_count and target_count
            else "OBSERVED_ONE_SIDE"
        )
        entities.append(item)
    entities.sort(key=lambda item: (-item["occurrence_count_source"], item["entity_id"]))
    return {
        "schema_version": "1.0.0",
        "project_id": project_id,
        "registry_version": SCAN_VERSION,
        "generated_from": "read-only extracted source/target paragraphs",
        "entities": entities,
    }


def detect_patterns(
    candidates: Iterable[Mapping[str, Any]],
    *,
    min_occurrences: int = 2,
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, ...], list[Mapping[str, Any]]] = {}
    for candidate in candidates:
        flags = set(candidate.get("risk_flags") or [])
        entities = candidate.get("entities") or []
        concepts = candidate.get("concepts") or []
        actors = candidate.get("actors") or []
        keys: list[tuple[str, ...]] = []
        for entity in entities:
            if entity.get("kind") == "SUBSTITUTION":
                keys.append(
                    (
                        "ENTITY_SUBSTITUTION",
                        str(entity.get("entity_id")),
                        ",".join(entity.get("target_entities") or []),
                    )
                )
            elif entity.get("kind") == "OMISSION":
                keys.append(("ENTITY_OMISSION", str(entity.get("entity_id"))))
        for concept in concepts:
            if "POLITICAL_CONCEPT_GENERALIZATION" in flags:
                keys.append(("CONCEPT_GENERALIZATION", str(concept.get("concept_id"))))
            elif "POLITICAL_CONCEPT_SUBSTITUTION" in flags:
                keys.append(("CONCEPT_SUBSTITUTION", str(concept.get("concept_id"))))
            elif "POLITICAL_CONCEPT_OMISSION" in flags:
                keys.append(("CONCEPT_OMISSION", str(concept.get("concept_id"))))
        for actor in actors:
            if actor.get("kind") == "SUBSTITUTION":
                keys.append(
                    (
                        "ACTOR_SUBSTITUTION",
                        str(actor.get("actor_id")),
                        ",".join(actor.get("target_actors") or []),
                    )
                )
        for key in keys:
            groups.setdefault(key, []).append(candidate)

    patterns = []
    for key, items in groups.items():
        if len(items) < min_occurrences:
            continue
        related_issues = sorted(
            {
                str(issue_id)
                for item in items
                for issue_id in (
                    [item.get("issue_id")] if item.get("issue_id") else []
                ) + list(item.get("related_issue_ids") or [])
                if issue_id
            }
        )
        related_alignments = sorted(
            {str(item.get("alignment_id")) for item in items if item.get("alignment_id")}
        )
        pattern_id = _id("PAT", "|".join(key))
        patterns.append(
            {
                "pattern_id": pattern_id,
                "pattern_type": key[0],
                "source_entity": key[1] if len(key) > 1 else None,
                "target_entities": key[2].split(",") if len(key) > 2 and key[2] else [],
                "occurrence_count": len(items),
                "related_issue_ids": related_issues,
                "related_alignment_group_ids": related_alignments,
                "directionality": "SOURCE_TO_TARGET",
                "evidence": [
                    {
                        "candidate_id": item.get("candidate_id"),
                        "issue_id": item.get("issue_id"),
                        "chapter_id": item.get("chapter_id"),
                        "alignment_id": item.get("alignment_id"),
                        "source_excerpt": item.get("source_excerpt"),
                        "target_excerpt": item.get("target_excerpt"),
                    }
                    for item in items[:12]
                ],
                "pattern_confidence": round(min(0.95, 0.55 + 0.05 * len(items)), 4),
                "review_status": "REVIEW_REQUIRED",
                "note": "Pattern record only; it does not create or replace Issues.",
            }
        )
    patterns.sort(key=lambda item: (-item["occurrence_count"], item["pattern_id"]))
    return patterns


__all__ = [
    "PoliticalCandidate",
    "SCAN_VERSION",
    "build_entity_registry",
    "detect_patterns",
    "scan_alignment_groups",
]
