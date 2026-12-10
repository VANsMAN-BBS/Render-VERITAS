"""Import agent results and merge chunked result files safely."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project, utc_now
from ..models.alignment import ChapterAlignment
from ..utils.hashing import sha256_file, sha256_json
from ..utils.paths import atomic_copy_file, atomic_write_json, ensure_dir, read_json, safe_child
from ..validation.schema_validator import SchemaValidator
from .task_manager import TaskManager

LOGGER = logging.getLogger(__name__)


def _read_object(path: Path) -> dict[str, Any]:
    try:
        value = read_json(path)
    except json.JSONDecodeError as exc:
        raise ValueError(f"agent result is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("agent result root must be a JSON object")
    return value


def _manifest(project: Project, group: ChapterAlignment) -> dict[str, Any]:
    path = project.path.task_file(group.chapter_id, "task_manifest.json")
    value = _read_object(path)
    return value


def import_agent_result(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    source_file: str | Path,
    *,
    chunk_id: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    task_dir = project.path.task_dir(group.chapter_id)
    ensure_dir(task_dir)
    source = Path(source_file).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"agent result file not found: {source}")
    with TaskManager(project, config) as manager:
        if chunk_id is None:
            target = task_dir / "agent_result.json"
            if target.exists() and not force and source.resolve() != target.resolve():
                raise FileExistsError(
                    f"agent_result.json already exists; use --force to replace: {target}"
                )
            payload = _read_object(source)
            if source.resolve() != target.resolve():
                atomic_copy_file(source, target)
            digest = sha256_file(target)
            manager.mark_result_imported(
                group.chapter_id,
                digest,
                reason="agent result imported",
            )
            return {
                "chapter_id": group.chapter_id,
                "path": str(target),
                "sha256": digest,
                "chunk_id": None,
                "merged": False,
            }
        manifest = _manifest(project, group)
        chunk_definitions = {
            str(item["chunk_id"]): item for item in manifest.get("chunks", [])
        }
        chunk_def = chunk_definitions.get(chunk_id)
        if chunk_def is None:
            raise ValueError(f"unknown chunk_id: {chunk_id}")
        chunk_definition_path = safe_child(
            project.path.book_dir,
            *str(chunk_def["path"]).split("/"),
        )
        chunk_data = _read_object(chunk_definition_path)
        payload = _read_object(source)
        _validate_chunk_payload(payload, chunk_data, group, config, project.book_id)
        output_relative = str(chunk_def["output_path"])
        output_path = safe_child(project.path.book_dir, *output_relative.split("/"))
        if output_path.exists() and not force and source.resolve() != output_path.resolve():
            raise FileExistsError(
                f"chunk result already exists; use --force to replace: {output_path}"
            )
        if source.resolve() != output_path.resolve():
            atomic_copy_file(source, output_path)
        result_files: dict[str, Path] = {}
        for definition in manifest.get("chunks", []):
            candidate = safe_child(
                project.path.book_dir,
                *str(definition["output_path"]).split("/"),
            )
            if candidate.exists():
                result_files[str(definition["chunk_id"])] = candidate
        all_present = len(result_files) == len(manifest.get("chunks", []))
        merged_path = None
        if all_present:
            merged = _merge_chunk_results(
                project, config, group, manifest, result_files
            )
            merged_path = task_dir / "agent_result.json"
            if merged_path.exists() and not force and source.resolve() != merged_path.resolve():
                raise FileExistsError(
                    f"merged agent result already exists; use --force to replace: {merged_path}"
                )
            atomic_write_json(merged_path, merged)
            manager.mark_result_imported(
                group.chapter_id,
                sha256_json(merged),
                reason=f"all {len(result_files)} chunk results merged",
            )
        else:
            record = manager.get(group.chapter_id)
            if record is not None:
                record.metadata["chunks_ingested"] = sorted(result_files)
                record.metadata["chunks_required"] = len(manifest.get("chunks", []))
                manager.update(
                    group.chapter_id,
                    status="PROCESSING",
                    metadata=record.metadata,
                    reason=f"chunk {chunk_id} imported; waiting for remaining chunks",
                    force=True,
                )
        return {
            "chapter_id": group.chapter_id,
            "chunk_id": chunk_id,
            "chunk_result": str(output_path),
            "merged": all_present,
            "merged_result": str(merged_path) if merged_path else None,
            "ingested_chunks": sorted(result_files),
            "required_chunks": len(manifest.get("chunks", [])),
        }


def _validate_chunk_payload(
    payload: dict[str, Any],
    chunk: dict[str, Any],
    group: ChapterAlignment,
    config: AppConfig,
    book_id: str,
) -> None:
    validator = SchemaValidator(config)
    schema = validator.validate(payload, "audit_result.schema.json")
    if not schema["valid"]:
        raise ValueError(
            "chunk result failed schema validation: "
            + "; ".join(error["message"] for error in schema["errors"][:5])
        )
    if payload.get("chapter_id") != group.chapter_id:
        raise ValueError("chunk result chapter_id mismatch")
    if payload.get("book_id") != book_id:
        raise ValueError("chunk result book_id mismatch")
    allowed_source = set(chunk["coverage"]["source_paragraph_ids"])
    allowed_target = set(chunk["coverage"]["target_paragraph_ids"])
    scope = payload.get("review_scope", {})
    for key, allowed in (
        ("source_paragraph_ids", allowed_source),
        ("target_paragraph_ids", allowed_target),
    ):
        unknown = set(scope.get(key, [])) - allowed
        if unknown:
            raise ValueError(f"chunk {key} outside chunk coverage: {sorted(unknown)}")
    for key, allowed, side in (
        ("reviewed_source_paragraph_ids", allowed_source, "source"),
        ("reviewed_target_paragraph_ids", allowed_target, "target"),
    ):
        unknown = set(payload.get(key, [])) - allowed
        if unknown:
            raise ValueError(f"chunk {side} reviewed IDs outside chunk coverage: {sorted(unknown)}")
    for exception in payload.get("coverage_exceptions", []):
        allowed = allowed_source if exception.get("side") == "source" else allowed_target
        if exception.get("paragraph_id") not in allowed:
            raise ValueError("chunk coverage exception outside chunk coverage")
    for issue in payload.get("issues", []):
        source_id = issue.get("source_evidence", {}).get("paragraph_id")
        if source_id not in allowed_source:
            raise ValueError(f"chunk issue {issue.get('issue_id')} uses source outside chunk")
        target = issue.get("target_evidence", {})
        if target.get("status") == "PRESENT" and target.get("paragraph_id") not in allowed_target:
            raise ValueError(f"chunk issue {issue.get('issue_id')} uses target outside chunk")


def _merge_chunk_results(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    manifest: dict[str, Any],
    result_files: dict[str, Path],
) -> dict[str, Any]:
    validator = SchemaValidator(config)
    ordered_chunks = [str(item["chunk_id"]) for item in manifest.get("chunks", [])]
    results: list[dict[str, Any]] = []
    for chunk_id in ordered_chunks:
        path = result_files[chunk_id]
        payload = _read_object(path)
        chunk_def_path = safe_child(
            project.path.book_dir,
            *str(
                next(item for item in manifest["chunks"] if item["chunk_id"] == chunk_id)["path"]
            ).split("/"),
        )
        chunk = _read_object(chunk_def_path)
        _validate_chunk_payload(payload, chunk, group, config, project.book_id)
        results.append(payload)
    source_ids: list[str] = []
    target_ids: list[str] = []
    reviewed_source: list[str] = []
    reviewed_target: list[str] = []
    exceptions: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    notes: list[str] = []
    seen_issues: set[str] = set()
    for chunk_id, payload in zip(ordered_chunks, results, strict=True):
        for value, destination in (
            (payload.get("review_scope", {}).get("source_paragraph_ids", []), source_ids),
            (payload.get("review_scope", {}).get("target_paragraph_ids", []), target_ids),
            (payload.get("reviewed_source_paragraph_ids", []), reviewed_source),
            (payload.get("reviewed_target_paragraph_ids", []), reviewed_target),
        ):
            for paragraph_id in value:
                if paragraph_id not in destination:
                    destination.append(paragraph_id)
        exceptions.extend(payload.get("coverage_exceptions", []))
        for issue in payload.get("issues", []):
            issue_id = str(issue.get("issue_id"))
            if issue_id in seen_issues:
                raise ValueError(f"duplicate issue_id across chunks: {issue_id}")
            seen_issues.add(issue_id)
            issues.append(issue)
        summary = payload.get("chapter_summary", {})
        if summary.get("overall_assessment"):
            notes.append(f"{chunk_id}: {summary['overall_assessment']}")
        notes.extend(f"{chunk_id}: {note}" for note in summary.get("notes", []))
    merged = {
        "schema_version": "1.0.0",
        "book_id": project.book_id,
        "chapter_id": group.chapter_id,
        "source_chapter_id": group.source_chapter_ids[0],
        "target_chapter_id": group.target_chapter_ids[0],
        "agent": {
            "name": "MERGED_CHUNK_RESULTS",
            "run_id": f"merge-{sha256_json([sha256_file(result_files[cid]) for cid in ordered_chunks])[:16]}",
            "model": None,
            "started_at": None,
            "completed_at": utc_now(),
        },
        "review_scope": {
            "source_paragraph_ids": source_ids,
            "target_paragraph_ids": target_ids,
        },
        "reviewed_source_paragraph_ids": reviewed_source,
        "reviewed_target_paragraph_ids": reviewed_target,
        "coverage_exceptions": exceptions,
        "issues": issues,
        "chapter_summary": {
            "overall_assessment": f"Merged result from {len(results)} validated chunk submissions.",
            "notes": notes,
        },
        "notes": [
            "Python merged chunk results without changing issue contents.",
            "Original chunk result files remain in the chunks directory.",
        ],
    }
    schema = validator.validate(merged, "audit_result.schema.json")
    if not schema["valid"]:
        raise ValueError(
            "merged chunk result failed schema validation: "
            + "; ".join(error["message"] for error in schema["errors"][:5])
        )
    return merged
