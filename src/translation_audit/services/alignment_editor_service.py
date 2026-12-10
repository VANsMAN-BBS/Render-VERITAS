"""Visual alignment view and manual calibration overlay.

The overlay is a chapter-level replacement list stored separately from the
Stage 13 rule and AI artifacts. It preserves full paragraph coverage, records
history, supports undo, and protects manually locked relations from AI changes.
"""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..utils.paths import atomic_write_json, ensure_dir, read_json
from .errors import ServiceError
from .event_log import log_event
from .extraction_service import ExtractionService
from .project_service import ProjectService
from .runtime import RuntimeConfig
from .storage import utc_now


class AlignmentEditError(ServiceError):
    code = "ALIGNMENT_EDIT_ERROR"
    status_code = 400


_ALIGNMENT_SUFFIX = re.compile(r"_(\d+)$")


def relation_type(source_ids: list[str], target_ids: list[str], status: str) -> str:
    if status == "UNRESOLVED":
        return "UNRESOLVED"
    if not target_ids:
        return "UNMATCHED_SOURCE"
    if not source_ids:
        return "UNMATCHED_TARGET"
    if len(source_ids) == 1 and len(target_ids) == 1:
        return "ONE_TO_ONE"
    if len(source_ids) == 1:
        return "ONE_TO_MANY"
    if len(target_ids) == 1:
        return "MANY_TO_ONE"
    return "MANY_TO_MANY"


