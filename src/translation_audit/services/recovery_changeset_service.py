"""Stage 16F-pre Phase E recovery changesets and safe apply.

The service is deny-by-default: only explicitly allowed test projects can be
opened. The authorized Phase C/D project and the original project are always
protected from writes. No real provider is called, and Phase E never applies a
changeset to the authorized working project.
"""

from __future__ import annotations

import copy
import hashlib
import json
import pathlib
import re
from datetime import datetime, timezone
from typing import Any

import jsonschema

from ..alignment.integrity_scanner import (
    build_project_snapshot,
    scan_project,
    scan_snapshot,
)
from ..utils.paths import atomic_write_bytes, atomic_write_json, ensure_dir, read_json
from .alignment_editor_service import AlignmentEditorService, relation_type
from .errors import ServiceError
from .event_log import log_event
from .extraction_service import ExtractionService
from .migrations import PHASE_E_MIGRATIONS, apply_migrations
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import ProjectDatabase

CHANGE_TYPES = (
    "KEEP_CURRENT",
    "REPLACE_RELATION",
    "SPLIT_RELATION",
    "MERGE_RELATIONS",
    "SHIFT_ALIGNMENT",
    "MARK_UNRESOLVED",
)
CHANGESET_STATUSES = (
    "DRAFT",
    "VALIDATED",
    "CONFLICTED",
    "APPROVED",
    "APPLIED",
    "UNDONE",
    "REJECTED",
    "STALE",
)
ALLOWED_TRANSITIONS = {
    "DRAFT": {"VALIDATED", "CONFLICTED", "REJECTED", "STALE"},
    "VALIDATED": {"APPROVED", "CONFLICTED", "REJECTED", "STALE"},
    "CONFLICTED": {"VALIDATED", "REJECTED", "STALE"},
    "APPROVED": {"APPLIED", "CONFLICTED", "REJECTED", "STALE"},
    "APPLIED": {"UNDONE", "STALE", "CONFLICTED"},
    "UNDONE": set(),
    "REJECTED": set(),
    "STALE": set(),
}
ACTIVE_CONFLICT_STATUSES = ("VALIDATED", "APPROVED", "APPLIED")
DEFAULT_PROTECTED_PROJECTS = ("PRJ_7c2bfa6963a0", "PRJ_55771b9c800c")
SCHEMA_RELATIVE = "schemas/recovery_changeset.schema.json"
_ALIGNMENT_SUFFIX = re.compile(r"_(\d+)$")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _sha16(value: Any) -> str:
    return _sha(value)[:16]


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _ids(relation: dict[str, Any], key: str) -> list[str]:
    return [str(value) for value in relation.get(key) or []]


class RecoveryChangesetError(ServiceError):
    code = "RECOVERY_CHANGESET_ERROR"
    status_code = 400


class ChangesetNotFoundError(RecoveryChangesetError):
    code = "CHANGESET_NOT_FOUND"
    status_code = 404


class ChangesetProjectNotAuthorizedError(RecoveryChangesetError):
    code = "CHANGESET_PROJECT_NOT_AUTHORIZED"
    status_code = 403


class ProtectedProjectError(RecoveryChangesetError):
    code = "PROTECTED_PROJECT"
    status_code = 403


class StaleChangesetError(RecoveryChangesetError):
    code = "STALE_CHANGESET"
    status_code = 409


class ChangesetConflictError(RecoveryChangesetError):
    code = "CHANGESET_CONFLICT"
    status_code = 409


class InvalidChangesetTransitionError(RecoveryChangesetError):
    code = "INVALID_CHANGESET_TRANSITION"
    status_code = 409


class ApplyNotAuthorizedError(RecoveryChangesetError):
    code = "APPLY_NOT_AUTHORIZED"
    status_code = 403


class UndoConflictError(RecoveryChangesetError):
    code = "UNDO_CONFLICT"
    status_code = 409


class RecoveryChangesetValidator:
    def __init__(self, schema_path: pathlib.Path | str | None = None) -> None:
        if schema_path is None:
            schema_path = pathlib.Path(__file__).resolve().parents[3] / SCHEMA_RELATIVE
        self.schema_path = pathlib.Path(schema_path)
        self.schema = read_json(self.schema_path)
        self.validator = jsonschema.Draft202012Validator(self.schema)

    def validate_schema(self, payload: Any) -> dict[str, Any]:
        errors = []
        for error in sorted(
            self.validator.iter_errors(payload), key=lambda item: list(item.path)
        ):
            location = "/".join(str(part) for part in error.path) or "$"
            errors.append(f"SCHEMA:{location}:{error.message}")
        return {"valid": not errors, "errors": errors}


