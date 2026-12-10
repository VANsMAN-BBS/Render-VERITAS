"""Deterministic alignment integrity scanner (Stage 16F-pre Phase B).

The scanner is intentionally read-only. It builds an immutable snapshot from the
project's alignment, overlay and extraction files, scans that snapshot with
deterministic rules, and verifies the input digest before and after the scan.
It never edits alignment/overlay data and never calls a Provider.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import statistics
from collections import Counter, defaultdict
from typing import Any

from ..utils.paths import read_json
from ..services.runtime import RuntimeConfig


class IntegrityScanError(RuntimeError):
    code = "INTEGRITY_SCAN_ERROR"


class SnapshotMismatchError(IntegrityScanError):
    code = "SNAPSHOT_MISMATCH"


class StaleInputError(IntegrityScanError):
    code = "STALE_INPUT"


SCANNER_VERSION = "1.0.0"
CLASSIFICATIONS = (
    "HARD_INTEGRITY_ERROR",
    "STRUCTURAL_SUSPICION",
    "LOW_CONFIDENCE",
    "EXPECTED_UNRESOLVED",
)
LOW_CONFIDENCE_THRESHOLD = 0.62
BODY_NODE_TYPES = {"BODY_PARAGRAPH"}
HEADING_NODE_TYPES = {"SECTION_HEADING", "CHAPTER_TITLE"}

RULES = [
    {
        "rule_id": "HARD_DUPLICATE_OWNERSHIP",
        "classification": "HARD_INTEGRITY_ERROR",
        "description": "A source or target paragraph appears in more than one effective relation.",
    },
    {
        "rule_id": "HARD_CROSS_CHAPTER",
        "classification": "HARD_INTEGRITY_ERROR",
        "description": "A relation references a paragraph outside its chapter mapping.",
    },
    {
        "rule_id": "HARD_EMPTY_RELATION",
        "classification": "HARD_INTEGRITY_ERROR",
        "description": "A relation contains neither source nor target paragraphs.",
    },
    {
        "rule_id": "HARD_UNKNOWN_PARAGRAPH",
        "classification": "HARD_INTEGRITY_ERROR",
        "description": "A relation references a paragraph ID absent from the extraction snapshot.",
    },
    {
        "rule_id": "HARD_CHAPTER_MAPPING_MISMATCH",
        "classification": "HARD_INTEGRITY_ERROR",
        "description": "A relation or chapter group disagrees with the semantic chapter mapping.",
    },
    {
        "rule_id": "HARD_STATUS_CARDINALITY_MISMATCH",
        "classification": "HARD_INTEGRITY_ERROR",
        "description": "UNMATCHED status contradicts the populated side, or a matched status has an empty side.",
    },
    {
        "rule_id": "HARD_PROVENANCE_MISMATCH",
        "classification": "HARD_INTEGRITY_ERROR",
        "description": "A relation references a different extraction set/version when provenance is present.",
    },
    {
        "rule_id": "UNCOVERED_BODY_PARAGRAPH",
        "classification": "STRUCTURAL_SUSPICION",
        "description": "A body paragraph appears in no effective relation. Treated as a reviewable alignment gap, not proof of omission.",
    },
    {
        "rule_id": "CONSECUTIVE_UNCOVERED_PARAGRAPHS",
        "classification": "STRUCTURAL_SUSPICION",
        "description": "Two or more consecutive body paragraphs appear in no effective relation.",
    },
    {
        "rule_id": "LOCAL_ORDER_INVERSION",
        "classification": "STRUCTURAL_SUSPICION",
        "description": "Target ordinal order regresses relative to source order for adjacent 1:1 body relations.",
    },
    {
        "rule_id": "ORDER_JUMP",
        "classification": "STRUCTURAL_SUSPICION",
        "description": "A large target/source ordinal gap difference between adjacent 1:1 body relations.",
    },
    {
        "rule_id": "CASCADE_SUSPICION",
        "classification": "STRUCTURAL_SUSPICION",
        "description": "A sustained ordinal-offset shift across adjacent 1:1 body relations, consistent with a local cascade.",
    },
    {
        "rule_id": "CONTEXT_DISCONTINUITY",
        "classification": "STRUCTURAL_SUSPICION",
        "description": "A 1:1 relation's ordinal offset is a local outlier versus nearby relations.",
    },
    {
        "rule_id": "ABNORMAL_GROUPING",
        "classification": "STRUCTURAL_SUSPICION",
        "description": "A 1:N/N:1 relation has non-contiguous paragraphs, extreme length ratio, or a very large fan-out.",
    },
    {
        "rule_id": "LOW_CONFIDENCE_RELATION",
        "classification": "LOW_CONFIDENCE",
        "description": "A matched relation has confidence below the Stage 16D low-confidence threshold (0.62).",
    },
    {
        "rule_id": "EXPECTED_UNRESOLVED",
        "classification": "EXPECTED_UNRESOLVED",
        "description": "An explicit UNRESOLVED/UNMATCHED relation or a relation with an empty side; retained, not an error.",
    },
]


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: pathlib.Path) -> str:
    return _sha_bytes(path.read_bytes())


def _effective_type(relation: dict[str, Any]) -> str:
    source = list(relation.get("source_paragraph_ids") or [])
    target = list(relation.get("target_paragraph_ids") or [])
    status = relation.get("status")
    if status == "UNRESOLVED":
        return "UNRESOLVED"
    if not target:
        return "UNMATCHED_SOURCE"
    if not source:
        return "UNMATCHED_TARGET"
    if len(source) == 1 and len(target) == 1:
        return "ONE_TO_ONE"
    if len(source) == 1:
        return "ONE_TO_MANY"
    if len(target) == 1:
        return "MANY_TO_ONE"
    return "MANY_TO_MANY"


def _normalize_relation(
    item: dict[str, Any], chapter_id: str, chapter_mapping_id: str
) -> dict[str, Any]:
    return {
        "alignment_id": item["alignment_id"],
        "chapter_id": chapter_id,
        "chapter_mapping_id": chapter_mapping_id,
        "source_paragraph_ids": list(item.get("source_paragraph_ids") or []),
        "target_paragraph_ids": list(item.get("target_paragraph_ids") or []),
        "status": item.get("status") or "LOW",
        "alignment_type": _effective_type(item),
        "confidence": float(item.get("confidence") or 0.0),
        "origin": item.get("origin") or "RULE",
        "locked": bool(item.get("locked", False)),
        "method": item.get("method"),
        "rationale": item.get("rationale"),
        "extraction_set_id": item.get("extraction_set_id"),
        "source_extraction_version_id": item.get("source_extraction_version_id"),
        "target_extraction_version_id": item.get("target_extraction_version_id"),
    }


def _paragraph_record(paragraph: dict[str, Any], side: str, chapter_id: str) -> dict[str, Any]:
    text = paragraph.get("normalized_text") or paragraph.get("raw_text") or ""
    text_sha = paragraph.get("text_sha256")
    if not text_sha:
        text_sha = _sha_bytes(text.encode("utf-8"))
    return {
        "paragraph_id": paragraph["paragraph_id"],
        "side": side,
        "chapter_id": chapter_id,
        "ordinal": int(paragraph.get("ordinal") or 0),
        "node_type": paragraph.get("node_type") or "BODY_PARAGRAPH",
        "char_len": len(text),
        "text_excerpt": text[:240],
        "text_sha256": text_sha,
    }


def _file_hashes(project_dir: pathlib.Path) -> dict[str, dict[str, Any]]:
    alignment = project_dir / "alignment"
    extracted = project_dir / "extracted"
    paths: list[pathlib.Path] = []
    for path in [
        alignment / "chapters.json",
        alignment / "alignment_stats.json",
        alignment / "alignment_manifest.json",
        alignment / "restoration_provenance.json",
        alignment / "overlay" / "manual.json",
        extracted / "source.json",
        extracted / "target.json",
    ]:
        if path.is_file():
            paths.append(path)
    paths.extend(sorted((alignment / "paragraphs").glob("*.json")))
    paths.extend(sorted((extracted / "versions").glob("*/*/extraction.json")))
    result = {}
    for path in sorted(set(paths)):
        result[str(path.relative_to(project_dir)).replace("\\", "/")] = {
            "sha256": _sha_file(path),
            "size_bytes": path.stat().st_size,
        }
    return result


def build_project_snapshot(
    runtime: RuntimeConfig,
    project_id: str,
    expected_snapshot_id: str | None = None,
) -> dict[str, Any]:
    project_dir = runtime.project_dir(project_id)
    alignment_dir = project_dir / "alignment"
    chapters_path = alignment_dir / "chapters.json"
    if not chapters_path.is_file():
        raise IntegrityScanError("alignment/chapters.json is missing")
    chapters_payload = read_json(chapters_path)
    groups = list(chapters_payload.get("groups") or [])
    overlay_path = alignment_dir / "overlay" / "manual.json"
    overlay = read_json(overlay_path) if overlay_path.is_file() else {"version": 0, "chapters": {}, "history": []}
    provenance_path = alignment_dir / "restoration_provenance.json"
    provenance = read_json(provenance_path) if provenance_path.is_file() else {}
    manifest_path = alignment_dir / "alignment_manifest.json"
    manifest = read_json(manifest_path) if manifest_path.is_file() else {}

    extraction = {}
    for side in ("source", "target"):
        path = project_dir / "extracted" / f"{side}.json"
        if not path.is_file():
            raise IntegrityScanError(f"extracted/{side}.json is missing")
        extraction[side] = read_json(path)

    paragraphs: dict[str, dict[str, Any]] = {}
    for side in ("source", "target"):
        for chapter in extraction[side].get("chapters") or []:
            for paragraph in chapter.get("paragraphs") or []:
                record = _paragraph_record(paragraph, side, chapter["chapter_id"])
                paragraphs[record["paragraph_id"]] = record

    relations: list[dict[str, Any]] = []
    base_by_chapter: dict[str, list[dict[str, Any]]] = {}
    for group in groups:
        chapter_id = group["chapter_id"]
        paragraph_path = alignment_dir / "paragraphs" / f"{chapter_id}.json"
        base_relations = []
        if paragraph_path.is_file():
            payload = read_json(paragraph_path)
            base_relations = [
                _normalize_relation(item, chapter_id, group["chapter_mapping_id"])
                for item in payload.get("groups") or []
            ]
        base_by_chapter[chapter_id] = base_relations
        if chapter_id in (overlay.get("chapters") or {}):
            overlay_relations = [
                _normalize_relation(item, chapter_id, group["chapter_mapping_id"])
                for item in overlay["chapters"][chapter_id].get("relations") or []
            ]
        else:
            overlay_relations = base_relations
        relations.extend(overlay_relations)

    semantic_entries = [
        {
            "alignment_id": item["alignment_id"],
            "chapter_mapping_id": item["chapter_mapping_id"],
            "source_paragraph_ids": item["source_paragraph_ids"],
            "target_paragraph_ids": item["target_paragraph_ids"],
            "alignment_type": item["alignment_type"],
            "status": item["status"],
        }
        for item in sorted(relations, key=lambda value: value["alignment_id"])
    ]
    semantic_hash = _sha_bytes(_canonical(semantic_entries).encode("utf-8"))
    source_snapshot_id = provenance.get("source_snapshot_id")
    snapshot_id = "ALSNAP_" + _sha_bytes(
        _canonical(
            {
                "new_project_id": project_id,
                "source_snapshot_id": source_snapshot_id,
                "relation_semantic_hash": semantic_hash,
            }
        ).encode("utf-8")
    )[:16]
    if expected_snapshot_id and snapshot_id != expected_snapshot_id:
        raise SnapshotMismatchError(
            f"snapshot mismatch: computed {snapshot_id}, expected {expected_snapshot_id}"
        )

    file_hashes = _file_hashes(project_dir)
    set_id = manifest.get("extraction_set_id") or provenance.get("extraction_set_id")
    source_version_id = manifest.get("source_extraction_version_id")
    target_version_id = manifest.get("target_extraction_version_id")
    input_digest = _sha_bytes(
        _canonical(
            {
                "project_id": project_id,
                "snapshot_id": snapshot_id,
                "source_snapshot_id": source_snapshot_id,
                "overlay_version": overlay.get("version", 0),
                "extraction_set_id": set_id,
                "source_extraction_version_id": source_version_id,
                "target_extraction_version_id": target_version_id,
                "relation_semantic_hash": semantic_hash,
                "file_hashes": file_hashes,
            }
        ).encode("utf-8")
    )
    manual_relations = [
        item
        for item in relations
        if item["origin"] in {"MANUAL", "AI_ACCEPTED"} or item["locked"]
    ]
    return {
        "schema_version": "1.0.0",
        "scanner_version": SCANNER_VERSION,
        "project_id": project_id,
        "snapshot_id": snapshot_id,
        "source_snapshot_id": source_snapshot_id,
        "relation_semantic_hash": semantic_hash,
        "overlay_version": overlay.get("version", 0),
        "extraction_set_id": set_id,
        "source_extraction_version_id": source_version_id,
        "target_extraction_version_id": target_version_id,
        "chapter_count": len(groups),
        "chapters": [
            {
                "chapter_id": group["chapter_id"],
                "chapter_mapping_id": group["chapter_mapping_id"],
                "source_chapter_ids": list(group["source_chapter_ids"]),
                "target_chapter_ids": list(group["target_chapter_ids"]),
                "overlay_applied": group["chapter_id"] in (overlay.get("chapters") or {}),
            }
            for group in groups
        ],
        "paragraphs": paragraphs,
        "relations": relations,
        "manual_relations": [
            {
                "alignment_id": item["alignment_id"],
                "chapter_id": item["chapter_id"],
                "chapter_mapping_id": item["chapter_mapping_id"],
                "source_paragraph_ids": item["source_paragraph_ids"],
                "target_paragraph_ids": item["target_paragraph_ids"],
                "status": item["status"],
                "alignment_type": item["alignment_type"],
                "locked": item["locked"],
                "origin": item["origin"],
            }
            for item in sorted(manual_relations, key=lambda value: value["alignment_id"])
        ],
        "file_hashes": file_hashes,
        "input_digest": input_digest,
        "paragraph_count": len(paragraphs),
        "relation_count": len(relations),
        "base_by_chapter": base_by_chapter,
    }


def _source_ordinals(relation: dict[str, Any], paragraphs: dict[str, dict[str, Any]]) -> list[int]:
    return [paragraphs[pid]["ordinal"] for pid in relation["source_paragraph_ids"] if pid in paragraphs]


def _target_ordinals(relation: dict[str, Any], paragraphs: dict[str, dict[str, Any]]) -> list[int]:
    return [paragraphs[pid]["ordinal"] for pid in relation["target_paragraph_ids"] if pid in paragraphs]


def _chars(ids: list[str], paragraphs: dict[str, dict[str, Any]]) -> int:
    return sum(paragraphs[pid]["char_len"] for pid in ids if pid in paragraphs)


def _is_body_relation(relation: dict[str, Any], paragraphs: dict[str, dict[str, Any]]) -> bool:
    ids = relation["source_paragraph_ids"] + relation["target_paragraph_ids"]
    if not ids:
        return False
    return all(
        paragraphs.get(pid, {}).get("node_type") in BODY_NODE_TYPES for pid in ids
    )


def _excerpts(ids: list[str], paragraphs: dict[str, dict[str, Any]], limit: int = 2) -> list[dict[str, Any]]:
    return [
        {
            "paragraph_id": pid,
            "ordinal": paragraphs[pid]["ordinal"],
            "node_type": paragraphs[pid]["node_type"],
            "text_excerpt": paragraphs[pid]["text_excerpt"],
        }
        for pid in ids[:limit]
        if pid in paragraphs
    ]


def scan_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    paragraphs = snapshot["paragraphs"]
    chapters = snapshot["chapters"]
    relations = snapshot["relations"]
    chapter_by_id = {item["chapter_id"]: item for item in chapters}

    def chapter_for_paragraph(pid: str) -> dict[str, Any]:
        chapter_id = pid.rsplit("_P", 1)[0]
        for item in chapters:
            if chapter_id in item["source_chapter_ids"] or chapter_id in item["target_chapter_ids"]:
                return item
        return {}

    anomalies: list[dict[str, Any]] = []
    seen_anomaly_ids: set[str] = set()

    def add_anomaly(
        *,
        rule: str,
        classification: str,
        anomaly_type: str,
        severity: str,
        confidence: float,
        chapter_id: str | None,
        chapter_mapping_id: str | None,
        source_ids: list[str],
        target_ids: list[str],
        alignment_ids: list[str],
        evidence: dict[str, Any],
        left_context_ids: list[str] | None = None,
        right_context_ids: list[str] | None = None,
        manual_protected: bool = False,
    ) -> str:
        key = {
            "rule": rule,
            "classification": classification,
            "chapter_id": chapter_id,
            "source": sorted(source_ids),
            "target": sorted(target_ids),
            "alignments": sorted(alignment_ids),
        }
        anomaly_id = "ANOM_" + _sha_bytes(_canonical(key).encode("utf-8"))[:16]
        if anomaly_id in seen_anomaly_ids:
            return anomaly_id
        seen_anomaly_ids.add(anomaly_id)
        if (not left_context_ids or not right_context_ids) and alignment_ids:
            chapter_relations = sorted(
                [item for item in relations if item["chapter_id"] == chapter_id],
                key=lambda item: (
                    min(_source_ordinals(item, paragraphs) or [10**9]),
                    min(_target_ordinals(item, paragraphs) or [10**9]),
                    item["alignment_id"],
                ),
            )
            positions = [
                index
                for index, item in enumerate(chapter_relations)
                if item["alignment_id"] in set(alignment_ids)
            ]
            if positions:
                left_relations = chapter_relations[max(0, min(positions) - 2): min(positions)]
                right_relations = chapter_relations[max(positions) + 1: max(positions) + 3]
                if not left_context_ids:
                    left_context_ids = [
                        pid
                        for item in left_relations
                        for pid in item["source_paragraph_ids"] + item["target_paragraph_ids"]
                    ]
                if not right_context_ids:
                    right_context_ids = [
                        pid
                        for item in right_relations
                        for pid in item["source_paragraph_ids"] + item["target_paragraph_ids"]
                    ]
        anomalies.append(
            {
                "anomaly_id": anomaly_id,
                "project_id": snapshot["project_id"],
                "snapshot_id": snapshot["snapshot_id"],
                "overlay_version": snapshot["overlay_version"],
                "source_extraction_version_id": snapshot["source_extraction_version_id"],
                "target_extraction_version_id": snapshot["target_extraction_version_id"],
                "chapter_id": chapter_id,
                "chapter_mapping_id": chapter_mapping_id,
                "anomaly_type": anomaly_type,
                "classification": classification,
                "severity": severity,
                "confidence": round(float(confidence), 6),
                "source_paragraph_ids": list(source_ids),
                "target_paragraph_ids": list(target_ids),
                "related_alignment_ids": list(alignment_ids),
                "left_context_ids": list(left_context_ids or []),
                "right_context_ids": list(right_context_ids or []),
                "detection_rule": rule,
                "evidence": evidence,
                "status": "OPEN",
                "manual_protected": manual_protected,
            }
        )
        return anomaly_id

    # ---------------------------------------------------------------- hard rules
    source_owner: dict[str, list[str]] = defaultdict(list)
    target_owner: dict[str, list[str]] = defaultdict(list)
    for relation in relations:
        for pid in relation["source_paragraph_ids"]:
            source_owner[pid].append(relation["alignment_id"])
        for pid in relation["target_paragraph_ids"]:
            target_owner[pid].append(relation["alignment_id"])

    for pid, owners in sorted(source_owner.items()):
        if len(owners) > 1:
            chapter = chapter_for_paragraph(pid)
            add_anomaly(
                rule="HARD_DUPLICATE_OWNERSHIP",
                classification="HARD_INTEGRITY_ERROR",
                anomaly_type="DUPLICATE_SOURCE_OWNERSHIP",
                severity="HIGH",
                confidence=1.0,
                chapter_id=chapter.get("chapter_id"),
                chapter_mapping_id=chapter.get("chapter_mapping_id"),
                source_ids=[pid],
                target_ids=[],
                alignment_ids=owners,
                evidence={"owners": owners, "side": "source"},
            )
    for pid, owners in sorted(target_owner.items()):
        if len(owners) > 1:
            chapter = chapter_for_paragraph(pid)
            add_anomaly(
                rule="HARD_DUPLICATE_OWNERSHIP",
                classification="HARD_INTEGRITY_ERROR",
                anomaly_type="DUPLICATE_TARGET_OWNERSHIP",
                severity="HIGH",
                confidence=1.0,
                chapter_id=chapter.get("chapter_id"),
                chapter_mapping_id=chapter.get("chapter_mapping_id"),
                source_ids=[],
                target_ids=[pid],
                alignment_ids=owners,
                evidence={"owners": owners, "side": "target"},
            )

    for relation in relations:
        chapter = chapter_by_id.get(relation["chapter_id"], {})
        expected_mapping = chapter.get("chapter_mapping_id")
        manual = relation["origin"] in {"MANUAL", "AI_ACCEPTED"} or relation["locked"]
        if relation["chapter_mapping_id"] != expected_mapping:
            add_anomaly(
                rule="HARD_CHAPTER_MAPPING_MISMATCH",
                classification="HARD_INTEGRITY_ERROR",
                anomaly_type="CHAPTER_MAPPING_MISMATCH",
                severity="HIGH",
                confidence=1.0,
                chapter_id=relation["chapter_id"],
                chapter_mapping_id=relation["chapter_mapping_id"],
                source_ids=relation["source_paragraph_ids"],
                target_ids=relation["target_paragraph_ids"],
                alignment_ids=[relation["alignment_id"]],
                evidence={
                    "expected_mapping_id": expected_mapping,
                    "actual_mapping_id": relation["chapter_mapping_id"],
                },
                manual_protected=manual,
            )
        if not relation["source_paragraph_ids"] and not relation["target_paragraph_ids"]:
            add_anomaly(
                rule="HARD_EMPTY_RELATION",
                classification="HARD_INTEGRITY_ERROR",
                anomaly_type="EMPTY_RELATION",
                severity="HIGH",
                confidence=1.0,
                chapter_id=relation["chapter_id"],
                chapter_mapping_id=relation["chapter_mapping_id"],
                source_ids=[],
                target_ids=[],
                alignment_ids=[relation["alignment_id"]],
                evidence={"status": relation["status"]},
                manual_protected=manual,
            )
        for pid in relation["source_paragraph_ids"] + relation["target_paragraph_ids"]:
            if pid not in paragraphs:
                add_anomaly(
                    rule="HARD_UNKNOWN_PARAGRAPH",
                    classification="HARD_INTEGRITY_ERROR",
                    anomaly_type="UNKNOWN_PARAGRAPH",
                    severity="HIGH",
                    confidence=1.0,
                    chapter_id=relation["chapter_id"],
                    chapter_mapping_id=relation["chapter_mapping_id"],
                    source_ids=[pid] if pid.startswith("S_") else [],
                    target_ids=[pid] if pid.startswith("T_") else [],
                    alignment_ids=[relation["alignment_id"]],
                    evidence={"unknown_paragraph_id": pid},
                    manual_protected=manual,
                )
        source_chapters = {pid.rsplit("_P", 1)[0] for pid in relation["source_paragraph_ids"]}
        target_chapters = {pid.rsplit("_P", 1)[0] for pid in relation["target_paragraph_ids"]}
        if source_chapters - set(chapter.get("source_chapter_ids") or []):
            add_anomaly(
                rule="HARD_CROSS_CHAPTER",
                classification="HARD_INTEGRITY_ERROR",
                anomaly_type="CROSS_CHAPTER_SOURCE",
                severity="HIGH",
                confidence=1.0,
                chapter_id=relation["chapter_id"],
                chapter_mapping_id=relation["chapter_mapping_id"],
                source_ids=relation["source_paragraph_ids"],
                target_ids=[],
                alignment_ids=[relation["alignment_id"]],
                evidence={
                    "unexpected_source_chapters": sorted(source_chapters - set(chapter.get("source_chapter_ids") or [])),
                    "expected_source_chapters": chapter.get("source_chapter_ids"),
                },
                manual_protected=manual,
            )
        if target_chapters - set(chapter.get("target_chapter_ids") or []):
            add_anomaly(
                rule="HARD_CROSS_CHAPTER",
                classification="HARD_INTEGRITY_ERROR",
                anomaly_type="CROSS_CHAPTER_TARGET",
                severity="HIGH",
                confidence=1.0,
                chapter_id=relation["chapter_id"],
                chapter_mapping_id=relation["chapter_mapping_id"],
                source_ids=[],
                target_ids=relation["target_paragraph_ids"],
                alignment_ids=[relation["alignment_id"]],
                evidence={
                    "unexpected_target_chapters": sorted(target_chapters - set(chapter.get("target_chapter_ids") or [])),
                    "expected_target_chapters": chapter.get("target_chapter_ids"),
                },
                manual_protected=manual,
            )
        if relation["status"] == "UNMATCHED_SOURCE" and relation["target_paragraph_ids"]:
            add_anomaly(
                rule="HARD_STATUS_CARDINALITY_MISMATCH",
                classification="HARD_INTEGRITY_ERROR",
                anomaly_type="STATUS_CARDINALITY_MISMATCH",
                severity="HIGH",
                confidence=1.0,
                chapter_id=relation["chapter_id"],
                chapter_mapping_id=relation["chapter_mapping_id"],
                source_ids=relation["source_paragraph_ids"],
                target_ids=relation["target_paragraph_ids"],
                alignment_ids=[relation["alignment_id"]],
                evidence={"status": relation["status"], "target_count": len(relation["target_paragraph_ids"])},
                manual_protected=manual,
            )
        if relation["status"] == "UNMATCHED_TARGET" and relation["source_paragraph_ids"]:
            add_anomaly(
                rule="HARD_STATUS_CARDINALITY_MISMATCH",
                classification="HARD_INTEGRITY_ERROR",
                anomaly_type="STATUS_CARDINALITY_MISMATCH",
                severity="HIGH",
                confidence=1.0,
                chapter_id=relation["chapter_id"],
                chapter_mapping_id=relation["chapter_mapping_id"],
                source_ids=relation["source_paragraph_ids"],
                target_ids=relation["target_paragraph_ids"],
                alignment_ids=[relation["alignment_id"]],
                evidence={"status": relation["status"], "source_count": len(relation["source_paragraph_ids"])},
                manual_protected=manual,
            )
        for field, expected in (
            ("extraction_set_id", snapshot["extraction_set_id"]),
            ("source_extraction_version_id", snapshot["source_extraction_version_id"]),
            ("target_extraction_version_id", snapshot["target_extraction_version_id"]),
        ):
            actual = relation.get(field)
            if actual and expected and actual != expected:
                add_anomaly(
                    rule="HARD_PROVENANCE_MISMATCH",
                    classification="HARD_INTEGRITY_ERROR",
                    anomaly_type="PROVENANCE_MISMATCH",
                    severity="HIGH",
                    confidence=1.0,
                    chapter_id=relation["chapter_id"],
                    chapter_mapping_id=relation["chapter_mapping_id"],
                    source_ids=relation["source_paragraph_ids"],
                    target_ids=relation["target_paragraph_ids"],
                    alignment_ids=[relation["alignment_id"]],
                    evidence={"field": field, "expected": expected, "actual": actual},
                    manual_protected=manual,
                )

    # Chapter group integrity.
    seen_source_chapters: dict[str, str] = {}
    seen_target_chapters: dict[str, str] = {}
    for chapter in chapters:
        for cid in chapter["source_chapter_ids"]:
            if cid in seen_source_chapters:
                add_anomaly(
                    rule="HARD_CHAPTER_MAPPING_MISMATCH",
                    classification="HARD_INTEGRITY_ERROR",
                    anomaly_type="DUPLICATE_CHAPTER_MAPPING",
                    severity="HIGH",
                    confidence=1.0,
                    chapter_id=chapter["chapter_id"],
                    chapter_mapping_id=chapter["chapter_mapping_id"],
                    source_ids=[],
                    target_ids=[],
                    alignment_ids=[],
                    evidence={"chapter_id": cid, "used_by": [seen_source_chapters[cid], chapter["chapter_id"]]},
                )
            seen_source_chapters[cid] = chapter["chapter_id"]
        for cid in chapter["target_chapter_ids"]:
            if cid in seen_target_chapters:
                add_anomaly(
                    rule="HARD_CHAPTER_MAPPING_MISMATCH",
                    classification="HARD_INTEGRITY_ERROR",
                    anomaly_type="DUPLICATE_CHAPTER_MAPPING",
                    severity="HIGH",
                    confidence=1.0,
                    chapter_id=chapter["chapter_id"],
                    chapter_mapping_id=chapter["chapter_mapping_id"],
                    source_ids=[],
                    target_ids=[],
                    alignment_ids=[],
                    evidence={"chapter_id": cid, "used_by": [seen_target_chapters[cid], chapter["chapter_id"]]},
                )
            seen_target_chapters[cid] = chapter["chapter_id"]

    # ---------------------------------------------------------- uncovered body
    represented = set(source_owner) | set(target_owner)
    for chapter in chapters:
        for side, chapter_key, prefix in (
            ("source", "source_chapter_ids", "S_"),
            ("target", "target_chapter_ids", "T_"),
        ):
            expected = [
                paragraph
                for paragraph in paragraphs.values()
                if paragraph["side"] == side
                and paragraph["chapter_id"] in chapter[chapter_key]
                and paragraph["node_type"] in BODY_NODE_TYPES
            ]
            expected.sort(key=lambda item: (item["chapter_id"], item["ordinal"]))
            run: list[dict[str, Any]] = []
            runs: list[list[dict[str, Any]]] = []
            for paragraph in expected:
                if paragraph["paragraph_id"] not in represented:
                    run.append(paragraph)
                else:
                    if run:
                        runs.append(run)
                        run = []
            if run:
                runs.append(run)
            for uncovered in runs:
                ids = [item["paragraph_id"] for item in uncovered]
                ordinals = [item["ordinal"] for item in uncovered]
                left = [
                    item["paragraph_id"]
                    for item in expected
                    if item["ordinal"] < min(ordinals)
                ][-2:]
                right = [
                    item["paragraph_id"]
                    for item in expected
                    if item["ordinal"] > max(ordinals)
                ][:2]
                add_anomaly(
                    rule="CONSECUTIVE_UNCOVERED_PARAGRAPHS"
                    if len(ids) > 1
                    else "UNCOVERED_BODY_PARAGRAPH",
                    classification="STRUCTURAL_SUSPICION",
                    anomaly_type="CONSECUTIVE_UNCOVERED_PARAGRAPHS"
                    if len(ids) > 1
                    else "UNCOVERED_BODY_PARAGRAPH",
                    severity="HIGH" if len(ids) > 1 else "MEDIUM",
                    confidence=0.9,
                    chapter_id=chapter["chapter_id"],
                    chapter_mapping_id=chapter["chapter_mapping_id"],
                    source_ids=ids if side == "source" else [],
                    target_ids=ids if side == "target" else [],
                    alignment_ids=[],
                    evidence={
                        "side": side,
                        "count": len(ids),
                        "ordinals": ordinals,
                        "note": "Uncovered body paragraph(s) may be a translation omission or an alignment gap; not classified as a translation error.",
                    },
                    left_context_ids=left,
                    right_context_ids=right,
                )

    # ------------------------------------------------------ order and cascade
    body_relations = [item for item in relations if _is_body_relation(item, paragraphs)]
    by_chapter: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for relation in body_relations:
        by_chapter[relation["chapter_id"]].append(relation)

    def relation_bounds(relation: dict[str, Any]) -> tuple[int, int, int, int]:
        source = _source_ordinals(relation, paragraphs)
        target = _target_ordinals(relation, paragraphs)
        return min(source), max(source), min(target), max(target)

    cascade_ids: set[str] = set()
    for chapter_id, chapter_relations in sorted(by_chapter.items()):
        ordered = sorted(
            chapter_relations,
            key=lambda item: (
                min(_source_ordinals(item, paragraphs) or [10**9]),
                min(_target_ordinals(item, paragraphs) or [10**9]),
                item["alignment_id"],
            ),
        )
        ones = [
            item
            for item in ordered
            if item["alignment_type"] == "ONE_TO_ONE"
            and item["source_paragraph_ids"]
            and item["target_paragraph_ids"]
        ]
        ones_positions = [
            index
            for index, item in enumerate(ordered)
            if item["alignment_type"] == "ONE_TO_ONE"
            and item["source_paragraph_ids"]
            and item["target_paragraph_ids"]
        ]
        for previous, current in zip(ordered, ordered[1:]):
            if (
                previous["alignment_type"] != "ONE_TO_ONE"
                or current["alignment_type"] != "ONE_TO_ONE"
                or not previous["source_paragraph_ids"]
                or not previous["target_paragraph_ids"]
                or not current["source_paragraph_ids"]
                or not current["target_paragraph_ids"]
            ):
                continue
            p_src_min, p_src_max, p_tgt_min, p_tgt_max = relation_bounds(previous)
            c_src_min, c_src_max, c_tgt_min, c_tgt_max = relation_bounds(current)
            manual = current["origin"] in {"MANUAL", "AI_ACCEPTED"} or current["locked"]
            if c_tgt_min < p_tgt_min:
                add_anomaly(
                    rule="LOCAL_ORDER_INVERSION",
                    classification="STRUCTURAL_SUSPICION",
                    anomaly_type="LOCAL_ORDER_INVERSION",
                    severity="HIGH",
                    confidence=0.8,
                    chapter_id=chapter_id,
                    chapter_mapping_id=current["chapter_mapping_id"],
                    source_ids=current["source_paragraph_ids"],
                    target_ids=current["target_paragraph_ids"],
                    alignment_ids=[previous["alignment_id"], current["alignment_id"]],
                    evidence={
                        "previous_target_ordinal": p_tgt_min,
                        "current_target_ordinal": c_tgt_min,
                        "previous_source_ordinal": p_src_min,
                        "current_source_ordinal": c_src_min,
                    },
                    manual_protected=manual,
                )
            source_gap = c_src_min - p_src_max
            target_gap = c_tgt_min - p_tgt_max
            if (
                target_gap >= 3
                and target_gap - source_gap >= 3
                and source_gap <= 1
            ) or (
                source_gap >= 3
                and source_gap - target_gap >= 3
                and target_gap <= 1
            ):
                add_anomaly(
                    rule="ORDER_JUMP",
                    classification="STRUCTURAL_SUSPICION",
                    anomaly_type="ORDER_JUMP",
                    severity="MEDIUM",
                    confidence=0.65,
                    chapter_id=chapter_id,
                    chapter_mapping_id=current["chapter_mapping_id"],
                    source_ids=current["source_paragraph_ids"],
                    target_ids=current["target_paragraph_ids"],
                    alignment_ids=[previous["alignment_id"], current["alignment_id"]],
                    evidence={
                        "source_gap": source_gap,
                        "target_gap": target_gap,
                        "previous_source_ordinal": p_src_min,
                        "current_source_ordinal": c_src_min,
                        "previous_target_ordinal": p_tgt_min,
                        "current_target_ordinal": c_tgt_min,
                    },
                    manual_protected=manual,
                )

        # Cascade: two stable 1:1 deltas before and after a >=2 ordinal shift.
        delta = [
            (
                min(_target_ordinals(item, paragraphs))
                - min(_source_ordinals(item, paragraphs))
            )
            for item in ones
        ]
        for index in range(2, len(ones) - 1):
            positions = ones_positions[index - 2: index + 3]
            if len(positions) != 5 or positions != list(
                range(positions[0], positions[0] + 5)
            ):
                continue
            if (
                abs(delta[index] - delta[index - 1]) >= 2
                and delta[index - 2] == delta[index - 1]
                and delta[index] == delta[index + 1]
            ):
                window = ones[max(0, index - 2): min(len(ones), index + 3)]
                ids = [item["alignment_id"] for item in window]
                cascade_ids.update(ids)
                manual = any(
                    item["origin"] in {"MANUAL", "AI_ACCEPTED"} or item["locked"]
                    for item in window
                )
                add_anomaly(
                    rule="CASCADE_SUSPICION",
                    classification="STRUCTURAL_SUSPICION",
                    anomaly_type="CASCADE_SUSPICION",
                    severity="MEDIUM",
                    confidence=0.55,
                    chapter_id=chapter_id,
                    chapter_mapping_id=window[0]["chapter_mapping_id"],
                    source_ids=[
                        pid for item in window for pid in item["source_paragraph_ids"]
                    ],
                    target_ids=[
                        pid for item in window for pid in item["target_paragraph_ids"]
                    ],
                    alignment_ids=ids,
                    evidence={
                        "delta_before": delta[index - 1],
                        "delta_after": delta[index],
                        "window_alignment_ids": ids,
                        "source_ordinals": [
                            min(_source_ordinals(item, paragraphs)) for item in window
                        ],
                        "target_ordinals": [
                            min(_target_ordinals(item, paragraphs)) for item in window
                        ],
                        "note": "Sustained offset shift across adjacent 1:1 relations; a legitimate split/merge cannot be excluded without review.",
                    },
                    manual_protected=manual,
                )

        # Local offset outlier against nearby 1:1 relations.
        for index, relation in enumerate(ones):
            if relation["alignment_id"] in cascade_ids:
                continue
            neighbors = ones[max(0, index - 2): index] + ones[index + 1: index + 3]
            if len(neighbors) < 2:
                continue
            neighbor_deltas = [
                min(_target_ordinals(item, paragraphs))
                - min(_source_ordinals(item, paragraphs))
                for item in neighbors
            ]
            median_delta = statistics.median(neighbor_deltas)
            current_delta = (
                min(_target_ordinals(relation, paragraphs))
                - min(_source_ordinals(relation, paragraphs))
            )
            if abs(current_delta - median_delta) >= 3:
                manual = relation["origin"] in {"MANUAL", "AI_ACCEPTED"} or relation["locked"]
                add_anomaly(
                    rule="CONTEXT_DISCONTINUITY",
                    classification="STRUCTURAL_SUSPICION",
                    anomaly_type="CONTEXT_DISCONTINUITY",
                    severity="LOW",
                    confidence=0.55,
                    chapter_id=chapter_id,
                    chapter_mapping_id=relation["chapter_mapping_id"],
                    source_ids=relation["source_paragraph_ids"],
                    target_ids=relation["target_paragraph_ids"],
                    alignment_ids=[relation["alignment_id"]],
                    evidence={
                        "current_delta": current_delta,
                        "neighbor_median_delta": median_delta,
                        "neighbor_alignment_ids": [item["alignment_id"] for item in neighbors],
                    },
                    manual_protected=manual,
                )

    # -------------------------------------------------------- abnormal grouping
    for chapter_id, chapter_relations in sorted(by_chapter.items()):
        ratios = []
        for relation in chapter_relations:
            if relation["alignment_type"] == "ONE_TO_ONE":
                source_chars = _chars(relation["source_paragraph_ids"], paragraphs)
                target_chars = _chars(relation["target_paragraph_ids"], paragraphs)
                if source_chars > 0 and target_chars > 0:
                    ratios.append(target_chars / source_chars)
        median_ratio = statistics.median(ratios) if ratios else 0.35
        for relation in chapter_relations:
            source_ids = relation["source_paragraph_ids"]
            target_ids = relation["target_paragraph_ids"]
            if len(source_ids) <= 1 and len(target_ids) <= 1:
                continue
            manual = relation["origin"] in {"MANUAL", "AI_ACCEPTED"} or relation["locked"]
            source_ordinals = _source_ordinals(relation, paragraphs)
            target_ordinals = _target_ordinals(relation, paragraphs)
            issues = []
            if source_ordinals and len(source_ordinals) != len(set(source_ordinals)):
                issues.append("duplicate source ordinal in group")
            if target_ordinals and len(target_ordinals) != len(set(target_ordinals)):
                issues.append("duplicate target ordinal in group")
            if source_ordinals and max(source_ordinals) - min(source_ordinals) + 1 != len(source_ordinals):
                issues.append("non-contiguous source group")
            if target_ordinals and max(target_ordinals) - min(target_ordinals) + 1 != len(target_ordinals):
                issues.append("non-contiguous target group")
            source_chars = _chars(source_ids, paragraphs)
            target_chars = _chars(target_ids, paragraphs)
            ratio = round(target_chars / source_chars, 6) if source_chars else None
            if ratio is not None and (
                ratio < 0.25 * median_ratio or ratio > 4 * median_ratio
            ):
                issues.append("extreme length ratio")
            if max(len(source_ids), len(target_ids)) >= 4 and min(len(source_ids), len(target_ids)) == 1:
                issues.append("large fan-out")
            if issues:
                add_anomaly(
                    rule="ABNORMAL_GROUPING",
                    classification="STRUCTURAL_SUSPICION",
                    anomaly_type="ABNORMAL_GROUPING",
                    severity="MEDIUM" if "non-contiguous" in " ".join(issues) else "LOW",
                    confidence=0.7 if "non-contiguous" in " ".join(issues) else 0.55,
                    chapter_id=chapter_id,
                    chapter_mapping_id=relation["chapter_mapping_id"],
                    source_ids=source_ids,
                    target_ids=target_ids,
                    alignment_ids=[relation["alignment_id"]],
                    evidence={
                        "issues": issues,
                        "source_count": len(source_ids),
                        "target_count": len(target_ids),
                        "source_chars": source_chars,
                        "target_chars": target_chars,
                        "char_ratio": ratio,
                        "chapter_median_ratio": round(median_ratio, 6),
                        "note": "Translation split/merge/compression can be legitimate; review before any repair.",
                    },
                    manual_protected=manual,
                )

    # ------------------------------------------------------- low / unresolved
    for relation in relations:
        manual = relation["origin"] in {"MANUAL", "AI_ACCEPTED"} or relation["locked"]
        expected_unresolved = (
            relation["status"] in {"UNRESOLVED", "UNMATCHED_SOURCE", "UNMATCHED_TARGET"}
            or not relation["source_paragraph_ids"]
            or not relation["target_paragraph_ids"]
        )
        if expected_unresolved:
            add_anomaly(
                rule="EXPECTED_UNRESOLVED",
                classification="EXPECTED_UNRESOLVED",
                anomaly_type="EXPECTED_UNRESOLVED",
                severity="INFO",
                confidence=1.0,
                chapter_id=relation["chapter_id"],
                chapter_mapping_id=relation["chapter_mapping_id"],
                source_ids=relation["source_paragraph_ids"],
                target_ids=relation["target_paragraph_ids"],
                alignment_ids=[relation["alignment_id"]],
                evidence={
                    "status": relation["status"],
                    "alignment_type": relation["alignment_type"],
                    "note": "Explicitly unresolved/unmatched; retained and not an error.",
                },
                manual_protected=manual,
            )
            continue
        if relation["confidence"] < LOW_CONFIDENCE_THRESHOLD:
            add_anomaly(
                rule="LOW_CONFIDENCE_RELATION",
                classification="LOW_CONFIDENCE",
                anomaly_type="LOW_CONFIDENCE_RELATION",
                severity="LOW",
                confidence=relation["confidence"],
                chapter_id=relation["chapter_id"],
                chapter_mapping_id=relation["chapter_mapping_id"],
                source_ids=relation["source_paragraph_ids"],
                target_ids=relation["target_paragraph_ids"],
                alignment_ids=[relation["alignment_id"]],
                evidence={
                    "confidence": relation["confidence"],
                    "threshold": LOW_CONFIDENCE_THRESHOLD,
                    "note": "Low rule confidence is a review signal, not proof of an alignment error.",
                },
                manual_protected=manual,
            )

    classification_rank = {name: index for index, name in enumerate(CLASSIFICATIONS)}
    anomalies.sort(
        key=lambda item: (
            classification_rank.get(item["classification"], 99),
            item["chapter_id"] or "",
            item["anomaly_type"],
            item["related_alignment_ids"],
            item["source_paragraph_ids"],
            item["target_paragraph_ids"],
            item["anomaly_id"],
        )
    )

    manual_by_id = {item["alignment_id"]: item for item in snapshot["manual_relations"]}
    manual_protection = []
    for alignment_id, relation in sorted(manual_by_id.items()):
        related = [
            anomaly["anomaly_id"]
            for anomaly in anomalies
            if alignment_id in anomaly["related_alignment_ids"]
        ]
        manual_protection.append(
            {
                **relation,
                "manual_protected": True,
                "related_anomaly_ids": related,
                "hard_error_ids": [
                    anomaly["anomaly_id"]
                    for anomaly in anomalies
                    if anomaly["anomaly_id"] in related
                    and anomaly["classification"] == "HARD_INTEGRITY_ERROR"
                ],
            }
        )

    classification_counts = Counter(item["classification"] for item in anomalies)
    type_counts = Counter(item["anomaly_type"] for item in anomalies)
    hard_count = classification_counts.get("HARD_INTEGRITY_ERROR", 0)
    return {
        "schema_version": "1.0.0",
        "stage": "16F-pre",
        "phase": "B",
        "scanner_version": SCANNER_VERSION,
        "project_id": snapshot["project_id"],
        "snapshot_id": snapshot["snapshot_id"],
        "source_snapshot_id": snapshot["source_snapshot_id"],
        "relation_semantic_hash": snapshot["relation_semantic_hash"],
        "overlay_version": snapshot["overlay_version"],
        "extraction_set_id": snapshot["extraction_set_id"],
        "source_extraction_version_id": snapshot["source_extraction_version_id"],
        "target_extraction_version_id": snapshot["target_extraction_version_id"],
        "chapter_count": snapshot["chapter_count"],
        "paragraph_count": snapshot["paragraph_count"],
        "relation_count": snapshot["relation_count"],
        "manual_relation_count": len(manual_by_id),
        "classification_counts": {
            name: classification_counts.get(name, 0) for name in CLASSIFICATIONS
        },
        "anomaly_type_counts": dict(sorted(type_counts.items())),
        "hard_error_count": hard_count,
        "structural_suspicion_count": classification_counts.get("STRUCTURAL_SUSPICION", 0),
        "low_confidence_count": classification_counts.get("LOW_CONFIDENCE", 0),
        "expected_unresolved_count": classification_counts.get("EXPECTED_UNRESOLVED", 0),
        "anomalies": anomalies,
        "manual_protection": manual_protection,
        "rules": RULES,
        "integrity_status": "PASS" if not anomalies else "PASS_WITH_REVIEW",
        "verdict": "BLOCKED_BY_ALIGNMENT_INTEGRITY" if hard_count else "PASS_WITH_REVIEW",
    }


def scan_project(
    runtime: RuntimeConfig,
    project_id: str,
    expected_snapshot_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build, scan and re-verify a project snapshot.

    Returns (snapshot, result, input_integrity). Raises SnapshotMismatchError or
    StaleInputError before returning a result.
    """

    before = build_project_snapshot(runtime, project_id, expected_snapshot_id)
    result = scan_snapshot(before)
    after = build_project_snapshot(runtime, project_id, expected_snapshot_id)
    input_integrity = {
        "project_id": project_id,
        "snapshot_id": before["snapshot_id"],
        "input_digest_before": before["input_digest"],
        "input_digest_after": after["input_digest"],
        "input_stable": before["input_digest"] == after["input_digest"],
        "file_hashes_before": before["file_hashes"],
        "file_hashes_after": after["file_hashes"],
    }
    if not input_integrity["input_stable"]:
        raise StaleInputError(
            "alignment input changed during the scan; result discarded"
        )
    result["input_digest_before"] = before["input_digest"]
    result["input_digest_after"] = after["input_digest"]
    result["input_stable"] = True
    return before, result, input_integrity


__all__ = [
    "IntegrityScanError",
    "SnapshotMismatchError",
    "StaleInputError",
    "build_project_snapshot",
    "scan_snapshot",
    "scan_project",
    "RULES",
]