class AlignmentEditorService:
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

    # ---------------------------------------------------------------- storage
    def _alignment_dir(self, project_id: str) -> Path:
        return self.config.project_alignment_dir(project_id)

    def _overlay_path(self, project_id: str) -> Path:
        return ensure_dir(self._alignment_dir(project_id) / "overlay") / "manual.json"

    def _load_overlay(self, project_id: str) -> dict[str, Any]:
        path = self._overlay_path(project_id)
        if not path.is_file():
            return {
                "schema_version": "1.0.0",
                "project_id": project_id,
                "version": 0,
                "updated_at": utc_now(),
                "chapters": {},
                "history": [],
            }
        payload = read_json(path)
        payload.setdefault("chapters", {})
        payload.setdefault("history", [])
        return payload

    def _save_overlay(self, project_id: str, overlay: dict[str, Any]) -> None:
        overlay["updated_at"] = utc_now()
        atomic_write_json(self._overlay_path(project_id), overlay)

    # ---------------------------------------------------------------- base data
    def _base_chapters(self, project_id: str) -> dict[str, dict[str, Any]]:
        alignment_dir = self._alignment_dir(project_id)
        final_path = alignment_dir / "final_alignment.json"
        if final_path.is_file():
            payload = read_json(final_path)
            return {
                str(item["chapter_id"]): item
                for item in payload.get("chapters", [])
                if item.get("chapter_id")
            }
        index_path = alignment_dir / "chapters.json"
        if not index_path.is_file():
            raise AlignmentEditError("rule alignment is not available for this project")
        index = read_json(index_path)
        chapters: dict[str, dict[str, Any]] = {}
        for group in index.get("groups", []):
            chapter_id = str(group["chapter_id"])
            path = alignment_dir / "paragraphs" / f"{chapter_id}.json"
            if not path.is_file():
                continue
            alignment = read_json(path)
            chapters[chapter_id] = {**group, "paragraphs": alignment.get("groups", [])}
        return chapters

    def _paragraph_maps(self, project_id: str) -> tuple[dict[str, dict], dict[str, dict]]:
        source_payload = self.extraction.load_extracted(project_id, "source")
        target_payload = self.extraction.load_extracted(project_id, "target")
        source = {
            str(item["paragraph_id"]): item
            for chapter in source_payload.get("chapters", [])
            for item in chapter.get("paragraphs", [])
        }
        target = {
            str(item["paragraph_id"]): item
            for chapter in target_payload.get("chapters", [])
            for item in chapter.get("paragraphs", [])
        }
        return source, target

    def _chapter_group(self, project_id: str, chapter_id: str) -> dict[str, Any]:
        path = self._alignment_dir(project_id) / "chapters.json"
        if not path.is_file():
            raise AlignmentEditError("chapter alignment index is missing")
        index = read_json(path)
        for group in index.get("groups", []):
            if str(group.get("chapter_id")) == chapter_id:
                return group
        raise AlignmentEditError(f"chapter group not found: {chapter_id}")

    def _expected_ids(self, project_id: str, chapter_id: str) -> tuple[list[str], list[str]]:
        group = self._chapter_group(project_id, chapter_id)
        source_payload = self.extraction.load_extracted(project_id, "source")
        target_payload = self.extraction.load_extracted(project_id, "target")
        source_chapters = {
            str(item["chapter_id"]): item for item in source_payload.get("chapters", [])
        }
        target_chapters = {
            str(item["chapter_id"]): item for item in target_payload.get("chapters", [])
        }
        source_ids: list[str] = []
        target_ids: list[str] = []
        for cid in group.get("source_chapter_ids", []):
            source_ids.extend(
                str(p["paragraph_id"]) for p in source_chapters.get(cid, {}).get("paragraphs", [])
            )
        for cid in group.get("target_chapter_ids", []):
            target_ids.extend(
                str(p["paragraph_id"]) for p in target_chapters.get(cid, {}).get("paragraphs", [])
            )
        return source_ids, target_ids

    @staticmethod
    def _normalize(item: dict[str, Any]) -> dict[str, Any]:
        source_ids = [str(value) for value in item.get("source_paragraph_ids", [])]
        target_ids = [str(value) for value in item.get("target_paragraph_ids", [])]
        status = str(item.get("final_status") or item.get("status") or "LOW")
        confidence = item.get("final_confidence")
        if confidence is None:
            confidence = item.get("confidence", 0.0)
        ai = item.get("ai_alignment") or {}
        origin = str(item.get("origin") or ("AI" if ai else "RULE"))
        method = str(item.get("final_method") or item.get("method") or origin)
        return {
            "alignment_id": str(item["alignment_id"]),
            "source_paragraph_ids": source_ids,
            "target_paragraph_ids": target_ids,
            "status": status,
            "confidence": float(confidence or 0.0),
            "method": method,
            "origin": origin,
            "locked": bool(item.get("locked", origin == "MANUAL")),
            "relation_type": relation_type(source_ids, target_ids, status),
            "rationale": item.get("rationale") or ai.get("rationale"),
            "ai_task_id": item.get("ai_task_id") or ai.get("ai_task_id"),
            "model": item.get("model") or ai.get("model"),
            "updated_at": item.get("updated_at"),
            "cross_chapter": bool(item.get("cross_chapter", False)),
            "chapter_mapping_id": item.get("chapter_mapping_id"),
            "extraction_set_id": item.get("extraction_set_id"),
            "source_extraction_version_id": item.get("source_extraction_version_id"),
            "target_extraction_version_id": item.get("target_extraction_version_id"),
            "alignment_type": relation_type(source_ids, target_ids, status),
        }

    def _effective_relations(
        self, project_id: str, chapter_id: str, overlay: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        overlay = overlay or self._load_overlay(project_id)
        chapter = overlay.get("chapters", {}).get(chapter_id)
        if chapter and isinstance(chapter.get("relations"), list):
            return [self._normalize(item) for item in chapter["relations"]]
        base = self._base_chapters(project_id).get(chapter_id, {})
        return [self._normalize(item) for item in base.get("paragraphs", [])]

    # ---------------------------------------------------------------- view
    def view(
        self,
        project_id: str,
        chapter_id: str | None = None,
        *,
        status: str | None = None,
        origin: str | None = None,
        query: str | None = None,
        unmatched_only: bool = False,
        unresolved_only: bool = False,
        manual_only: bool = False,
        ai_only: bool = False,
        offset: int = 0,
        limit: int = 200,
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        base_chapters = self._base_chapters(project_id)
        if not base_chapters:
            raise AlignmentEditError("rule alignment is not available for this project")
        if chapter_id is None:
            chapter_id = next(iter(base_chapters))
        if chapter_id not in base_chapters:
            raise AlignmentEditError(f"chapter group not found: {chapter_id}")
        overlay = self._load_overlay(project_id)
        relations = self._effective_relations(project_id, chapter_id, overlay)
        source_map, target_map = self._paragraph_maps(project_id)
        group = self._chapter_group(project_id, chapter_id)
        # Manual relations must keep the same provenance as rule relations.
        chapter_metadata = {
            "chapter_mapping_id": group.get("chapter_mapping_id"),
            "extraction_set_id": group.get("extraction_set_id"),
            "source_extraction_version_id": group.get("source_extraction_version_id"),
            "target_extraction_version_id": group.get("target_extraction_version_id"),
        }
        for relation in relations:
            for key, value in chapter_metadata.items():
                if not relation.get(key) and value:
                    relation[key] = value
            if not relation.get("alignment_type"):
                relation["alignment_type"] = relation_type(
                    relation["source_paragraph_ids"],
                    relation["target_paragraph_ids"],
                    relation["status"],
                )
        source_title = ""
        target_title = ""
        if group.get("source_chapter_ids"):
            source_title = next(
                (
                    item.get("title", "")
                    for item in self.extraction.load_extracted(project_id, "source").get("chapters", [])
                    if item.get("chapter_id") == group["source_chapter_ids"][0]
                ),
                "",
            )
        if group.get("target_chapter_ids"):
            target_title = next(
                (
                    item.get("title", "")
                    for item in self.extraction.load_extracted(project_id, "target").get("chapters", [])
                    if item.get("chapter_id") == group["target_chapter_ids"][0]
                ),
                "",
            )

        def card(paragraph_id: str, side: str) -> dict[str, Any]:
            item = (source_map if side == "source" else target_map).get(paragraph_id, {})
            return {
                "paragraph_id": paragraph_id,
                "side": side,
                "chapter_id": item.get("chapter_id"),
                "node_type": item.get("node_type"),
                "ordinal": item.get("ordinal"),
                "text": item.get("normalized_text", item.get("raw_text", "")),
            }

        filtered: list[dict[str, Any]] = []
        needle = (query or "").strip().lower()
        for relation in relations:
            if status and relation["status"] != status:
                continue
            if origin and relation["origin"] != origin:
                continue
            if unmatched_only and relation["relation_type"] not in {
                "UNMATCHED_SOURCE",
                "UNMATCHED_TARGET",
            }:
                continue
            if unresolved_only and relation["status"] != "UNRESOLVED":
                continue
            if manual_only and not relation["locked"]:
                continue
            if ai_only and relation["origin"] not in {"AI", "AI_ACCEPTED"}:
                continue
            source_cards = [card(pid, "source") for pid in relation["source_paragraph_ids"]]
            target_cards = [card(pid, "target") for pid in relation["target_paragraph_ids"]]
            if needle and not any(
                needle in item["text"].lower() for item in [*source_cards, *target_cards]
            ):
                continue
            filtered.append(
                {
                    **relation,
                    "source_paragraphs": source_cards,
                    "target_paragraphs": target_cards,
                }
            )

        total = len(filtered)
        start = max(0, offset)
        end = start + max(1, min(limit, 500))
        page = filtered[start:end]
        counts: dict[str, int] = {}
        for relation in relations:
            counts[relation["relation_type"]] = counts.get(relation["relation_type"], 0) + 1
        chapter_list = []
        for cid, item in base_chapters.items():
            chapter_list.append(
                {
                    "chapter_id": cid,
                    "source_chapter_ids": item.get("source_chapter_ids", []),
                    "target_chapter_ids": item.get("target_chapter_ids", []),
                    "relation": item.get("relation"),
                    "status": item.get("status"),
                    "relation_count": len(item.get("paragraphs", [])),
                }
            )
        return {
            "project_id": project_id,
            "chapter_id": chapter_id,
            "chapter": {
                "chapter_id": chapter_id,
                "source_chapter_ids": group.get("source_chapter_ids", []),
                "target_chapter_ids": group.get("target_chapter_ids", []),
                "relation": group.get("relation"),
                "status": group.get("status"),
                "source_title": source_title,
                "target_title": target_title,
            },
            "relations": page,
            "total": total,
            "offset": start,
            "limit": end - start,
            "has_more": end < total,
            "stats": {
                "relations": len(relations),
                "one_to_one": counts.get("ONE_TO_ONE", 0),
                "one_to_many": counts.get("ONE_TO_MANY", 0),
                "many_to_one": counts.get("MANY_TO_ONE", 0),
                "many_to_many": counts.get("MANY_TO_MANY", 0),
                "unmatched_source": counts.get("UNMATCHED_SOURCE", 0),
                "unmatched_target": counts.get("UNMATCHED_TARGET", 0),
                "unresolved": counts.get("UNRESOLVED", 0),
                "manual": sum(1 for item in relations if item["locked"]),
                "ai": sum(
                    1 for item in relations if item["origin"] in {"AI", "AI_ACCEPTED"}
                ),
            },
            "chapters": chapter_list,
        }

    # ---------------------------------------------------------------- manual
    @staticmethod
    def _next_id(chapter_id: str, relations: list[dict[str, Any]]) -> str:
        highest = 0
        for relation in relations:
            match = _ALIGNMENT_SUFFIX.search(relation["alignment_id"])
            if match:
                highest = max(highest, int(match.group(1)))
        return f"AL_{chapter_id}_{max(highest + 1, 9000):04d}"

    @staticmethod
    def _split_remaining(
        relation: dict[str, Any], remove_source: set[str], remove_target: set[str]
    ) -> list[dict[str, Any]]:
        source_ids = [
            pid for pid in relation["source_paragraph_ids"] if pid not in remove_source
        ]
        target_ids = [
            pid for pid in relation["target_paragraph_ids"] if pid not in remove_target
        ]
        if not source_ids and not target_ids:
            return []
        status = relation["status"]
        if not target_ids:
            status = "UNMATCHED_SOURCE"
        elif not source_ids:
            status = "UNMATCHED_TARGET"
        return [
            {
                **relation,
                "source_paragraph_ids": source_ids,
                "target_paragraph_ids": target_ids,
                "status": status,
                "relation_type": relation_type(source_ids, target_ids, status),
            }
        ]

    @staticmethod
    def _validate_ownership(
        relations: list[dict[str, Any]],
        expected_source: list[str],
        expected_target: list[str],
        *,
        allow_cross_chapter: bool = False,
    ) -> None:
        seen_source: set[str] = set()
        seen_target: set[str] = set()
        for relation in relations:
            for pid in relation["source_paragraph_ids"]:
                if pid in seen_source:
                    raise AlignmentEditError(f"source paragraph used twice: {pid}")
                seen_source.add(pid)
            for pid in relation["target_paragraph_ids"]:
                if pid in seen_target:
                    raise AlignmentEditError(f"target paragraph used twice: {pid}")
                seen_target.add(pid)
        if allow_cross_chapter:
            return
        missing_source = [pid for pid in expected_source if pid not in seen_source]
        missing_target = [pid for pid in expected_target if pid not in seen_target]
        extra_source = [pid for pid in seen_source if pid not in set(expected_source)]
        extra_target = [pid for pid in seen_target if pid not in set(expected_target)]
        if missing_source or missing_target or extra_source or extra_target:
            raise AlignmentEditError(
                "manual change would break chapter coverage: "
                f"missing_source={len(missing_source)}, missing_target={len(missing_target)}, "
                f"extra_source={len(extra_source)}, extra_target={len(extra_target)}"
            )

    def change(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.projects.get_project(project_id)
        action = str(payload.get("action") or "").lower()
        chapter_id = str(payload.get("chapter_id") or "")
        if not chapter_id:
            raise AlignmentEditError("chapter_id is required")
        group = self._chapter_group(project_id, chapter_id)
        chapter_metadata = {
            "chapter_mapping_id": group.get("chapter_mapping_id"),
            "extraction_set_id": group.get("extraction_set_id"),
            "source_extraction_version_id": group.get("source_extraction_version_id"),
            "target_extraction_version_id": group.get("target_extraction_version_id"),
        }
        overlay = self._load_overlay(project_id)
        before = self._effective_relations(project_id, chapter_id, overlay)
        source_ids = [str(value) for value in payload.get("source_paragraph_ids", [])]
        target_ids = [str(value) for value in payload.get("target_paragraph_ids", [])]
        alignment_id = payload.get("alignment_id")
        status = str(payload.get("status") or "HIGH").upper()
        note = str(payload.get("note") or "")
        allow_cross = bool(payload.get("allow_cross_chapter", False))
        relations = [dict(item) for item in before]

        if action in {"create", "update"}:
            if not source_ids and not target_ids:
                raise AlignmentEditError("a relation needs source or target paragraphs")
            if action == "update":
                if not alignment_id:
                    raise AlignmentEditError("alignment_id is required for update")
                relations = [
                    item for item in relations if item["alignment_id"] != alignment_id
                ]
            remove_source = set(source_ids)
            remove_target = set(target_ids)
            split: list[dict[str, Any]] = []
            for item in relations:
                split.extend(self._split_remaining(item, remove_source, remove_target))
            relations = split
            new_id = (
                str(alignment_id)
                if action == "update" and alignment_id
                else self._next_id(chapter_id, relations)
            )
            relations.append(
                {
                    **chapter_metadata,
                    "alignment_id": new_id,
                    "source_paragraph_ids": source_ids,
                    "target_paragraph_ids": target_ids,
                    "status": status,
                    "confidence": 1.0 if status == "HIGH" else 0.8,
                    "method": "MANUAL",
                    "origin": "MANUAL",
                    "locked": True,
                    "relation_type": relation_type(source_ids, target_ids, status),
                    "alignment_type": relation_type(source_ids, target_ids, status),
                    "rationale": note or "manual calibration",
                    "cross_chapter": allow_cross,
                    "updated_at": utc_now(),
                }
            )
        elif action in {"delete", "unlink", "mark_unmatched"}:
            if not alignment_id:
                raise AlignmentEditError("alignment_id is required")
            target_relation = next(
                (item for item in relations if item["alignment_id"] == alignment_id), None
            )
            if target_relation is None:
                raise AlignmentEditError(f"alignment not found: {alignment_id}")
            relations = [
                item for item in relations if item["alignment_id"] != alignment_id
            ]
            source_only = list(target_relation["source_paragraph_ids"])
            target_only = list(target_relation["target_paragraph_ids"])
            if source_only:
                relations.append(
                    {
                        **chapter_metadata,
                        "alignment_id": self._next_id(chapter_id, relations),
                        "source_paragraph_ids": source_only,
                        "target_paragraph_ids": [],
                        "status": "UNMATCHED_SOURCE",
                        "confidence": 0.0,
                        "method": "MANUAL_UNMATCHED",
                        "origin": "MANUAL",
                        "locked": True,
                        "relation_type": "UNMATCHED_SOURCE",
                        "alignment_type": "UNMATCHED_SOURCE",
                        "rationale": note or "manually unlinked",
                        "updated_at": utc_now(),
                    }
                )
            if target_only:
                relations.append(
                    {
                        **chapter_metadata,
                        "alignment_id": self._next_id(chapter_id, relations),
                        "source_paragraph_ids": [],
                        "target_paragraph_ids": target_only,
                        "status": "UNMATCHED_TARGET",
                        "confidence": 0.0,
                        "method": "MANUAL_UNMATCHED",
                        "origin": "MANUAL",
                        "locked": True,
                        "relation_type": "UNMATCHED_TARGET",
                        "alignment_type": "UNMATCHED_TARGET",
                        "rationale": note or "manually unlinked",
                        "updated_at": utc_now(),
                    }
                )
        elif action == "mark_unresolved":
            if not alignment_id:
                raise AlignmentEditError("alignment_id is required")
            found = False
            for item in relations:
                if item["alignment_id"] == alignment_id:
                    item["status"] = "UNRESOLVED"
                    item["origin"] = "MANUAL"
                    item["locked"] = True
                    item["relation_type"] = "UNRESOLVED"
                    item["method"] = "MANUAL_UNRESOLVED"
                    item["updated_at"] = utc_now()
                    found = True
            if not found:
                raise AlignmentEditError(f"alignment not found: {alignment_id}")
        elif action in {"lock", "unlock"}:
            if not alignment_id:
                raise AlignmentEditError("alignment_id is required")
            for item in relations:
                if item["alignment_id"] == alignment_id:
                    item["locked"] = action == "lock"
                    item["origin"] = "MANUAL" if item["locked"] else item["origin"]
                    item["updated_at"] = utc_now()
                    break
        else:
            raise AlignmentEditError(f"unsupported action: {action}")

        expected_source, expected_target = self._expected_ids(project_id, chapter_id)
        self._validate_ownership(
            relations,
            expected_source,
            expected_target,
            allow_cross_chapter=allow_cross,
        )
        operation = {
            "operation_id": "OP_" + secrets.token_hex(6),
            "version": int(overlay.get("version", 0)) + 1,
            "chapter_id": chapter_id,
            "action": action,
            "before": before,
            "after": relations,
            "timestamp": utc_now(),
            "note": note,
            "undone": False,
        }
        overlay["version"] = operation["version"]
        overlay["chapters"][chapter_id] = {
            "relations": relations,
            "version": operation["version"],
            "updated_at": utc_now(),
        }
        overlay["history"].append(operation)
        self._save_overlay(project_id, overlay)
        log_event(
            "INFO",
            "alignment.manual.changed",
            f"Manual alignment change: {action}",
            project_id=project_id,
            stage="alignment",
            chapter_id=chapter_id,
            details={
                "action": action,
                "alignment_id": alignment_id,
                "version": operation["version"],
                "source_paragraph_ids": source_ids,
                "target_paragraph_ids": target_ids,
                "note": note,
            },
        )
        return self.view(project_id, chapter_id)

    def undo(self, project_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        overlay = self._load_overlay(project_id)
        target = None
        for entry in reversed(overlay.get("history", [])):
            if not entry.get("undone") and entry.get("action") != "UNDO":
                target = entry
                break
        if target is None:
            raise AlignmentEditError("no manual change to undo")
        chapter_id = target["chapter_id"]
        current = self._effective_relations(project_id, chapter_id, overlay)
        restored = target.get("before") or []
        target["undone"] = True
        overlay["version"] = int(overlay.get("version", 0)) + 1
        overlay["chapters"][chapter_id] = {
            "relations": restored,
            "version": overlay["version"],
            "updated_at": utc_now(),
        }
        overlay["history"].append(
            {
                "operation_id": "OP_" + secrets.token_hex(6),
                "version": overlay["version"],
                "chapter_id": chapter_id,
                "action": "UNDO",
                "before": current,
                "after": restored,
                "timestamp": utc_now(),
                "note": f"undo {target['operation_id']}",
                "undone": False,
            }
        )
        self._save_overlay(project_id, overlay)
        log_event(
            "INFO",
            "alignment.manual.undone",
            "Manual alignment change undone",
            project_id=project_id,
            stage="alignment",
            chapter_id=chapter_id,
            details={"version": overlay["version"], "undone_operation": target["operation_id"]},
        )
        return self.view(project_id, chapter_id)

    def history(self, project_id: str) -> dict[str, Any]:
        self.projects.get_project(project_id)
        overlay = self._load_overlay(project_id)
        return {
            "project_id": project_id,
            "version": overlay.get("version", 0),
            "history": list(reversed(overlay.get("history", []))),
        }

    # ---------------------------------------------------------------- AI suggestions
    def accept_suggestions(
        self,
        project_id: str,
        task_id: str,
        alignment_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        validated_path = (
            self._alignment_dir(project_id) / "ai" / "validated" / f"{task_id}.json"
        )
        task_path = self._alignment_dir(project_id) / "ai" / "tasks" / f"{task_id}.json"
        if not validated_path.is_file() or not task_path.is_file():
            raise AlignmentEditError(f"AI suggestion not found: {task_id}")
        validated = read_json(validated_path)
        task = read_json(task_path)
        chapter_id = str(task.get("chapter_id") or task.get("input", {}).get("chapter_id"))
        overlay = self._load_overlay(project_id)
        before = self._effective_relations(project_id, chapter_id, overlay)
        group = self._chapter_group(project_id, chapter_id)
        chapter_metadata = {
            "chapter_mapping_id": group.get("chapter_mapping_id"),
            "extraction_set_id": group.get("extraction_set_id"),
            "source_extraction_version_id": group.get("source_extraction_version_id"),
            "target_extraction_version_id": group.get("target_extraction_version_id"),
        }
        accepted = 0
        skipped = 0
        conflicts: list[str] = []
        wanted = set(alignment_ids or [])
        relations = [dict(item) for item in before]
        for suggestion in validated.get("relations", []):
            if wanted and suggestion["alignment_id"] not in wanted:
                continue
            source_ids = [str(value) for value in suggestion.get("source_paragraph_ids", [])]
            target_ids = [str(value) for value in suggestion.get("target_paragraph_ids", [])]
            locked = [
                item
                for item in relations
                if item.get("locked")
                and (
                    set(source_ids) & set(item["source_paragraph_ids"])
                    or set(target_ids) & set(item["target_paragraph_ids"])
                )
            ]
            if locked:
                skipped += 1
                conflicts.append(suggestion["alignment_id"])
                continue
            existing = next(
                (
                    item
                    for item in relations
                    if item["alignment_id"] == suggestion["alignment_id"]
                ),
                None,
            )
            relations = [
                item
                for item in relations
                if not (
                    set(source_ids) & set(item["source_paragraph_ids"])
                    or set(target_ids) & set(item["target_paragraph_ids"])
                )
            ]
            alignment_id = (
                existing["alignment_id"]
                if existing
                else self._next_id(chapter_id, relations)
            )
            relations = [
                item for item in relations if item["alignment_id"] != alignment_id
            ]
            relations.append(
                {
                    **chapter_metadata,
                    "alignment_id": alignment_id,
                    "source_paragraph_ids": source_ids,
                    "target_paragraph_ids": target_ids,
                    "status": suggestion.get("status", "MEDIUM"),
                    "confidence": float(suggestion.get("confidence", 0.0)),
                    "method": "AI_ACCEPTED",
                    "origin": "AI_ACCEPTED",
                    "locked": False,
                    "relation_type": relation_type(
                        source_ids, target_ids, suggestion.get("status", "MEDIUM")
                    ),
                    "alignment_type": relation_type(
                        source_ids, target_ids, suggestion.get("status", "MEDIUM")
                    ),
                    "rationale": suggestion.get("rationale"),
                    "ai_task_id": task_id,
                    "model": validated.get("model"),
                    "updated_at": utc_now(),
                }
            )
            accepted += 1
        expected_source, expected_target = self._expected_ids(project_id, chapter_id)
        self._validate_ownership(relations, expected_source, expected_target)
        overlay["version"] = int(overlay.get("version", 0)) + 1
        overlay["chapters"][chapter_id] = {
            "relations": relations,
            "version": overlay["version"],
            "updated_at": utc_now(),
        }
        overlay["history"].append(
            {
                "operation_id": "OP_" + secrets.token_hex(6),
                "version": overlay["version"],
                "chapter_id": chapter_id,
                "action": "AI_ACCEPT",
                "before": before,
                "after": relations,
                "timestamp": utc_now(),
                "note": f"accepted {accepted} AI suggestion(s) from {task_id}",
                "undone": False,
            }
        )
        self._save_overlay(project_id, overlay)
        log_event(
            "INFO",
            "alignment.manual.ai_accepted",
            "AI alignment suggestions accepted into the manual overlay",
            project_id=project_id,
            stage="alignment",
            chapter_id=chapter_id,
            details={
                "task_id": task_id,
                "accepted": accepted,
                "skipped": skipped,
                "conflicts": conflicts,
            },
        )
        return {
            "task_id": task_id,
            "chapter_id": chapter_id,
            "accepted": accepted,
            "skipped": skipped,
            "conflicts": conflicts,
            "view": self.view(project_id, chapter_id),
        }

    def reject_suggestions(
        self,
        project_id: str,
        task_id: str,
        alignment_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        self.projects.get_project(project_id)
        path = ensure_dir(self._alignment_dir(project_id) / "ai") / "rejected.json"
        payload = read_json(path) if path.is_file() else {"schema_version": "1.0.0", "rejections": []}
        payload["rejections"].append(
            {
                "task_id": task_id,
                "alignment_ids": list(alignment_ids or []),
                "rejected_at": utc_now(),
            }
        )
        atomic_write_json(path, payload)
        log_event(
            "INFO",
            "alignment.manual.ai_rejected",
            "AI alignment suggestions rejected",
            project_id=project_id,
            stage="alignment",
            details={"task_id": task_id, "alignment_ids": list(alignment_ids or [])},
        )
        return {"task_id": task_id, "rejected": len(alignment_ids or [])}


__all__ = ["AlignmentEditError", "AlignmentEditorService", "relation_type"]
