"""Extraction version lifecycle: create, validate, activate, rollback.

Historical versions live in ``extracted/versions/{side}/{version_id}/``. The
active projection (``extracted/{side}.json`` plus the ``chapters``/``paragraphs``
tables) is switched only after a version validates, and the previous active
version stays readable for rollback.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import uuid
from typing import Any

from ..config import AppConfig
from ..services.event_log import log_event
from ..services.errors import ServiceError
from ..services.extraction_service import ExtractionService
from ..services.project_service import ProjectService
from ..services.runtime import RuntimeConfig
from ..services.storage import ProjectDatabase, utc_now
from ..utils.paths import atomic_write_json, ensure_dir, read_json


class ExtractionVersionError(ServiceError):
    code = "EXTRACTION_VERSION_ERROR"
    status_code = 400


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _payload_bytes(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class ExtractionVersionService:
    def __init__(
        self,
        config: RuntimeConfig,
        projects: ProjectService,
        extraction: ExtractionService,
        app_config: AppConfig | None = None,
    ) -> None:
        self.config = config
        self.projects = projects
        self.extraction = extraction
        self.app_config = app_config or AppConfig.load()

    # --- paths -------------------------------------------------------------
    def _db(self, project_id: str) -> ProjectDatabase:
        return ProjectDatabase(self.config.project_db_path(project_id))

    def _versions_root(self, project_id: str) -> pathlib.Path:
        return self.config.project_extracted_dir(project_id) / "versions"

    def _version_dir(self, project_id: str, side: str, version_id: str) -> pathlib.Path:
        return self._versions_root(project_id) / side / version_id

    def _active_payload_path(self, project_id: str, side: str) -> pathlib.Path:
        return self.config.project_extracted_dir(project_id) / f"{side}.json"

    def _update_manifest(
        self, project_id: str, side: str, summary: dict[str, Any]
    ) -> None:
        path = self.config.project_extracted_dir(project_id) / "extraction_manifest.json"
        manifest = (
            read_json(path)
            if path.is_file()
            else {
                "schema_version": "1.0.0",
                "project_id": project_id,
                "sides": {},
            }
        )
        manifest["project_id"] = project_id
        manifest.setdefault("sides", {})[side] = summary
        manifest["updated_at"] = utc_now()
        atomic_write_json(path, manifest)

    def _mark_alignment_stale(
        self,
        project_id: str,
        *,
        reason: str,
        set_id: str | None = None,
        versions: dict[str, str] | None = None,
    ) -> None:
        alignment_dir = self.config.project_alignment_dir(project_id)
        if not (alignment_dir / "chapters.json").is_file():
            return
        atomic_write_json(
            alignment_dir / "stale.json",
            {
                "status": "STALE",
                "reason": reason,
                "set_id": set_id,
                "extraction_versions": versions or {},
                "marked_at": utc_now(),
            },
        )

    # --- legacy migration ---------------------------------------------------
    def ensure_legacy_version(self, project_id: str, side: str) -> dict[str, Any] | None:
        self.projects.get_project(project_id)
        with self._db(project_id) as db:
            active = db.get_active_extraction_version(project_id, side)
            if active is not None:
                return active
            path = self._active_payload_path(project_id, side)
            if not path.is_file():
                return None
            raw = path.read_bytes()
            payload = json.loads(raw.decode("utf-8"))
            versions = db.list_extraction_versions(project_id, side)
            version_number = max((int(v["version_number"]) for v in versions), default=0) + 1
            version_id = self._new_version_id(side)
            now = utc_now()
            artifact_dir = self._version_dir(project_id, side, version_id)
            ensure_dir(artifact_dir)
            (artifact_dir / "extraction.json").write_bytes(raw)
            summary = payload.get("extraction") or {}
            manifest = {
                "schema_version": "1.0.0",
                "project_id": project_id,
                "side": side,
                "version_id": version_id,
                "version_number": version_number,
                "legacy": True,
                "source_file_sha256": summary.get("source_sha256"),
                "parser_version": summary.get("parser_version"),
                "extraction_schema_version": payload.get("schema_version"),
                "created_at": now,
                "result_sha256": _sha256_bytes(raw),
                "chapter_count": summary.get("chapter_count"),
                "paragraph_count": summary.get("paragraph_count"),
                "validation_status": "VALIDATED",
            }
            atomic_write_json(artifact_dir / "manifest.json", manifest)
            atomic_write_json(
                artifact_dir / "validation.json",
                {"valid": True, "legacy": True, "checks": ["legacy payload adopted without modification"]},
            )
            record = {
                "version_id": version_id,
                "project_id": project_id,
                "side": side,
                "version_number": version_number,
                "status": "ACTIVE",
                "parser_version": summary.get("parser_version") or "unknown",
                "extraction_schema_version": payload.get("schema_version") or "1.0.0",
                "source_file_sha256": summary.get("source_sha256") or "",
                "result_sha256": _sha256_bytes(raw),
                "statistics": summary,
                "error_summary": None,
                "artifact_dir": str(artifact_dir),
                "created_at": now,
                "activated_at": now,
            }
            db.create_extraction_version(record)
            db.set_extraction_state(project_id, side, version_id)
            log_event(
                "INFO",
                "extraction.version.legacy_adopted",
                "Legacy extraction adopted as initial version",
                project_id=project_id,
                stage="extraction",
                details={"side": side, "version_id": version_id, "version_number": version_number},
            )
            return db.get_extraction_version(version_id)

    # --- creation -----------------------------------------------------------
    @staticmethod
    def _new_version_id(side: str) -> str:
        return f"EXV_{side.upper()}_{uuid.uuid4().hex[:12].upper()}"

    def _file_sha256(self, project_id: str, side: str) -> str | None:
        with self._db(project_id) as db:
            record = db.get_file(side)
        return record.get("sha256") if record else None

    def _write_artifacts(
        self,
        project_id: str,
        side: str,
        version_id: str,
        version_number: int,
        payload: dict[str, Any],
        summary: dict[str, Any],
        validation: dict[str, Any],
    ) -> tuple[pathlib.Path, str]:
        artifact_dir = self._version_dir(project_id, side, version_id)
        ensure_dir(artifact_dir)
        raw = _payload_bytes(payload)
        (artifact_dir / "extraction.json").write_bytes(raw)
        result_sha = _sha256_bytes(raw)
        manifest = {
            "schema_version": "1.0.0",
            "project_id": project_id,
            "side": side,
            "version_id": version_id,
            "version_number": version_number,
            "legacy": False,
            "source_file_sha256": summary.get("source_sha256"),
            "parser_version": summary.get("parser_version"),
            "extraction_schema_version": payload.get("schema_version"),
            "created_at": utc_now(),
            "result_sha256": result_sha,
            "chapter_count": summary.get("chapter_count"),
            "paragraph_count": summary.get("paragraph_count"),
            "validation_status": validation.get("status"),
        }
        atomic_write_json(artifact_dir / "manifest.json", manifest)
        atomic_write_json(artifact_dir / "validation.json", validation)
        return artifact_dir, result_sha

    def _validate_payload(
        self,
        project_id: str,
        side: str,
        payload: dict[str, Any],
        summary: dict[str, Any],
        result_sha: str | None = None,
    ) -> dict[str, Any]:
        chapters = payload.get("chapters") or []
        chapter_ids = [str(chapter.get("chapter_id")) for chapter in chapters]
        paragraphs = [
            paragraph
            for chapter in chapters
            for paragraph in (chapter.get("paragraphs") or [])
        ]
        paragraph_ids = [str(paragraph.get("paragraph_id")) for paragraph in paragraphs]
        checks: list[str] = []
        errors: list[str] = []
        if not chapters:
            errors.append("no chapters")
        else:
            checks.append("chapters_non_empty")
        if len(chapter_ids) != len(set(chapter_ids)):
            errors.append("duplicate chapter ids")
        else:
            checks.append("chapter_ids_unique")
        if len(paragraph_ids) != len(set(paragraph_ids)):
            errors.append("duplicate paragraph ids")
        else:
            checks.append("paragraph_ids_unique")
        if any(str(paragraph.get("chapter_id")) not in set(chapter_ids) for paragraph in paragraphs):
            errors.append("paragraph references unknown chapter")
        else:
            checks.append("paragraph_chapter_links_valid")
        if int(summary.get("chapter_count") or -1) != len(chapters):
            errors.append("chapter_count mismatch")
        else:
            checks.append("chapter_count_matches")
        if int(summary.get("paragraph_count") or -1) != len(paragraphs):
            errors.append("paragraph_count mismatch")
        else:
            checks.append("paragraph_count_matches")
        if any(not (paragraph.get("raw_text") or "").strip() for paragraph in paragraphs):
            errors.append("empty paragraph text")
        else:
            checks.append("paragraph_text_non_empty")

        book = payload.get("book") or {}
        parse_report = book.get("parse_report") or {}
        structure = parse_report.get("structure") or {}
        if structure:
            nodes = structure.get("nodes") or []
            if int(structure.get("node_count") or -1) != len(nodes):
                errors.append("structure node_count mismatch")
            else:
                checks.append("structure_node_count_matches")
            formal = [
                chapter
                for chapter in chapters
                if bool(chapter.get("is_formal_chapter", True))
            ]
            if not formal:
                errors.append("no formal body chapters")
            else:
                checks.append("formal_chapters_present")
            if int(structure.get("formal_unit_count") or -1) != len(formal):
                errors.append("formal chapter count mismatch")
            else:
                checks.append("formal_chapter_count_matches")
            if any(
                not (chapter.get("structure_type") or "").strip()
                for chapter in chapters
            ):
                errors.append("chapter structure type missing")
            else:
                checks.append("chapter_structure_types_present")
            if summary.get("formal_chapter_count") is not None and int(
                summary.get("formal_chapter_count") or 0
            ) != len(formal):
                errors.append("summary formal chapter count mismatch")
            else:
                checks.append("summary_formal_count_matches")
        if book.get("navigation"):
            def count_nodes(items: list[dict[str, Any]]) -> int:
                return sum(1 + count_nodes(item.get("children") or []) for item in items)

            if structure and int(structure.get("node_count") or -1) != count_nodes(
                book.get("navigation") or []
            ):
                errors.append("navigation tree node count mismatch")
            else:
                checks.append("navigation_tree_preserved")
        current_sha = self._file_sha256(project_id, side)
        if current_sha and summary.get("source_sha256") and current_sha != summary.get("source_sha256"):
            errors.append("source file hash mismatch")
        else:
            checks.append("source_hash_matches")
        if result_sha:
            path = self._active_payload_path(project_id, side)
            # result hash is checked against the version artifact by the caller
            checks.append("result_hash_present")
        status = "VALIDATED" if not errors else "FAILED"
        return {
            "valid": not errors,
            "status": status,
            "checks": checks,
            "errors": errors,
            "chapter_count": len(chapters),
            "paragraph_count": len(paragraphs),
            "source_file_sha256": summary.get("source_sha256"),
            "validated_at": utc_now(),
        }

    def create_version(self, project_id: str, side: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        if side not in {"source", "target"}:
            raise ExtractionVersionError("side must be 'source' or 'target'")
        self.ensure_legacy_version(project_id, side)
        version_id = self._new_version_id(side)
        now = utc_now()
        try:
            built = self.extraction.build_side(project_id, side)
        except Exception as exc:
            with self._db(project_id) as db:
                versions = db.list_extraction_versions(project_id, side)
                version_number = max((int(v["version_number"]) for v in versions), default=0) + 1
                return db.create_extraction_version(
                    {
                        "version_id": version_id,
                        "project_id": project_id,
                        "side": side,
                        "version_number": version_number,
                        "status": "FAILED",
                        "parser_version": "unknown",
                        "extraction_schema_version": self.app_config.versions.get("schema_version", "1.0.0"),
                        "source_file_sha256": self._file_sha256(project_id, side) or "",
                        "result_sha256": None,
                        "statistics": {},
                        "error_summary": f"{type(exc).__name__}: {exc}",
                        "artifact_dir": str(self._version_dir(project_id, side, version_id)),
                        "created_at": now,
                    }
                )
        payload = built["payload"]
        summary = built["summary"]
        with self._db(project_id) as db:
            versions = db.list_extraction_versions(project_id, side)
            version_number = max((int(v["version_number"]) for v in versions), default=0) + 1
            validation = self._validate_payload(project_id, side, payload, summary)
            artifact_dir, result_sha = self._write_artifacts(
                project_id, side, version_id, version_number, payload, summary, validation
            )
            record = {
                "version_id": version_id,
                "project_id": project_id,
                "side": side,
                "version_number": version_number,
                "status": validation["status"],
                "parser_version": summary.get("parser_version") or "unknown",
                "extraction_schema_version": payload.get("schema_version") or "1.0.0",
                "source_file_sha256": summary.get("source_sha256") or "",
                "result_sha256": result_sha,
                "statistics": summary,
                "error_summary": "; ".join(validation["errors"]) or None,
                "artifact_dir": str(artifact_dir),
                "created_at": now,
            }
            version = db.create_extraction_version(record)
        log_event(
            "INFO" if validation["valid"] else "ERROR",
            "extraction.version.created",
            f"Extraction version {validation['status'].lower()} for {side}",
            project_id=project_id,
            stage="extraction",
            details={"side": side, "version_id": version_id, "version_number": version_number, "status": validation["status"]},
        )
        return version if version is not None else record

    # --- validation and activation -----------------------------------------
    def validate_version(self, project_id: str, version_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        with self._db(project_id) as db:
            version = db.get_extraction_version(version_id)
            if version is None or version["project_id"] != project_id:
                raise ExtractionVersionError("extraction version not found")
            artifact = pathlib.Path(version["artifact_dir"]) / "extraction.json"
            if not artifact.is_file():
                return db.set_extraction_version_status(
                    version_id, "FAILED", error_summary="extraction artifact missing"
                )
            try:
                raw = artifact.read_bytes()
                result_sha = _sha256_bytes(raw)
                payload = json.loads(raw.decode("utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                return db.set_extraction_version_status(
                    version_id,
                    "FAILED",
                    error_summary=f"corrupt extraction artifact: {type(exc).__name__}",
                )
            summary = payload.get("extraction") or {}
            validation = self._validate_payload(project_id, version["side"], payload, summary, result_sha)
            if validation["valid"] and result_sha != version.get("result_sha256"):
                validation["valid"] = False
                validation["status"] = "FAILED"
                validation["errors"].append("result hash mismatch")
            return db.set_extraction_version_status(
                version_id,
                validation["status"],
                error_summary="; ".join(validation["errors"]) or None,
                result_sha256=result_sha,
                statistics=summary,
            )

    def _activation_payload(self, project_id: str, version: dict[str, Any]) -> dict[str, Any]:
        artifact = pathlib.Path(version["artifact_dir"]) / "extraction.json"
        if not artifact.is_file():
            raise ExtractionVersionError("extraction artifact missing")
        try:
            raw = artifact.read_bytes()
            if version.get("result_sha256") and _sha256_bytes(raw) != version["result_sha256"]:
                raise ExtractionVersionError("extraction artifact hash mismatch")
            payload = json.loads(raw.decode("utf-8"))
        except ExtractionVersionError:
            raise
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExtractionVersionError(
                f"corrupt extraction artifact: {type(exc).__name__}"
            ) from exc
        summary = payload.get("extraction") or {}
        current_sha = self._file_sha256(project_id, version["side"])
        if current_sha and summary.get("source_sha256") and current_sha != summary["source_sha256"]:
            raise ExtractionVersionError("source file hash changed; refusing activation")
        chapter_rows = []
        paragraph_rows = []
        for chapter in payload.get("chapters") or []:
            chapter_rows.append(
                {
                    "chapter_id": chapter.get("chapter_id"),
                    "ordinal": chapter.get("ordinal"),
                    "title": chapter.get("title", ""),
                    "source_files": chapter.get("source_files", []),
                    "spine_indices": chapter.get("spine_indices", []),
                    "paragraph_count": chapter.get("paragraph_count", len(chapter.get("paragraphs") or [])),
                    "node_type_counts": chapter.get("node_type_counts", {}),
                    "detection_method": chapter.get("detection_method", "VERSION"),
                    "confidence": chapter.get("confidence"),
                    "text_sha256": chapter.get("text_sha256"),
                }
            )
            for paragraph in chapter.get("paragraphs") or []:
                location = paragraph.get("source_location") or {}
                attributes = location.get("attributes") or {}
                paragraph_rows.append(
                    {
                        "paragraph_id": paragraph.get("paragraph_id"),
                        "chapter_id": paragraph.get("chapter_id"),
                        "ordinal": paragraph.get("ordinal"),
                        "node_type": paragraph.get("node_type"),
                        "text_preview": (paragraph.get("normalized_text") or "")[:300],
                        "text_sha256": location.get("text_sha256") or "",
                        "char_start": attributes.get("char_start"),
                        "char_end": attributes.get("char_end"),
                        "locator": location,
                    }
                )
        return {
            "version_id": version["version_id"],
            "side": version["side"],
            "chapters": chapter_rows,
            "paragraphs": paragraph_rows,
            "summary": summary,
            "raw": raw,
        }

    def _ensure_activatable(self, project_id: str, version: dict[str, Any]) -> None:
        if version["status"] == "FAILED":
            raise ExtractionVersionError("cannot activate a failed extraction version")
        if version["status"] not in {"VALIDATED", "ACTIVE"}:
            refreshed = self.validate_version(project_id, version["version_id"])
            if not refreshed or refreshed["status"] != "VALIDATED":
                raise ExtractionVersionError("extraction version did not validate")

    def activate_version(self, project_id: str, side: str, version_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        with self._db(project_id) as db:
            version = db.get_extraction_version(version_id)
            if version is None or version["project_id"] != project_id or version["side"] != side:
                raise ExtractionVersionError("extraction version not found")
            self._ensure_activatable(project_id, version)
            activation = self._activation_payload(project_id, version)
        projection = self._active_payload_path(project_id, side)
        old_bytes = projection.read_bytes() if projection.is_file() else None
        temp = projection.with_suffix(f".tmp-{uuid.uuid4().hex}")
        ensure_dir(projection.parent)
        temp.write_bytes(activation["raw"])
        os.replace(temp, projection)
        try:
            with self._db(project_id) as db:
                db.activate_extraction_versions(
                    project_id,
                    {side: {k: activation[k] for k in ("version_id", "chapters", "paragraphs", "summary")}},
                )
        except Exception:
            if old_bytes is None:
                projection.unlink(missing_ok=True)
            else:
                projection.write_bytes(old_bytes)
            raise
        self._update_manifest(project_id, side, activation["summary"])
        self._mark_alignment_stale(
            project_id,
            reason=f"{side} extraction version activated",
            versions={side: version_id},
        )
        log_event(
            "INFO",
            "extraction.version.activated",
            f"Extraction version activated for {side}",
            project_id=project_id,
            stage="extraction",
            details={"side": side, "version_id": version_id},
        )
        with self._db(project_id) as db:
            return db.get_active_extraction_version(project_id, side) or version

    def activate_set(
        self, project_id: str, source_version_id: str, target_version_id: str
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        with self._db(project_id) as db:
            source = db.get_extraction_version(source_version_id)
            target = db.get_extraction_version(target_version_id)
            if source is None or target is None:
                raise ExtractionVersionError("extraction version not found")
            if source["side"] != "source" or target["side"] != "target":
                raise ExtractionVersionError("version sides do not match the requested set")
            self._ensure_activatable(project_id, source)
            self._ensure_activatable(project_id, target)
            source_activation = self._activation_payload(project_id, source)
            target_activation = self._activation_payload(project_id, target)
        set_id = f"EXS_{uuid.uuid4().hex[:12].upper()}"
        projections = {
            "source": self._active_payload_path(project_id, "source"),
            "target": self._active_payload_path(project_id, "target"),
        }
        old_bytes = {side: (path.read_bytes() if path.is_file() else None) for side, path in projections.items()}
        for side, activation in (("source", source_activation), ("target", target_activation)):
            path = projections[side]
            temp = path.with_suffix(f".tmp-{uuid.uuid4().hex}")
            ensure_dir(path.parent)
            temp.write_bytes(activation["raw"])
            os.replace(temp, path)
        try:
            with self._db(project_id) as db:
                db.activate_extraction_versions(
                    project_id,
                    {
                        "source": {k: source_activation[k] for k in ("version_id", "chapters", "paragraphs", "summary")},
                        "target": {k: target_activation[k] for k in ("version_id", "chapters", "paragraphs", "summary")},
                    },
                    set_id=set_id,
                )
        except Exception:
            for side, path in projections.items():
                if old_bytes[side] is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(old_bytes[side])
            raise
        for side, activation in (
            ("source", source_activation),
            ("target", target_activation),
        ):
            self._update_manifest(project_id, side, activation["summary"])
        self._mark_alignment_stale(
            project_id,
            reason="bilingual extraction set activated",
            set_id=set_id,
            versions={
                "source": source_version_id,
                "target": target_version_id,
            },
        )
        log_event(
            "INFO",
            "extraction.version.set_activated",
            "Bilingual extraction set activated",
            project_id=project_id,
            stage="extraction",
            details={
                "set_id": set_id,
                "source_version_id": source_version_id,
                "target_version_id": target_version_id,
            },
        )
        with self._db(project_id) as db:
            return {
                "set_id": set_id,
                "source": db.get_active_extraction_version(project_id, "source"),
                "target": db.get_active_extraction_version(project_id, "target"),
            }

    # --- read ---------------------------------------------------------------
    def list_versions(self, project_id: str, side: str | None = None) -> dict[str, Any]:
        self.projects.get_project(project_id)
        sides = [side] if side else ["source", "target"]
        for current in sides:
            self.ensure_legacy_version(project_id, current)
        with self._db(project_id) as db:
            versions = db.list_extraction_versions(project_id, side)
            state = {current: db.get_extraction_state(project_id, current) for current in sides}
            active = {current: db.get_active_extraction_version(project_id, current) for current in sides}
            sets = db.list_extraction_sets(project_id)
        return {"project_id": project_id, "versions": versions, "state": state, "active": active, "sets": sets}

    def get_version(self, project_id: str, version_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        with self._db(project_id) as db:
            version = db.get_extraction_version(version_id)
            if version is None or version["project_id"] != project_id:
                raise ExtractionVersionError("extraction version not found")
        artifact_dir = pathlib.Path(version["artifact_dir"])
        version["manifest"] = read_json(artifact_dir / "manifest.json") if (artifact_dir / "manifest.json").is_file() else None
        version["validation"] = read_json(artifact_dir / "validation.json") if (artifact_dir / "validation.json").is_file() else None
        return version

    def active(self, project_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        for side in ("source", "target"):
            self.ensure_legacy_version(project_id, side)
        with self._db(project_id) as db:
            return {
                "project_id": project_id,
                "source": db.get_active_extraction_version(project_id, "source"),
                "target": db.get_active_extraction_version(project_id, "target"),
                "state": {
                    side: db.get_extraction_state(project_id, side)
                    for side in ("source", "target")
                },
                "sets": db.list_extraction_sets(project_id),
            }

    def rollback(self, project_id: str, side: str, version_id: str) -> dict[str, Any]:
        return self.activate_version(project_id, side, version_id)


__all__ = ["ExtractionVersionService", "ExtractionVersionError"]