class RecoveryChangesetService:
    def __init__(
        self,
        runtime: RuntimeConfig,
        projects: ProjectService,
        extraction: ExtractionService,
        editor: AlignmentEditorService,
        *,
        allowed_project_ids: set[str] | None = None,
        protected_project_ids: set[str] | None = None,
        read_only_project_ids: set[str] | None = None,
        live_test_project_ids: set[str] | None = None,
        validator: RecoveryChangesetValidator | None = None,
    ) -> None:
        self.runtime = runtime
        self.projects = projects
        self.extraction = extraction
        self.editor = editor
        self.allowed_project_ids = set(allowed_project_ids or [])
        self.protected_project_ids = set(
            protected_project_ids or DEFAULT_PROTECTED_PROJECTS
        )
        self.read_only_project_ids = set(
            read_only_project_ids or {"PRJ_7c2bfa6963a0"}
        )
        self.live_test_project_ids = set(live_test_project_ids or [])
        self.validator = validator or RecoveryChangesetValidator()

    # ------------------------------------------------------------------ guards
    def _assert_write_project(self, project_id: str) -> None:
        if project_id in self.protected_project_ids:
            raise ProtectedProjectError(
                "Phase E is read-only for the authorized and original projects"
            )
        if (
            project_id not in self.allowed_project_ids
            and project_id not in self.live_test_project_ids
        ):
            raise ChangesetProjectNotAuthorizedError(
                "Phase E apply is not authorized for this project"
            )
        self.projects.get_project(project_id)

    def _assert_apply_project(self, project_id: str) -> None:
        if project_id in self.live_test_project_ids and project_id not in self.allowed_project_ids:
            raise ProtectedProjectError(
                "Apply and Undo are disabled for the live recovery test project until separately authorized"
            )
        self._assert_write_project(project_id)

    def _assert_read_project(self, project_id: str) -> None:
        if project_id in self.allowed_project_ids or project_id in self.read_only_project_ids:
            self.projects.get_project(project_id)
            return
        raise ChangesetProjectNotAuthorizedError(
            "project is not authorized for Phase E"
        )

    def _is_read_only(self, project_id: str) -> bool:
        return (
            project_id in self.read_only_project_ids
            and project_id not in self.allowed_project_ids
        )

    def _db(self, project_id: str) -> ProjectDatabase:
        self._assert_write_project(project_id)
        db = ProjectDatabase(self.runtime.project_db_path(project_id))
        try:
            apply_migrations(db.connection, PHASE_E_MIGRATIONS, "phase-e")
        except Exception:
            db.close()
            raise
        return db

    def _overlay_path(self, project_id: str) -> pathlib.Path:
        return self.runtime.project_alignment_dir(project_id) / "overlay" / "manual.json"

    def _default_overlay(self, project_id: str) -> dict[str, Any]:
        return {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "version": 0,
            "updated_at": _now(),
            "chapters": {},
            "history": [],
        }

    def _read_overlay_file(
        self, project_id: str
    ) -> tuple[bool, bytes | None, dict[str, Any]]:
        path = self._overlay_path(project_id)
        if not path.is_file():
            return False, None, self._default_overlay(project_id)
        raw = path.read_bytes()
        return True, raw, read_json(path)

    def _row(
        self, db: ProjectDatabase, project_id: str, changeset_id: str
    ) -> dict[str, Any]:
        row = db.connection.execute(
            "SELECT * FROM s16f_recovery_changesets WHERE project_id=? AND changeset_id=?",
            (project_id, changeset_id),
        ).fetchone()
        if row is None:
            raise ChangesetNotFoundError(f"changeset not found: {changeset_id}")
        return dict(row)

    # ------------------------------------------------------------------ events
    def _record_event(
        self,
        db: ProjectDatabase,
        project_id: str,
        changeset_id: str,
        from_status: str | None,
        to_status: str,
        actor_type: str,
        actor_id: str,
        reason: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        event_id = "CEV_" + _sha16(
            {
                "changeset_id": changeset_id,
                "from": from_status,
                "to": to_status,
                "at": _now(),
                "reason": reason,
            }
        )
        db.connection.execute(
            """
            INSERT INTO s16f_changeset_events(
                event_id, changeset_id, project_id, from_status, to_status,
                actor_type, actor_id, reason, details_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                changeset_id,
                project_id,
                from_status,
                to_status,
                actor_type,
                actor_id,
                reason,
                _dumps(details or {}),
                _now(),
            ),
        )

    def _set_status(
        self,
        db: ProjectDatabase,
        project_id: str,
        changeset_id: str,
        status: str,
        *,
        actor_id: str = "LOCAL_USER",
        actor_type: str = "LOCAL_USER",
        reason: str = "",
        details: dict[str, Any] | None = None,
        **fields: Any,
    ) -> None:
        row = self._row(db, project_id, changeset_id)
        current = row["status"]
        if current == status:
            return
        if status not in ALLOWED_TRANSITIONS.get(current, set()):
            raise InvalidChangesetTransitionError(
                f"illegal changeset transition {current} -> {status}"
            )
        assignments = ", ".join(f"{key}=?" for key in fields)
        suffix = f", {assignments}" if assignments else ""
        db.connection.execute(
            f"UPDATE s16f_recovery_changesets SET status=?, updated_at=?{suffix} "
            "WHERE changeset_id=?",
            [status, _now()] + list(fields.values()) + [changeset_id],
        )
        self._record_event(
            db,
            project_id,
            changeset_id,
            current,
            status,
            actor_type,
            actor_id,
            reason or f"transition to {status}",
            details,
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _norm_relation(relation: dict[str, Any]) -> dict[str, Any]:
        source = _ids(relation, "source_paragraph_ids")
        target = _ids(relation, "target_paragraph_ids")
        status = str(relation.get("status") or "HIGH")
        return {
            "alignment_id": relation.get("alignment_id"),
            "chapter_id": relation.get("chapter_id"),
            "chapter_mapping_id": relation.get("chapter_mapping_id"),
            "source_paragraph_ids": source,
            "target_paragraph_ids": target,
            "status": status,
            "alignment_type": relation_type(source, target, status),
            "confidence": float(relation.get("confidence") or 0.8),
            "origin": str(relation.get("origin") or "RECOVERY_APPLIED"),
            "locked": bool(relation.get("locked", False)),
            "rationale": relation.get("rationale"),
        }

    @staticmethod
    def _relation_signature(relation: dict[str, Any]) -> dict[str, Any]:
        return {
            "alignment_id": relation.get("alignment_id"),
            "source_paragraph_ids": list(relation.get("source_paragraph_ids") or []),
            "target_paragraph_ids": list(relation.get("target_paragraph_ids") or []),
            "status": relation.get("status"),
        }

    def _chapter_relations(
        self, snapshot: dict[str, Any], chapter_id: str
    ) -> list[dict[str, Any]]:
        return [
            self._norm_relation(relation)
            for relation in snapshot["relations"]
            if relation["chapter_id"] == chapter_id
        ]

    def _overlay_relation(
        self,
        relation: dict[str, Any],
        *,
        chapter: dict[str, Any],
        snapshot: dict[str, Any],
        updated_at: str,
    ) -> dict[str, Any]:
        source = list(relation["source_paragraph_ids"])
        target = list(relation["target_paragraph_ids"])
        status = relation["status"]
        return {
            **relation,
            "chapter_mapping_id": chapter.get("chapter_mapping_id"),
            "extraction_set_id": snapshot.get("extraction_set_id"),
            "source_extraction_version_id": snapshot.get("source_extraction_version_id"),
            "target_extraction_version_id": snapshot.get("target_extraction_version_id"),
            "relation_type": relation_type(source, target, status),
            "alignment_type": relation_type(source, target, status),
            "updated_at": updated_at,
        }

    @staticmethod
    def _next_alignment_id(chapter_id: str, used: set[str], value: int) -> tuple[str, int]:
        candidate = value
        while True:
            alignment_id = f"AL_{chapter_id}_{candidate:04d}"
            if alignment_id not in used:
                return alignment_id, candidate + 1
            candidate += 1

    def _generate_ids(
        self,
        chapter_id: str,
        current_ids: set[str],
        after_relations: list[dict[str, Any]],
    ) -> list[str]:
        highest = 0
        for alignment_id in current_ids:
            match = _ALIGNMENT_SUFFIX.search(alignment_id)
            if match:
                highest = max(highest, int(match.group(1)))
        counter = max(highest + 1, 9000)
        used = set(current_ids)
        result: list[str] = []
        for relation in after_relations:
            explicit = relation.get("alignment_id")
            if explicit:
                result.append(str(explicit))
                used.add(str(explicit))
                continue
            alignment_id, counter = self._next_alignment_id(chapter_id, used, counter)
            used.add(alignment_id)
            result.append(alignment_id)
        return result

    @staticmethod
    def _find_chapter(
        snapshot: dict[str, Any], chapter_id: str
    ) -> dict[str, Any]:
        for chapter in snapshot["chapters"]:
            if chapter["chapter_id"] == chapter_id:
                return chapter
        raise RecoveryChangesetError(f"chapter mapping not found: {chapter_id}")

    # ------------------------------------------------------------------- create
    def create_changeset(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self._assert_write_project(project_id)
        schema = self.validator.validate_schema(payload)
        if not schema["valid"]:
            raise RecoveryChangesetError(
                "invalid changeset payload", details={"errors": schema["errors"]}
            )
        change_type = str(payload["change_type"]).upper()
        if change_type not in CHANGE_TYPES:
            raise RecoveryChangesetError(f"unsupported change type: {change_type}")
        changes = list(payload["changes"])
        for index, change in enumerate(changes):
            declared = str(change.get("change_type") or change_type).upper()
            if declared != change_type:
                raise RecoveryChangesetError(
                    f"change {index} type {declared} does not match changeset type {change_type}"
                )

        snapshot = build_project_snapshot(self.runtime, project_id)
        expected_snapshot = payload.get("expected_snapshot_id")
        if expected_snapshot and expected_snapshot != snapshot["snapshot_id"]:
            raise StaleChangesetError(
                f"snapshot mismatch: expected {expected_snapshot}, got {snapshot['snapshot_id']}"
            )
        expected_overlay = payload.get("expected_overlay_version")
        if expected_overlay is not None and int(expected_overlay) != int(
            snapshot["overlay_version"]
        ):
            raise StaleChangesetError(
                "overlay version mismatch at changeset creation"
            )

        chapter_id = payload.get("chapter_id")
        relation_map = {item["alignment_id"]: item for item in snapshot["relations"]}
        before_chapters = set()
        for change in changes:
            for relation in change.get("before_relations") or []:
                alignment_id = relation.get("alignment_id")
                if not alignment_id:
                    raise RecoveryChangesetError(
                        "before_relations require an alignment_id"
                    )
                current = relation_map.get(alignment_id)
                if current is not None:
                    before_chapters.add(current["chapter_id"])
        if chapter_id:
            before_chapters.add(str(chapter_id))
        if len(before_chapters) != 1:
            raise RecoveryChangesetError(
                "a changeset must target exactly one chapter mapping"
            )
        chapter_id = before_chapters.pop()
        chapter = self._find_chapter(snapshot, chapter_id)

        affected_paragraphs: set[str] = set()
        affected_alignments: set[str] = set()
        for change in changes:
            affected_paragraphs |= set(change["affected_source_paragraph_ids"])
            affected_paragraphs |= set(change["affected_target_paragraph_ids"])
            for relation in (
                list(change.get("before_relations") or [])
                + list(change.get("after_relations") or [])
            ):
                affected_paragraphs |= set(relation.get("source_paragraph_ids") or [])
                affected_paragraphs |= set(relation.get("target_paragraph_ids") or [])
                if relation.get("alignment_id"):
                    affected_alignments.add(str(relation["alignment_id"]))

        suggestion_id = str(payload.get("suggestion_id") or "")
        if not suggestion_id:
            raise RecoveryChangesetError("suggestion_id is required")
        fingerprint = _sha(
            {
                "change_type": change_type,
                "changes": changes,
                "chapter_id": chapter_id,
                "expected_overlay_version": int(snapshot["overlay_version"]),
            }
        )
        changeset_id = "CHG_" + _sha16(
            {
                "project_id": project_id,
                "suggestion_id": suggestion_id,
                "fingerprint": fingerprint,
            }
        )
        db = self._db(project_id)
        try:
            existing = db.connection.execute(
                "SELECT * FROM s16f_recovery_changesets WHERE changeset_id=?",
                (changeset_id,),
            ).fetchone()
            if existing is not None:
                result = self._payload(db, project_id, dict(existing), include_context=False)
                result["created"] = False
                return result

            created_at = _now()
            with db.connection:
                db.connection.execute(
                    """
                    INSERT INTO s16f_recovery_changesets(
                        changeset_id, project_id, snapshot_id, semantic_snapshot_hash,
                        input_digest, scan_id, window_id, recovery_search_task_id,
                        suggestion_id, source_extraction_version_id,
                        target_extraction_version_id, extraction_set_id,
                        chapter_id, chapter_mapping_id, change_type,
                        expected_overlay_version, changes_json,
                        affected_paragraph_ids_json, affected_alignment_ids_json,
                        validation_result_json, status, reason, fingerprint,
                        is_test_fixture, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        changeset_id,
                        project_id,
                        snapshot["snapshot_id"],
                        snapshot["relation_semantic_hash"],
                        snapshot["input_digest"],
                        payload.get("scan_id"),
                        payload.get("window_id"),
                        payload.get("recovery_search_task_id"),
                        suggestion_id,
                        snapshot.get("source_extraction_version_id") or "",
                        snapshot.get("target_extraction_version_id") or "",
                        snapshot.get("extraction_set_id") or "",
                        chapter_id,
                        chapter.get("chapter_mapping_id"),
                        change_type,
                        int(snapshot["overlay_version"]),
                        _dumps(changes),
                        _dumps(sorted(affected_paragraphs)),
                        _dumps(sorted(affected_alignments)),
                        "{}",
                        "DRAFT",
                        str(payload["reason"]),
                        fingerprint,
                        1 if bool(payload.get("is_test_fixture", True)) else 0,
                        created_at,
                        created_at,
                    ),
                )
                self._record_event(
                    db,
                    project_id,
                    changeset_id,
                    None,
                    "DRAFT",
                    "LOCAL_USER",
                    "LOCAL_USER",
                    "changeset created",
                    {"change_type": change_type, "chapter_id": chapter_id},
                )
            log_event(
                "INFO",
                "recovery.changeset.created",
                "Phase E recovery changeset created",
                project_id=project_id,
                stage="alignment",
                details={"changeset_id": changeset_id, "chapter_id": chapter_id},
            )
            result = self._payload(
                db, project_id, self._row(db, project_id, changeset_id), include_context=True
            )
            result["created"] = True
            return result
        finally:
            db.close()

    # ---------------------------------------------------------------- validation
    def _validate_internal(
        self,
        db: ProjectDatabase,
        project_id: str,
        row: dict[str, Any],
        *,
        for_apply: bool = False,
    ) -> dict[str, Any]:
        errors: list[str] = []
        warnings: list[str] = []
        snapshot = build_project_snapshot(self.runtime, project_id)
        expected_meta = {
            "snapshot_id": row["snapshot_id"],
            "relation_semantic_hash": row["semantic_snapshot_hash"],
            "input_digest": row["input_digest"],
            "extraction_set_id": row["extraction_set_id"],
            "source_extraction_version_id": row["source_extraction_version_id"],
            "target_extraction_version_id": row["target_extraction_version_id"],
            "overlay_version": int(row["expected_overlay_version"]),
        }
        current_meta = {
            "snapshot_id": snapshot["snapshot_id"],
            "relation_semantic_hash": snapshot["relation_semantic_hash"],
            "input_digest": snapshot["input_digest"],
            "extraction_set_id": snapshot.get("extraction_set_id") or "",
            "source_extraction_version_id": snapshot.get("source_extraction_version_id")
            or "",
            "target_extraction_version_id": snapshot.get("target_extraction_version_id")
            or "",
            "overlay_version": int(snapshot["overlay_version"]),
        }
        differences = [
            field for field in expected_meta if expected_meta[field] != current_meta[field]
        ]
        if differences:
            return {
                "valid": False,
                "stale": True,
                "errors": [f"STALE_INPUT:{field}" for field in differences],
                "warnings": [],
                "differences": differences,
                "snapshot": snapshot,
            }

        chapter_id = row["chapter_id"]
        chapter = self._find_chapter(snapshot, chapter_id)
        source_chapters = set(chapter["source_chapter_ids"])
        target_chapters = set(chapter["target_chapter_ids"])
        paragraph_index = {
            pid: meta
            for pid, meta in snapshot["paragraphs"].items()
            if meta["chapter_id"] in source_chapters | target_chapters
        }
        current_relations = self._chapter_relations(snapshot, chapter_id)
        current_by_id = {
            relation["alignment_id"]: relation for relation in current_relations
        }
        manual_ids = {
            relation["alignment_id"]
            for relation in snapshot["manual_relations"]
            if relation["chapter_id"] == chapter_id
        }
        changes = _loads(row["changes_json"], [])
        if not changes:
            errors.append("EMPTY_CHANGESET")
        change_type = row["change_type"]

        def check_ids(ids: list[str], side: str, where: str) -> None:
            for pid in ids:
                meta = paragraph_index.get(pid)
                if meta is None:
                    if pid in snapshot["paragraphs"]:
                        errors.append(f"CROSS_CHAPTER:{where}:{pid}")
                    else:
                        errors.append(f"UNKNOWN_PARAGRAPH:{where}:{pid}")
                    continue
                if meta["side"] != side:
                    errors.append(f"WRONG_SIDE:{where}:{pid}")
                allowed = source_chapters if side == "source" else target_chapters
                if meta["chapter_id"] not in allowed:
                    errors.append(f"CROSS_CHAPTER:{where}:{pid}")

        composed = [dict(relation) for relation in current_relations]
        removed_ids: set[str] = set()
        affected_ids: set[str] = set()
        all_current_ids = set(current_by_id)
        new_relations_for_ids: list[dict[str, Any]] = []
        for c_index, change in enumerate(changes):
            where = f"changes[{c_index}]"
            declared = str(change.get("change_type") or change_type).upper()
            if declared != change_type:
                errors.append(f"CHANGE_TYPE_MISMATCH:{where}")
            before_relations = list(change.get("before_relations") or [])
            after_relations = list(change.get("after_relations") or [])
            affected_source = [
                str(value) for value in change.get("affected_source_paragraph_ids") or []
            ]
            affected_target = [
                str(value) for value in change.get("affected_target_paragraph_ids") or []
            ]
            affected_ids |= set(affected_source) | set(affected_target)
            check_ids(affected_source, "source", f"{where}.affected_source")
            check_ids(affected_target, "target", f"{where}.affected_target")
            if not before_relations:
                errors.append(f"EMPTY_BEFORE_RELATIONS:{where}")
            matched_before: list[dict[str, Any]] = []
            for b_index, before in enumerate(before_relations):
                location = f"{where}.before[{b_index}]"
                alignment_id = before.get("alignment_id")
                if not alignment_id:
                    errors.append(f"MISSING_ALIGNMENT_ID:{location}")
                    continue
                current = current_by_id.get(str(alignment_id))
                if current is None:
                    errors.append(f"BEFORE_RELATION_MISSING:{location}:{alignment_id}")
                    continue
                expected_signature = self._relation_signature(before)
                actual_signature = self._relation_signature(current)
                if expected_signature["source_paragraph_ids"] != actual_signature[
                    "source_paragraph_ids"
                ] or expected_signature["target_paragraph_ids"] != actual_signature[
                    "target_paragraph_ids"
                ]:
                    errors.append(f"BEFORE_RELATION_MISMATCH:{location}:{alignment_id}")
                if before.get("status") and str(before["status"]) != current["status"]:
                    errors.append(f"BEFORE_STATUS_MISMATCH:{location}:{alignment_id}")
                if alignment_id in manual_ids and change_type != "KEEP_CURRENT":
                    errors.append(f"MANUAL_PROTECTED:{location}:{alignment_id}")
                matched_before.append(current)
                removed_ids.add(str(alignment_id))
            if change_type == "KEEP_CURRENT" and self._relation_signature(
                before_relations[0] if before_relations else {}
            ) != self._relation_signature(after_relations[0] if after_relations else {}):
                errors.append(f"KEEP_CURRENT_CHANGED:{where}")
            normalized_after: list[dict[str, Any]] = []
            for a_index, after in enumerate(after_relations):
                location = f"{where}.after[{a_index}]"
                source = _ids(after, "source_paragraph_ids")
                target = _ids(after, "target_paragraph_ids")
                check_ids(source, "source", f"{location}.source")
                check_ids(target, "target", f"{location}.target")
                if not source and not target:
                    errors.append(f"EMPTY_RELATION:{location}")
                if not source or not target:
                    if str(after.get("status") or "").upper() not in {
                        "UNMATCHED_SOURCE",
                        "UNMATCHED_TARGET",
                        "UNRESOLVED",
                        "EXPECTED_UNRESOLVED",
                    }:
                        errors.append(f"INCOMPLETE_RELATION_STATUS:{location}")
                if len(source) > 1 and len(target) > 1:
                    errors.append(f"M_N_CARDINALITY:{location}")
                if len(set(source)) != len(source) or len(set(target)) != len(target):
                    errors.append(f"DUPLICATE_PARAGRAPH_IN_RELATION:{location}")
                alignment_id = after.get("alignment_id")
                if alignment_id and str(alignment_id) in manual_ids:
                    errors.append(f"MANUAL_PROTECTED:{location}:{alignment_id}")
                if alignment_id and str(alignment_id) not in all_current_ids:
                    warnings.append(f"NEW_EXPLICIT_ALIGNMENT_ID:{location}:{alignment_id}")
                status = str(after.get("status") or "")
                if change_type == "MARK_UNRESOLVED" and not status:
                    status = "UNRESOLVED"
                status = status or "HIGH"
                normalized_after.append(
                    {
                        "alignment_id": str(alignment_id) if alignment_id else None,
                        "chapter_id": chapter_id,
                        "chapter_mapping_id": chapter.get("chapter_mapping_id"),
                        "source_paragraph_ids": source,
                        "target_paragraph_ids": target,
                        "status": status,
                        "alignment_type": relation_type(source, target, status),
                        "confidence": float(
                            after.get("confidence")
                            if after.get("confidence") is not None
                            else 0.8
                        ),
                        "origin": str(after.get("origin") or "RECOVERY_APPLIED"),
                        "locked": bool(after.get("locked", False)),
                        "rationale": after.get("rationale"),
                    }
                )
            affected_from_relations = {
                pid
                for relation in before_relations + after_relations
                for pid in relation.get("source_paragraph_ids") or []
            } | {
                pid
                for relation in before_relations + after_relations
                for pid in relation.get("target_paragraph_ids") or []
            }
            if affected_from_relations - (set(affected_source) | set(affected_target)):
                warnings.append(f"AFFECTED_IDS_NARROWER_THAN_RELATIONS:{where}")
            composed = [
                relation
                for relation in composed
                if relation["alignment_id"] not in {
                    item["alignment_id"] for item in matched_before
                }
            ]
            new_relations_for_ids.extend(normalized_after)
            composed.extend(normalized_after)

        remaining_ids = set(current_by_id) - removed_ids
        explicit_new_ids = [
            str(relation["alignment_id"])
            for relation in new_relations_for_ids
            if relation.get("alignment_id")
        ]
        if len(explicit_new_ids) != len(set(explicit_new_ids)):
            errors.append("DUPLICATE_EXPLICIT_ALIGNMENT_ID")
        for alignment_id in explicit_new_ids:
            if alignment_id in remaining_ids:
                errors.append(f"ALIGNMENT_ID_COLLISION:{alignment_id}")
            if alignment_id in manual_ids:
                errors.append(f"MANUAL_PROTECTED:new:{alignment_id}")
        used_ids = remaining_ids | set(explicit_new_ids)
        highest = 0
        for alignment_id in used_ids:
            match = _ALIGNMENT_SUFFIX.search(alignment_id)
            if match:
                highest = max(highest, int(match.group(1)))
        counter = max(highest + 1, 9000)
        for relation in new_relations_for_ids:
            if relation.get("alignment_id"):
                continue
            alignment_id, counter = self._next_alignment_id(
                chapter_id, used_ids, counter
            )
            relation["alignment_id"] = alignment_id
            used_ids.add(alignment_id)

        # stable final identifiers + duplicate checks
        ids = [relation["alignment_id"] for relation in composed]
        if len(ids) != len(set(ids)):
            errors.append("DUPLICATE_ALIGNMENT_ID")
        seen_source: dict[str, str] = {}
        seen_target: dict[str, str] = {}
        for relation in composed:
            for pid in relation["source_paragraph_ids"]:
                if pid in seen_source:
                    errors.append(
                        f"DUPLICATE_SOURCE_OWNER:{pid}:{seen_source[pid]}:{relation['alignment_id']}"
                    )
                seen_source[pid] = relation["alignment_id"]
            for pid in relation["target_paragraph_ids"]:
                if pid in seen_target:
                    errors.append(
                        f"DUPLICATE_TARGET_OWNER:{pid}:{seen_target[pid]}:{relation['alignment_id']}"
                    )
                seen_target[pid] = relation["alignment_id"]
            if (
                not relation["source_paragraph_ids"]
                and not relation["target_paragraph_ids"]
            ):
                errors.append(f"EMPTY_RELATION_FINAL:{relation['alignment_id']}")
            if (
                len(relation["source_paragraph_ids"]) > 1
                and len(relation["target_paragraph_ids"]) > 1
            ):
                errors.append(f"M_N_CARDINALITY_FINAL:{relation['alignment_id']}")

        # affected coverage: each affected paragraph appears exactly once
        final_owner: dict[str, int] = {}
        for relation in composed:
            for pid in relation["source_paragraph_ids"] + relation["target_paragraph_ids"]:
                final_owner[pid] = final_owner.get(pid, 0) + 1
        for pid in sorted(affected_ids):
            if final_owner.get(pid, 0) != 1:
                errors.append(f"AFFECTED_COVERAGE:{pid}:{final_owner.get(pid, 0)}")

        # untouched relations must remain identical
        for relation in current_relations:
            if relation["alignment_id"] in removed_ids:
                continue
            final = next(
                (
                    item
                    for item in composed
                    if item["alignment_id"] == relation["alignment_id"]
                ),
                None,
            )
            if final is None:
                errors.append(f"UNTOUCHED_RELATION_LOST:{relation['alignment_id']}")
            elif self._relation_signature(final) != self._relation_signature(relation):
                errors.append(f"UNTOUCHED_RELATION_CHANGED:{relation['alignment_id']}")

        # manual relations must be unchanged
        for alignment_id in manual_ids:
            final = next(
                (item for item in composed if item["alignment_id"] == alignment_id),
                None,
            )
            current = current_by_id.get(alignment_id)
            if current is None:
                continue
            if final is None or self._relation_signature(final) != self._relation_signature(
                current
            ):
                errors.append(f"MANUAL_RELATION_CHANGED:{alignment_id}")

        # order preservation for composed relations
        ordered = []
        for relation in composed:
            source_ordinals = [
                paragraph_index[pid]["ordinal"]
                for pid in relation["source_paragraph_ids"]
                if pid in paragraph_index
            ]
            target_ordinals = [
                paragraph_index[pid]["ordinal"]
                for pid in relation["target_paragraph_ids"]
                if pid in paragraph_index
            ]
            if source_ordinals and target_ordinals:
                ordered.append(
                    (
                        min(source_ordinals),
                        min(target_ordinals),
                        relation["alignment_id"],
                    )
                )
        ordered.sort()
        for previous, current in zip(ordered, ordered[1:]):
            if current[1] < previous[1]:
                errors.append(f"ORDER_REVERSAL:{previous[2]}:{current[2]}")

        # competing changesets
        conflict_rows = db.connection.execute(
            "SELECT * FROM s16f_recovery_changesets WHERE project_id=? "
            "AND changeset_id<>? AND status IN (?, ?, ?) "
            "ORDER BY created_at",
            (project_id, row["changeset_id"], *ACTIVE_CONFLICT_STATUSES),
        ).fetchall()
        current_paragraphs = set(_loads(row["affected_paragraph_ids_json"], []))
        current_alignments = set(_loads(row["affected_alignment_ids_json"], []))
        conflicts = []
        for other in conflict_rows:
            other_paragraphs = set(_loads(other["affected_paragraph_ids_json"], []))
            other_alignments = set(_loads(other["affected_alignment_ids_json"], []))
            if current_paragraphs & other_paragraphs or current_alignments & other_alignments:
                conflicts.append(
                    {
                        "other_changeset_id": other["changeset_id"],
                        "chapter_id": other["chapter_id"],
                        "status": other["status"],
                        "shared_paragraph_ids": sorted(
                            current_paragraphs & other_paragraphs
                        ),
                        "shared_alignment_ids": sorted(
                            current_alignments & other_alignments
                        ),
                    }
                )
                errors.append(f"CHANGESET_CONFLICT:{other['changeset_id']}")

        # pre-apply virtual integrity scan (Phase B scanner)
        other_relations = [
            self._norm_relation(relation)
            for relation in snapshot["relations"]
            if relation["chapter_id"] != chapter_id
        ]
        virtual_snapshot = {
            **snapshot,
            "relations": other_relations + composed,
            "relation_count": len(other_relations) + len(composed),
        }
        pre_scan = scan_snapshot(virtual_snapshot)
        if pre_scan["hard_error_count"]:
            for anomaly in pre_scan["anomalies"]:
                if anomaly["classification"] == "HARD_INTEGRITY_ERROR":
                    errors.append(f"PRE_SCAN_HARD_ERROR:{anomaly['anomaly_type']}")

        valid = not errors
        return {
            "valid": valid,
            "stale": False,
            "errors": errors,
            "warnings": warnings,
            "differences": [],
            "snapshot": snapshot,
            "chapter": chapter,
            "current_relations": current_relations,
            "composed_relations": composed,
            "removed_alignment_ids": sorted(removed_ids),
            "affected_paragraph_ids": sorted(affected_ids),
            "affected_alignment_ids": sorted(current_alignments),
            "conflicts": conflicts,
            "pre_scan": pre_scan,
        }

    def validate_changeset(
        self,
        project_id: str,
        changeset_id: str,
        *,
        actor_id: str = "LOCAL_USER",
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            row = self._row(db, project_id, changeset_id)
            if row["status"] not in {"DRAFT", "VALIDATED", "CONFLICTED", "APPROVED"}:
                raise InvalidChangesetTransitionError(
                    f"cannot validate changeset in status {row['status']}"
                )
            outcome = self._validate_internal(db, project_id, row)
            if outcome["stale"]:
                with db.connection:
                    db.connection.execute(
                        "UPDATE s16f_recovery_changesets SET validation_result_json=?, updated_at=? WHERE changeset_id=?",
                        (
                            _dumps(
                                {
                                    "valid": False,
                                    "stale": True,
                                    "errors": outcome["errors"],
                                    "differences": outcome["differences"],
                                }
                            ),
                            _now(),
                            changeset_id,
                        ),
                    )
                    self._set_status(
                        db,
                        project_id,
                        changeset_id,
                        "STALE",
                        actor_id=actor_id,
                        reason="snapshot or overlay input changed",
                        details={"differences": outcome["differences"]},
                    )
                raise StaleChangesetError(
                    "changeset input is stale",
                    details={"differences": outcome["differences"]},
                )
            validation_result = {
                "valid": outcome["valid"],
                "stale": False,
                "errors": outcome["errors"],
                "warnings": outcome["warnings"],
                "conflicts": outcome["conflicts"],
                "composed_relations": outcome["composed_relations"],
                "affected_paragraph_ids": outcome["affected_paragraph_ids"],
                "affected_alignment_ids": outcome["affected_alignment_ids"],
                "pre_scan": self._scan_summary(outcome["pre_scan"]),
                "validated_at": _now(),
            }
            target_status = "VALIDATED" if outcome["valid"] else "CONFLICTED"
            with db.connection:
                db.connection.execute(
                    """
                    UPDATE s16f_recovery_changesets
                    SET validation_result_json=?, affected_paragraph_ids_json=?,
                        affected_alignment_ids_json=?, updated_at=?, validated_at=?
                    WHERE changeset_id=?
                    """,
                    (
                        _dumps(validation_result),
                        _dumps(outcome["affected_paragraph_ids"]),
                        _dumps(outcome["affected_alignment_ids"]),
                        _now(),
                        _now(),
                        changeset_id,
                    ),
                )
                for conflict in outcome["conflicts"]:
                    conflict_id = "CFL_" + _sha16(
                        {**conflict, "changeset_id": changeset_id}
                    )
                    db.connection.execute(
                        """
                        INSERT OR REPLACE INTO s16f_changeset_conflicts(
                            conflict_id, changeset_id, other_changeset_id,
                            conflict_type, details_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            conflict_id,
                            changeset_id,
                            conflict["other_changeset_id"],
                            "PARAGRAPH_OR_RELATION_OVERLAP",
                            _dumps(conflict),
                            _now(),
                        ),
                    )
                self._set_status(
                    db,
                    project_id,
                    changeset_id,
                    target_status,
                    actor_id=actor_id,
                    reason=(
                        "structural validation passed"
                        if outcome["valid"]
                        else "structural validation failed"
                    ),
                    details={"errors": outcome["errors"]},
                )
            log_event(
                "INFO" if outcome["valid"] else "WARNING",
                "recovery.changeset.validated",
                "Phase E changeset validation completed",
                project_id=project_id,
                stage="alignment",
                details={
                    "changeset_id": changeset_id,
                    "valid": outcome["valid"],
                    "error_count": len(outcome["errors"]),
                },
            )
            return self._payload(
                db,
                project_id,
                self._row(db, project_id, changeset_id),
                include_context=True,
            )
        finally:
            db.close()

    @staticmethod
    def _scan_summary(scan: dict[str, Any]) -> dict[str, Any]:
        return {
            "snapshot_id": scan.get("snapshot_id"),
            "overlay_version": scan.get("overlay_version"),
            "relation_count": scan.get("relation_count"),
            "hard_error_count": scan.get("hard_error_count", 0),
            "structural_suspicion_count": scan.get("structural_suspicion_count", 0),
            "low_confidence_count": scan.get("low_confidence_count", 0),
            "expected_unresolved_count": scan.get("expected_unresolved_count", 0),
            "classification_counts": scan.get("classification_counts"),
            "verdict": scan.get("verdict"),
        }

    @staticmethod
    def _anomaly_delta(
        pre_scan: dict[str, Any], post_scan: dict[str, Any]
    ) -> dict[str, Any]:
        pre = {item["anomaly_id"]: item for item in pre_scan.get("anomalies") or []}
        post = {item["anomaly_id"]: item for item in post_scan.get("anomalies") or []}
        new_ids = sorted(set(post) - set(pre))
        resolved_ids = sorted(set(pre) - set(post))
        changed_ids = []
        for anomaly_id in sorted(set(pre) & set(post)):
            before = pre[anomaly_id]
            after = post[anomaly_id]
            if (
                before.get("classification") != after.get("classification")
                or before.get("anomaly_type") != after.get("anomaly_type")
                or before.get("related_alignment_ids")
                != after.get("related_alignment_ids")
            ):
                changed_ids.append(anomaly_id)
        return {
            "new": new_ids,
            "resolved": resolved_ids,
            "changed": changed_ids,
        }

    # ----------------------------------------------------------------- approval
    def approve_changeset(
        self,
        project_id: str,
        changeset_id: str,
        *,
        actor_id: str = "LOCAL_USER",
        reason: str,
    ) -> dict[str, Any]:
        if not (reason or "").strip():
            raise RecoveryChangesetError("approval reason is required")
        db = self._db(project_id)
        try:
            row = self._row(db, project_id, changeset_id)
            if row["status"] == "APPROVED":
                result = self._payload(db, project_id, row)
                result["changed"] = False
                return result
            if row["status"] != "VALIDATED":
                raise InvalidChangesetTransitionError(
                    "only VALIDATED changesets can be approved"
                )
            outcome = self._validate_internal(db, project_id, row)
            if outcome["stale"]:
                with db.connection:
                    self._set_status(
                        db,
                        project_id,
                        changeset_id,
                        "STALE",
                        actor_id=actor_id,
                        reason="input changed before approval",
                        details={"differences": outcome["differences"]},
                    )
                raise StaleChangesetError("changeset input became stale")
            if not outcome["valid"]:
                with db.connection:
                    db.connection.execute(
                        "UPDATE s16f_recovery_changesets SET validation_result_json=?, updated_at=? WHERE changeset_id=?",
                        (
                            _dumps(
                                {
                                    "valid": False,
                                    "errors": outcome["errors"],
                                    "warnings": outcome["warnings"],
                                }
                            ),
                            _now(),
                            changeset_id,
                        ),
                    )
                    self._set_status(
                        db,
                        project_id,
                        changeset_id,
                        "CONFLICTED",
                        actor_id=actor_id,
                        reason="validation failed before approval",
                        details={"errors": outcome["errors"]},
                    )
                raise ChangesetConflictError(
                    "changeset failed re-validation before approval"
                )
            with db.connection:
                self._set_status(
                    db,
                    project_id,
                    changeset_id,
                    "APPROVED",
                    actor_id=actor_id,
                    reason=reason,
                    approved_by=actor_id,
                    approved_at=_now(),
                )
            return self._payload(
                db, project_id, self._row(db, project_id, changeset_id)
            )
        finally:
            db.close()

    def reject_changeset(
        self,
        project_id: str,
        changeset_id: str,
        *,
        actor_id: str = "LOCAL_USER",
        reason: str,
    ) -> dict[str, Any]:
        if not (reason or "").strip():
            raise RecoveryChangesetError("rejection reason is required")
        db = self._db(project_id)
        try:
            row = self._row(db, project_id, changeset_id)
            if row["status"] == "REJECTED":
                result = self._payload(db, project_id, row)
                result["changed"] = False
                return result
            if row["status"] in {"APPLIED", "UNDONE"}:
                raise InvalidChangesetTransitionError(
                    "applied or undone changesets cannot be rejected"
                )
            with db.connection:
                self._set_status(
                    db,
                    project_id,
                    changeset_id,
                    "REJECTED",
                    actor_id=actor_id,
                    reason=reason,
                )
            return self._payload(
                db, project_id, self._row(db, project_id, changeset_id)
            )
        finally:
            db.close()

    # -------------------------------------------------------------------- apply
    def _compose_after_overlay(
        self,
        project_id: str,
        row: dict[str, Any],
        snapshot: dict[str, Any],
        composed_relations: list[dict[str, Any]],
        before_overlay: dict[str, Any],
        *,
        reason: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        chapter_id = row["chapter_id"]
        chapter = self._find_chapter(snapshot, chapter_id)
        updated_at = _now()
        overlay_relations = [
            self._overlay_relation(
                relation,
                chapter=chapter,
                snapshot=snapshot,
                updated_at=updated_at,
            )
            for relation in composed_relations
        ]
        next_version = int(before_overlay.get("version", 0)) + 1
        after_overlay = copy.deepcopy(before_overlay)
        after_overlay["version"] = next_version
        after_overlay.setdefault("chapters", {})[chapter_id] = {
            "relations": overlay_relations,
            "version": next_version,
            "updated_at": updated_at,
        }
        history_entry = {
            "operation_id": "OP_" + _sha16(
                {"changeset_id": row["changeset_id"], "version": next_version}
            ),
            "version": next_version,
            "chapter_id": chapter_id,
            "action": "APPLY_CHANGESET",
            "changeset_id": row["changeset_id"],
            "suggestion_id": row["suggestion_id"],
            "before": self._chapter_relations(snapshot, chapter_id),
            "after": overlay_relations,
            "timestamp": updated_at,
            "note": reason,
            "undone": False,
        }
        after_overlay.setdefault("history", []).append(history_entry)
        return after_overlay, history_entry

    def apply_changeset(
        self,
        project_id: str,
        changeset_id: str,
        *,
        authorized: bool,
        actor_id: str = "LOCAL_USER",
        reason: str,
    ) -> dict[str, Any]:
        if authorized is not True:
            raise ApplyNotAuthorizedError(
                "apply requires explicit user authorization"
            )
        if not (reason or "").strip():
            raise RecoveryChangesetError("apply reason is required")
        self._assert_apply_project(project_id)
        db = self._db(project_id)
        try:
            row = self._row(db, project_id, changeset_id)
            if row["status"] == "APPLIED":
                result = self._payload(
                    db, project_id, row, include_context=True
                )
                result["changed"] = False
                return result
            if row["status"] != "APPROVED":
                raise InvalidChangesetTransitionError(
                    "only APPROVED changesets can be applied"
                )
            outcome = self._validate_internal(db, project_id, row)
            if outcome["stale"]:
                with db.connection:
                    self._set_status(
                        db,
                        project_id,
                        changeset_id,
                        "STALE",
                        actor_id=actor_id,
                        reason="input changed before apply",
                        details={"differences": outcome["differences"]},
                    )
                raise StaleChangesetError("changeset input became stale")
            if not outcome["valid"]:
                with db.connection:
                    db.connection.execute(
                        "UPDATE s16f_recovery_changesets SET validation_result_json=?, updated_at=? WHERE changeset_id=?",
                        (
                            _dumps(
                                {
                                    "valid": False,
                                    "errors": outcome["errors"],
                                    "warnings": outcome["warnings"],
                                }
                            ),
                            _now(),
                            changeset_id,
                        ),
                    )
                    self._set_status(
                        db,
                        project_id,
                        changeset_id,
                        "CONFLICTED",
                        actor_id=actor_id,
                        reason="validation failed at apply",
                        details={"errors": outcome["errors"]},
                    )
                raise ChangesetConflictError(
                    "changeset failed re-validation at apply"
                )

            snapshot = outcome["snapshot"]
            before_exists, before_bytes, before_overlay = self._read_overlay_file(
                project_id
            )
            if int(before_overlay.get("version", 0)) != int(
                row["expected_overlay_version"]
            ):
                raise StaleChangesetError("overlay version changed before apply")
            before_sha = _sha_bytes(before_bytes) if before_bytes is not None else None
            after_overlay, history_entry = self._compose_after_overlay(
                project_id,
                row,
                snapshot,
                outcome["composed_relations"],
                before_overlay,
                reason=reason,
            )
            overlay_path = self._overlay_path(project_id)
            ensure_dir(overlay_path.parent)
            try:
                atomic_write_json(overlay_path, after_overlay)
                after_bytes = overlay_path.read_bytes()
                after_sha = _sha_bytes(after_bytes)
                operation_id = "COP_" + _sha16(
                    {
                        "changeset_id": changeset_id,
                        "type": "APPLY",
                        "at": _now(),
                    }
                )
                apply_record = {
                    "operation_id": operation_id,
                    "overlay_version_before": int(before_overlay.get("version", 0)),
                    "overlay_version_after": int(after_overlay["version"]),
                    "overlay_sha256_before": before_sha,
                    "overlay_sha256_after": after_sha,
                    "before_overlay_exists": before_exists,
                    "before_overlay": before_overlay,
                    "before_overlay_raw": (
                        before_bytes.decode("utf-8")
                        if before_exists and before_bytes is not None
                        else None
                    ),
                    "after_overlay": after_overlay,
                    "after_overlay_raw": after_bytes.decode("utf-8"),
                    "history_entry": history_entry,
                    "composed_relations": outcome["composed_relations"],
                    "pre_scan": self._scan_summary(outcome["pre_scan"]),
                }
                with db.connection:
                    db.connection.execute(
                        """
                        INSERT INTO s16f_changeset_operations(
                            operation_id, changeset_id, project_id, operation_type,
                            overlay_version_before, overlay_version_after,
                            overlay_sha256_before, overlay_sha256_after,
                            before_overlay_exists, before_overlay_json,
                            after_overlay_json, scan_json, actor_type, actor_id,
                            reason, undo_of_operation_id, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            operation_id,
                            changeset_id,
                            project_id,
                            "APPLY",
                            apply_record["overlay_version_before"],
                            apply_record["overlay_version_after"],
                            before_sha,
                            after_sha,
                            1 if before_exists else 0,
                            _dumps(before_overlay),
                            _dumps(after_overlay),
                            "{}",
                            "LOCAL_USER",
                            actor_id,
                            reason,
                            None,
                            _now(),
                        ),
                    )
                    self._set_status(
                        db,
                        project_id,
                        changeset_id,
                        "APPLIED",
                        actor_id=actor_id,
                        reason=reason,
                        applied_by=actor_id,
                        applied_at=_now(),
                        apply_record_json=_dumps(apply_record),
                    )
            except Exception:
                if before_exists and before_bytes is not None:
                    atomic_write_bytes(overlay_path, before_bytes)
                else:
                    if overlay_path.is_file():
                        overlay_path.unlink()
                raise

            try:
                post_snapshot, post_scan, post_integrity = scan_project(
                    self.runtime, project_id
                )
                delta = self._anomaly_delta(outcome["pre_scan"], post_scan)
                apply_record["post_scan"] = self._scan_summary(post_scan)
                apply_record["post_snapshot_id"] = post_snapshot["snapshot_id"]
                apply_record["post_integrity"] = {
                    "input_stable": post_integrity["input_stable"],
                    "input_digest_before": post_integrity["input_digest_before"],
                    "input_digest_after": post_integrity["input_digest_after"],
                }
                apply_record["anomaly_lifecycle"] = delta
                if post_scan["hard_error_count"]:
                    # roll back both overlay and status
                    if before_exists and before_bytes is not None:
                        atomic_write_bytes(overlay_path, before_bytes)
                    else:
                        if overlay_path.is_file():
                            overlay_path.unlink()
                    with db.connection:
                        db.connection.execute(
                            "UPDATE s16f_recovery_changesets SET apply_record_json=?, updated_at=? WHERE changeset_id=?",
                            (_dumps(apply_record), _now(), changeset_id),
                        )
                        self._set_status(
                            db,
                            project_id,
                            changeset_id,
                            "CONFLICTED",
                            actor_id="SYSTEM",
                            actor_type="SYSTEM",
                            reason="post-apply integrity scan found hard errors",
                            details={
                                "hard_error_count": post_scan["hard_error_count"]
                            },
                        )
                    raise ChangesetConflictError(
                        "post-apply integrity scan found hard errors; overlay rolled back"
                    )
                with db.connection:
                    db.connection.execute(
                        "UPDATE s16f_recovery_changesets SET apply_record_json=?, updated_at=? WHERE changeset_id=?",
                        (_dumps(apply_record), _now(), changeset_id),
                    )
                    db.connection.execute(
                        "UPDATE s16f_changeset_operations SET scan_json=? WHERE operation_id=?",
                        (_dumps(apply_record), operation_id),
                    )
            except ChangesetConflictError:
                raise
            except Exception as exc:  # noqa: BLE001
                apply_record["post_scan_error"] = f"{type(exc).__name__}: {exc}"
                with db.connection:
                    db.connection.execute(
                        "UPDATE s16f_recovery_changesets SET apply_record_json=?, updated_at=? WHERE changeset_id=?",
                        (_dumps(apply_record), _now(), changeset_id),
                    )

            log_event(
                "INFO",
                "recovery.changeset.applied",
                "Phase E changeset applied to an isolated test project",
                project_id=project_id,
                stage="alignment",
                details={
                    "changeset_id": changeset_id,
                    "overlay_version": apply_record["overlay_version_after"],
                },
            )
            result = self._payload(
                db,
                project_id,
                self._row(db, project_id, changeset_id),
                include_context=True,
            )
            result["changed"] = True
            return result
        finally:
            db.close()

    # --------------------------------------------------------------------- undo
    def undo_changeset(
        self,
        project_id: str,
        changeset_id: str,
        *,
        authorized: bool,
        actor_id: str = "LOCAL_USER",
        reason: str,
    ) -> dict[str, Any]:
        if authorized is not True:
            raise ApplyNotAuthorizedError("undo requires explicit user authorization")
        if not (reason or "").strip():
            raise RecoveryChangesetError("undo reason is required")
        self._assert_apply_project(project_id)
        db = self._db(project_id)
        try:
            row = self._row(db, project_id, changeset_id)
            if row["status"] == "UNDONE":
                result = self._payload(
                    db, project_id, row, include_context=True
                )
                result["changed"] = False
                return result
            if row["status"] != "APPLIED":
                raise InvalidChangesetTransitionError(
                    "only APPLIED changesets can be undone"
                )
            apply_record = _loads(row.get("apply_record_json"), {})
            if not apply_record.get("overlay_sha256_after"):
                raise UndoConflictError("apply record is incomplete")
            later = db.connection.execute(
                "SELECT changeset_id FROM s16f_recovery_changesets "
                "WHERE project_id=? AND changeset_id<>? AND status='APPLIED' "
                "LIMIT 1",
                (project_id, changeset_id),
            ).fetchone()
            if later is not None:
                raise UndoConflictError(
                    f"a later applied changeset depends on this state: {later['changeset_id']}"
                )
            overlay_path = self._overlay_path(project_id)
            _, current_bytes, current_overlay = self._read_overlay_file(project_id)
            current_sha = _sha_bytes(current_bytes) if current_bytes is not None else None
            if current_sha != apply_record["overlay_sha256_after"]:
                raise UndoConflictError(
                    "overlay changed after apply; refusing to undo"
                )
            if int(current_overlay.get("version", 0)) != int(
                apply_record["overlay_version_after"]
            ):
                raise UndoConflictError("overlay version no longer matches apply record")
            before_exists = bool(apply_record["before_overlay_exists"])
            before_overlay = apply_record["before_overlay"]
            after_overlay = apply_record["after_overlay"]
            try:
                if before_exists:
                    raw_before = apply_record.get("before_overlay_raw")
                    if raw_before is not None:
                        atomic_write_bytes(overlay_path, raw_before.encode("utf-8"))
                    else:
                        atomic_write_bytes(
                            overlay_path, _dumps(before_overlay).encode("utf-8")
                        )
                else:
                    if overlay_path.is_file():
                        overlay_path.unlink()
                    parent = overlay_path.parent
                    if parent.is_dir() and not any(parent.iterdir()):
                        parent.rmdir()
                operation_id = "COP_" + _sha16(
                    {
                        "changeset_id": changeset_id,
                        "type": "UNDO",
                        "at": _now(),
                    }
                )
                undo_record = {
                    "operation_id": operation_id,
                    "undo_of_operation_id": apply_record.get("operation_id"),
                    "overlay_version_before": int(after_overlay["version"]),
                    "overlay_version_after": int(before_overlay.get("version", 0)),
                    "overlay_sha256_before": apply_record["overlay_sha256_after"],
                    "overlay_sha256_after": apply_record["overlay_sha256_before"],
                    "restored_before_state": True,
                }
                with db.connection:
                    db.connection.execute(
                        """
                        INSERT INTO s16f_changeset_operations(
                            operation_id, changeset_id, project_id, operation_type,
                            overlay_version_before, overlay_version_after,
                            overlay_sha256_before, overlay_sha256_after,
                            before_overlay_exists, before_overlay_json,
                            after_overlay_json, scan_json, actor_type, actor_id,
                            reason, undo_of_operation_id, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            operation_id,
                            changeset_id,
                            project_id,
                            "UNDO",
                            undo_record["overlay_version_before"],
                            undo_record["overlay_version_after"],
                            apply_record["overlay_sha256_after"],
                            apply_record["overlay_sha256_before"],
                            1 if before_exists else 0,
                            _dumps(after_overlay),
                            _dumps(before_overlay),
                            "{}",
                            "LOCAL_USER",
                            actor_id,
                            reason,
                            apply_record.get("operation_id"),
                            _now(),
                        ),
                    )
                    self._set_status(
                        db,
                        project_id,
                        changeset_id,
                        "UNDONE",
                        actor_id=actor_id,
                        reason=reason,
                        undone_by=actor_id,
                        undone_at=_now(),
                        undo_record_json=_dumps(undo_record),
                    )
            except Exception:
                if current_bytes is not None:
                    atomic_write_bytes(overlay_path, current_bytes)
                raise

            try:
                restored_snapshot, restored_scan, restored_integrity = scan_project(
                    self.runtime, project_id
                )
                undo_record["post_undo_scan"] = self._scan_summary(restored_scan)
                undo_record["post_undo_snapshot_id"] = restored_snapshot["snapshot_id"]
                undo_record["post_undo_integrity"] = {
                    "input_stable": restored_integrity["input_stable"],
                }
                with db.connection:
                    db.connection.execute(
                        "UPDATE s16f_recovery_changesets SET undo_record_json=?, updated_at=? WHERE changeset_id=?",
                        (_dumps(undo_record), _now(), changeset_id),
                    )
                    db.connection.execute(
                        "UPDATE s16f_changeset_operations SET scan_json=? WHERE operation_id=?",
                        (_dumps(undo_record), operation_id),
                    )
            except Exception as exc:  # noqa: BLE001
                undo_record["post_undo_scan_error"] = f"{type(exc).__name__}: {exc}"
                with db.connection:
                    db.connection.execute(
                        "UPDATE s16f_recovery_changesets SET undo_record_json=?, updated_at=? WHERE changeset_id=?",
                        (_dumps(undo_record), _now(), changeset_id),
                    )
            log_event(
                "INFO",
                "recovery.changeset.undone",
                "Phase E changeset undone and previous overlay restored",
                project_id=project_id,
                stage="alignment",
                details={"changeset_id": changeset_id},
            )
            result = self._payload(
                db,
                project_id,
                self._row(db, project_id, changeset_id),
                include_context=True,
            )
            result["changed"] = True
            return result
        finally:
            db.close()

    # ----------------------------------------------------------------- queries
    def _payload(
        self,
        db: ProjectDatabase,
        project_id: str,
        row: dict[str, Any],
        *,
        include_context: bool = False,
    ) -> dict[str, Any]:
        payload = dict(row)
        payload["changes"] = _loads(payload.pop("changes_json", None), [])
        payload["affected_paragraph_ids"] = _loads(
            payload.pop("affected_paragraph_ids_json", None), []
        )
        payload["affected_alignment_ids"] = _loads(
            payload.pop("affected_alignment_ids_json", None), []
        )
        payload["validation_result"] = _loads(
            payload.pop("validation_result_json", None), {}
        )
        payload["apply_record"] = _loads(
            payload.pop("apply_record_json", None), {}
        )
        payload["undo_record"] = _loads(
            payload.pop("undo_record_json", None), {}
        )
        payload["is_test_fixture"] = bool(payload.get("is_test_fixture"))
        payload["events"] = [
            {
                **dict(event),
                "details": _loads(event["details_json"], {}),
            }
            for event in db.connection.execute(
                "SELECT * FROM s16f_changeset_events WHERE changeset_id=? "
                "ORDER BY created_at, event_id",
                (row["changeset_id"],),
            ).fetchall()
        ]
        for event in payload["events"]:
            event.pop("details_json", None)
        payload["conflicts"] = [
            {
                **dict(conflict),
                "details": _loads(conflict["details_json"], {}),
            }
            for conflict in db.connection.execute(
                "SELECT * FROM s16f_changeset_conflicts WHERE changeset_id=? "
                "ORDER BY created_at",
                (row["changeset_id"],),
            ).fetchall()
        ]
        for conflict in payload["conflicts"]:
            conflict.pop("details_json", None)
        if include_context:
            operations = []
            for operation in db.connection.execute(
                "SELECT * FROM s16f_changeset_operations WHERE changeset_id=? "
                "ORDER BY created_at, operation_id",
                (row["changeset_id"],),
            ).fetchall():
                item = dict(operation)
                item["before_overlay"] = _loads(
                    item.pop("before_overlay_json", None), {}
                )
                item["after_overlay"] = _loads(
                    item.pop("after_overlay_json", None), {}
                )
                item["scan"] = _loads(item.pop("scan_json", None), {})
                operations.append(item)
            payload["operations"] = operations
        return payload

    def capability(self, project_id: str) -> dict[str, Any]:
        """Return backend-derived write/apply permissions for the UI."""

        if project_id in self.protected_project_ids:
            if project_id not in self.read_only_project_ids:
                raise ProtectedProjectError(
                    "project is frozen for Phase E/F"
                )
            self.projects.get_project(project_id)
            return {
                "project_id": project_id,
                "read_only": True,
                "write_enabled": False,
                "recovery_enabled": False,
                "changeset_enabled": False,
                "approval_enabled": False,
                "apply_enabled": False,
                "undo_enabled": False,
                "protected": True,
                "test_project": False,
                "reason": "authorized working project is read-only",
            }
        if project_id in self.live_test_project_ids:
            self.projects.get_project(project_id)
            return {
                "project_id": project_id,
                "read_only": False,
                "write_enabled": True,
                "recovery_enabled": True,
                "changeset_enabled": True,
                "approval_enabled": True,
                "apply_enabled": False,
                "undo_enabled": False,
                "protected": False,
                "test_project": True,
                "reason": "isolated live recovery test project; apply and undo are disabled",
            }
        if project_id in self.allowed_project_ids:
            self.projects.get_project(project_id)
            return {
                "project_id": project_id,
                "read_only": False,
                "write_enabled": True,
                "recovery_enabled": True,
                "changeset_enabled": True,
                "approval_enabled": True,
                "apply_enabled": True,
                "undo_enabled": True,
                "protected": False,
                "test_project": True,
                "reason": "explicitly authorized isolated test project",
            }
        if project_id in self.read_only_project_ids:
            self.projects.get_project(project_id)
            return {
                "project_id": project_id,
                "read_only": True,
                "write_enabled": False,
                "recovery_enabled": False,
                "changeset_enabled": False,
                "approval_enabled": False,
                "apply_enabled": False,
                "undo_enabled": False,
                "protected": False,
                "test_project": False,
                "reason": "project is read-only for Phase E/F",
            }
        raise ChangesetProjectNotAuthorizedError(
            "project is not authorized for Phase E/F"
        )

    def list_changesets(
        self,
        project_id: str,
        *,
        status: str | None = None,
        chapter_id: str | None = None,
        window_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        if self._is_read_only(project_id):
            self._assert_read_project(project_id)
            return {"changesets": [], "total": 0, "limit": limit, "offset": offset}
        db = self._db(project_id)
        try:
            clauses = ["project_id=?"]
            params: list[Any] = [project_id]
            for field, value in (
                ("status", status),
                ("chapter_id", chapter_id),
                ("window_id", window_id),
            ):
                if value:
                    clauses.append(f"{field}=?")
                    params.append(value)
            where = " AND ".join(clauses)
            total = db.connection.execute(
                f"SELECT COUNT(*) FROM s16f_recovery_changesets WHERE {where}",
                params,
            ).fetchone()[0]
            rows = [
                self._payload(db, project_id, dict(row))
                for row in db.connection.execute(
                    f"SELECT * FROM s16f_recovery_changesets WHERE {where} "
                    "ORDER BY created_at DESC, changeset_id DESC LIMIT ? OFFSET ?",
                    params + [max(1, min(limit, 500)), max(0, offset)],
                ).fetchall()
            ]
            return {
                "changesets": rows,
                "total": int(total),
                "limit": limit,
                "offset": offset,
            }
        finally:
            db.close()

    def get_changeset(
        self,
        project_id: str,
        changeset_id: str,
        *,
        include_context: bool = True,
    ) -> dict[str, Any]:
        if self._is_read_only(project_id):
            self._assert_read_project(project_id)
            raise ChangesetNotFoundError(
                f"no Phase E changesets exist for read-only project: {changeset_id}"
            )
        db = self._db(project_id)
        try:
            row = self._row(db, project_id, changeset_id)
            return self._payload(
                db, project_id, row, include_context=include_context
            )
        finally:
            db.close()

    def export_changeset(self, project_id: str, changeset_id: str) -> dict[str, Any]:
        payload = self.get_changeset(project_id, changeset_id, include_context=True)
        return {
            "schema_version": "1.0.0",
            "stage": "16F-pre",
            "phase": "E",
            "project_id": project_id,
            "changeset": payload,
        }


__all__ = [
    "CHANGE_TYPES",
    "CHANGESET_STATUSES",
    "ALLOWED_TRANSITIONS",
    "RecoveryChangesetError",
    "ChangesetNotFoundError",
    "ChangesetProjectNotAuthorizedError",
    "ProtectedProjectError",
    "StaleChangesetError",
    "ChangesetConflictError",
    "InvalidChangesetTransitionError",
    "ApplyNotAuthorizedError",
    "UndoConflictError",
    "RecoveryChangesetValidator",
    "RecoveryChangesetService",
]
