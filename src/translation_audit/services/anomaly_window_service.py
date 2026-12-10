"""Stage 16F-pre Phase C anomaly-window persistence and lifecycle service.

The service is intentionally scoped to the isolated Stage 16F project. It applies
the Phase C migration only when first used on an allowed project, so the original
project database is never altered.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
from datetime import datetime, timezone
from typing import Any

from ..alignment.integrity_scanner import build_project_snapshot
from ..utils.paths import read_json
from .errors import ServiceError
from .event_log import log_event
from .migrations import PHASE_C_MIGRATIONS, apply_migrations
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import ProjectDatabase

WINDOW_STATUSES = (
    "NEW",
    "OPEN",
    "DEFERRED",
    "DISMISSED",
    "CONFIRMED",
    "RESOLVED",
    "STALE",
)
ALLOWED_TRANSITIONS = {
    "NEW": {"OPEN", "DEFERRED", "DISMISSED", "STALE"},
    "OPEN": {"DEFERRED", "DISMISSED", "CONFIRMED", "STALE"},
    "DEFERRED": {"OPEN", "DISMISSED", "STALE"},
    "DISMISSED": {"OPEN", "STALE"},
    "CONFIRMED": {"RESOLVED", "DEFERRED", "STALE"},
    "RESOLVED": {"OPEN", "STALE"},
    "STALE": set(),
}
CLASSIFICATION_PRIORITY = {
    "HARD_INTEGRITY_ERROR": 0,
    "STRUCTURAL_SUSPICION": 1,
    "LOW_CONFIDENCE": 2,
    "EXPECTED_UNRESOLVED": 3,
}
SEVERITY_PRIORITY = {"HIGH": 0, "MEDIUM": 1, "LOW": 2, "INFO": 3}
GROUPING_VERSION = "1.0.0"


class AnomalyWindowError(ServiceError):
    code = "ANOMALY_WINDOW_ERROR"
    status_code = 400


class AnomalyWindowNotFoundError(AnomalyWindowError):
    code = "ANOMALY_WINDOW_NOT_FOUND"
    status_code = 404


class ScanRecordNotFoundError(AnomalyWindowError):
    code = "SCAN_NOT_FOUND"
    status_code = 404


class ProjectNotAuthorizedError(AnomalyWindowError):
    code = "PROJECT_NOT_AUTHORIZED"
    status_code = 403


class InvalidWindowStatusError(AnomalyWindowError):
    code = "INVALID_WINDOW_STATUS"
    status_code = 400


class InvalidStatusTransitionError(AnomalyWindowError):
    code = "INVALID_STATUS_TRANSITION"
    status_code = 409


class StaleWindowError(AnomalyWindowError):
    code = "STALE_WINDOW"
    status_code = 409


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _sha_file(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


class AnomalyWindowService:
    def __init__(
        self,
        runtime: RuntimeConfig,
        projects: ProjectService,
        *,
        allowed_project_ids: set[str] | None = None,
        scan_dir: pathlib.Path | None = None,
    ) -> None:
        self.runtime = runtime
        self.projects = projects
        self.allowed_project_ids = set(allowed_project_ids or [])
        self.scan_dir = pathlib.Path(scan_dir) if scan_dir else (
            pathlib.Path(__file__).resolve().parents[3]
            / "stage16"
            / "validation"
            / "stage16f_pre"
            / "integrity_scan"
        )

    # ------------------------------------------------------------------ guards
    def _assert_project(self, project_id: str) -> None:
        if self.allowed_project_ids and project_id not in self.allowed_project_ids:
            raise ProjectNotAuthorizedError(
                "Phase C is restricted to the authorized isolated project"
            )
        self.projects.get_project(project_id)

    def _db(self, project_id: str) -> ProjectDatabase:
        self._assert_project(project_id)
        db = ProjectDatabase(self.runtime.project_db_path(project_id))
        try:
            apply_migrations(db.connection, PHASE_C_MIGRATIONS, "phase-c")
        except Exception:
            db.close()
            raise
        return db

    def _scan_row(self, db: ProjectDatabase, project_id: str, scan_id: str) -> dict[str, Any]:
        row = db.connection.execute(
            "SELECT * FROM s16f_scan_records WHERE project_id=? AND scan_id=?",
            (project_id, scan_id),
        ).fetchone()
        if row is None:
            raise ScanRecordNotFoundError(f"scan record not found: {scan_id}")
        return dict(row)

    def _window_row(
        self, db: ProjectDatabase, project_id: str, window_id: str
    ) -> dict[str, Any]:
        row = db.connection.execute(
            "SELECT * FROM s16f_anomaly_windows WHERE project_id=? AND window_id=?",
            (project_id, window_id),
        ).fetchone()
        if row is None:
            raise AnomalyWindowNotFoundError(f"anomaly window not found: {window_id}")
        return dict(row)

    # --------------------------------------------------------------- snapshot guard
    def _current_snapshot_metadata(self, project_id: str) -> dict[str, Any]:
        try:
            snapshot = build_project_snapshot(self.runtime, project_id)
            return {
                "available": True,
                "snapshot_id": snapshot["snapshot_id"],
                "semantic_snapshot_hash": snapshot["relation_semantic_hash"],
                "input_digest": snapshot["input_digest"],
                "overlay_version": snapshot["overlay_version"],
                "extraction_set_id": snapshot["extraction_set_id"],
                "source_extraction_version_id": snapshot["source_extraction_version_id"],
                "target_extraction_version_id": snapshot["target_extraction_version_id"],
            }
        except Exception as exc:
            return {"available": False, "error": f"{type(exc).__name__}: {exc}"}

    def _scan_metadata(self, scan: dict[str, Any]) -> dict[str, Any]:
        return {
            "available": True,
            "snapshot_id": scan["snapshot_id"],
            "semantic_snapshot_hash": scan["semantic_snapshot_hash"],
            "input_digest": scan["input_digest"],
            "overlay_version": int(scan["overlay_version"]),
            "extraction_set_id": scan["extraction_set_id"],
            "source_extraction_version_id": scan["source_extraction_version_id"],
            "target_extraction_version_id": scan["target_extraction_version_id"],
        }

    @staticmethod
    def _compare_metadata(expected: dict[str, Any], current: dict[str, Any]) -> list[str]:
        if not current.get("available"):
            return ["current_snapshot_unavailable"]
        fields = (
            "snapshot_id",
            "semantic_snapshot_hash",
            "input_digest",
            "overlay_version",
            "extraction_set_id",
            "source_extraction_version_id",
            "target_extraction_version_id",
        )
        return [field for field in fields if expected.get(field) != current.get(field)]

    # --------------------------------------------------------------------- import
    def import_scan(
        self,
        project_id: str,
        *,
        scan_dir: pathlib.Path | str | None = None,
        verify_input: bool = True,
        actor_id: str = "LOCAL_USER",
    ) -> dict[str, Any]:
        self._assert_project(project_id)
        directory = pathlib.Path(scan_dir) if scan_dir else self.scan_dir
        result_path = directory / "scan_result.json"
        snapshot_path = directory / "scan_input_snapshot.json"
        if not result_path.is_file() or not snapshot_path.is_file():
            raise AnomalyWindowError(f"Phase B scan artifacts not found in {directory}")
        result = read_json(result_path)
        snapshot = read_json(snapshot_path)
        anomalies = list(result.get("anomalies") or [])
        if result.get("project_id") != project_id or snapshot.get("project_id") != project_id:
            raise AnomalyWindowError("scan artifacts do not belong to this project")
        if result.get("snapshot_id") != snapshot.get("snapshot_id"):
            raise AnomalyWindowError("scan result and input snapshot IDs differ")
        if int(result.get("relation_count") or snapshot.get("relation_count") or 0) != snapshot.get("relation_count"):
            raise AnomalyWindowError("scan result and input snapshot relation counts differ")
        if int(result.get("anomaly_count", len(anomalies))) != len(anomalies):
            raise AnomalyWindowError("scan anomaly count does not match anomaly list")
        if len({item["anomaly_id"] for item in anomalies}) != len(anomalies):
            raise AnomalyWindowError("duplicate anomaly IDs in scan artifact")

        scanner_version = str(result.get("scanner_version") or "unknown")
        rule_set_version = "RULES_" + _sha(result.get("rules") or [])[:12]
        input_digest = str(
            result.get("input_digest_before")
            or snapshot.get("input_digest")
            or ""
        )
        scan_key = {
            "project_id": project_id,
            "snapshot_id": result["snapshot_id"],
            "input_digest": input_digest,
            "scanner_version": scanner_version,
            "rule_set_version": rule_set_version,
        }
        scan_id = "SCAN_" + _sha(scan_key)[:16]
        created_at = str(result.get("completed_at") or _now())

        scan_status = "VERIFIED"
        differences: list[str] = []
        if verify_input:
            current = self._current_snapshot_metadata(project_id)
            differences = self._compare_metadata(
                {
                    "snapshot_id": result["snapshot_id"],
                    "semantic_snapshot_hash": result.get("relation_semantic_hash"),
                    "input_digest": input_digest,
                    "overlay_version": int(result.get("overlay_version") or 0),
                    "extraction_set_id": result.get("extraction_set_id"),
                    "source_extraction_version_id": result.get("source_extraction_version_id"),
                    "target_extraction_version_id": result.get("target_extraction_version_id"),
                },
                current,
            )
            if differences:
                scan_status = "STALE"

        db = self._db(project_id)
        try:
            existing = db.connection.execute(
                "SELECT * FROM s16f_scan_records WHERE scan_id=?", (scan_id,)
            ).fetchone()
            if existing is not None:
                summary = self._scan_summary(db, project_id, scan_id)
                summary.update({"created": False, "scan_status": dict(existing)["scan_status"]})
                return summary

            previous = db.connection.execute(
                "SELECT scan_id FROM s16f_scan_records "
                "WHERE project_id=? AND snapshot_id=? AND scan_id<>? "
                "ORDER BY created_at DESC, scan_id DESC LIMIT 1",
                (project_id, result["snapshot_id"], scan_id),
            ).fetchone()
            previous_scan_id = previous["scan_id"] if previous else None
            manual_ids = {
                item["alignment_id"]
                for item in snapshot.get("manual_relations") or []
            }
            with db.connection:
                db.connection.execute(
                    """
                    INSERT INTO s16f_scan_records(
                        scan_id, project_id, snapshot_id, semantic_snapshot_hash,
                        input_digest, scanner_version, rule_set_version, overlay_version,
                        extraction_set_id, source_extraction_version_id,
                        target_extraction_version_id, created_at, anomaly_count,
                        scan_status, source_scan_path, source_scan_sha256,
                        source_snapshot_path, source_snapshot_sha256, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        scan_id,
                        project_id,
                        result["snapshot_id"],
                        result.get("relation_semantic_hash") or "",
                        input_digest,
                        scanner_version,
                        rule_set_version,
                        int(result.get("overlay_version") or 0),
                        result.get("extraction_set_id") or "",
                        result.get("source_extraction_version_id") or "",
                        result.get("target_extraction_version_id") or "",
                        created_at,
                        len(anomalies),
                        scan_status,
                        str(result_path),
                        _sha_file(result_path),
                        str(snapshot_path),
                        _sha_file(snapshot_path),
                        _dumps({"differences": differences}),
                    ),
                )
                for item in anomalies:
                    related = list(item.get("related_alignment_ids") or [])
                    protected = [aid for aid in related if aid in manual_ids]
                    if item.get("manual_protected") and not protected:
                        protected = related
                    lifecycle = "STALE" if scan_status == "STALE" else "NEW"
                    db.connection.execute(
                        """
                        INSERT INTO s16f_anomaly_records(
                            scan_id, anomaly_id, project_id, snapshot_id,
                            chapter_mapping_id, chapter_id, anomaly_type,
                            severity_class, classification, confidence,
                            related_alignment_ids_json, source_paragraph_ids_json,
                            target_paragraph_ids_json, left_context_ids_json,
                            right_context_ids_json, evidence_json, context_reference_json,
                            protected_manual_relations_json, lifecycle_status,
                            manual_protected, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            scan_id,
                            item["anomaly_id"],
                            project_id,
                            result["snapshot_id"],
                            item.get("chapter_mapping_id"),
                            item.get("chapter_id"),
                            item["anomaly_type"],
                            item.get("severity") or "INFO",
                            item["classification"],
                            float(item.get("confidence") or 0.0),
                            _dumps(related),
                            _dumps(item.get("source_paragraph_ids") or []),
                            _dumps(item.get("target_paragraph_ids") or []),
                            _dumps(item.get("left_context_ids") or []),
                            _dumps(item.get("right_context_ids") or []),
                            _dumps(item.get("evidence") or {}),
                            _dumps(
                                {
                                    "left_context_ids": item.get("left_context_ids") or [],
                                    "right_context_ids": item.get("right_context_ids") or [],
                                    "related_alignment_ids": related,
                                }
                            ),
                            _dumps(protected),
                            lifecycle,
                            1 if item.get("manual_protected") else 0,
                            created_at,
                            created_at,
                        ),
                    )
                self._record_scan_changes(
                    db,
                    project_id,
                    result["snapshot_id"],
                    scan_id,
                    previous_scan_id,
                    anomalies,
                    created_at,
                )
                self._build_windows(
                    db,
                    project_id,
                    scan_id,
                    snapshot,
                    scan_status,
                    created_at,
                )
        finally:
            db.close()

        log_event(
            "INFO",
            "anomaly.scan.imported",
            "Phase B scan imported into anomaly-window store",
            project_id=project_id,
            stage="alignment",
            details={
                "scan_id": scan_id,
                "snapshot_id": result["snapshot_id"],
                "anomaly_count": len(anomalies),
                "scan_status": scan_status,
                "actor_id": actor_id,
            },
        )
        with self._db(project_id) as db:
            summary = self._scan_summary(db, project_id, scan_id)
        summary["created"] = True
        summary["scan_status"] = scan_status
        summary["input_differences"] = differences
        return summary

    # --------------------------------------------------------------- import helpers
    def _record_scan_changes(
        self,
        db: ProjectDatabase,
        project_id: str,
        snapshot_id: str,
        scan_id: str,
        previous_scan_id: str | None,
        anomalies: list[dict[str, Any]],
        created_at: str,
    ) -> None:
        old: dict[str, dict[str, Any]] = {}
        if previous_scan_id:
            rows = db.connection.execute(
                "SELECT * FROM s16f_anomaly_records WHERE scan_id=?", (previous_scan_id,)
            ).fetchall()
            for row in rows:
                item = dict(row)
                old[item["anomaly_id"]] = {
                    key: item[key]
                    for key in (
                        "chapter_mapping_id",
                        "chapter_id",
                        "anomaly_type",
                        "severity_class",
                        "classification",
                        "confidence",
                    )
                }
                old[item["anomaly_id"]].update(
                    {
                        "related_alignment_ids_json": _loads(
                            item["related_alignment_ids_json"], []
                        ),
                        "source_paragraph_ids_json": _loads(
                            item["source_paragraph_ids_json"], []
                        ),
                        "target_paragraph_ids_json": _loads(
                            item["target_paragraph_ids_json"], []
                        ),
                        "evidence_json": _loads(item["evidence_json"], {}),
                    }
                )
        current = {
            item["anomaly_id"]: {
                "chapter_mapping_id": item.get("chapter_mapping_id"),
                "chapter_id": item.get("chapter_id"),
                "anomaly_type": item["anomaly_type"],
                "severity_class": item.get("severity") or "INFO",
                "classification": item["classification"],
                "confidence": float(item.get("confidence") or 0.0),
                "related_alignment_ids": item.get("related_alignment_ids") or [],
                "source_paragraph_ids": item.get("source_paragraph_ids") or [],
                "target_paragraph_ids": item.get("target_paragraph_ids") or [],
                "evidence": item.get("evidence") or {},
            }
            for item in anomalies
        }
        changes: list[tuple[str, str, dict[str, Any]]] = []
        for anomaly_id, value in sorted(current.items()):
            if anomaly_id not in old:
                changes.append((anomaly_id, "ADDED", {"current": value}))
            elif _canonical(old[anomaly_id]) != _canonical(
                {
                    "chapter_mapping_id": value["chapter_mapping_id"],
                    "chapter_id": value["chapter_id"],
                    "anomaly_type": value["anomaly_type"],
                    "severity_class": value["severity_class"],
                    "classification": value["classification"],
                    "confidence": value["confidence"],
                    "related_alignment_ids_json": value["related_alignment_ids"],
                    "source_paragraph_ids_json": value["source_paragraph_ids"],
                    "target_paragraph_ids_json": value["target_paragraph_ids"],
                    "evidence_json": value["evidence"],
                }
            ):
                changes.append((anomaly_id, "CHANGED", {"previous": old[anomaly_id], "current": value}))
        for anomaly_id in sorted(set(old) - set(current)):
            changes.append((anomaly_id, "REMOVED", {"previous": old[anomaly_id]}))
        for anomaly_id, change_type, details in changes:
            change_id = "CHG_" + _sha(
                {"scan_id": scan_id, "anomaly_id": anomaly_id, "change_type": change_type}
            )[:16]
            db.connection.execute(
                """
                INSERT OR REPLACE INTO s16f_scan_changes(
                    change_id, project_id, snapshot_id, scan_id, previous_scan_id,
                    anomaly_id, change_type, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    change_id,
                    project_id,
                    snapshot_id,
                    scan_id,
                    previous_scan_id,
                    anomaly_id,
                    change_type,
                    _dumps(details),
                    created_at,
                ),
            )

    # --------------------------------------------------------------- window build
    @staticmethod
    def _ordinals(ids: list[str], paragraphs: dict[str, dict[str, Any]]) -> list[int]:
        return [paragraphs[pid]["ordinal"] for pid in ids if pid in paragraphs]

    def _anchor(
        self,
        anomaly: dict[str, Any],
        paragraphs: dict[str, dict[str, Any]],
        relations: dict[str, dict[str, Any]],
    ) -> tuple[int, int]:
        source = _loads(anomaly["source_paragraph_ids_json"], [])
        target = _loads(anomaly["target_paragraph_ids_json"], [])
        ordinals = self._ordinals(source + target, paragraphs)
        if not ordinals:
            for alignment_id in _loads(anomaly["related_alignment_ids_json"], []):
                relation = relations.get(alignment_id)
                if relation:
                    ordinals.extend(
                        self._ordinals(
                            list(relation["source_paragraph_ids"])
                            + list(relation["target_paragraph_ids"]),
                            paragraphs,
                        )
                    )
        if not ordinals:
            return 0, 0
        return min(ordinals), max(ordinals)

    def _build_windows(
        self,
        db: ProjectDatabase,
        project_id: str,
        scan_id: str,
        snapshot: dict[str, Any],
        scan_status: str,
        created_at: str,
    ) -> int:
        paragraphs = snapshot.get("paragraphs") or {}
        relations = {
            item["alignment_id"]: item for item in snapshot.get("relations") or []
        }
        manual_ids = {
            item["alignment_id"] for item in snapshot.get("manual_relations") or []
        }
        rows = [
            dict(row)
            for row in db.connection.execute(
                "SELECT * FROM s16f_anomaly_records WHERE scan_id=?", (scan_id,)
            ).fetchall()
        ]
        expected = [
            item for item in rows if item["classification"] == "EXPECTED_UNRESOLVED"
        ]
        candidates = [
            item
            for item in rows
            if item["classification"] in {"HARD_INTEGRITY_ERROR", "STRUCTURAL_SUSPICION", "LOW_CONFIDENCE"}
        ]
        by_chapter: dict[str, list[dict[str, Any]]] = {}
        for item in candidates:
            key = item["chapter_id"] or item["chapter_mapping_id"] or "UNKNOWN"
            by_chapter.setdefault(key, []).append(item)

        chapter_relations: dict[str, list[dict[str, Any]]] = {}
        for relation in snapshot.get("relations") or []:
            chapter_relations.setdefault(relation["chapter_id"], []).append(relation)
        for chapter_id, values in chapter_relations.items():
            values.sort(
                key=lambda item: (
                    min(self._ordinals(item["source_paragraph_ids"], paragraphs) or [10**9]),
                    min(self._ordinals(item["target_paragraph_ids"], paragraphs) or [10**9]),
                    item["alignment_id"],
                )
            )
        relation_positions = {
            chapter_id: {
                item["alignment_id"]: index for index, item in enumerate(values)
            }
            for chapter_id, values in chapter_relations.items()
        }

        created = 0
        for chapter_key, chapter_candidates in sorted(by_chapter.items()):
            chapter_candidates.sort(
                key=lambda item: (
                    *self._anchor(item, paragraphs, relations),
                    item["anomaly_id"],
                )
            )
            clusters: list[list[dict[str, Any]]] = []
            current: list[dict[str, Any]] = []
            for item in chapter_candidates:
                if not current:
                    current = [item]
                    continue
                previous = current[-1]
                prev_start, prev_end = self._anchor(previous, paragraphs, relations)
                cur_start, cur_end = self._anchor(item, paragraphs, relations)
                gap = cur_start - prev_end
                positions = relation_positions.get(item["chapter_id"] or "", {})
                prev_positions = [
                    positions[aid]
                    for aid in _loads(previous["related_alignment_ids_json"], [])
                    if aid in positions
                ]
                cur_positions = [
                    positions[aid]
                    for aid in _loads(item["related_alignment_ids_json"], [])
                    if aid in positions
                ]
                alignment_adjacent = bool(
                    prev_positions
                    and cur_positions
                    and min(abs(a - b) for a in prev_positions for b in cur_positions) <= 1
                )
                both_low = (
                    previous["classification"] == "LOW_CONFIDENCE"
                    and item["classification"] == "LOW_CONFIDENCE"
                )
                related = gap <= 2 or (
                    not both_low and gap <= 4 and alignment_adjacent
                )
                if related:
                    current.append(item)
                else:
                    clusters.append(current)
                    current = [item]
            if current:
                clusters.append(current)

            for cluster in clusters:
                only_low = all(
                    item["classification"] == "LOW_CONFIDENCE" for item in cluster
                )
                if only_low and len(cluster) < 2:
                    continue
                chunks = (
                    [cluster[index: index + 8] for index in range(0, len(cluster), 8)]
                    if only_low and len(cluster) > 8
                    else [cluster]
                )
                for chunk in chunks:
                    member_ids = sorted(item["anomaly_id"] for item in chunk)
                    fingerprint = _sha(
                        {
                            "project_id": project_id,
                            "snapshot_id": snapshot["snapshot_id"],
                            "chapter_id": chunk[0]["chapter_id"],
                            "member_anomaly_ids": member_ids,
                            "grouping_version": GROUPING_VERSION,
                        }
                    )
                    window_id = "AWIN_" + fingerprint[:16]
                    exists = db.connection.execute(
                        "SELECT 1 FROM s16f_anomaly_windows WHERE scan_id=? AND group_fingerprint=?",
                        (scan_id, fingerprint),
                    ).fetchone()
                    if exists:
                        continue
                    # Keep the first scan's stable ID. A later scan of the same
                    # snapshot uses a deterministic scan-specific suffix so its
                    # windows do not collide with the historical scan.
                    suffix = 0
                    while db.connection.execute(
                        "SELECT 1 FROM s16f_anomaly_windows WHERE window_id=?",
                        (window_id,),
                    ).fetchone():
                        suffix += 1
                        window_id = "AWIN_" + _sha(
                            {"base": fingerprint, "scan_id": scan_id, "suffix": suffix}
                        )[:16]

                    ordered_primary = sorted(
                        chunk,
                        key=lambda item: (
                            CLASSIFICATION_PRIORITY.get(item["classification"], 99),
                            SEVERITY_PRIORITY.get(item["severity_class"], 99),
                            -float(item["confidence"] or 0.0),
                            item["anomaly_id"],
                        ),
                    )
                    primary = ordered_primary[0]
                    source_ids = sorted(
                        {
                            pid
                            for item in chunk
                            for pid in _loads(item["source_paragraph_ids_json"], [])
                        },
                        key=lambda pid: (paragraphs.get(pid, {}).get("ordinal", 10**9), pid),
                    )
                    target_ids = sorted(
                        {
                            pid
                            for item in chunk
                            for pid in _loads(item["target_paragraph_ids_json"], [])
                        },
                        key=lambda pid: (paragraphs.get(pid, {}).get("ordinal", 10**9), pid),
                    )
                    related_alignment_ids = sorted(
                        {
                            aid
                            for item in chunk
                            for aid in _loads(item["related_alignment_ids_json"], [])
                        }
                    )
                    source_ordinals = self._ordinals(source_ids, paragraphs)
                    target_ordinals = self._ordinals(target_ids, paragraphs)
                    source_range = {
                        "ids": source_ids,
                        "min_ordinal": min(source_ordinals) if source_ordinals else None,
                        "max_ordinal": max(source_ordinals) if source_ordinals else None,
                        "chapter_ids": sorted(
                            {paragraphs[pid]["chapter_id"] for pid in source_ids if pid in paragraphs}
                        ),
                    }
                    target_range = {
                        "ids": target_ids,
                        "min_ordinal": min(target_ordinals) if target_ordinals else None,
                        "max_ordinal": max(target_ordinals) if target_ordinals else None,
                        "chapter_ids": sorted(
                            {paragraphs[pid]["chapter_id"] for pid in target_ids if pid in paragraphs}
                        ),
                    }
                    context = self._window_context(
                        snapshot,
                        chunk,
                        expected,
                        source_range,
                        target_range,
                        related_alignment_ids,
                    )
                    protected = sorted(
                        set(related_alignment_ids) & manual_ids
                        | {
                            aid
                            for item in chunk
                            if item["manual_protected"]
                            for aid in _loads(item["related_alignment_ids_json"], [])
                        }
                    )
                    lifecycle = "STALE" if scan_status == "STALE" else "NEW"
                    db.connection.execute(
                        """
                        INSERT INTO s16f_anomaly_windows(
                            window_id, scan_id, project_id, snapshot_id,
                            chapter_mapping_id, chapter_id, member_anomaly_ids_json,
                            source_paragraph_range_json, target_paragraph_range_json,
                            related_alignment_ids_json, context_window_json,
                            primary_anomaly_type, classification, lifecycle_status,
                            protected_manual_relations_json, grouping_version,
                            group_fingerprint, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            window_id,
                            scan_id,
                            project_id,
                            snapshot["snapshot_id"],
                            primary["chapter_mapping_id"],
                            primary["chapter_id"],
                            _dumps(member_ids),
                            _dumps(source_range),
                            _dumps(target_range),
                            _dumps(related_alignment_ids),
                            _dumps(context),
                            primary["anomaly_type"],
                            primary["classification"],
                            lifecycle,
                            _dumps(protected),
                            GROUPING_VERSION,
                            fingerprint,
                            created_at,
                            created_at,
                        ),
                    )
                    for item in chunk:
                        db.connection.execute(
                            """
                            INSERT INTO s16f_anomaly_window_members(
                                window_id, scan_id, anomaly_id, project_id, snapshot_id,
                                role, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                window_id,
                                scan_id,
                                item["anomaly_id"],
                                project_id,
                                snapshot["snapshot_id"],
                                "PRIMARY" if item["anomaly_id"] == primary["anomaly_id"] else "MEMBER",
                                created_at,
                            ),
                        )
                    created += 1
        return created

    def _window_context(
        self,
        snapshot: dict[str, Any],
        cluster: list[dict[str, Any]],
        expected: list[dict[str, Any]],
        source_range: dict[str, Any],
        target_range: dict[str, Any],
        related_alignment_ids: list[str],
    ) -> dict[str, Any]:
        paragraphs = snapshot.get("paragraphs") or {}
        chapter_id = cluster[0]["chapter_id"]
        source_chapter_ids = sorted(
            {
                paragraphs[pid]["chapter_id"]
                for pid in source_range["ids"]
                if pid in paragraphs
            }
        )
        target_chapter_ids = sorted(
            {
                paragraphs[pid]["chapter_id"]
                for pid in target_range["ids"]
                if pid in paragraphs
            }
        )
        left_source = []
        right_source = []
        left_target = []
        right_target = []
        for side, chapter_ids, target in (
            ("source", source_chapter_ids, (left_source, right_source)),
            ("target", target_chapter_ids, (left_target, right_target)),
        ):
            chapter_paragraphs = sorted(
                [
                    item
                    for item in paragraphs.values()
                    if item["side"] == side and item["chapter_id"] in chapter_ids
                ],
                key=lambda item: (item["chapter_id"], item["ordinal"]),
            )
            range_data = source_range if side == "source" else target_range
            min_ordinal = range_data["min_ordinal"]
            max_ordinal = range_data["max_ordinal"]
            if min_ordinal is not None:
                before = [
                    item["paragraph_id"]
                    for item in chapter_paragraphs
                    if item["ordinal"] < min_ordinal
                ]
                target[0].extend(before[-2:])
            if max_ordinal is not None:
                after = [
                    item["paragraph_id"]
                    for item in chapter_paragraphs
                    if item["ordinal"] > max_ordinal
                ]
                target[1].extend(after[:2])

        chapter_relations = [
            item
            for item in snapshot.get("relations") or []
            if item["chapter_id"] == chapter_id
        ]
        chapter_relations.sort(
            key=lambda item: (
                min(self._ordinals(item["source_paragraph_ids"], paragraphs) or [10**9]),
                min(self._ordinals(item["target_paragraph_ids"], paragraphs) or [10**9]),
                item["alignment_id"],
            )
        )
        positions = [
            index
            for index, item in enumerate(chapter_relations)
            if item["alignment_id"] in set(related_alignment_ids)
        ]
        left_alignments = []
        right_alignments = []
        if positions:
            left_alignments = [
                item["alignment_id"]
                for item in chapter_relations[max(0, min(positions) - 2): min(positions)]
            ]
            right_alignments = [
                item["alignment_id"]
                for item in chapter_relations[max(positions) + 1: max(positions) + 3]
            ]
        context_expected = []
        for item in expected:
            if item["chapter_id"] != chapter_id:
                continue
            item_source = _loads(item["source_paragraph_ids_json"], [])
            item_target = _loads(item["target_paragraph_ids_json"], [])
            ordinals = self._ordinals(item_source + item_target, paragraphs)
            if not ordinals:
                continue
            if source_range["min_ordinal"] is None and target_range["min_ordinal"] is None:
                continue
            low = min(
                value
                for value in (
                    source_range["min_ordinal"],
                    target_range["min_ordinal"],
                    min(ordinals),
                )
                if value is not None
            )
            high = max(
                value
                for value in (
                    source_range["max_ordinal"],
                    target_range["max_ordinal"],
                    max(ordinals),
                )
                if value is not None
            )
            if min(ordinals) >= low - 2 and max(ordinals) <= high + 2:
                context_expected.append(item["anomaly_id"])
        return {
            "left_source_paragraph_ids": left_source,
            "right_source_paragraph_ids": right_source,
            "left_target_paragraph_ids": left_target,
            "right_target_paragraph_ids": right_target,
            "left_alignment_ids": left_alignments,
            "right_alignment_ids": right_alignments,
            "expected_unresolved_anomaly_ids": sorted(context_expected),
        }

    # ------------------------------------------------------------------- lifecycle
    def _record_lifecycle_event(
        self,
        db: ProjectDatabase,
        project_id: str,
        snapshot_id: str,
        entity_type: str,
        entity_id: str,
        window_id: str | None,
        from_status: str | None,
        to_status: str,
        actor_type: str,
        actor_id: str,
        reason: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        event_id = "EVT_" + _sha(
            {
                "project_id": project_id,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "from": from_status,
                "to": to_status,
                "reason": reason,
                "at": _now(),
            }
        )[:16]
        db.connection.execute(
            """
            INSERT INTO s16f_lifecycle_events(
                event_id, project_id, snapshot_id, entity_type, entity_id,
                window_id, from_status, to_status, actor_type, actor_id,
                reason, created_at, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                project_id,
                snapshot_id,
                entity_type,
                entity_id,
                window_id,
                from_status,
                to_status,
                actor_type,
                actor_id,
                reason,
                _now(),
                _dumps(details or {}),
            ),
        )

    def _window_payload(
        self,
        db: ProjectDatabase,
        project_id: str,
        window: dict[str, Any],
        *,
        check_validity: bool = True,
        current: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        scan = self._scan_row(db, project_id, window["scan_id"])
        members = [
            dict(row)
            for row in db.connection.execute(
                "SELECT * FROM s16f_anomaly_window_members "
                "WHERE window_id=? ORDER BY role DESC, anomaly_id",
                (window["window_id"],),
            ).fetchall()
        ]
        anomalies = []
        for member in members:
            row = db.connection.execute(
                "SELECT * FROM s16f_anomaly_records WHERE scan_id=? AND anomaly_id=?",
                (window["scan_id"], member["anomaly_id"]),
            ).fetchone()
            if row is None:
                continue
            item = dict(row)
            for key, target_key, default in (
                ("related_alignment_ids_json", "related_alignment_ids", []),
                ("source_paragraph_ids_json", "source_paragraph_ids", []),
                ("target_paragraph_ids_json", "target_paragraph_ids", []),
                ("left_context_ids_json", "left_context_ids", []),
                ("right_context_ids_json", "right_context_ids", []),
                ("protected_manual_relations_json", "protected_manual_relations", []),
                ("evidence_json", "evidence", {}),
                ("context_reference_json", "context_reference", {}),
            ):
                item[target_key] = _loads(item.pop(key, None), default)
            anomalies.append(item)
        validity = {"valid": None, "differences": []}
        if check_validity:
            if current is None:
                current = self._current_snapshot_metadata(project_id)
            differences = self._compare_metadata(self._scan_metadata(scan), current)
            validity = {"valid": not differences, "differences": differences}
        return {
            **window,
            "scan_provenance": {
                "scan_id": scan["scan_id"],
                "snapshot_id": scan["snapshot_id"],
                "semantic_snapshot_hash": scan["semantic_snapshot_hash"],
                "input_digest": scan["input_digest"],
                "overlay_version": scan["overlay_version"],
                "extraction_set_id": scan["extraction_set_id"],
                "source_extraction_version_id": scan["source_extraction_version_id"],
                "target_extraction_version_id": scan["target_extraction_version_id"],
            },
            "member_anomaly_ids": _loads(window["member_anomaly_ids_json"], []),
            "source_paragraph_range": _loads(window["source_paragraph_range_json"], {}),
            "target_paragraph_range": _loads(window["target_paragraph_range_json"], {}),
            "related_alignment_ids": _loads(window["related_alignment_ids_json"], []),
            "context_window": _loads(window["context_window_json"], {}),
            "protected_manual_relations": _loads(
                window["protected_manual_relations_json"], []
            ),
            "members": members,
            "anomalies": anomalies,
            "validity": validity,
        }

    def update_window_status(
        self,
        project_id: str,
        window_id: str,
        status: str,
        reason: str,
        *,
        actor_id: str = "LOCAL_USER",
        check_validity: bool = True,
    ) -> dict[str, Any]:
        status = status.upper()
        if status not in WINDOW_STATUSES:
            raise InvalidWindowStatusError(f"unknown window status: {status}")
        if not reason.strip():
            raise InvalidWindowStatusError("a reason is required for lifecycle changes")
        db = self._db(project_id)
        try:
            window = self._window_row(db, project_id, window_id)
            if check_validity:
                scan = self._scan_row(db, project_id, window["scan_id"])
                current = self._current_snapshot_metadata(project_id)
                differences = self._compare_metadata(self._scan_metadata(scan), current)
                if differences and status != "STALE":
                    with db.connection:
                        db.connection.execute(
                            "UPDATE s16f_anomaly_windows SET lifecycle_status='STALE', updated_at=? WHERE window_id=?",
                            (_now(), window_id),
                        )
                        self._record_lifecycle_event(
                            db,
                            project_id,
                            window["snapshot_id"],
                            "WINDOW",
                            window_id,
                            window_id,
                            window["lifecycle_status"],
                            "STALE",
                            "SYSTEM",
                            "SNAPSHOT_GUARD",
                            "snapshot or input version changed; window invalidated",
                            {"differences": differences},
                        )
                    raise StaleWindowError(
                        "window snapshot is stale; revalidate before changing status",
                        details={"differences": differences},
                    )
            if window["lifecycle_status"] == status:
                return {
                    **self._window_payload(db, project_id, window, check_validity=False),
                    "changed": False,
                }
            if status not in ALLOWED_TRANSITIONS.get(window["lifecycle_status"], set()):
                raise InvalidStatusTransitionError(
                    f"illegal transition {window['lifecycle_status']} -> {status}"
                )
            with db.connection:
                db.connection.execute(
                    "UPDATE s16f_anomaly_windows SET lifecycle_status=?, updated_at=? WHERE window_id=?",
                    (status, _now(), window_id),
                )
                self._record_lifecycle_event(
                    db,
                    project_id,
                    window["snapshot_id"],
                    "WINDOW",
                    window_id,
                    window_id,
                    window["lifecycle_status"],
                    status,
                    "LOCAL_USER",
                    actor_id,
                    reason,
                    {},
                )
            updated = self._window_row(db, project_id, window_id)
            return {
                **self._window_payload(db, project_id, updated, check_validity=False),
                "changed": True,
            }
        finally:
            db.close()

    def rebuild_windows(self, project_id: str, scan_id: str) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            scan = self._scan_row(db, project_id, scan_id)
            snapshot_path = pathlib.Path(scan.get("source_snapshot_path") or "")
            if not snapshot_path.is_file():
                raise AnomalyWindowError("source scan snapshot is missing")
            snapshot = read_json(snapshot_path)
            with db.connection:
                db.connection.execute(
                    "DELETE FROM s16f_anomaly_window_members WHERE scan_id=?", (scan_id,)
                )
                db.connection.execute(
                    "DELETE FROM s16f_anomaly_windows WHERE scan_id=?", (scan_id,)
                )
                created = self._build_windows(
                    db,
                    project_id,
                    scan_id,
                    snapshot,
                    scan["scan_status"],
                    _now(),
                )
            return {
                "scan_id": scan_id,
                "window_count": created,
                "scan_status": scan["scan_status"],
            }
        finally:
            db.close()

    def revalidate_window(self, project_id: str, window_id: str) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            window = self._window_row(db, project_id, window_id)
            scan = self._scan_row(db, project_id, window["scan_id"])
            current = self._current_snapshot_metadata(project_id)
            differences = self._compare_metadata(self._scan_metadata(scan), current)
            if differences:
                if window["lifecycle_status"] != "STALE":
                    with db.connection:
                        db.connection.execute(
                            "UPDATE s16f_anomaly_windows SET lifecycle_status='STALE', updated_at=? WHERE window_id=?",
                            (_now(), window_id),
                        )
                        self._record_lifecycle_event(
                            db,
                            project_id,
                            window["snapshot_id"],
                            "WINDOW",
                            window_id,
                            window_id,
                            window["lifecycle_status"],
                            "STALE",
                            "SYSTEM",
                            "SNAPSHOT_GUARD",
                            "revalidation failed: snapshot/input differs",
                            {"differences": differences},
                        )
                return {
                    "window_id": window_id,
                    "valid": False,
                    "status": "STALE",
                    "differences": differences,
                }
            if window["lifecycle_status"] == "STALE":
                with db.connection:
                    db.connection.execute(
                        "UPDATE s16f_anomaly_windows SET lifecycle_status='OPEN', updated_at=? WHERE window_id=?",
                        (_now(), window_id),
                    )
                    self._record_lifecycle_event(
                        db,
                        project_id,
                        window["snapshot_id"],
                        "WINDOW",
                        window_id,
                        window_id,
                        "STALE",
                        "OPEN",
                        "SYSTEM",
                        "SNAPSHOT_GUARD",
                        "revalidation succeeded; window reopened",
                        {},
                    )
            updated = self._window_row(db, project_id, window_id)
            return {
                "window_id": window_id,
                "valid": True,
                "status": updated["lifecycle_status"],
                "differences": [],
            }
        finally:
            db.close()

    def window_history(self, project_id: str, window_id: str) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            self._window_row(db, project_id, window_id)
            rows = [
                dict(row)
                for row in db.connection.execute(
                    "SELECT * FROM s16f_lifecycle_events "
                    "WHERE project_id=? AND entity_type='WINDOW' AND entity_id=? "
                    "ORDER BY created_at, event_id",
                    (project_id, window_id),
                ).fetchall()
            ]
            for row in rows:
                row["details"] = _loads(row.pop("details_json", None), {})
            return {"window_id": window_id, "events": rows, "count": len(rows)}
        finally:
            db.close()

    # ------------------------------------------------------------------- queries
    def _scan_summary(self, db: ProjectDatabase, project_id: str, scan_id: str) -> dict[str, Any]:
        scan = self._scan_row(db, project_id, scan_id)
        window_count = db.connection.execute(
            "SELECT COUNT(*) FROM s16f_anomaly_windows WHERE scan_id=?", (scan_id,)
        ).fetchone()[0]
        anomaly_count = db.connection.execute(
            "SELECT COUNT(*) FROM s16f_anomaly_records WHERE scan_id=?", (scan_id,)
        ).fetchone()[0]
        return {
            **scan,
            "metadata": _loads(scan.pop("metadata_json", None), {}),
            "window_count": int(window_count),
            "imported_anomaly_count": int(anomaly_count),
        }

    def list_scans(
        self, project_id: str, *, limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            total = db.connection.execute(
                "SELECT COUNT(*) FROM s16f_scan_records WHERE project_id=?", (project_id,)
            ).fetchone()[0]
            rows = [
                self._scan_summary(db, project_id, row["scan_id"])
                for row in db.connection.execute(
                    "SELECT scan_id FROM s16f_scan_records WHERE project_id=? "
                    "ORDER BY created_at DESC, scan_id DESC LIMIT ? OFFSET ?",
                    (project_id, max(1, min(limit, 500)), max(0, offset)),
                ).fetchall()
            ]
            return {"scans": rows, "total": int(total), "limit": limit, "offset": offset}
        finally:
            db.close()

    def get_scan(self, project_id: str, scan_id: str) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            summary = self._scan_summary(db, project_id, scan_id)
            current = self._current_snapshot_metadata(project_id)
            differences = self._compare_metadata(self._scan_metadata(summary), current)
            summary["validity"] = {"valid": not differences, "differences": differences}
            return summary
        finally:
            db.close()

    def list_anomalies(
        self,
        project_id: str,
        scan_id: str,
        *,
        chapter_id: str | None = None,
        classification: str | None = None,
        anomaly_type: str | None = None,
        lifecycle_status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            self._scan_row(db, project_id, scan_id)
            clauses = ["scan_id=?"]
            params: list[Any] = [scan_id]
            for field, value in (
                ("chapter_id", chapter_id),
                ("classification", classification),
                ("anomaly_type", anomaly_type),
                ("lifecycle_status", lifecycle_status),
            ):
                if value:
                    clauses.append(f"{field}=?")
                    params.append(value)
            where = " AND ".join(clauses)
            total = db.connection.execute(
                f"SELECT COUNT(*) FROM s16f_anomaly_records WHERE {where}", params
            ).fetchone()[0]
            rows = []
            for row in db.connection.execute(
                f"SELECT * FROM s16f_anomaly_records WHERE {where} "
                "ORDER BY anomaly_id LIMIT ? OFFSET ?",
                params + [max(1, min(limit, 500)), max(0, offset)],
            ).fetchall():
                item = dict(row)
                for key, target_key, default in (
                    ("related_alignment_ids_json", "related_alignment_ids", []),
                    ("source_paragraph_ids_json", "source_paragraph_ids", []),
                    ("target_paragraph_ids_json", "target_paragraph_ids", []),
                    ("left_context_ids_json", "left_context_ids", []),
                    ("right_context_ids_json", "right_context_ids", []),
                    ("protected_manual_relations_json", "protected_manual_relations", []),
                    ("evidence_json", "evidence", {}),
                    ("context_reference_json", "context_reference", {}),
                ):
                    item[target_key] = _loads(item.pop(key, None), default)
                rows.append(item)
            return {"anomalies": rows, "total": int(total), "limit": limit, "offset": offset}
        finally:
            db.close()

    def list_windows(
        self,
        project_id: str,
        *,
        scan_id: str | None = None,
        snapshot_id: str | None = None,
        chapter_id: str | None = None,
        classification: str | None = None,
        lifecycle_status: str | None = None,
        limit: int = 100,
        offset: int = 0,
        check_validity: bool = True,
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            clauses = ["project_id=?"]
            params: list[Any] = [project_id]
            for field, value in (
                ("scan_id", scan_id),
                ("snapshot_id", snapshot_id),
                ("chapter_id", chapter_id),
                ("classification", classification),
                ("lifecycle_status", lifecycle_status),
            ):
                if value:
                    clauses.append(f"{field}=?")
                    params.append(value)
            where = " AND ".join(clauses)
            total = db.connection.execute(
                f"SELECT COUNT(*) FROM s16f_anomaly_windows WHERE {where}", params
            ).fetchone()[0]
            current = self._current_snapshot_metadata(project_id) if check_validity else None
            rows = [
                self._window_payload(
                    db, project_id, dict(row), check_validity=check_validity, current=current
                )
                for row in db.connection.execute(
                    f"SELECT * FROM s16f_anomaly_windows WHERE {where} "
                    "ORDER BY created_at DESC, window_id LIMIT ? OFFSET ?",
                    params + [max(1, min(limit, 500)), max(0, offset)],
                ).fetchall()
            ]
            return {"windows": rows, "total": int(total), "limit": limit, "offset": offset}
        finally:
            db.close()

    def get_window(
        self,
        project_id: str,
        window_id: str,
        *,
        check_validity: bool = True,
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            window = self._window_row(db, project_id, window_id)
            payload = self._window_payload(
                db, project_id, window, check_validity=check_validity
            )
            payload["history"] = self.window_history(project_id, window_id)["events"]
            return payload
        finally:
            db.close()

    def scan_changes(
        self, project_id: str, scan_id: str, *, limit: int = 200, offset: int = 0
    ) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            self._scan_row(db, project_id, scan_id)
            total = db.connection.execute(
                "SELECT COUNT(*) FROM s16f_scan_changes WHERE scan_id=?", (scan_id,)
            ).fetchone()[0]
            rows = [
                dict(row)
                for row in db.connection.execute(
                    "SELECT * FROM s16f_scan_changes WHERE scan_id=? "
                    "ORDER BY change_type, anomaly_id LIMIT ? OFFSET ?",
                    (scan_id, max(1, min(limit, 500)), max(0, offset)),
                ).fetchall()
            ]
            for row in rows:
                row["details"] = _loads(row.pop("details_json", None), {})
            return {"changes": rows, "total": int(total), "limit": limit, "offset": offset}
        finally:
            db.close()

    def export_scan(self, project_id: str, scan_id: str) -> dict[str, Any]:
        db = self._db(project_id)
        try:
            scan = self._scan_summary(db, project_id, scan_id)
            anomalies = self.list_anomalies(
                project_id, scan_id, limit=500, offset=0
            )["anomalies"]
            windows = self.list_windows(
                project_id, scan_id=scan_id, limit=500, offset=0, check_validity=False
            )["windows"]
            return {
                "schema_version": "1.0.0",
                "stage": "16F-pre",
                "phase": "C",
                "project_id": project_id,
                "scan": scan,
                "anomalies": anomalies,
                "windows": windows,
                "changes": self.scan_changes(project_id, scan_id, limit=500)["changes"],
            }
        finally:
            db.close()


__all__ = [
    "AnomalyWindowError",
    "AnomalyWindowNotFoundError",
    "ScanRecordNotFoundError",
    "ProjectNotAuthorizedError",
    "InvalidWindowStatusError",
    "InvalidStatusTransitionError",
    "StaleWindowError",
    "AnomalyWindowService",
    "WINDOW_STATUSES",
    "ALLOWED_TRANSITIONS",
]
