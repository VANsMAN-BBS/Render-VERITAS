"""Stage 16F-pre Phase D local alignment recovery search.

This module is deliberately offline and read-only with respect to alignment and
overlay data. It freezes the search input when a task is created, builds
deterministic L1/L2/L3 context and bidirectional candidates, validates any
structured suggestion independently, and archives every attempt.

Only the ``TEST_FIXTURE`` provider is accepted. No real provider request path is
implemented. Fixture tasks and suggestions are always marked
``is_test_fixture=1`` and never presented as real model conclusions.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import statistics
import time
from datetime import datetime, timezone
from typing import Any

import jsonschema

from ..alignment.integrity_scanner import build_project_snapshot
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from ..utils.text import estimate_tokens
from .anomaly_window_service import AnomalyWindowService
from .errors import ServiceError
from .event_log import log_event
from .migrations import PHASE_D_MIGRATIONS, PHASE_G_MIGRATIONS, apply_migrations
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import ProjectDatabase

SEARCH_LEVELS = ("L1", "L2", "L3")
SEARCH_STRATEGY_VERSION = "1.0.0"
GROUPING_COMPATIBLE_VERSION = "1.0.0"
PROMPT_ID = "translation_audit.local_recovery"
PROMPT_VERSION = "1.0.0"
FIXTURE_PROVIDER_ID = "TEST_FIXTURE"
FIXTURE_MODEL_ID = "local-recovery-fixture"
SCHEMA_RELATIVE = "schemas/local_recovery_suggestion.schema.json"

HYPOTHESIS_TYPES = (
    "KEEP_CURRENT",
    "REPLACE_RELATION",
    "SPLIT_RELATION",
    "MERGE_RELATIONS",
    "SHIFT_ALIGNMENT",
    "MARK_UNRESOLVED",
    "INSUFFICIENT_EVIDENCE",
)

TASK_STATUSES = ("CREATED", "RUNNING", "COMPLETED", "FAILED", "STALE", "CANCELLED")
ALLOWED_TASK_TRANSITIONS = {
    "CREATED": {"RUNNING", "STALE", "CANCELLED"},
    "RUNNING": {"COMPLETED", "FAILED", "STALE", "INVALID_RESPONSE"},
    "COMPLETED": {"RUNNING", "STALE"},
    "FAILED": {"RUNNING", "STALE"},
    "INVALID_RESPONSE": {"RUNNING", "STALE"},
    "STALE": {"RUNNING"},
    "CANCELLED": set(),
}

LEVEL_BUDGETS: dict[str, dict[str, int]] = {
    "L1": {
        "window": 3,
        "max_paragraphs_per_side": 20,
        "max_relations": 80,
        "max_candidates": 12,
        "max_input_tokens": 8000,
        "max_output_tokens": 1600,
    },
    "L2": {
        "window": 8,
        "max_paragraphs_per_side": 48,
        "max_relations": 160,
        "max_candidates": 24,
        "max_input_tokens": 16000,
        "max_output_tokens": 2400,
    },
    "L3": {
        "window": 8,
        "max_paragraphs_per_side": 260,
        "max_relations": 520,
        "max_candidates": 40,
        "max_input_tokens": 48000,
        "max_output_tokens": 4000,
    },
}

SNAPSHOT_FIELDS = (
    "snapshot_id",
    "semantic_snapshot_hash",
    "input_digest",
    "overlay_version",
    "extraction_set_id",
    "source_extraction_version_id",
    "target_extraction_version_id",
)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _sha16(value: Any) -> str:
    return _sha(value)[:16]


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _body_ordinals(ids: list[str], index: dict[str, dict[str, Any]]) -> list[int]:
    return [index[pid]["ordinal"] for pid in ids if pid in index]


class LocalRecoveryError(ServiceError):
    code = "LOCAL_RECOVERY_ERROR"
    status_code = 400


class RecoveryProjectNotAuthorizedError(LocalRecoveryError):
    code = "RECOVERY_PROJECT_NOT_AUTHORIZED"
    status_code = 403


class RecoveryTaskNotFoundError(LocalRecoveryError):
    code = "RECOVERY_TASK_NOT_FOUND"
    status_code = 404


class InvalidSearchLevelError(LocalRecoveryError):
    code = "INVALID_SEARCH_LEVEL"
    status_code = 400


class RecoveryBudgetError(LocalRecoveryError):
    code = "RECOVERY_BUDGET_EXCEEDED"
    status_code = 400


class StaleRecoveryInputError(LocalRecoveryError):
    code = "STALE_RECOVERY_INPUT"
    status_code = 409


class ProviderNotAuthorizedError(LocalRecoveryError):
    code = "PROVIDER_NOT_AUTHORIZED"
    status_code = 403


class LevelEscalationError(LocalRecoveryError):
    code = "LEVEL_ESCALATION_REQUIRED"
    status_code = 400


class InvalidTaskTransitionError(LocalRecoveryError):
    code = "INVALID_TASK_TRANSITION"
    status_code = 409


class FixtureProviderError(LocalRecoveryError):
    code = "FIXTURE_PROVIDER_ERROR"
    status_code = 502


class LocalRecoveryValidator:
    """Independent JSON-Schema and structural validator for AI suggestions."""

    def __init__(self, schema_path: pathlib.Path | str | None = None) -> None:
        if schema_path is None:
            schema_path = pathlib.Path(__file__).resolve().parents[3] / SCHEMA_RELATIVE
        self.schema_path = pathlib.Path(schema_path)
        self.schema = read_json(self.schema_path)
        self.validator = jsonschema.Draft202012Validator(self.schema)

    # ------------------------------------------------------------------ schema
    def validate_schema(self, payload: Any) -> dict[str, Any]:
        errors = []
        for error in sorted(
            self.validator.iter_errors(payload), key=lambda item: list(item.path)
        ):
            location = "/".join(str(part) for part in error.path) or "$"
            errors.append(f"SCHEMA:{location}:{error.message}")
        return {"valid": not errors, "errors": errors}

    # ----------------------------------------------------------------- program
    @staticmethod
    def _relation_view(relation: dict[str, Any]) -> dict[str, Any]:
        return {
            "alignment_id": relation.get("alignment_id"),
            "source_paragraph_ids": list(relation.get("source_paragraph_ids") or []),
            "target_paragraph_ids": list(relation.get("target_paragraph_ids") or []),
        }

    def validate_program(
        self, payload: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        errors: list[str] = []
        warnings: list[str] = []
        index: dict[str, dict[str, Any]] = context.get("paragraph_index") or {}
        foreign: dict[str, dict[str, Any]] = context.get("foreign_paragraph_index") or {}
        source_chapters = set(context.get("source_chapter_ids") or [])
        target_chapters = set(context.get("target_chapter_ids") or [])
        chapter_relations = context.get("chapter_relations") or []
        relation_by_id = {
            item["alignment_id"]: item for item in chapter_relations
        }
        manual_ids = {
            item["alignment_id"] for item in context.get("manual_relations") or []
        }
        unresolved_ids = {
            item["alignment_id"] for item in context.get("unresolved_relations") or []
        }

        # ---- envelope
        expected_envelope = {
            "window_id": context["window_id"],
            "search_task_id": context["task_id"],
            "search_level": context["search_level"],
            "base_snapshot_id": context["snapshot_id"],
            "base_overlay_version": context["overlay_version"],
        }
        for field, expected in expected_envelope.items():
            if payload.get(field) != expected:
                errors.append(f"ENVELOPE_MISMATCH:{field}")

        def check_ids(ids: list[str], side: str, where: str) -> None:
            for pid in ids:
                meta = index.get(pid)
                if meta is None:
                    if pid in foreign:
                        errors.append(f"CROSS_CHAPTER:{where}:{pid}")
                    else:
                        errors.append(f"UNKNOWN_PARAGRAPH:{where}:{pid}")
                    continue
                if meta["side"] != side:
                    errors.append(f"WRONG_SIDE:{where}:{pid}")
                allowed = source_chapters if side == "source" else target_chapters
                if meta["chapter_id"] not in allowed:
                    errors.append(f"CROSS_CHAPTER:{where}:{pid}")

        def relation_ids(relation: dict[str, Any]) -> tuple[list[str], list[str]]:
            return (
                list(relation.get("source_paragraph_ids") or []),
                list(relation.get("target_paragraph_ids") or []),
            )

        suggestion_ids: set[str] = set()
        for s_index, suggestion in enumerate(payload.get("suggestions") or []):
            where = f"suggestions[{s_index}]"
            sid = str(suggestion.get("suggestion_id") or "")
            if not sid:
                errors.append(f"MISSING_SUGGESTION_ID:{where}")
            elif sid in suggestion_ids:
                errors.append(f"DUPLICATE_SUGGESTION_ID:{sid}")
            suggestion_ids.add(sid)

            hypothesis = suggestion.get("hypothesis_type")
            if hypothesis not in HYPOTHESIS_TYPES:
                errors.append(f"UNKNOWN_HYPOTHESIS:{where}")

            affected_source = list(suggestion.get("affected_source_paragraph_ids") or [])
            affected_target = list(suggestion.get("affected_target_paragraph_ids") or [])
            check_ids(affected_source, "source", f"{where}.affected_source")
            check_ids(affected_target, "target", f"{where}.affected_target")
            affected = set(affected_source) | set(affected_target)

            groups = {
                "current_relations": list(suggestion.get("current_relations") or []),
                "proposed_relations": list(suggestion.get("proposed_relations") or []),
                "preserved_relations": list(suggestion.get("preserved_relations") or []),
                "unresolved_relations": list(suggestion.get("unresolved_relations") or []),
            }
            for group_name, relations in groups.items():
                for rel_index, relation in enumerate(relations):
                    location = f"{where}.{group_name}[{rel_index}]"
                    source, target = relation_ids(relation)
                    check_ids(source, "source", location)
                    check_ids(target, "target", location)
                    if len(set(source)) != len(source):
                        errors.append(f"DUPLICATE_SOURCE:{location}")
                    if len(set(target)) != len(target):
                        errors.append(f"DUPLICATE_TARGET:{location}")
                    if not source and not target and group_name != "unresolved_relations":
                        errors.append(f"EMPTY_RELATION:{location}")
                    if len(source) > 1 and len(target) > 1:
                        errors.append(f"M_N_CARDINALITY:{location}")
                    alignment_id = relation.get("alignment_id")
                    if (
                        alignment_id
                        and alignment_id in manual_ids
                        and group_name == "proposed_relations"
                    ):
                        errors.append(f"MANUAL_PROTECTED:{location}:{alignment_id}")
                    source_ordinals = _body_ordinals(source, index)
                    target_ordinals = _body_ordinals(target, index)
                    if len(source_ordinals) > 1 and len(target_ordinals) > 1:
                        ordered_targets = [
                            ordinal
                            for _, ordinal in sorted(
                                zip(source_ordinals, target_ordinals)
                            )
                        ]
                        if ordered_targets != sorted(ordered_targets):
                            errors.append(f"ORDER_REVERSAL:{location}")

            # duplicate ownership across proposed relations
            proposed = groups["proposed_relations"]
            seen_source: dict[str, int] = {}
            seen_target: dict[str, int] = {}
            for rel_index, relation in enumerate(proposed):
                source, target = relation_ids(relation)
                for pid in source:
                    if pid in seen_source:
                        errors.append(
                            f"DUPLICATE_PROPOSAL_SOURCE:{where}:{pid}:"
                            f"{seen_source[pid]}:{rel_index}"
                        )
                    seen_source[pid] = rel_index
                for pid in target:
                    if pid in seen_target:
                        errors.append(
                            f"DUPLICATE_PROPOSAL_TARGET:{where}:{pid}:"
                            f"{seen_target[pid]}:{rel_index}"
                        )
                    seen_target[pid] = rel_index

            # occupied paragraphs outside the accounted relations
            accounted = {
                relation.get("alignment_id")
                for relation in (
                    groups["current_relations"]
                    + groups["preserved_relations"]
                    + groups["unresolved_relations"]
                )
                if relation.get("alignment_id")
            }
            owner_source: dict[str, list[str]] = {}
            owner_target: dict[str, list[str]] = {}
            for relation in chapter_relations:
                aid = relation["alignment_id"]
                for pid in relation.get("source_paragraph_ids") or []:
                    owner_source.setdefault(pid, []).append(aid)
                for pid in relation.get("target_paragraph_ids") or []:
                    owner_target.setdefault(pid, []).append(aid)
            for rel_index, relation in enumerate(proposed):
                source, target = relation_ids(relation)
                for pid in source:
                    for owner in owner_source.get(pid, []):
                        if owner not in accounted:
                            errors.append(
                                f"OCCUPANCY_CONFLICT:{where}.proposed[{rel_index}]:{pid}:{owner}"
                            )
                for pid in target:
                    for owner in owner_target.get(pid, []):
                        if owner not in accounted:
                            errors.append(
                                f"OCCUPANCY_CONFLICT:{where}.proposed[{rel_index}]:{pid}:{owner}"
                            )

            # every current relation that touches an affected paragraph must be
            # either evaluated (current) or explicitly preserved/unresolved
            for relation in chapter_relations:
                ids = set(relation.get("source_paragraph_ids") or []) | set(
                    relation.get("target_paragraph_ids") or []
                )
                if ids & affected and relation["alignment_id"] not in accounted:
                    errors.append(
                        f"CURRENT_RELATION_NOT_ACCOUNTED:{where}:"
                        f"{relation['alignment_id']}"
                    )

            # order across proposed relations
            ordered = []
            for relation in proposed:
                source, target = relation_ids(relation)
                source_ordinals = _body_ordinals(source, index)
                target_ordinals = _body_ordinals(target, index)
                if source_ordinals and target_ordinals:
                    ordered.append(
                        (min(source_ordinals), min(target_ordinals), relation.get("alignment_id"))
                    )
            ordered.sort()
            for previous, current in zip(ordered, ordered[1:]):
                if current[1] < previous[1]:
                    errors.append(f"PROPOSAL_ORDER_REVERSAL:{where}:{previous[2]}:{current[2]}")

            # alignment id references must be real and not invented
            for group_name, relations in groups.items():
                for rel_index, relation in enumerate(relations):
                    aid = relation.get("alignment_id")
                    if aid and aid not in relation_by_id and aid not in manual_ids:
                        errors.append(
                            f"UNKNOWN_ALIGNMENT:{where}.{group_name}[{rel_index}]:{aid}"
                        )
                    if aid and aid in unresolved_ids and group_name == "proposed_relations":
                        warnings.append(
                            f"UNRESOLVED_ALIGNMENT_REUSED:{where}:{aid}"
                        )

            if hypothesis == "MARK_UNRESOLVED":
                unresolved_relations = groups["unresolved_relations"]
                if not unresolved_relations:
                    errors.append(f"MARK_UNRESOLVED_WITHOUT_RELATION:{where}")
            if hypothesis == "KEEP_CURRENT" and not groups["current_relations"]:
                errors.append(f"KEEP_CURRENT_WITHOUT_RELATIONS:{where}")
            if hypothesis == "INSUFFICIENT_EVIDENCE" and groups["proposed_relations"]:
                warnings.append(f"INSUFFICIENT_EVIDENCE_WITH_PROPOSAL:{where}")

            # A change proposal must not silently orphan the source side of a
            # relation it evaluated. Every source paragraph evaluated in
            # current_relations must survive in proposed or unresolved output.
            if hypothesis in {
                "REPLACE_RELATION",
                "SPLIT_RELATION",
                "MERGE_RELATIONS",
                "SHIFT_ALIGNMENT",
                "MARK_UNRESOLVED",
            }:
                surviving_source = {
                    pid
                    for relation in groups["proposed_relations"]
                    + groups["unresolved_relations"]
                    for pid in relation.get("source_paragraph_ids") or []
                }
                for relation in groups["current_relations"]:
                    for pid in relation.get("source_paragraph_ids") or []:
                        if pid not in surviving_source:
                            errors.append(
                                f"SOURCE_ORPHANED:{where}:{pid}:"
                                f"{relation.get('alignment_id')}"
                            )

        structural = (
            "INVALID"
            if errors
            else ("VALID_WITH_WARNINGS" if warnings else "VALID")
        )
        return {
            "program_valid": not errors,
            "errors": errors,
            "warnings": warnings,
            "structural_validity": structural,
        }

    def validate(self, payload: Any, context: dict[str, Any]) -> dict[str, Any]:
        schema = self.validate_schema(payload)
        if not schema["valid"]:
            return {
                "schema_valid": False,
                "schema_errors": schema["errors"],
                "program_valid": False,
                "program_errors": [],
                "warnings": [],
                "structural_validity": "INVALID",
                "suggestions": [],
            }
        program = self.validate_program(payload, context)
        suggestions = []
        per_suggestion_errors: list[str] = []
        for suggestion in payload.get("suggestions") or []:
            single_payload = {
                key: payload[key]
                for key in (
                    "window_id",
                    "search_task_id",
                    "search_level",
                    "base_snapshot_id",
                    "base_overlay_version",
                )
            }
            single_payload["suggestions"] = [suggestion]
            single = self.validate_program(single_payload, context)
            acceptable = bool(single["program_valid"])
            if not acceptable:
                per_suggestion_errors.extend(single["errors"])
            suggestions.append(
                {
                    "suggestion_id": suggestion["suggestion_id"],
                    "hypothesis_type": suggestion["hypothesis_type"],
                    "semantic_confidence": float(suggestion["confidence"]),
                    "structural_validity": single["structural_validity"],
                    "acceptable": acceptable,
                    "errors": single["errors"],
                    "warnings": single["warnings"],
                }
            )
        aggregate_valid = all(item["acceptable"] for item in suggestions)
        warnings = list(program["warnings"])
        for item in suggestions:
            for warning in item["warnings"]:
                if warning not in warnings:
                    warnings.append(warning)

        return {
            "schema_valid": True,
            "schema_errors": [],
            "program_valid": aggregate_valid and program["program_valid"],
            "program_errors": program["errors"] + per_suggestion_errors,
            "warnings": warnings,
            "structural_validity": (
                "INVALID"
                if not (aggregate_valid and program["program_valid"])
                else ("VALID_WITH_WARNINGS" if warnings else "VALID")
            ),
            "suggestions": suggestions,
        }


class LocalRecoveryService:
    def __init__(
        self,
        runtime: RuntimeConfig,
        projects: ProjectService,
        windows: AnomalyWindowService,
        *,
        allowed_project_ids: set[str] | None = None,
        prompt_registry: Any | None = None,
        validator: LocalRecoveryValidator | None = None,
        providers: Any | None = None,
        live_project_ids: set[str] | None = None,
    ) -> None:
        self.runtime = runtime
        self.projects = projects
        self.windows = windows
        self.allowed_project_ids = set(allowed_project_ids or [])
        self.prompt_registry = prompt_registry
        self.validator = validator or LocalRecoveryValidator()
        self.providers = providers
        self.live_project_ids = set(live_project_ids or [])

    # ------------------------------------------------------------------ guards
    def _assert_project(self, project_id: str) -> None:
        if self.allowed_project_ids and project_id not in self.allowed_project_ids:
            raise RecoveryProjectNotAuthorizedError(
                "Phase D is restricted to the authorized isolated project"
            )
        self.projects.get_project(project_id)

    def _db(self, project_id: str) -> ProjectDatabase:
        self._assert_project(project_id)
        db = ProjectDatabase(self.runtime.project_db_path(project_id))
        try:
            apply_migrations(db.connection, PHASE_D_MIGRATIONS, "phase-d")
            if project_id in self.live_project_ids:
                apply_migrations(db.connection, PHASE_G_MIGRATIONS, "phase-g")
        except Exception:
            db.close()
            raise
        return db

    def _task_row(
        self, db: ProjectDatabase, project_id: str, task_id: str
    ) -> dict[str, Any]:
        row = db.connection.execute(
            "SELECT * FROM s16f_recovery_tasks WHERE project_id=? AND task_id=?",
            (project_id, task_id),
        ).fetchone()
        if row is None:
            raise RecoveryTaskNotFoundError(f"recovery task not found: {task_id}")
        return dict(row)

    def _require_provider(
        self, project_id: str, provider_id: str, is_test_fixture: bool
    ) -> dict[str, Any] | None:
        if is_test_fixture:
            if provider_id != FIXTURE_PROVIDER_ID:
                raise ProviderNotAuthorizedError(
                    "test fixture tasks must use TEST_FIXTURE"
                )
            return None
        if project_id not in self.live_project_ids:
            raise ProviderNotAuthorizedError(
                "real provider recovery is allowed only in the isolated live test project"
            )
        if self.providers is None:
            raise ProviderNotAuthorizedError("provider service is unavailable")
        provider = self.providers.get(provider_id)
        if not provider.get("enabled"):
            raise ProviderNotAuthorizedError("provider is disabled")
        if not provider.get("has_api_key"):
            raise ProviderNotAuthorizedError("provider API key is not configured")
        return provider

    # --------------------------------------------------------------- provenance
    def _current_snapshot(self, project_id: str) -> dict[str, Any]:
        try:
            return build_project_snapshot(self.runtime, project_id)
        except Exception as exc:  # noqa: BLE001 - surfaced as stale input
            raise StaleRecoveryInputError(
                f"current project snapshot is unavailable: {type(exc).__name__}"
            ) from exc

    @staticmethod
    def _metadata_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
        return {
            "snapshot_id": snapshot["snapshot_id"],
            "semantic_snapshot_hash": snapshot["relation_semantic_hash"],
            "input_digest": snapshot["input_digest"],
            "overlay_version": int(snapshot["overlay_version"]),
            "extraction_set_id": snapshot["extraction_set_id"],
            "source_extraction_version_id": snapshot["source_extraction_version_id"],
            "target_extraction_version_id": snapshot["target_extraction_version_id"],
        }

    @staticmethod
    def _differences(expected: dict[str, Any], current: dict[str, Any]) -> list[str]:
        return [
            field for field in SNAPSHOT_FIELDS if expected.get(field) != current.get(field)
        ]

    def _window_scan_metadata(self, window: dict[str, Any]) -> dict[str, Any]:
        provenance = window["scan_provenance"]
        return {
            "snapshot_id": provenance["snapshot_id"],
            "semantic_snapshot_hash": provenance["semantic_snapshot_hash"],
            "input_digest": provenance["input_digest"],
            "overlay_version": int(provenance["overlay_version"]),
            "extraction_set_id": provenance["extraction_set_id"],
            "source_extraction_version_id": provenance["source_extraction_version_id"],
            "target_extraction_version_id": provenance["target_extraction_version_id"],
        }

    def _task_metadata(self, task: dict[str, Any]) -> dict[str, Any]:
        return {
            "snapshot_id": task["snapshot_id"],
            "semantic_snapshot_hash": task["semantic_snapshot_hash"],
            "input_digest": task["input_digest"],
            "overlay_version": int(task["overlay_version"]),
            "extraction_set_id": task["extraction_set_id"],
            "source_extraction_version_id": task["source_extraction_version_id"],
            "target_extraction_version_id": task["target_extraction_version_id"],
        }

    # ------------------------------------------------------------------- context
    def _load_paragraph_texts(
        self, project_id: str, snapshot: dict[str, Any]
    ) -> tuple[dict[str, str], dict[str, str], dict[str, int]]:
        texts: dict[str, str] = {}
        sources: dict[str, str] = {}
        stats = {"verified": 0, "fallback": 0, "missing": 0}
        for side in ("source", "target"):
            path = self.runtime.project_dir(project_id) / "extracted" / f"{side}.json"
            if not path.is_file():
                continue
            payload = read_json(path)
            for chapter in payload.get("chapters") or []:
                for paragraph in chapter.get("paragraphs") or []:
                    pid = paragraph.get("paragraph_id")
                    if not pid:
                        continue
                    text = paragraph.get("normalized_text") or paragraph.get("raw_text") or ""
                    meta = snapshot["paragraphs"].get(pid)
                    if meta is None:
                        continue
                    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    if digest == meta["text_sha256"]:
                        texts[pid] = text
                        sources[pid] = "extracted_full_text"
                        stats["verified"] += 1
                    else:
                        texts[pid] = meta["text_excerpt"]
                        sources[pid] = "snapshot_excerpt_hash_mismatch"
                        stats["fallback"] += 1
        for pid, meta in snapshot["paragraphs"].items():
            if pid not in texts:
                texts[pid] = meta["text_excerpt"]
                sources[pid] = "snapshot_excerpt"
                stats["fallback"] += 1
        return texts, sources, stats

    @staticmethod
    def _find_chapter(snapshot: dict[str, Any], window: dict[str, Any]) -> dict[str, Any]:
        for chapter in snapshot.get("chapters") or []:
            if window.get("chapter_id") and chapter["chapter_id"] == window["chapter_id"]:
                return chapter
        for chapter in snapshot.get("chapters") or []:
            if (
                window.get("chapter_mapping_id")
                and chapter["chapter_mapping_id"] == window["chapter_mapping_id"]
            ):
                return chapter
        raise LocalRecoveryError("window chapter mapping is not present in the snapshot")

    def _build_context(
        self,
        project_id: str,
        task_id: str,
        window: dict[str, Any],
        snapshot: dict[str, Any],
        search_level: str,
        escalation_reason: str | None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
        budget = LEVEL_BUDGETS[search_level]
        chapter = self._find_chapter(snapshot, window)
        source_chapters = list(chapter["source_chapter_ids"])
        target_chapters = list(chapter["target_chapter_ids"])
        paragraphs = snapshot["paragraphs"]
        texts, text_sources, text_stats = self._load_paragraph_texts(project_id, snapshot)

        source_chapter_set = set(source_chapters)
        target_chapter_set = set(target_chapters)
        chapter_ids = source_chapter_set | target_chapter_set
        index: dict[str, dict[str, Any]] = {}
        for pid, meta in paragraphs.items():
            if meta["chapter_id"] in chapter_ids:
                index[pid] = {
                    "paragraph_id": pid,
                    "side": meta["side"],
                    "chapter_id": meta["chapter_id"],
                    "ordinal": meta["ordinal"],
                    "node_type": meta["node_type"],
                    "char_len": meta["char_len"],
                }
        foreign_index: dict[str, dict[str, Any]] = {}
        foreign_counts = {"source": 0, "target": 0}
        for pid, meta in sorted(paragraphs.items()):
            if meta["chapter_id"] in chapter_ids:
                continue
            side = meta["side"]
            if side not in foreign_counts or foreign_counts[side] >= 60:
                continue
            foreign_counts[side] += 1
            foreign_index[pid] = {
                "paragraph_id": pid,
                "side": side,
                "chapter_id": meta["chapter_id"],
                "ordinal": meta["ordinal"],
                "node_type": meta["node_type"],
                "char_len": meta["char_len"],
            }

        chapter_relations = []
        for relation in snapshot["relations"]:
            if relation["chapter_id"] == chapter["chapter_id"]:
                chapter_relations.append(
                    {
                        "alignment_id": relation["alignment_id"],
                        "chapter_id": relation["chapter_id"],
                        "chapter_mapping_id": relation["chapter_mapping_id"],
                        "source_paragraph_ids": list(relation["source_paragraph_ids"]),
                        "target_paragraph_ids": list(relation["target_paragraph_ids"]),
                        "status": relation["status"],
                        "alignment_type": relation["alignment_type"],
                        "confidence": float(relation.get("confidence") or 0.0),
                        "origin": relation.get("origin"),
                        "locked": bool(relation.get("locked")),
                        "method": relation.get("method"),
                        "rationale": relation.get("rationale"),
                    }
                )
        chapter_relations.sort(key=lambda item: item["alignment_id"])
        relation_ids = {item["alignment_id"] for item in chapter_relations}
        manual_relations = [
            {
                "alignment_id": item["alignment_id"],
                "chapter_id": item["chapter_id"],
                "chapter_mapping_id": item["chapter_mapping_id"],
                "source_paragraph_ids": list(item["source_paragraph_ids"]),
                "target_paragraph_ids": list(item["target_paragraph_ids"]),
                "status": item["status"],
                "alignment_type": item["alignment_type"],
                "locked": bool(item["locked"]),
                "origin": item["origin"],
            }
            for item in snapshot["manual_relations"]
            if item["alignment_id"] in relation_ids
        ]
        unresolved_relations = [
            item for item in chapter_relations if item["status"] == "UNRESOLVED"
        ]

        window_source_ids = list(window["source_paragraph_range"].get("ids") or [])
        window_target_ids = list(window["target_paragraph_range"].get("ids") or [])
        window_related_ids = list(window["related_alignment_ids"])
        window_relations = [
            item for item in chapter_relations if item["alignment_id"] in set(window_related_ids)
        ]
        for anomaly in window.get("anomalies") or []:
            for pid in anomaly.get("source_paragraph_ids") or []:
                if pid not in window_source_ids:
                    window_source_ids.append(pid)
            for pid in anomaly.get("target_paragraph_ids") or []:
                if pid not in window_target_ids:
                    window_target_ids.append(pid)

        anchor_source = sorted(
            set(_body_ordinals(window_source_ids, index))
        )
        anchor_target = sorted(
            set(_body_ordinals(window_target_ids, index))
        )
        if not anchor_source:
            anchor_source = sorted(_body_ordinals(window_source_ids, index))
        if not anchor_target:
            anchor_target = sorted(_body_ordinals(window_target_ids, index))

        def ordered_body(side: str) -> list[str]:
            return [
                pid
                for pid, meta in sorted(
                    index.items(),
                    key=lambda item: (item[1]["ordinal"], item[0]),
                )
                if meta["side"] == side and meta["node_type"] == "BODY_PARAGRAPH"
            ]

        def select_focus(side: str, anchor: list[int]) -> list[str]:
            chapter_set = source_chapter_set if side == "source" else target_chapter_set
            all_body = ordered_body(side)
            if search_level == "L3":
                selected = list(all_body)
            else:
                margin = budget["window"]
                low = (min(anchor) - margin) if anchor else None
                high = (max(anchor) + margin) if anchor else None
                selected = [
                    pid
                    for pid in all_body
                    if low is None or high is None or low <= index[pid]["ordinal"] <= high
                ]
            referenced = [
                pid
                for pid in (window_source_ids if side == "source" else window_target_ids)
                if pid in index and index[pid]["side"] == side
            ]
            for pid in referenced:
                if pid not in selected:
                    selected.append(pid)
            chapter_ordinals = {
                index[pid]["ordinal"]: pid
                for pid in selected
                if index[pid]["chapter_id"] in chapter_set
            }
            if len(selected) > budget["max_paragraphs_per_side"]:
                anchors = set(anchor)
                order = sorted(
                    selected,
                    key=lambda pid: (
                        0 if index[pid]["ordinal"] in anchors else 1,
                        abs(index[pid]["ordinal"] - (min(anchor) if anchor else 0)),
                        index[pid]["ordinal"],
                        pid,
                    ),
                )
                selected = order[: budget["max_paragraphs_per_side"]]
                selected = sorted(
                    selected, key=lambda pid: (index[pid]["ordinal"], pid)
                )
            return selected

        focus_source_ids = select_focus("source", anchor_source)
        focus_target_ids = select_focus("target", anchor_target)

        # deterministic token trimming: keep anchors and referenced ids, drop
        # the farthest context paragraphs until the input budget is respected.
        def paragraph_card(pid: str) -> dict[str, Any]:
            meta = index[pid]
            return {
                "paragraph_id": pid,
                "ordinal": meta["ordinal"],
                "node_type": meta["node_type"],
                "chapter_id": meta["chapter_id"],
                "text": texts.get(pid, ""),
                "text_source": text_sources.get(pid, "snapshot_excerpt"),
                "anchor": meta["ordinal"] in set(anchor_source if meta["side"] == "source" else anchor_target),
            }

        source_cards = [paragraph_card(pid) for pid in focus_source_ids]
        target_cards = [paragraph_card(pid) for pid in focus_target_ids]

        focus_relation_ids = set(window_related_ids)
        focus_ordinals = set(_body_ordinals(focus_source_ids, index)) | set(
            _body_ordinals(focus_target_ids, index)
        )
        current_relations = []
        for relation in chapter_relations:
            ordinals = set(_body_ordinals(relation["source_paragraph_ids"], index)) | set(
                _body_ordinals(relation["target_paragraph_ids"], index)
            )
            if relation["alignment_id"] in focus_relation_ids or ordinals & focus_ordinals:
                current_relations.append(relation)
        if len(current_relations) > budget["max_relations"]:
            anchor_mid = (
                (min(anchor_source) + max(anchor_source)) / 2 if anchor_source else 0
            )
            current_relations.sort(
                key=lambda item: (
                    0 if item["alignment_id"] in focus_relation_ids else 1,
                    abs(
                        (
                            (min(_body_ordinals(item["source_paragraph_ids"], index) or [anchor_mid])[0])
                        )
                        - anchor_mid
                    ),
                    item["alignment_id"],
                )
            )
            current_relations = current_relations[: budget["max_relations"]]
            current_relations.sort(key=lambda item: item["alignment_id"])

        def tokens_for(cards: list[dict[str, Any]]) -> int:
            return sum(estimate_tokens(card["text"]) for card in cards)

        dropped_source: list[str] = []
        dropped_target: list[str] = []
        while (
            tokens_for(source_cards) + tokens_for(target_cards) + 1200
            > budget["max_input_tokens"]
        ):
            candidates: list[tuple[float, str, str]] = []
            if len(source_cards) > 1:
                non_anchor = [card for card in source_cards if not card["anchor"]]
                if non_anchor:
                    card = non_anchor[-1]
                    candidates.append(
                        (
                            abs(card["ordinal"] - (anchor_source[0] if anchor_source else 0)),
                            "source",
                            card["paragraph_id"],
                        )
                    )
            if len(target_cards) > 1:
                non_anchor = [card for card in target_cards if not card["anchor"]]
                if non_anchor:
                    card = non_anchor[-1]
                    candidates.append(
                        (
                            abs(card["ordinal"] - (anchor_target[0] if anchor_target else 0)),
                            "target",
                            card["paragraph_id"],
                        )
                    )
            if not candidates:
                raise RecoveryBudgetError(
                    "window anchor text alone exceeds the search token budget"
                )
            _, side, pid = sorted(candidates, key=lambda item: (item[0], item[1], item[2]))[-1]
            if side == "source":
                source_cards = [card for card in source_cards if card["paragraph_id"] != pid]
                dropped_source.append(pid)
            else:
                target_cards = [card for card in target_cards if card["paragraph_id"] != pid]
                dropped_target.append(pid)

        prompt_view = {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "window_id": window["window_id"],
            "search_task_id": task_id,
            "search_level": search_level,
            "search_strategy_version": SEARCH_STRATEGY_VERSION,
            "base_snapshot_id": snapshot["snapshot_id"],
            "base_overlay_version": int(snapshot["overlay_version"]),
            "source_extraction_version_id": snapshot["source_extraction_version_id"],
            "target_extraction_version_id": snapshot["target_extraction_version_id"],
            "extraction_set_id": snapshot["extraction_set_id"],
            "chapter_id": chapter["chapter_id"],
            "chapter_mapping_id": chapter["chapter_mapping_id"],
            "source_chapter_ids": source_chapters,
            "target_chapter_ids": target_chapters,
            "window": {
                "member_anomaly_ids": list(window.get("member_anomaly_ids") or []),
                "classification": window.get("classification"),
                "primary_anomaly_type": window.get("primary_anomaly_type"),
                "related_alignment_ids": window_related_ids,
                "source_paragraph_ids": window_source_ids,
                "target_paragraph_ids": window_target_ids,
                "context_window": window.get("context_window") or {},
                "protected_manual_relations": list(
                    window.get("protected_manual_relations") or []
                ),
            },
            "window_anomalies": [
                {
                    "anomaly_id": anomaly.get("anomaly_id"),
                    "anomaly_type": anomaly.get("anomaly_type"),
                    "classification": anomaly.get("classification"),
                    "severity": anomaly.get("severity_class"),
                    "confidence": anomaly.get("confidence"),
                    "related_alignment_ids": anomaly.get("related_alignment_ids") or [],
                    "source_paragraph_ids": anomaly.get("source_paragraph_ids") or [],
                    "target_paragraph_ids": anomaly.get("target_paragraph_ids") or [],
                    "evidence": anomaly.get("evidence") or {},
                }
                for anomaly in window.get("anomalies") or []
            ],
            "focus": {
                "source_paragraphs": source_cards,
                "target_paragraphs": target_cards,
                "anchor_source_ordinals": anchor_source,
                "anchor_target_ordinals": anchor_target,
                "left_source_paragraph_ids": window.get("context_window", {}).get(
                    "left_source_paragraph_ids", []
                ),
                "right_source_paragraph_ids": window.get("context_window", {}).get(
                    "right_source_paragraph_ids", []
                ),
                "left_target_paragraph_ids": window.get("context_window", {}).get(
                    "left_target_paragraph_ids", []
                ),
                "right_target_paragraph_ids": window.get("context_window", {}).get(
                    "right_target_paragraph_ids", []
                ),
            },
            "allowed_paragraph_ids": {
                "source": [
                    pid
                    for pid in sorted(index)
                    if index[pid]["side"] == "source"
                ],
                "target": [
                    pid
                    for pid in sorted(index)
                    if index[pid]["side"] == "target"
                ],
            },
            "current_relations": current_relations,
            "manual_relations": manual_relations,
            "unresolved_relations": unresolved_relations,
            "level_justification": {
                "search_level": search_level,
                "window_size": budget["window"],
                "escalation_reason": escalation_reason,
                "added_context": (
                    "local window only"
                    if search_level == "L1"
                    else (
                        "expanded paragraph window and adjacent accepted relations"
                        if search_level == "L2"
                        else "chapter-mapping-wide candidate search, not whole-chapter realignment"
                    )
                ),
            },
            "budget": budget,
        }

        current_tokens = estimate_tokens(_canonical(prompt_view))
        text_stats = dict(text_stats)
        text_stats["dropped_source"] = len(dropped_source)
        text_stats["dropped_target"] = len(dropped_target)

        context = {
            **prompt_view,
            "snapshot_id": snapshot["snapshot_id"],
            "semantic_snapshot_hash": snapshot["relation_semantic_hash"],
            "input_digest": snapshot["input_digest"],
            "overlay_version": int(snapshot["overlay_version"]),
            "scan_id": window["scan_id"],
            "chapter_relations": chapter_relations,
            "paragraph_index": index,
            "foreign_paragraph_index": foreign_index,
            "prompt_id": PROMPT_ID,
            "prompt_version": PROMPT_VERSION,
            "task_id": task_id,
            "budget_usage": {
                "input_tokens_estimate": current_tokens,
                "relation_count": len(current_relations),
                "paragraph_count": len(source_cards) + len(target_cards),
                "dropped_source_paragraph_ids": dropped_source,
                "dropped_target_paragraph_ids": dropped_target,
                "text_integrity": text_stats,
            },
        }
        if current_tokens > budget["max_input_tokens"]:
            raise RecoveryBudgetError(
                f"context requires ~{current_tokens} tokens, budget is "
                f"{budget['max_input_tokens']}"
            )
        return context, current_relations, current_tokens

    # ------------------------------------------------------------------ candidates
    def _build_candidates(
        self, context: dict[str, Any], snapshot: dict[str, Any]
    ) -> list[dict[str, Any]]:
        index = context["paragraph_index"]
        relations = context["chapter_relations"]
        texts = {
            card["paragraph_id"]: card["text"]
            for side in ("source_paragraphs", "target_paragraphs")
            for card in context["focus"][side]
        }
        window_ids = set(context["window"]["related_alignment_ids"])
        occupancy_target: dict[str, list[str]] = {}
        occupancy_source: dict[str, list[str]] = {}
        for relation in relations:
            for pid in relation["target_paragraph_ids"]:
                occupancy_target.setdefault(pid, []).append(relation["alignment_id"])
            for pid in relation["source_paragraph_ids"]:
                occupancy_source.setdefault(pid, []).append(relation["alignment_id"])

        offsets = []
        for relation in relations:
            if relation["alignment_id"] not in window_ids:
                continue
            for source_id in relation["source_paragraph_ids"]:
                for target_id in relation["target_paragraph_ids"]:
                    if source_id in index and target_id in index:
                        offsets.append(
                            index[target_id]["ordinal"] - index[source_id]["ordinal"]
                        )
        for relation in relations:
            if relation["alignment_id"] in window_ids:
                continue
            for source_id in relation["source_paragraph_ids"]:
                for target_id in relation["target_paragraph_ids"]:
                    if source_id in index and target_id in index:
                        offsets.append(
                            index[target_id]["ordinal"] - index[source_id]["ordinal"]
                        )
        if offsets:
            expected_offset = statistics.median(offsets)
        elif context["focus"]["anchor_source_ordinals"] and context["focus"]["anchor_target_ordinals"]:
            expected_offset = statistics.median(context["focus"]["anchor_target_ordinals"]) - statistics.median(
                context["focus"]["anchor_source_ordinals"]
            )
        else:
            expected_offset = 0

        def ordinals(ids: list[str]) -> list[int]:
            return [index[pid]["ordinal"] for pid in ids if pid in index]

        def relation_left_of(ordinal: int) -> dict[str, Any] | None:
            candidates = [
                relation
                for relation in relations
                if (ordinals(relation["source_paragraph_ids"]) or [10**9])[0] < ordinal
                and relation["source_paragraph_ids"]
            ]
            if not candidates:
                return None
            return max(
                candidates,
                key=lambda relation: (ordinals(relation["source_paragraph_ids"]) or [0])[0],
            )

        def relation_right_of(ordinal: int) -> dict[str, Any] | None:
            candidates = [
                relation
                for relation in relations
                if (ordinals(relation["source_paragraph_ids"]) or [10**9])[0] > ordinal
                and relation["source_paragraph_ids"]
            ]
            if not candidates:
                return None
            return min(
                candidates,
                key=lambda relation: (ordinals(relation["source_paragraph_ids"]) or [10**9])[0],
            )

        def score(source_ids: list[str], target_ids: list[str]) -> tuple[float, dict[str, Any]]:
            s_ord = ordinals(source_ids)
            t_ord = ordinals(target_ids)
            if not s_ord or not t_ord:
                return 0.0, {}
            gap = abs(
                (sum(t_ord) / len(t_ord))
                - (sum(s_ord) / len(s_ord))
                - expected_offset
            )
            ordinal_alignment = 1.0 / (1.0 + gap)
            neighbor_checks = 0
            neighbor_hits = 0
            left = relation_left_of(min(s_ord))
            if left and ordinals(left["target_paragraph_ids"]):
                neighbor_checks += 1
                if max(ordinals(left["target_paragraph_ids"])) < min(t_ord):
                    neighbor_hits += 1
            right = relation_right_of(max(s_ord))
            if right and ordinals(right["target_paragraph_ids"]):
                neighbor_checks += 1
                if min(ordinals(right["target_paragraph_ids"])) > max(t_ord):
                    neighbor_hits += 1
            neighbor_support = neighbor_hits / neighbor_checks if neighbor_checks else 0.5
            occupied_outside = any(
                any(owner not in window_ids for owner in occupancy_target.get(pid, []))
                for pid in target_ids
            ) or any(
                any(owner not in window_ids for owner in occupancy_source.get(pid, []))
                for pid in source_ids
            )
            free = 0.0 if occupied_outside else 1.0
            chars_source = sum(index[pid]["char_len"] for pid in source_ids if pid in index)
            chars_target = sum(index[pid]["char_len"] for pid in target_ids if pid in index)
            if chars_source and chars_target:
                length_ratio = min(chars_source, chars_target) / max(
                    chars_source, chars_target
                )
            else:
                length_ratio = 0.0
            source_tokens = set(
                token
                for pid in source_ids
                for token in _lexical_tokens(texts.get(pid, ""))
            )
            target_tokens = set(
                token
                for pid in target_ids
                for token in _lexical_tokens(texts.get(pid, ""))
            )
            if source_tokens and target_tokens:
                overlap = len(source_tokens & target_tokens) / len(
                    source_tokens | target_tokens
                )
            else:
                overlap = 0.0
            total = (
                0.42 * ordinal_alignment
                + 0.24 * neighbor_support
                + 0.14 * free
                + 0.10 * length_ratio
                + 0.10 * overlap
            )
            if occupied_outside:
                total *= 0.6
            basis = {
                "expected_offset": expected_offset,
                "ordinal_gap": round(gap, 6),
                "ordinal_alignment": round(ordinal_alignment, 6),
                "neighbor_support": round(neighbor_support, 6),
                "free_paragraphs": bool(free),
                "length_ratio": round(length_ratio, 6),
                "lexical_overlap": round(overlap, 6),
                "occupied_outside_window": occupied_outside,
                "occupancy": {
                    pid: occupancy_target.get(pid, []) for pid in target_ids
                },
            }
            return total, basis

        def direction_candidates(
            direction: str, anchor_side: str, pool_side: str
        ) -> list[dict[str, Any]]:
            anchor_ids = [
                card["paragraph_id"]
                for card in context["focus"][
                    "source_paragraphs" if anchor_side == "source" else "target_paragraphs"
                ]
            ]
            pool_ids = [
                card["paragraph_id"]
                for card in context["focus"][
                    "source_paragraphs" if pool_side == "source" else "target_paragraphs"
                ]
            ]
            pool_ids.sort(key=lambda pid: (index[pid]["ordinal"], pid))
            span = LEVEL_BUDGETS[context["search_level"]]["window"] + 3
            results: list[dict[str, Any]] = []
            anchor_ordinals = context["focus"][
                "anchor_source_ordinals" if anchor_side == "source" else "anchor_target_ordinals"
            ]
            anchor_mid = statistics.median(anchor_ordinals) if anchor_ordinals else 0
            ordered_anchor = sorted(
                anchor_ids,
                key=lambda pid: (
                    0 if index[pid]["ordinal"] in set(anchor_ordinals) else 1,
                    abs(index[pid]["ordinal"] - anchor_mid),
                    pid,
                ),
            )[:14]
            for anchor_id in ordered_anchor:
                if anchor_id not in index:
                    continue
                anchor_ordinal = index[anchor_id]["ordinal"]
                if anchor_side == "source":
                    expected = anchor_ordinal + expected_offset
                else:
                    expected = anchor_ordinal - expected_offset
                nearby = [
                    pid
                    for pid in pool_ids
                    if abs(index[pid]["ordinal"] - expected) <= span
                ]
                nearby.sort(key=lambda pid: (index[pid]["ordinal"], pid))
                local: list[dict[str, Any]] = []
                for position, pool_id in enumerate(nearby):
                    groups = [[pool_id]]
                    if position + 1 < len(nearby):
                        groups.append([pool_id, nearby[position + 1]])
                    for group in groups:
                        if len(group) > 1:
                            if index[group[1]]["ordinal"] != index[group[0]]["ordinal"] + 1:
                                continue
                        source_ids = [anchor_id] if anchor_side == "source" else group
                        target_ids = group if anchor_side == "source" else [anchor_id]
                        if len(source_ids) > 1 and len(target_ids) > 1:
                            continue
                        total, basis = score(source_ids, target_ids)
                        local.append(
                            {
                                "direction": direction,
                                "source_ids": source_ids,
                                "target_ids": target_ids,
                                "score": round(total, 6),
                                "basis": basis,
                            }
                        )
                local.sort(
                    key=lambda item: (
                        -item["score"],
                        ordinals(item["target_ids"]) if anchor_side == "source" else ordinals(item["source_ids"]),
                        item["source_ids"],
                        item["target_ids"],
                    )
                )
                results.extend(local[:3])
            results.sort(
                key=lambda item: (
                    -item["score"],
                    item["source_ids"],
                    item["target_ids"],
                )
            )
            return results

        candidates = direction_candidates("SOURCE_TO_TARGET", "source", "target")
        candidates += direction_candidates("TARGET_TO_SOURCE", "target", "source")
        max_candidates = LEVEL_BUDGETS[context["search_level"]]["max_candidates"]
        # deterministic interleave so both directions survive the cap
        by_direction: dict[str, list[dict[str, Any]]] = {}
        for candidate in candidates:
            by_direction.setdefault(candidate["direction"], []).append(candidate)
        interleaved: list[dict[str, Any]] = []
        while len(interleaved) < max_candidates and any(by_direction.values()):
            for direction in ("SOURCE_TO_TARGET", "TARGET_TO_SOURCE"):
                bucket = by_direction.get(direction) or []
                if bucket and len(interleaved) < max_candidates:
                    interleaved.append(bucket.pop(0))
        for rank, candidate in enumerate(interleaved, start=1):
            candidate["rank"] = rank
        return interleaved

    # --------------------------------------------------------------------- task
    def _task_id(
        self,
        project_id: str,
        window_id: str,
        snapshot_id: str,
        search_level: str,
        provider_id: str,
        model_id: str,
        is_test_fixture: bool,
    ) -> str:
        return "RST_" + _sha16(
            {
                "project_id": project_id,
                "window_id": window_id,
                "snapshot_id": snapshot_id,
                "search_level": search_level,
                "search_strategy_version": SEARCH_STRATEGY_VERSION,
                "prompt_version": PROMPT_VERSION,
                "provider_id": provider_id,
                "model_id": model_id,
                "is_test_fixture": is_test_fixture,
            }
        )

    def _prompt_content(self, context: dict[str, Any]) -> tuple[str, str]:
        if self.prompt_registry is None:
            return "", ""
        try:
            schema_text = read_json(self.validator.schema_path)
        except Exception:  # noqa: BLE001 - prompt still useful without schema text
            schema_text = self.validator.schema
        prompt_input = {
            key: value
            for key, value in context.items()
            if key
            not in {
                "paragraph_index",
                "foreign_paragraph_index",
                "chapter_relations",
            }
        }
        rendered = self.prompt_registry.render(
            PROMPT_ID,
            {
                "task_json": _canonical(prompt_input),
                "output_schema_json": _canonical(schema_text),
            },
            version=PROMPT_VERSION,
        )
        return rendered.content, rendered.content_sha256

    def _previous_level_completed(
        self, db: ProjectDatabase, project_id: str, window_id: str, snapshot_id: str, level: str
    ) -> bool:
        row = db.connection.execute(
            "SELECT 1 FROM s16f_recovery_tasks "
            "WHERE project_id=? AND window_id=? AND snapshot_id=? AND search_level=? "
            "AND task_status='COMPLETED' LIMIT 1",
            (project_id, window_id, snapshot_id, level),
        ).fetchone()
        return row is not None

    def create_task(
        self,
        project_id: str,
        window_id: str,
        search_level: str = "L1",
        *,
        provider_id: str = FIXTURE_PROVIDER_ID,
        model_id: str = FIXTURE_MODEL_ID,
        escalation_reason: str | None = None,
        is_test_fixture: bool = True,
        parent_task_id: str | None = None,
        max_attempts: int = 1,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        self._assert_project(project_id)
        search_level = search_level.upper()
        if search_level not in SEARCH_LEVELS:
            raise InvalidSearchLevelError(f"unknown search level: {search_level}")
        provider = self._require_provider(project_id, provider_id, is_test_fixture)
        if provider is not None:
            model_id = str(provider.get("model") or model_id)
        if max_attempts < 1 or max_attempts > 5:
            raise RecoveryBudgetError("max_attempts must be between 1 and 5")
        if search_level in {"L2", "L3"} and not (escalation_reason or "").strip():
            raise LevelEscalationError(
                f"{search_level} requires an escalation reason"
            )

        window = self.windows.get_window(project_id, window_id, check_validity=True)
        if not window["validity"]["valid"]:
            raise StaleRecoveryInputError(
                "anomaly window is stale and cannot seed a recovery task",
                details={"differences": window["validity"]["differences"]},
            )
        snapshot = self._current_snapshot(project_id)
        differences = self._differences(
            self._window_scan_metadata(window),
            self._metadata_from_snapshot(snapshot),
        )
        if differences:
            raise StaleRecoveryInputError(
                "window snapshot/input no longer matches the live project",
                details={"differences": differences},
            )

        db = self._db(project_id)
        try:
            previous_level = {"L2": "L1", "L3": "L2"}.get(search_level)
            if previous_level and not self._previous_level_completed(
                db, project_id, window_id, window["snapshot_id"], previous_level
            ):
                raise LevelEscalationError(
                    f"{search_level} requires a completed {previous_level} task for this window"
                )
            task_id = self._task_id(
                project_id,
                window_id,
                window["snapshot_id"],
                search_level,
                provider_id,
                model_id,
                is_test_fixture,
            )
            existing = db.connection.execute(
                "SELECT * FROM s16f_recovery_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if existing is not None:
                payload = self._task_payload(
                    db,
                    project_id,
                    dict(existing),
                    current_meta=self._metadata_from_snapshot(snapshot),
                )
                payload["created"] = False
                return payload

            context, current_relations, tokens = self._build_context(
                project_id, task_id, window, snapshot, search_level, escalation_reason
            )
            candidates = self._build_candidates(context, snapshot)
            context["candidate_count"] = len(candidates)
            input_hash = _sha(context)
            prompt_content, prompt_sha = self._prompt_content(context)
            created_at = _now()
            budget = LEVEL_BUDGETS[search_level]
            candidate_summary = {
                "count": len(candidates),
                "by_direction": {
                    direction: sum(
                        1 for item in candidates if item["direction"] == direction
                    )
                    for direction in ("SOURCE_TO_TARGET", "TARGET_TO_SOURCE")
                },
                "top": [
                    {
                        "direction": item["direction"],
                        "source_ids": item["source_ids"],
                        "target_ids": item["target_ids"],
                        "score": item["score"],
                    }
                    for item in candidates[:10]
                ],
            }
            with db.connection:
                db.connection.execute(
                    """
                    INSERT INTO s16f_recovery_tasks(
                        task_id, project_id, window_id, scan_id, snapshot_id,
                        semantic_snapshot_hash, input_digest, extraction_set_id,
                        source_extraction_version_id, target_extraction_version_id,
                        overlay_version, chapter_id, chapter_mapping_id, search_level,
                        search_strategy_version, prompt_id, prompt_version,
                        prompt_sha256, provider_id, model_id, task_status,
                        is_test_fixture, parent_task_id, budget_json,
                        input_context_json, input_hash, candidate_summary_json,
                        error_message, escalation_reason, created_at, updated_at,
                        started_at, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        project_id,
                        window_id,
                        window["scan_id"],
                        window["snapshot_id"],
                        context["semantic_snapshot_hash"],
                        context["input_digest"],
                        context["extraction_set_id"],
                        context["source_extraction_version_id"],
                        context["target_extraction_version_id"],
                        context["overlay_version"],
                        context["chapter_id"],
                        context["chapter_mapping_id"],
                        search_level,
                        SEARCH_STRATEGY_VERSION,
                        PROMPT_ID,
                        PROMPT_VERSION,
                        prompt_sha,
                        provider_id,
                        model_id,
                        "CREATED",
                        1 if is_test_fixture else 0,
                        parent_task_id,
                        _dumps(
                            {
                                **budget,
                                "input_tokens_estimate": tokens,
                                "max_attempts": max_attempts,
                                "max_output_tokens": max_output_tokens
                                or budget["max_output_tokens"],
                                "fixture": is_test_fixture,
                            }
                        ),
                        _dumps(context),
                        input_hash,
                        _dumps(candidate_summary),
                        None,
                        escalation_reason,
                        created_at,
                        created_at,
                        None,
                        None,
                    ),
                )
                for candidate in candidates:
                    candidate_id = "RSC_" + _sha16(
                        {
                            "task_id": task_id,
                            "direction": candidate["direction"],
                            "rank": candidate["rank"],
                        }
                    )
                    db.connection.execute(
                        """
                        INSERT INTO s16f_recovery_candidates(
                            candidate_id, task_id, window_id, direction, rank,
                            source_ids_json, target_ids_json, score, basis_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            candidate_id,
                            task_id,
                            window_id,
                            candidate["direction"],
                            candidate["rank"],
                            _dumps(candidate["source_ids"]),
                            _dumps(candidate["target_ids"]),
                            float(candidate["score"]),
                            _dumps(candidate["basis"]),
                            created_at,
                        ),
                    )
            log_event(
                "INFO",
                "local_recovery.task.created",
                "Phase D local recovery task created (fixture-only)",
                project_id=project_id,
                stage="alignment",
                details={
                    "task_id": task_id,
                    "window_id": window_id,
                    "search_level": search_level,
                    "candidate_count": len(candidates),
                    "is_test_fixture": is_test_fixture,
                    "input_tokens_estimate": tokens,
                },
            )
            stored = self._task_row(db, project_id, task_id)
            payload = self._task_payload(
                db,
                project_id,
                stored,
                include_context=True,
                current_meta=self._metadata_from_snapshot(snapshot),
            )
            payload["created"] = True
            payload["prompt_rendered"] = bool(prompt_content)
            return payload
        finally:
            db.close()

    # ------------------------------------------------------------------ payloads
    def _task_payload(
        self,
        db: ProjectDatabase,
        project_id: str,
        task: dict[str, Any],
        *,
        include_context: bool = False,
        current_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = dict(task)
        payload["is_test_fixture"] = bool(task["is_test_fixture"])
        payload["budget"] = _loads(task.get("budget_json"), {})
        payload["candidate_summary"] = _loads(task.get("candidate_summary_json"), {})
        if include_context:
            payload["input_context"] = _loads(task.get("input_context_json"), {})
        payload.pop("input_context_json", None)
        payload.pop("budget_json", None)
        payload.pop("candidate_summary_json", None)
        attempt_count = db.connection.execute(
            "SELECT COUNT(*) FROM s16f_recovery_attempts WHERE task_id=?", (task["task_id"],)
        ).fetchone()[0]
        suggestion_count = db.connection.execute(
            "SELECT COUNT(*) FROM s16f_recovery_suggestions WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()[0]
        acceptable_count = db.connection.execute(
            "SELECT COUNT(*) FROM s16f_recovery_suggestions "
            "WHERE task_id=? AND status='ACCEPTABLE'",
            (task["task_id"],),
        ).fetchone()[0]
        payload["attempt_count"] = int(attempt_count)
        payload["suggestion_count"] = int(suggestion_count)
        payload["acceptable_suggestion_count"] = int(acceptable_count)
        if current_meta is None:
            current_meta = self._metadata_from_snapshot(
                self._current_snapshot(project_id)
            )
        differences = self._differences(self._task_metadata(task), current_meta)
        payload["validity"] = {"valid": not differences, "differences": differences}
        return payload

    def _attempt_payload(self, row: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        item["usage"] = _loads(item.pop("usage_json", None), {})
        item["usage_available"] = bool(item.get("usage_available"))
        item["validation_errors"] = _loads(
            item.pop("validation_errors_json", None), []
        )
        item["raw_response"] = _loads(item.pop("raw_response_json", None), None)
        item["is_test_fixture"] = bool(item.get("is_test_fixture"))
        return item

    def _suggestion_payload(self, row: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        item["suggestion"] = _loads(item.pop("suggestion_json", None), {})
        item["validation_errors"] = _loads(
            item.pop("validation_errors_json", None), []
        )
        item["warnings"] = _loads(item.pop("warnings_json", None), [])
        item["schema_valid"] = bool(item.get("schema_valid"))
        item["program_valid"] = bool(item.get("program_valid"))
        item["is_test_fixture"] = bool(item.get("is_test_fixture"))
        return item

    def list_tasks(
        self,
        project_id: str,
        *,
        window_id: str | None = None,
        status: str | None = None,
        search_level: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            clauses = ["project_id=?"]
            params: list[Any] = [project_id]
            for field, value in (
                ("window_id", window_id),
                ("task_status", status),
                ("search_level", search_level),
            ):
                if value:
                    clauses.append(f"{field}=?")
                    params.append(value)
            where = " AND ".join(clauses)
            total = db.connection.execute(
                f"SELECT COUNT(*) FROM s16f_recovery_tasks WHERE {where}", params
            ).fetchone()[0]
            current_meta = self._metadata_from_snapshot(self._current_snapshot(project_id))
            rows = [
                self._task_payload(
                    db, project_id, dict(row), current_meta=current_meta
                )
                for row in db.connection.execute(
                    f"SELECT * FROM s16f_recovery_tasks WHERE {where} "
                    "ORDER BY created_at DESC, task_id DESC LIMIT ? OFFSET ?",
                    params + [max(1, min(limit, 500)), max(0, offset)],
                ).fetchall()
            ]
            return {"tasks": rows, "total": int(total), "limit": limit, "offset": offset}
        finally:
            db.close()

    def get_task(
        self,
        project_id: str,
        task_id: str,
        *,
        include_context: bool = False,
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            task = self._task_row(db, project_id, task_id)
            return self._task_payload(
                db, project_id, task, include_context=include_context
            )
        finally:
            db.close()

    def list_candidates(
        self, project_id: str, task_id: str
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            self._task_row(db, project_id, task_id)
            rows = []
            for row in db.connection.execute(
                "SELECT * FROM s16f_recovery_candidates WHERE task_id=? "
                "ORDER BY rank",
                (task_id,),
            ).fetchall():
                item = dict(row)
                item["source_ids"] = _loads(item.pop("source_ids_json"), [])
                item["target_ids"] = _loads(item.pop("target_ids_json"), [])
                item["basis"] = _loads(item.pop("basis_json"), {})
                rows.append(item)
            return {"task_id": task_id, "candidates": rows, "count": len(rows)}
        finally:
            db.close()

    def list_attempts(self, project_id: str, task_id: str) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            self._task_row(db, project_id, task_id)
            rows = [
                self._attempt_payload(dict(row))
                for row in db.connection.execute(
                    "SELECT * FROM s16f_recovery_attempts WHERE task_id=? "
                    "ORDER BY attempt_number",
                    (task_id,),
                ).fetchall()
            ]
            return {"task_id": task_id, "attempts": rows, "count": len(rows)}
        finally:
            db.close()

    def list_suggestions(
        self, project_id: str, task_id: str
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            self._task_row(db, project_id, task_id)
            rows = [
                self._suggestion_payload(dict(row))
                for row in db.connection.execute(
                    "SELECT * FROM s16f_recovery_suggestions WHERE task_id=? "
                    "ORDER BY created_at, suggestion_id",
                    (task_id,),
                ).fetchall()
            ]
            return {"task_id": task_id, "suggestions": rows, "count": len(rows)}
        finally:
            db.close()

    def export_task(self, project_id: str, task_id: str) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            task = self._task_row(db, project_id, task_id)
            payload = self._task_payload(
                db, project_id, task, include_context=True
            )
        finally:
            db.close()
        return {
            "schema_version": "1.0.0",
            "stage": "16F-pre",
            "phase": "D",
            "project_id": project_id,
            "task": payload,
            "candidates": self.list_candidates(project_id, task_id)["candidates"],
            "attempts": self.list_attempts(project_id, task_id)["attempts"],
            "suggestions": self.list_suggestions(project_id, task_id)["suggestions"],
        }

    # ------------------------------------------------------------------ execution
    def _set_task_status(
        self,
        db: ProjectDatabase,
        project_id: str,
        task_id: str,
        status: str,
        **fields: Any,
    ) -> None:
        fields.pop("actor_id", None)
        fields.pop("actor_type", None)
        fields.pop("reason", None)
        task = self._task_row(db, project_id, task_id)
        if task["task_status"] == status:
            if fields:
                assignments = ", ".join(f"{key}=?" for key in fields)
                db.connection.execute(
                    f"UPDATE s16f_recovery_tasks SET {assignments}, updated_at=? WHERE task_id=?",
                    list(fields.values()) + [_now(), task_id],
                )
            return
        if status not in ALLOWED_TASK_TRANSITIONS.get(task["task_status"], set()):
            raise InvalidTaskTransitionError(
                f"illegal task transition {task['task_status']} -> {status}"
            )
        assignments = ", ".join(f"{key}=?" for key in fields)
        suffix = f", {assignments}" if assignments else ""
        db.connection.execute(
            f"UPDATE s16f_recovery_tasks SET task_status=?, updated_at=?{suffix} WHERE task_id=?",
            [status, _now()] + list(fields.values()) + [task_id],
        )

    def _attempt_dir(self, project_id: str, task_id: str, attempt: int) -> pathlib.Path:
        root = (
            self.runtime.project_dir(project_id)
            / "recovery_search"
            / "tasks"
            / task_id
        )
        return ensure_dir(root / f"attempt{attempt:03d}")

    def _allocate_attempt(
        self, db: ProjectDatabase, project_id: str, task_id: str
    ) -> tuple[int, pathlib.Path]:
        attempt = self._next_attempt_number(db, task_id)
        root = (
            self.runtime.project_dir(project_id)
            / "recovery_search"
            / "tasks"
            / task_id
        )
        while (root / f"attempt{attempt:03d}").exists():
            attempt += 1
        return attempt, ensure_dir(root / f"attempt{attempt:03d}")

    def _next_attempt_number(self, db: ProjectDatabase, task_id: str) -> int:
        row = db.connection.execute(
            "SELECT COALESCE(MAX(attempt_number), 0) FROM s16f_recovery_attempts WHERE task_id=?",
            (task_id,),
        ).fetchone()
        return int(row[0]) + 1

    def run_task(
        self,
        project_id: str,
        task_id: str,
        *,
        fixture_response: Any | None = None,
        fixture_scenario: str = "insufficient_evidence",
    ) -> dict[str, Any]:
        self._assert_project(project_id)
        db = self._db(project_id)
        try:
            task = self._task_row(db, project_id, task_id)
            if not bool(task["is_test_fixture"]):
                raise ProviderNotAuthorizedError(
                    "real provider tasks must use the explicit real-run endpoint"
                )
            self._require_provider(
                project_id, task["provider_id"], bool(task["is_test_fixture"])
            )
            current = self._current_snapshot(project_id)
            differences = self._differences(
                self._task_metadata(task), self._metadata_from_snapshot(current)
            )
            if differences:
                with db.connection:
                    self._set_task_status(
                        db,
                        project_id,
                        task_id,
                        "STALE",
                        error_message="snapshot/input changed after task creation",
                    )
                log_event(
                    "WARNING",
                    "local_recovery.task.stale",
                    "Phase D task invalidated before execution",
                    project_id=project_id,
                    stage="alignment",
                    details={"task_id": task_id, "differences": differences},
                )
                raise StaleRecoveryInputError(
                    "task input snapshot is stale; create a new task",
                    details={"differences": differences},
                )
            context = _loads(task["input_context_json"], {})
            context["task_id"] = task_id
            attempt_number, attempt_dir = self._allocate_attempt(
                db, project_id, task_id
            )
            request_started_at = _now()

            try:
                payload, content, raw_envelope = self._build_fixture_response(
                    task, context, fixture_response, fixture_scenario
                )
                provider_error = None
            except FixtureProviderError as exc:
                payload, content, raw_envelope = None, None, None
                provider_error = exc

            validation: dict[str, Any] | None = None
            if payload is not None:
                validation = self.validator.validate(payload, context)

            response_timestamp = _now()
            attempt_id = "RSA_" + _sha16(
                {"task_id": task_id, "attempt": attempt_number}
            )
            if provider_error is not None:
                validation_status = "ERROR"
                validation_errors = [f"PROVIDER_ERROR:{provider_error.message}"]
            elif payload is None:
                validation_status = "PARSE_ERROR"
                validation_errors = ["PARSE_ERROR:fixture response is not valid JSON"]
            elif not validation["schema_valid"]:
                validation_status = "SCHEMA_INVALID"
                validation_errors = validation["schema_errors"]
            elif not validation["program_valid"]:
                validation_status = "PROGRAM_INVALID"
                validation_errors = validation["program_errors"]
            else:
                validation_status = "VALID"
                validation_errors = []

            request_payload = {
                "task_id": task_id,
                "attempt": attempt_number,
                "provider_id": task["provider_id"],
                "model_id": task["model_id"],
                "search_level": task["search_level"],
                "input_hash": task["input_hash"],
                "prompt_id": task["prompt_id"],
                "prompt_version": task["prompt_version"],
                "prompt_sha256": task["prompt_sha256"],
                "fixture_scenario": fixture_scenario,
                "is_test_fixture": True,
                "created_at": request_started_at,
            }
            atomic_write_json(attempt_dir / "request.json", request_payload)
            response_payload = {
                "attempt_id": attempt_id,
                "task_id": task_id,
                "attempt": attempt_number,
                "provider_id": task["provider_id"],
                "model_id": task["model_id"],
                "fixture": True,
                "test_fixture": True,
                "scenario": fixture_scenario,
                "content": content,
                "envelope": raw_envelope,
                "validation_status": validation_status,
                "validation_errors": validation_errors,
                "usage_available": False,
                "note": "TEST_FIXTURE: this is a deterministic offline fixture, not a real model response",
                "created_at": response_timestamp,
            }
            atomic_write_json(attempt_dir / "response.json", response_payload)
            meta = {
                **request_payload,
                "attempt_id": attempt_id,
                "status": validation_status,
                "validation_errors": validation_errors,
                "response_path": str(attempt_dir / "response.json"),
                "saved_at": response_timestamp,
                "is_test_fixture": True,
                "usage_available": False,
            }
            atomic_write_json(attempt_dir / "meta.json", meta)

            with db.connection:
                self._set_task_status(
                    db,
                    project_id,
                    task_id,
                    "RUNNING",
                    started_at=request_started_at,
                    error_message=None,
                )
                db.connection.execute(
                    """
                    INSERT INTO s16f_recovery_attempts(
                        attempt_id, task_id, attempt_number, provider_id, model_id,
                        request_timestamp, response_timestamp, http_status,
                        finish_reason, raw_response_json, content, usage_json,
                        usage_available, validation_status, validation_errors_json,
                        error_summary, is_test_fixture, attempt_path, response_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        attempt_id,
                        task_id,
                        attempt_number,
                        task["provider_id"],
                        task["model_id"],
                        request_started_at,
                        response_timestamp,
                        None,
                        "TEST_FIXTURE" if provider_error is None else "ERROR",
                        _dumps(raw_envelope),
                        content,
                        _dumps(
                            {
                                "usage_available": False,
                                "note": "no real provider usage; TEST_FIXTURE",
                            }
                        ),
                        0,
                        validation_status,
                        _dumps(validation_errors),
                        (provider_error.message if provider_error else None),
                        1,
                        str(attempt_dir),
                        str(attempt_dir / "response.json"),
                    ),
                )
                if validation is not None and validation["schema_valid"]:
                    evaluated = {
                        item["suggestion_id"]: item
                        for item in validation.get("suggestions") or []
                    }
                    for suggestion in payload["suggestions"]:
                        item = evaluated.get(suggestion["suggestion_id"], {})
                        suggestion_id = "SUG_" + _sha16(
                            {
                                "task_id": task_id,
                                "attempt_id": attempt_id,
                                "suggestion_id": suggestion["suggestion_id"],
                            }
                        )
                        acceptable = bool(item.get("acceptable"))
                        db.connection.execute(
                            """
                            INSERT INTO s16f_recovery_suggestions(
                                suggestion_id, task_id, window_id, attempt_id,
                                hypothesis_type, suggestion_json, schema_valid,
                                program_valid, validation_errors_json, warnings_json,
                                structural_validity, semantic_confidence, status,
                                is_test_fixture, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                suggestion_id,
                                task_id,
                                task["window_id"],
                                attempt_id,
                                suggestion["hypothesis_type"],
                                _dumps(suggestion),
                                1,
                                1 if acceptable else 0,
                                _dumps(item.get("errors") or []),
                                _dumps(item.get("warnings") or []),
                                item.get("structural_validity")
                                or validation["structural_validity"],
                                float(suggestion["confidence"]),
                                "ACCEPTABLE" if acceptable else "INVALID",
                                1,
                                response_timestamp,
                            ),
                        )
                next_status = "FAILED" if provider_error is not None else "COMPLETED"
                completed_at = response_timestamp
                self._set_task_status(
                    db,
                    project_id,
                    task_id,
                    next_status,
                    completed_at=completed_at,
                    error_message=(
                        provider_error.message
                        if provider_error
                        else (
                            None
                            if validation_status in {"VALID"}
                            else f"attempt validation: {validation_status}"
                        )
                    ),
                )

            log_event(
                "INFO" if provider_error is None else "WARNING",
                "local_recovery.task.attempt",
                "Phase D fixture attempt archived",
                project_id=project_id,
                stage="alignment",
                details={
                    "task_id": task_id,
                    "attempt": attempt_number,
                    "validation_status": validation_status,
                    "is_test_fixture": True,
                },
            )
            stored = self._task_row(db, project_id, task_id)
            result = self._task_payload(
                db,
                project_id,
                stored,
                current_meta=self._metadata_from_snapshot(current),
            )
            result["attempt_id"] = attempt_id
            result["attempt"] = attempt_number
            result["validation_status"] = validation_status
            result["validation_errors"] = validation_errors
            result["validation"] = validation if validation else None
            result["response_path"] = str(attempt_dir / "response.json")
            return result
        finally:
            db.close()

    # ------------------------------------------------------------- real provider
    @staticmethod
    def _parse_json_content(content: str) -> tuple[dict[str, Any] | None, str | None]:
        text = (content or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        try:
            value = json.loads(text)
            if isinstance(value, dict):
                return value, None
            return None, "response JSON root is not an object"
        except json.JSONDecodeError as exc:
            start = text.find("{")
            end = text.rfind("}")
            if start >= 0 and end > start:
                try:
                    value = json.loads(text[start : end + 1])
                    if isinstance(value, dict):
                        return value, None
                except json.JSONDecodeError:
                    pass
            return None, f"invalid JSON: {exc.msg}"

    def run_real_task(
        self,
        project_id: str,
        task_id: str,
        *,
        authorized: bool,
        actor_id: str = "LOCAL_USER",
        reason: str,
    ) -> dict[str, Any]:
        if authorized is not True:
            raise ProviderNotAuthorizedError(
                "real recovery execution requires explicit user authorization"
            )
        if not (reason or "").strip():
            raise RecoveryBudgetError("a real-run reason is required")
        if project_id not in self.live_project_ids:
            raise ProviderNotAuthorizedError(
                "real recovery execution is restricted to the isolated live test project"
            )
        db = self._db(project_id)
        try:
            task = self._task_row(db, project_id, task_id)
            if bool(task["is_test_fixture"]):
                raise ProviderNotAuthorizedError(
                    "fixture tasks must use the fixture run endpoint"
                )
            self._require_provider(project_id, task["provider_id"], False)
            if self.prompt_registry is None:
                raise ProviderNotAuthorizedError("prompt registry is unavailable")
            budget = _loads(task.get("budget_json"), {})
            max_attempts = int(budget.get("max_attempts") or 1)
            attempts_done = db.connection.execute(
                "SELECT COUNT(*) FROM s16f_recovery_attempts WHERE task_id=?",
                (task_id,),
            ).fetchone()[0]
            if attempts_done >= max_attempts:
                raise RecoveryBudgetError(
                    f"attempt limit reached ({attempts_done}/{max_attempts})"
                )
            current = self._current_snapshot(project_id)
            differences = self._differences(
                self._task_metadata(task), self._metadata_from_snapshot(current)
            )
            if differences:
                with db.connection:
                    self._set_task_status(
                        db,
                        project_id,
                        task_id,
                        "STALE",
                        actor_id=actor_id,
                        reason="input changed before real run",
                        error_message="snapshot/input changed after task creation",
                    )
                raise StaleRecoveryInputError(
                    "task input snapshot is stale; create a new task",
                    details={"differences": differences},
                )
            context = _loads(task["input_context_json"], {})
            context["task_id"] = task_id
            prompt_content, prompt_sha = self._prompt_content(context)
            if not prompt_content:
                raise ProviderNotAuthorizedError("prompt could not be rendered")
            messages = [
                {"role": "system", "content": prompt_content},
                {"role": "user", "content": "Return the required JSON object now."},
            ]
            provider = self.providers.build_provider(task["provider_id"])
            provider_row = self.providers.get(task["provider_id"])
            attempt_number, attempt_dir = self._allocate_attempt(
                db, project_id, task_id
            )
            attempt_id = "RSA_" + _sha16(
                {"task_id": task_id, "attempt": attempt_number}
            )
            request_started_at = _now()
            request_payload = {
                "task_id": task_id,
                "attempt": attempt_number,
                "provider_id": task["provider_id"],
                "model_id": task["model_id"],
                "protocol": provider_row.get("protocol"),
                "prompt_id": task["prompt_id"],
                "prompt_version": task["prompt_version"],
                "prompt_sha256": prompt_sha,
                "input_hash": task["input_hash"],
                "search_level": task["search_level"],
                "max_attempts": max_attempts,
                "max_output_tokens": budget.get("max_output_tokens"),
                "is_test_fixture": False,
                "created_at": request_started_at,
            }
            atomic_write_json(attempt_dir / "request.json", request_payload)
            with db.connection:
                self._set_task_status(
                    db,
                    project_id,
                    task_id,
                    "RUNNING",
                    actor_id=actor_id,
                    reason=reason,
                    started_at=request_started_at,
                    error_message=None,
                )
            started = time.perf_counter()
            try:
                result = provider.chat(messages, response_format="json")
            except Exception as exc:  # noqa: BLE001
                from ..providers.errors import ProviderError, provider_error_context

                context_details = (
                    provider_error_context(exc)
                    if isinstance(exc, ProviderError)
                    else {"message": f"{type(exc).__name__}: {exc}"}
                )
                response_payload = {
                    "attempt_id": attempt_id,
                    "task_id": task_id,
                    "attempt": attempt_number,
                    "provider_id": task["provider_id"],
                    "model_id": task["model_id"],
                    "fixture": False,
                    "test_fixture": False,
                    "status": "ERROR",
                    "error": context_details,
                    "usage_available": False,
                    "created_at": _now(),
                }
                atomic_write_json(attempt_dir / "response.json", response_payload)
                atomic_write_json(
                    attempt_dir / "meta.json",
                    {
                        **request_payload,
                        "attempt_id": attempt_id,
                        "status": "ERROR",
                        "response_path": str(attempt_dir / "response.json"),
                        "saved_at": _now(),
                    },
                )
                with db.connection:
                    db.connection.execute(
                        """
                        INSERT INTO s16f_recovery_attempts(
                            attempt_id, task_id, attempt_number, provider_id, model_id,
                            request_timestamp, response_timestamp, http_status,
                            finish_reason, raw_response_json, content, usage_json,
                            usage_available, validation_status, validation_errors_json,
                            error_summary, is_test_fixture, attempt_path, response_path
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            attempt_id,
                            task_id,
                            attempt_number,
                            task["provider_id"],
                            task["model_id"],
                            request_started_at,
                            _now(),
                            None,
                            None,
                            _dumps(context_details),
                            None,
                            _dumps({"usage_available": False}),
                            0,
                            "ERROR",
                            _dumps([f"PROVIDER_ERROR:{type(exc).__name__}"]),
                            str(exc)[:2000],
                            0,
                            str(attempt_dir),
                            str(attempt_dir / "response.json"),
                        ),
                    )
                    self._set_task_status(
                        db,
                        project_id,
                        task_id,
                        "FAILED",
                        actor_id=actor_id,
                        reason="provider request failed",
                        completed_at=_now(),
                        error_message=f"{type(exc).__name__}: {exc}"[:2000],
                    )
                log_event(
                    "ERROR",
                    "local_recovery.real.failed",
                    "Real recovery provider request failed",
                    project_id=project_id,
                    stage="provider",
                    error_type=type(exc).__name__,
                    details={"task_id": task_id, "attempt": attempt_number},
                )
                raise
            latency_ms = (time.perf_counter() - started) * 1000
            response_timestamp = _now()
            usage = (
                result.usage.model_dump()
                if hasattr(result.usage, "model_dump")
                else dict(result.usage or {})
            )
            raw = result.raw_response if isinstance(result.raw_response, dict) else {}
            choices = raw.get("choices") if isinstance(raw.get("choices"), list) else []
            finish_reason = (
                choices[0].get("finish_reason")
                if choices and isinstance(choices[0], dict)
                else None
            )
            payload, parse_error = self._parse_json_content(result.content)
            validation = (
                self.validator.validate(payload, context) if payload is not None else None
            )
            if parse_error:
                validation_status = "PARSE_ERROR"
                validation_errors = [f"PARSE_ERROR:{parse_error}"]
            elif not validation["schema_valid"]:
                validation_status = "SCHEMA_INVALID"
                validation_errors = validation["schema_errors"]
            elif not validation["program_valid"]:
                validation_status = "PROGRAM_INVALID"
                validation_errors = validation["program_errors"]
            else:
                validation_status = "VALID"
                validation_errors = []
            response_payload = {
                "attempt_id": attempt_id,
                "task_id": task_id,
                "attempt": attempt_number,
                "provider_id": task["provider_id"],
                "model_id": result.model,
                "protocol": provider_row.get("protocol"),
                "fixture": False,
                "test_fixture": False,
                "content": result.content,
                "parsed": payload,
                "raw_response": raw,
                "usage": usage,
                "usage_available": bool(usage.get("usage_available")),
                "finish_reason": finish_reason,
                "latency_ms": latency_ms,
                "validation_status": validation_status,
                "validation_errors": validation_errors,
                "created_at": response_timestamp,
            }
            atomic_write_json(attempt_dir / "response.json", response_payload)
            atomic_write_json(
                attempt_dir / "meta.json",
                {
                    **request_payload,
                    "attempt_id": attempt_id,
                    "status": validation_status,
                    "response_path": str(attempt_dir / "response.json"),
                    "saved_at": response_timestamp,
                    "usage_available": bool(usage.get("usage_available")),
                },
            )
            with db.connection:
                db.connection.execute(
                    """
                    INSERT INTO s16f_recovery_attempts(
                        attempt_id, task_id, attempt_number, provider_id, model_id,
                        request_timestamp, response_timestamp, http_status,
                        finish_reason, raw_response_json, content, usage_json,
                        usage_available, validation_status, validation_errors_json,
                        error_summary, is_test_fixture, attempt_path, response_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        attempt_id,
                        task_id,
                        attempt_number,
                        task["provider_id"],
                        task["model_id"],
                        request_started_at,
                        response_timestamp,
                        200,
                        finish_reason,
                        _dumps(raw),
                        result.content,
                        _dumps(usage),
                        1 if usage.get("usage_available") else 0,
                        validation_status,
                        _dumps(validation_errors),
                        None,
                        0,
                        str(attempt_dir),
                        str(attempt_dir / "response.json"),
                    ),
                )
                if validation is not None and validation["schema_valid"]:
                    evaluated = {
                        item["suggestion_id"]: item
                        for item in validation.get("suggestions") or []
                    }
                    for suggestion in payload["suggestions"]:
                        item = evaluated.get(suggestion["suggestion_id"], {})
                        acceptable = bool(item.get("acceptable"))
                        suggestion_id = "SUG_" + _sha16(
                            {
                                "task_id": task_id,
                                "attempt_id": attempt_id,
                                "suggestion_id": suggestion["suggestion_id"],
                            }
                        )
                        db.connection.execute(
                            """
                            INSERT INTO s16f_recovery_suggestions(
                                suggestion_id, task_id, window_id, attempt_id,
                                hypothesis_type, suggestion_json, schema_valid,
                                program_valid, validation_errors_json, warnings_json,
                                structural_validity, semantic_confidence, status,
                                is_test_fixture, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                suggestion_id,
                                task_id,
                                task["window_id"],
                                attempt_id,
                                suggestion["hypothesis_type"],
                                _dumps(suggestion),
                                1,
                                1 if acceptable else 0,
                                _dumps(item.get("errors") or []),
                                _dumps(item.get("warnings") or []),
                                item.get("structural_validity")
                                or validation["structural_validity"],
                                float(suggestion["confidence"]),
                                "ACCEPTABLE" if acceptable else "INVALID",
                                0,
                                response_timestamp,
                            ),
                        )
                next_status = (
                    "INVALID_RESPONSE"
                    if parse_error or (validation and not validation["schema_valid"])
                    else "COMPLETED"
                )
                self._set_task_status(
                    db,
                    project_id,
                    task_id,
                    next_status,
                    actor_id=actor_id,
                    reason=reason,
                    completed_at=response_timestamp,
                    error_message=(
                        f"attempt validation: {validation_status}"
                        if validation_status not in {"VALID"}
                        else None
                    ),
                )
            log_event(
                "INFO",
                "local_recovery.real.completed",
                "Real recovery provider request completed",
                project_id=project_id,
                stage="provider",
                details={
                    "task_id": task_id,
                    "attempt": attempt_number,
                    "validation_status": validation_status,
                    "usage_available": bool(usage.get("usage_available")),
                },
            )
            result_payload = self._task_payload(
                db,
                project_id,
                self._task_row(db, project_id, task_id),
                include_context=True,
            )
            result_payload["attempt_id"] = attempt_id
            result_payload["attempt"] = attempt_number
            result_payload["validation_status"] = validation_status
            result_payload["validation_errors"] = validation_errors
            result_payload["validation"] = validation
            result_payload["response_path"] = str(attempt_dir / "response.json")
            result_payload["finish_reason"] = finish_reason
            result_payload["usage"] = usage
            result_payload["changed"] = True
            return result_payload
        finally:
            db.close()

    def cancel_task(
        self, project_id: str, task_id: str, *, actor_id: str = "LOCAL_USER"
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            row = self._task_row(db, project_id, task_id)
            if row["task_status"] == "CANCELLED":
                result = self._task_payload(db, project_id, row)
                result["changed"] = False
                return result
            if row["task_status"] != "CREATED":
                raise InvalidTaskTransitionError(
                    "only CREATED tasks can be cancelled; a request already running cannot be cancelled"
                )
            with db.connection:
                self._set_task_status(
                    db,
                    project_id,
                    task_id,
                    "CANCELLED",
                    actor_id=actor_id,
                    reason="cancelled by user before execution",
                )
            result = self._task_payload(db, project_id, self._task_row(db, project_id, task_id))
            result["changed"] = True
            return result
        finally:
            db.close()

    # ------------------------------------------------------------ suggestion review
    def review_suggestion(
        self,
        project_id: str,
        task_id: str,
        suggestion_id: str,
        *,
        action: str,
        reason: str = "",
        revised_suggestion: dict[str, Any] | None = None,
        actor_id: str = "LOCAL_USER",
    ) -> dict[str, Any]:
        if project_id not in self.live_project_ids:
            raise ProviderNotAuthorizedError(
                "suggestion review is restricted to the isolated live test project"
            )
        normalized = action.upper()
        if normalized not in {"ACCEPT", "REJECT", "DEFER"}:
            raise LocalRecoveryError(f"unsupported review action: {action}")
        db = self._db(project_id)
        try:
            task = self._task_row(db, project_id, task_id)
            if bool(task["is_test_fixture"]):
                raise ProviderNotAuthorizedError(
                    "fixture suggestions cannot enter the real review workflow"
                )
            row = db.connection.execute(
                "SELECT * FROM s16f_recovery_suggestions WHERE task_id=? AND suggestion_id=?",
                (task_id, suggestion_id),
            ).fetchone()
            if row is None:
                raise RecoveryTaskNotFoundError(
                    f"suggestion not found: {suggestion_id}"
                )
            original = _loads(dict(row)["suggestion_json"], {})
            review_id = "SRV_" + _sha16(
                {
                    "project_id": project_id,
                    "task_id": task_id,
                    "suggestion_id": suggestion_id,
                    "action": normalized,
                    "at": _now(),
                }
            )
            status_map = {
                "ACCEPT": "ACCEPTED",
                "REJECT": "REJECTED",
                "DEFER": "DEFERRED",
            }
            with db.connection:
                db.connection.execute(
                    """
                    INSERT INTO s16f_suggestion_reviews(
                        review_id, project_id, task_id, suggestion_id, action,
                        reason, actor_type, actor_id, original_suggestion_json,
                        revised_suggestion_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        review_id,
                        project_id,
                        task_id,
                        suggestion_id,
                        normalized,
                        reason,
                        "LOCAL_USER",
                        actor_id,
                        _dumps(original),
                        _dumps(revised_suggestion or {}),
                        _now(),
                    ),
                )
                db.connection.execute(
                    "UPDATE s16f_recovery_suggestions SET status=? WHERE task_id=? AND suggestion_id=?",
                    (status_map[normalized], task_id, suggestion_id),
                )
            return self.get_suggestion(
                project_id, task_id, suggestion_id
            )
        finally:
            db.close()

    def list_suggestion_reviews(
        self, project_id: str, task_id: str
    ) -> dict[str, Any]:
        if project_id not in self.live_project_ids:
            raise ProviderNotAuthorizedError(
                "suggestion review is restricted to the isolated live test project"
            )
        db = self._db(project_id)
        try:
            self._task_row(db, project_id, task_id)
            rows = [
                {
                    **dict(row),
                    "original_suggestion": _loads(
                        row["original_suggestion_json"], {}
                    ),
                    "revised_suggestion": _loads(
                        row["revised_suggestion_json"], {}
                    ),
                }
                for row in db.connection.execute(
                    "SELECT * FROM s16f_suggestion_reviews "
                    "WHERE project_id=? AND task_id=? ORDER BY created_at, rowid",
                    (project_id, task_id),
                ).fetchall()
            ]
            for row in rows:
                row.pop("original_suggestion_json", None)
                row.pop("revised_suggestion_json", None)
            return {"task_id": task_id, "reviews": rows, "count": len(rows)}
        finally:
            db.close()

    def get_suggestion(
        self, project_id: str, task_id: str, suggestion_id: str
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            self._task_row(db, project_id, task_id)
            row = db.connection.execute(
                "SELECT * FROM s16f_recovery_suggestions WHERE task_id=? AND suggestion_id=?",
                (task_id, suggestion_id),
            ).fetchone()
            if row is None:
                raise RecoveryTaskNotFoundError(
                    f"suggestion not found: {suggestion_id}"
                )
            payload = self._suggestion_payload(dict(row))
            payload["reviews"] = [
                {
                    **dict(review),
                    "original_suggestion": _loads(
                        review["original_suggestion_json"], {}
                    ),
                    "revised_suggestion": _loads(
                        review["revised_suggestion_json"], {}
                    ),
                }
                for review in db.connection.execute(
                    "SELECT * FROM s16f_suggestion_reviews "
                    "WHERE project_id=? AND task_id=? AND suggestion_id=? "
                    "ORDER BY created_at, rowid",
                    (project_id, task_id, suggestion_id),
                ).fetchall()
            ]
            for review in payload["reviews"]:
                review.pop("original_suggestion_json", None)
                review.pop("revised_suggestion_json", None)
            return payload
        finally:
            db.close()

    # ------------------------------------------------------------ fixture builder
    @staticmethod
    def _relation(
        source: list[str],
        target: list[str],
        *,
        alignment_id: str | None = None,
        status: str | None = None,
        rationale: str | None = None,
    ) -> dict[str, Any]:
        return {
            "alignment_id": alignment_id,
            "source_paragraph_ids": list(source),
            "target_paragraph_ids": list(target),
            "status": status,
            "rationale": rationale,
        }

    @staticmethod
    def _compact_relation(relation: dict[str, Any]) -> dict[str, Any]:
        return {
            "alignment_id": relation.get("alignment_id"),
            "source_paragraph_ids": list(relation.get("source_paragraph_ids") or []),
            "target_paragraph_ids": list(relation.get("target_paragraph_ids") or []),
            "status": relation.get("status"),
            "rationale": relation.get("rationale"),
        }

    def _accounted_relations(
        self,
        context: dict[str, Any],
        affected: set[str],
        exclude_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        exclude = exclude_ids or set()
        result = []
        for relation in context.get("chapter_relations") or []:
            if relation["alignment_id"] in exclude:
                continue
            ids = set(relation.get("source_paragraph_ids") or []) | set(
                relation.get("target_paragraph_ids") or []
            )
            if ids & affected:
                result.append(self._compact_relation(relation))
        return result

    def _base_fixture(
        self, task: dict[str, Any], suggestions: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return {
            "window_id": task["window_id"],
            "search_task_id": task["task_id"],
            "search_level": task["search_level"],
            "base_snapshot_id": task["snapshot_id"],
            "base_overlay_version": int(task["overlay_version"]),
            "suggestions": suggestions,
        }

    def _fixture_suggestion(
        self,
        task: dict[str, Any],
        context: dict[str, Any],
        *,
        hypothesis_type: str,
        current_relations: list[dict[str, Any]],
        proposed_relations: list[dict[str, Any]],
        preserved_relations: list[dict[str, Any]],
        unresolved_relations: list[dict[str, Any]],
        affected_source: list[str],
        affected_target: list[str],
        observation: str,
        reasoning: str,
        confidence: float,
        alternatives: list[str] | None = None,
        limitations: list[str] | None = None,
        suffix: str = "",
    ) -> dict[str, Any]:
        suggestion_id = "SUG_FIXTURE_" + _sha16(
            {
                "task_id": task["task_id"],
                "hypothesis_type": hypothesis_type,
                "source": affected_source,
                "target": affected_target,
                "suffix": suffix,
            }
        )
        return {
            "suggestion_id": suggestion_id,
            "hypothesis_type": hypothesis_type,
            "current_relations": current_relations,
            "proposed_relations": proposed_relations,
            "affected_source_paragraph_ids": affected_source,
            "affected_target_paragraph_ids": affected_target,
            "preserved_relations": preserved_relations,
            "unresolved_relations": unresolved_relations,
            "evidence": [
                {
                    "observation": observation,
                    "paragraph_ids": sorted(set(affected_source) | set(affected_target)),
                    "alignment_ids": sorted(
                        {
                            relation["alignment_id"]
                            for relation in current_relations
                            if relation.get("alignment_id")
                        }
                    ),
                }
            ],
            "reasoning": reasoning,
            "confidence": max(0.0, min(1.0, float(confidence))),
            "alternative_explanations": list(alternatives or []),
            "limitations": list(limitations or [])
            + ["TEST_FIXTURE: deterministic offline fixture, not a real model conclusion"],
        }

    def _window_relations(
        self, context: dict[str, Any]
    ) -> list[dict[str, Any]]:
        window_ids = set(context["window"]["related_alignment_ids"])
        return [
            self._compact_relation(relation)
            for relation in context["chapter_relations"]
            if relation["alignment_id"] in window_ids
        ]

    def _window_affected(
        self, context: dict[str, Any]
    ) -> tuple[list[str], list[str]]:
        source: set[str] = set()
        target: set[str] = set()
        for relation in self._window_relations(context):
            source |= set(relation["source_paragraph_ids"])
            target |= set(relation["target_paragraph_ids"])
        source |= set(context["window"].get("source_paragraph_ids") or [])
        target |= set(context["window"].get("target_paragraph_ids") or [])
        return sorted(source), sorted(target)

    def _fixture_relationships(
        self, context: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], list[str], list[str], list[dict[str, Any]]]:
        window_relations = self._window_relations(context)
        source, target = self._window_affected(context)
        affected = set(source) | set(target)
        others = [
            relation
            for relation in self._accounted_relations(context, affected)
            if relation["alignment_id"]
            not in {item["alignment_id"] for item in window_relations}
        ]
        return window_relations, source, target, others

    def _build_fixture_response(
        self,
        task: dict[str, Any],
        context: dict[str, Any],
        fixture_response: Any | None,
        scenario: str,
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        if fixture_response is not None:
            if isinstance(fixture_response, str):
                try:
                    payload = json.loads(fixture_response)
                except json.JSONDecodeError as exc:
                    raise LocalRecoveryError(f"fixture response is not JSON: {exc}") from exc
            elif isinstance(fixture_response, dict):
                payload = fixture_response
            else:
                raise LocalRecoveryError("fixture response must be a JSON object or string")
            content = _dumps(payload)
            envelope = {
                "fixture": True,
                "test_fixture": True,
                "scenario": "explicit_fixture_response",
                "provider_id": task["provider_id"],
                "model_id": task["model_id"],
                "payload": payload,
            }
            return payload, content, envelope

        if scenario == "simulated_provider_error":
            raise FixtureProviderError("simulated fixture provider failure")

        window_relations, source_ids, target_ids, other_relations = self._fixture_relationships(
            context
        )
        affected = set(source_ids) | set(target_ids)
        suggestions: list[dict[str, Any]] = []

        if scenario in {"insufficient_evidence", "keep_current", "multi_hypothesis"}:
            if scenario in {"keep_current", "multi_hypothesis"}:
                suggestions.append(
                    self._fixture_suggestion(
                        task,
                        context,
                        hypothesis_type="KEEP_CURRENT",
                        current_relations=window_relations,
                        proposed_relations=window_relations,
                        preserved_relations=other_relations,
                        unresolved_relations=[],
                        affected_source=source_ids,
                        affected_target=target_ids,
                        observation=(
                            "TEST_FIXTURE: the current window relations are internally "
                            "consistent in order and cardinality."
                        ),
                        reasoning=(
                            "Deterministic fixture that demonstrates the preferred "
                            "KEEP_CURRENT hypothesis for offline validation."
                        ),
                        confidence=0.5,
                        alternatives=["A local shift cannot be excluded without semantic review."],
                        suffix="keep",
                    )
                )
            if scenario in {"insufficient_evidence", "multi_hypothesis"}:
                suggestions.append(
                    self._fixture_suggestion(
                        task,
                        context,
                        hypothesis_type="INSUFFICIENT_EVIDENCE",
                        current_relations=window_relations,
                        proposed_relations=[],
                        preserved_relations=window_relations + other_relations,
                        unresolved_relations=[],
                        affected_source=source_ids,
                        affected_target=target_ids,
                        observation=(
                            "TEST_FIXTURE: no semantic model was called, so the offline "
                            "fixture cannot establish a better alignment."
                        ),
                        reasoning=(
                            "Insufficient evidence is the correct fixture outcome. "
                            "No repair is invented."
                        ),
                        confidence=0.0,
                        limitations=["Offline fixture only; semantic judgement is unavailable."],
                        suffix="insufficient",
                    )
                )
            if scenario == "multi_hypothesis":
                if window_relations:
                    target_relation = window_relations[0]
                    remaining = [
                        relation
                        for relation in window_relations
                        if relation["alignment_id"]
                        != target_relation["alignment_id"]
                    ]
                    suggestions.append(
                        self._fixture_suggestion(
                            task,
                            context,
                            hypothesis_type="MARK_UNRESOLVED",
                            current_relations=[target_relation],
                            proposed_relations=[],
                            preserved_relations=remaining + other_relations,
                            unresolved_relations=[target_relation],
                            affected_source=target_relation["source_paragraph_ids"],
                            affected_target=target_relation["target_paragraph_ids"],
                            observation=(
                                "TEST_FIXTURE: one local relation could reasonably be "
                                "marked unresolved rather than forced to a new target."
                            ),
                            reasoning=(
                                "Demonstrates the MARK_UNRESOLVED hypothesis without "
                                "inventing a target correspondence."
                            ),
                            confidence=0.2,
                            suffix="unresolved",
                        )
                    )
                candidates = self.list_candidates_by_context(context)
                used = False
                for candidate in candidates:
                    if used:
                        break
                    source = [pid for pid in candidate["source_ids"] if pid in affected]
                    target = list(candidate["target_ids"])
                    if not source or not target:
                        continue
                    current = [
                        relation
                        for relation in window_relations
                        if (
                            set(relation["source_paragraph_ids"]) & set(source)
                            or set(relation["target_paragraph_ids"]) & set(target)
                        )
                    ]
                    if not current:
                        continue
                    target_ordinals = _body_ordinals(target, context["paragraph_index"])
                    current_target_ordinals = []
                    for relation in current:
                        current_target_ordinals.extend(
                            _body_ordinals(
                                relation["target_paragraph_ids"], context["paragraph_index"]
                            )
                        )
                    if (
                        target_ordinals
                        and current_target_ordinals
                        and abs(
                            target_ordinals[0] - current_target_ordinals[0]
                        )
                        > 3
                    ):
                        continue
                    current_ids = {relation["alignment_id"] for relation in current}
                    preserved = [
                        relation
                        for relation in other_relations
                        if relation["alignment_id"] not in current_ids
                    ]
                    suggestion = self._fixture_suggestion(
                        task,
                        context,
                        hypothesis_type="SHIFT_ALIGNMENT",
                        current_relations=current,
                        proposed_relations=[
                            self._relation(source, target, status="LOW")
                        ],
                        preserved_relations=preserved,
                        unresolved_relations=[],
                        affected_source=sorted(set(source)),
                        affected_target=sorted(
                            set(target)
                            | {
                                pid
                                for relation in current
                                for pid in relation["target_paragraph_ids"]
                            }
                        ),
                        observation=(
                            "TEST_FIXTURE: a nearby free target group has a stronger "
                            f"ordinal and neighbour score ({candidate['score']})."
                        ),
                        reasoning=(
                            "Deterministic fixture that demonstrates expressing a "
                            "concrete alternative alignment candidate for validation."
                        ),
                        confidence=0.35,
                        alternatives=[
                            "The current relation may still be the correct translation correspondence."
                        ],
                        limitations=[
                            "Candidate ranking is structural only, not semantic."
                        ],
                        suffix=f"shift{candidate['rank']}",
                    )
                    suggestions.append(suggestion)
                    used = True
        elif scenario == "invalid_unknown_paragraph":
            relation = self._relation(
                source_ids[:1] or ["S_UNKNOWN_P0001"],
                ["T_CH999_P9999"],
                status="LOW",
            )
            suggestions.append(
                self._fixture_suggestion(
                    task,
                    context,
                    hypothesis_type="REPLACE_RELATION",
                    current_relations=window_relations[:1],
                    proposed_relations=[relation],
                    preserved_relations=other_relations,
                    unresolved_relations=[],
                    affected_source=source_ids[:1],
                    affected_target=target_ids[:1],
                    observation="TEST_FIXTURE: deliberately invalid unknown paragraph ID.",
                    reasoning="Negative fixture used to prove program validation rejects invented IDs.",
                    confidence=0.2,
                    suffix="unknown",
                )
            )
        elif scenario == "invalid_cross_chapter":
            foreign = [
                pid
                for pid in sorted(context.get("foreign_paragraph_index") or {})
                if (context["foreign_paragraph_index"][pid]["side"] == "target")
            ][:1]
            relation = self._relation(
                source_ids[:1] or ["S_UNKNOWN_P0001"],
                foreign or ["T_CH999_P9999"],
                status="LOW",
            )
            suggestions.append(
                self._fixture_suggestion(
                    task,
                    context,
                    hypothesis_type="REPLACE_RELATION",
                    current_relations=window_relations[:1],
                    proposed_relations=[relation],
                    preserved_relations=other_relations,
                    unresolved_relations=[],
                    affected_source=source_ids[:1],
                    affected_target=target_ids[:1],
                    observation="TEST_FIXTURE: deliberately invalid cross-chapter target.",
                    reasoning="Negative fixture used to prove chapter-boundary enforcement.",
                    confidence=0.2,
                    suffix="cross",
                )
            )
        elif scenario == "invalid_manual_protection":
            manual = (context.get("manual_relations") or [])[:1]
            if manual:
                relation = self._compact_relation(manual[0])
                proposals = [relation]
                current = [relation]
                affected_source = relation["source_paragraph_ids"]
                affected_target = relation["target_paragraph_ids"]
            else:
                proposals = [self._relation(source_ids[:1], target_ids[:1])]
                current = window_relations[:1]
                affected_source = source_ids[:1]
                affected_target = target_ids[:1]
            suggestions.append(
                self._fixture_suggestion(
                    task,
                    context,
                    hypothesis_type="REPLACE_RELATION",
                    current_relations=current,
                    proposed_relations=proposals,
                    preserved_relations=other_relations,
                    unresolved_relations=[],
                    affected_source=affected_source,
                    affected_target=affected_target,
                    observation="TEST_FIXTURE: deliberately proposes touching a protected manual relation.",
                    reasoning="Negative fixture used to prove Stage 16E manual protection.",
                    confidence=0.2,
                    suffix="manual",
                )
            )
        elif scenario == "invalid_empty_relation":
            suggestions.append(
                self._fixture_suggestion(
                    task,
                    context,
                    hypothesis_type="REPLACE_RELATION",
                    current_relations=window_relations[:1],
                    proposed_relations=[self._relation([], [])],
                    preserved_relations=other_relations,
                    unresolved_relations=[],
                    affected_source=source_ids[:1],
                    affected_target=target_ids[:1],
                    observation="TEST_FIXTURE: deliberately empty proposed relation.",
                    reasoning="Negative fixture used to prove empty relations are rejected.",
                    confidence=0.1,
                    suffix="empty",
                )
            )
        elif scenario == "invalid_duplicate_owner":
            source = source_ids[:1] or ["S_UNKNOWN_P0001"]
            suggestions.append(
                self._fixture_suggestion(
                    task,
                    context,
                    hypothesis_type="SPLIT_RELATION",
                    current_relations=window_relations[:1],
                    proposed_relations=[
                        self._relation(source, target_ids[:1]),
                        self._relation(source, target_ids[1:2] or target_ids[:1]),
                    ],
                    preserved_relations=other_relations,
                    unresolved_relations=[],
                    affected_source=source_ids[:1],
                    affected_target=target_ids[:2],
                    observation="TEST_FIXTURE: deliberately reuses one source paragraph twice.",
                    reasoning="Negative fixture used to prove duplicate ownership is rejected.",
                    confidence=0.1,
                    suffix="duplicate",
                )
            )
        else:
            raise LocalRecoveryError(f"unknown fixture scenario: {scenario}")

        payload = self._base_fixture(task, suggestions)
        content = _dumps(payload)
        envelope = {
            "fixture": True,
            "test_fixture": True,
            "scenario": scenario,
            "provider_id": task["provider_id"],
            "model_id": task["model_id"],
            "payload": payload,
        }
        return payload, content, envelope

    def list_candidates_by_context(
        self, context: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Recompute candidates from a frozen context (used by fixtures)."""

        snapshot = {
            "project_id": context["project_id"],
            "snapshot_id": context["snapshot_id"],
            "relation_semantic_hash": context["semantic_snapshot_hash"],
            "input_digest": context["input_digest"],
            "overlay_version": context["overlay_version"],
            "extraction_set_id": context["extraction_set_id"],
            "source_extraction_version_id": context["source_extraction_version_id"],
            "target_extraction_version_id": context["target_extraction_version_id"],
            "relations": [],
        }
        return self._build_candidates(context, snapshot)

    # ------------------------------------------------------------------- preview
    def preview_context(
        self,
        project_id: str,
        window_id: str,
        search_level: str = "L1",
        *,
        escalation_reason: str | None = None,
    ) -> dict[str, Any]:
        self._assert_project(project_id)
        search_level = search_level.upper()
        if search_level not in SEARCH_LEVELS:
            raise InvalidSearchLevelError(f"unknown search level: {search_level}")
        window = self.windows.get_window(project_id, window_id, check_validity=True)
        if not window["validity"]["valid"]:
            raise StaleRecoveryInputError("anomaly window is stale")
        snapshot = self._current_snapshot(project_id)
        differences = self._differences(
            self._window_scan_metadata(window),
            self._metadata_from_snapshot(snapshot),
        )
        if differences:
            raise StaleRecoveryInputError(
                "window snapshot/input no longer matches the live project",
                details={"differences": differences},
            )
        task_id = "RST_PREVIEW"
        context, current_relations, tokens = self._build_context(
            project_id, task_id, window, snapshot, search_level, escalation_reason
        )
        candidates = self._build_candidates(context, snapshot)
        return {
            "window_id": window_id,
            "search_level": search_level,
            "input_tokens_estimate": tokens,
            "current_relations": current_relations,
            "candidates": candidates,
            "context": context,
        }


def _lexical_tokens(text: str) -> list[str]:
    import re

    tokens = re.findall(r"[A-Za-z][A-Za-z'鈥橽-]{1,}|\d+", text or "")
    return [token.casefold() for token in tokens]


__all__ = [
    "LocalRecoveryError",
    "RecoveryProjectNotAuthorizedError",
    "RecoveryTaskNotFoundError",
    "InvalidSearchLevelError",
    "RecoveryBudgetError",
    "StaleRecoveryInputError",
    "ProviderNotAuthorizedError",
    "LevelEscalationError",
    "InvalidTaskTransitionError",
    "LocalRecoveryValidator",
    "LocalRecoveryService",
    "SEARCH_LEVELS",
    "LEVEL_BUDGETS",
    "FIXTURE_PROVIDER_ID",
    "SEARCH_STRATEGY_VERSION",
    "PROMPT_ID",
    "PROMPT_VERSION",
]


