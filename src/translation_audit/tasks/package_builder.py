"""Build one isolated, self-describing chapter task package."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import AppConfig, Project, utc_now
from ..models.alignment import ChapterAlignment, ParagraphAlignment
from ..models.chapter import Chapter
from ..utils.hashing import sha256_json, sha256_text
from ..utils.ids import make_task_id
from ..utils.paths import atomic_write_json, atomic_write_text, ensure_dir, read_json
from ..utils.text import cjk_char_count, estimate_tokens, text_length
from .task_manager import TaskManager

LOGGER = logging.getLogger(__name__)


@dataclass
class PackageResult:
    chapter_id: str
    task_id: str
    task_dir: Path
    requires_chunking: bool
    estimated_tokens: int
    estimated_bytes: int
    reused: bool = False
    warnings: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id,
            "task_id": self.task_id,
            "task_dir": str(self.task_dir),
            "requires_chunking": self.requires_chunking,
            "estimated_tokens": self.estimated_tokens,
            "estimated_bytes": self.estimated_bytes,
            "reused": self.reused,
            "warnings": list(self.warnings or []),
        }


def _paragraph_payload(paragraph: Any) -> dict[str, Any]:
    return {
        "paragraph_id": paragraph.paragraph_id,
        "ordinal": paragraph.ordinal,
        "node_type": paragraph.node_type,
        "raw_text": paragraph.raw_text,
        "normalized_text": paragraph.normalized_text,
        "source_location": paragraph.source_location.to_dict(),
        "footnote_refs": list(paragraph.footnote_refs),
    }


def _chapter_payload(chapter: Chapter) -> dict[str, Any]:
    return {
        "chapter_id": chapter.chapter_id,
        "ordinal": chapter.ordinal,
        "title": chapter.title,
        "nav_label": chapter.nav_label,
        "source_files": list(chapter.source_files),
        "spine_indices": list(chapter.spine_indices),
        "is_front_matter": chapter.is_front_matter,
        "paragraphs": [_paragraph_payload(paragraph) for paragraph in chapter.paragraphs],
    }


def _plain_chapter_text(chapter: Chapter) -> str:
    lines = [f"## {chapter.chapter_id} | {chapter.title}", ""]
    for paragraph in chapter.paragraphs:
        lines.append(f"[{paragraph.paragraph_id}] ({paragraph.node_type})")
        lines.append(paragraph.normalized_text)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _estimate_texts(source_chapters: list[Chapter], target_chapters: list[Chapter], config: AppConfig) -> int:
    source_text = "\n".join(
        paragraph.normalized_text
        for chapter in source_chapters
        for paragraph in chapter.paragraphs
    )
    target_text = "\n".join(
        paragraph.normalized_text
        for chapter in target_chapters
        for paragraph in chapter.paragraphs
    )
    chars_per_token = float(config.get("task.characters_per_token", 4.0))
    cjk_per_token = float(config.get("task.cjk_characters_per_token", 1.0))
    return (
        estimate_tokens(source_text, chars_per_token, cjk_per_token)
        + estimate_tokens(target_text, chars_per_token, cjk_per_token)
        + 1200
    )


def _context_payload(project: Project, source_chapters: list[Chapter], target_chapters: list[Chapter]) -> dict[str, Any]:
    context_dir = project.path.book_dir / "context"
    glossary: list[Any] = []
    characters: list[Any] = []
    notes: list[str] = []
    for filename, target in (("glossary.json", glossary), ("characters.json", characters)):
        path = context_dir / filename
        if path.exists():
            try:
                value = read_json(path)
            except (OSError, json.JSONDecodeError) as exc:
                notes.append(f"could not read {filename}: {exc}")
                continue
            if isinstance(value, list):
                target.extend(value)
            elif isinstance(value, dict):
                target.append(value)
            else:
                notes.append(f"{filename} must contain an object or array; ignored")
    return {
        "book": {
            "book_id": project.book_id,
            "source_title": project.manifest.get("source_title"),
            "target_title": project.manifest.get("target_title"),
            "source_author": project.manifest.get("source_author"),
            "target_author": project.manifest.get("target_author"),
        },
        "chapter_metadata": {
            "source": [{"chapter_id": chapter.chapter_id, "title": chapter.title} for chapter in source_chapters],
            "target": [{"chapter_id": chapter.chapter_id, "title": chapter.title} for chapter in target_chapters],
        },
        "glossary": glossary,
        "characters": characters,
        "notes": notes,
        "instruction": (
            "Only this chapter group is in scope. Do not assume terms or characters from "
            "chapters not present in this package."
        ),
    }


def _rules_payload(config: AppConfig) -> dict[str, Any]:
    return {
        "schema_version": config.versions["schema_version"],
        "severity_rules_version": config.severity_rules.get("version"),
        "category_rules_version": config.category_rules.get("version"),
        "categories": config.category_rules.get("categories", {}),
        "severity_levels": config.severity_rules.get("levels", {}),
        "intent_levels": config.category_rules.get("intent_levels", []),
        "sensitivity_mode_enabled": True,
        "sensitivity_notes": config.category_rules.get("sensitivity_notes", ""),
    }


def _locations_payload(source_chapters: list[Chapter], target_chapters: list[Chapter]) -> dict[str, Any]:
    def side(chapters: list[Chapter]) -> dict[str, Any]:
        return {
            paragraph.paragraph_id: {
                "chapter_id": chapter.chapter_id,
                "node_type": paragraph.node_type,
                "ordinal": paragraph.ordinal,
                "epub_path": paragraph.source_location.epub_path,
                "spine_index": paragraph.source_location.spine_index,
                "dom_xpath": paragraph.source_location.dom_xpath,
                "text_sha256": paragraph.source_location.text_sha256,
                "text_mode": paragraph.source_location.text_mode,
            }
            for chapter in chapters
            for paragraph in chapter.paragraphs
        }

    return {
        "schema_version": "1.0.0",
        "source": side(source_chapters),
        "target": side(target_chapters),
    }


def _template(source_ids: list[str], target_ids: list[str], group: ChapterAlignment) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "book_id": "",
        "chapter_id": group.chapter_id,
        "source_chapter_id": group.source_chapter_ids[0],
        "target_chapter_id": group.target_chapter_ids[0],
        "agent": {"name": "REPLACE_ME", "run_id": "REPLACE_ME", "model": None},
        "review_scope": {
            "source_paragraph_ids": list(source_ids),
            "target_paragraph_ids": list(target_ids),
        },
        "reviewed_source_paragraph_ids": [],
        "reviewed_target_paragraph_ids": [],
        "coverage_exceptions": [],
        "issues": [],
        "chapter_summary": {"overall_assessment": "", "notes": []},
        "notes": [],
    }


def _chunk_payloads(
    task_id: str,
    group: ChapterAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    alignment: ParagraphAlignment,
    config: AppConfig,
) -> tuple[list[dict[str, Any]], list[str]]:
    source_map = {
        paragraph.paragraph_id: paragraph
        for chapter in source_chapters
        for paragraph in chapter.paragraphs
    }
    target_map = {
        paragraph.paragraph_id: paragraph
        for chapter in target_chapters
        for paragraph in chapter.paragraphs
    }
    target_tokens = max(100, int(config.get("task.chunk_target_tokens", 60000)))
    chars_per_token = float(config.get("task.characters_per_token", 4.0))
    cjk_per_token = float(config.get("task.cjk_characters_per_token", 1.0))
    chunks: list[dict[str, Any]] = []
    warnings: list[str] = []
    current_groups: list[dict[str, Any]] = []
    current_source_ids: list[str] = []
    current_target_ids: list[str] = []
    current_tokens = 0

    def finish() -> None:
        nonlocal current_groups, current_source_ids, current_target_ids, current_tokens
        if not current_groups:
            return
        chunk_number = len(chunks) + 1
        chunk_id = f"{group.chapter_id}_C{chunk_number:03d}"
        chunk = {
            "schema_version": "1.0.0",
            "chunk_id": chunk_id,
            "parent_task_id": task_id,
            "chapter_id": group.chapter_id,
            "source_chapter_ids": list(group.source_chapter_ids),
            "target_chapter_ids": list(group.target_chapter_ids),
            "source_paragraphs": [
                _paragraph_payload(source_map[paragraph_id])
                for paragraph_id in current_source_ids
            ],
            "target_paragraphs": [
                _paragraph_payload(target_map[paragraph_id])
                for paragraph_id in current_target_ids
            ],
            "alignment_groups": list(current_groups),
            "coverage": {
                "source_paragraph_ids": list(current_source_ids),
                "target_paragraph_ids": list(current_target_ids),
            },
            "estimated_tokens": current_tokens,
            "output_schema_path": "schemas/audit_result.schema.json",
            "output_path": f"chapters/{group.chapter_id}/chunks/{chunk_id}.result.json",
            "chunking_note": (
                "Return the same audit_result schema for this chunk. Final chapter coverage "
                "will be checked only after all chunk results are merged by Python."
            ),
        }
        chunks.append(chunk)
        current_groups = []
        current_source_ids = []
        current_target_ids = []
        current_tokens = 0

    for alignment_group in alignment.groups:
        source_text = "\n".join(
            source_map[paragraph_id].normalized_text for paragraph_id in alignment_group.source_paragraph_ids
        )
        target_text = "\n".join(
            target_map[paragraph_id].normalized_text for paragraph_id in alignment_group.target_paragraph_ids
        )
        tokens = (
            estimate_tokens(source_text, chars_per_token, cjk_per_token)
            + estimate_tokens(target_text, chars_per_token, cjk_per_token)
            + 100
        )
        if tokens > target_tokens and current_groups:
            finish()
        if tokens > target_tokens:
            warnings.append(
                f"one alignment unit exceeds chunk target tokens ({tokens} > {target_tokens}); "
                "kept intact rather than splitting a paragraph or alignment group"
            )
        current_groups.append(alignment_group.to_dict())
        current_source_ids.extend(alignment_group.source_paragraph_ids)
        current_target_ids.extend(alignment_group.target_paragraph_ids)
        current_tokens += tokens
        if current_tokens >= target_tokens:
            finish()
    finish()
    return chunks, warnings


def resolve_group(index_data: dict[str, Any], identifier: str) -> ChapterAlignment:
    """Resolve ``CH001``, ``S_CH001`` or ``T_CH001`` to one chapter group."""

    groups = [ChapterAlignment.from_dict(item) for item in index_data.get("groups", [])]
    for group in groups:
        if identifier == group.chapter_id:
            return group
        if identifier in group.source_chapter_ids or identifier in group.target_chapter_ids:
            return group
    available = [group.chapter_id for group in groups]
    raise ValueError(f"chapter {identifier!r} not found in alignment; available: {available}")


def build_packages(
    project: Project,
    config: AppConfig,
    *,
    chapter: str | None = None,
    all_chapters: bool = False,
    force: bool = False,
) -> list[PackageResult]:
    """Build one or all matched chapter packages from persisted alignment."""

    from ..epub.reader import load_chapters
    from ..models.alignment import ParagraphAlignment
    from ..utils.paths import read_json

    index_path = project.path.chapter_alignment_index
    if not index_path.exists():
        raise FileNotFoundError("alignment has not been built; run 'taudit align' first")
    index_data = read_json(index_path)
    groups = [ChapterAlignment.from_dict(item) for item in index_data.get("groups", [])]
    if chapter and all_chapters:
        raise ValueError("choose a chapter or --all, not both")
    if not chapter and not all_chapters:
        raise ValueError("specify --chapter or --all")
    selected: list[ChapterAlignment]
    if all_chapters:
        selected = [group for group in groups if group.source_chapter_ids and group.target_chapter_ids]
    else:
        assert chapter is not None
        selected = [resolve_group(index_data, chapter)]
    source_chapters = load_chapters(project, "source")
    target_chapters = load_chapters(project, "target")
    results: list[PackageResult] = []
    with TaskManager(project, config) as manager:
        for group in selected:
            if not group.source_chapter_ids or not group.target_chapter_ids:
                message = f"chapter group {group.chapter_id} is unmatched and has no task package"
                if all_chapters:
                    LOGGER.warning(message)
                    continue
                raise ValueError(message)
            alignment_path = project.path.paragraph_alignment(group.chapter_id)
            if not alignment_path.exists():
                raise FileNotFoundError(
                    f"paragraph alignment missing for {group.chapter_id}: {alignment_path}"
                )
            alignment = ParagraphAlignment.from_dict(read_json(alignment_path))
            result = build_package(
                project,
                config,
                group,
                [source_chapters[chapter_id] for chapter_id in group.source_chapter_ids],
                [target_chapters[chapter_id] for chapter_id in group.target_chapter_ids],
                alignment,
                manager,
                force=force,
            )
            results.append(result)
    return results


def build_package(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    source_chapters: list[Chapter],
    target_chapters: list[Chapter],
    alignment: ParagraphAlignment,
    task_manager: TaskManager,
    *,
    force: bool = False,
) -> PackageResult:
    """Generate a complete task package without touching agent outputs."""

    if not group.source_chapter_ids or not group.target_chapter_ids:
        raise ValueError(f"cannot package unmatched chapter group {group.chapter_id}")
    source_ids = [paragraph.paragraph_id for chapter in source_chapters for paragraph in chapter.paragraphs]
    target_ids = [paragraph.paragraph_id for chapter in target_chapters for paragraph in chapter.paragraphs]
    if source_ids != alignment.source_paragraph_ids:
        raise ValueError("package source chapters do not match paragraph alignment")
    if target_ids != alignment.target_paragraph_ids:
        raise ValueError("package target chapters do not match paragraph alignment")
    task_id = make_task_id(group.chapter_id)
    task_dir = project.path.task_dir(group.chapter_id)
    ensure_dir(task_dir)
    ensure_dir(task_dir / "chunks")
    LOGGER.info("task=%s chapter=%s building package", task_id, group.chapter_id)
    record = task_manager.get_or_create(
        group.chapter_id, list(group.source_chapter_ids), list(group.target_chapter_ids)
    )
    existing_manifest_path = task_dir / "task_manifest.json"
    existing_manifest: dict[str, Any] | None = None
    if existing_manifest_path.exists():
        try:
            value = read_json(existing_manifest_path)
            existing_manifest = value if isinstance(value, dict) else None
        except (OSError, json.JSONDecodeError):
            existing_manifest = None
    agent_result_path = task_dir / "agent_result.json"

    source_text = "\n".join(_plain_chapter_text(chapter) for chapter in source_chapters)
    target_text = "\n".join(_plain_chapter_text(chapter) for chapter in target_chapters)
    context = _context_payload(project, source_chapters, target_chapters)
    locations = _locations_payload(source_chapters, target_chapters)
    alignment_payload = {
        "schema_version": config.versions["schema_version"],
        "alignment_version": config.versions["alignment_version"],
        "chapter_id": group.chapter_id,
        "source_chapter_ids": list(group.source_chapter_ids),
        "target_chapter_ids": list(group.target_chapter_ids),
        "relation": group.relation,
        "chapter_match_status": group.status,
        "chapter_confidence": group.confidence,
        "needs_agent_alignment": group.needs_agent_alignment,
        **alignment.to_dict(),
    }
    rules = _rules_payload(config)
    input_payload = {
        "schema_version": config.versions["schema_version"],
        "task_package_version": config.versions["task_package_version"],
        "task_id": task_id,
        "book_id": project.book_id,
        "chapter_id": group.chapter_id,
        "source_chapter_ids": list(group.source_chapter_ids),
        "target_chapter_ids": list(group.target_chapter_ids),
        "processing_mode": "whole",
        "created_at": utc_now(),
        "source": {"chapters": [_chapter_payload(chapter) for chapter in source_chapters]},
        "target": {"chapters": [_chapter_payload(chapter) for chapter in target_chapters]},
        "alignment_summary": {
            "relation": group.relation,
            "status": group.status,
            "confidence": group.confidence,
            "needs_agent_alignment": group.needs_agent_alignment,
            "paragraph_groups": len(alignment.groups),
        },
        "context": context,
        "rules": rules,
    }
    fingerprint_payload = {
        "task_package_version": config.versions["task_package_version"],
        "schema_version": config.versions["schema_version"],
        "extractor_version": config.versions["extractor_version"],
        "alignment_version": config.versions["alignment_version"],
        "config_version": config.versions["config_version"],
        "source_hashes": [paragraph.source_location.text_sha256 for chapter in source_chapters for paragraph in chapter.paragraphs],
        "target_hashes": [paragraph.source_location.text_sha256 for chapter in target_chapters for paragraph in chapter.paragraphs],
        "alignment": alignment_payload,
        "rules": rules,
        "context": sha256_json(context),
        "task_settings": {
            "max_estimated_tokens": config.get("task.max_estimated_tokens"),
            "chunk_target_tokens": config.get("task.chunk_target_tokens"),
            "max_input_bytes": config.get("task.max_input_bytes"),
            "characters_per_token": config.get("task.characters_per_token"),
            "cjk_characters_per_token": config.get("task.cjk_characters_per_token"),
        },
    }
    fingerprint = sha256_json(fingerprint_payload)
    expected_files = [
        "input.json",
        "source.txt",
        "target.txt",
        "alignment.json",
        "locations.json",
        "context.json",
        "task_manifest.json",
        "agent_result.template.json",
    ]
    complete_existing = (
        existing_manifest is not None
        and existing_manifest.get("package_fingerprint") == fingerprint
        and all((task_dir / name).exists() for name in expected_files)
    )
    if complete_existing and not force:
        estimated_tokens = int(existing_manifest.get("estimated_tokens", 0))
        estimated_bytes = int(existing_manifest.get("estimated_bytes", 0))
        requires = bool(existing_manifest.get("requires_chunking", False))
        task_manager.set_package_status(
            group.chapter_id,
            str(existing_manifest.get("package_status", "BUILT")),
            input_sha256=fingerprint,
            reason="task package unchanged; preserved agent outputs",
        )
        return PackageResult(
            chapter_id=group.chapter_id,
            task_id=task_id,
            task_dir=task_dir,
            requires_chunking=requires,
            estimated_tokens=estimated_tokens,
            estimated_bytes=estimated_bytes,
            reused=True,
            warnings=["existing package reused"],
        )

    estimated_tokens = _estimate_texts(source_chapters, target_chapters, config)
    max_tokens = int(config.get("task.max_estimated_tokens", 120000))
    max_bytes = int(config.get("task.max_input_bytes", 8388608))
    atomic_write_text(task_dir / "source.txt", source_text)
    atomic_write_text(task_dir / "target.txt", target_text)
    atomic_write_json(task_dir / "input.json", input_payload)
    atomic_write_json(task_dir / "alignment.json", alignment_payload)
    atomic_write_json(task_dir / "locations.json", locations)
    atomic_write_json(task_dir / "context.json", context)
    if not (task_dir / "agent_result.template.json").exists():
        template = _template(source_ids, target_ids, group)
        template["book_id"] = project.book_id
        atomic_write_json(task_dir / "agent_result.template.json", template)
    file_paths = [
        task_dir / "input.json",
        task_dir / "source.txt",
        task_dir / "target.txt",
        task_dir / "alignment.json",
        task_dir / "locations.json",
        task_dir / "context.json",
    ]
    estimated_bytes = sum(path.stat().st_size for path in file_paths)
    requires_chunking = estimated_tokens > max_tokens or estimated_bytes > max_bytes
    chunk_warnings: list[str] = []
    chunks: list[dict[str, Any]] = []
    if requires_chunking:
        chunks, chunk_warnings = _chunk_payloads(
            task_id, group, source_chapters, target_chapters, alignment, config
        )
        if estimated_tokens > max_tokens:
            chunk_warnings.insert(0, f"estimated_tokens {estimated_tokens} > {max_tokens}")
        if estimated_bytes > max_bytes:
            chunk_warnings.insert(
                0,
                f"package data is {estimated_bytes} bytes, above configured max_input_bytes {max_bytes}",
            )
        for chunk in chunks:
            atomic_write_json(task_dir / "chunks" / f"{chunk['chunk_id']}.json", chunk)
    produced_chunk_ids = {chunk["chunk_id"] for chunk in chunks}
    for stale in (task_dir / "chunks").glob("*.json"):
        if stale.name.endswith(".result.json"):
            continue  # never delete imported agent chunk results
        if stale.stem not in produced_chunk_ids:
            stale.unlink()
    package_status = "BUILT_REQUIRES_CHUNKING" if requires_chunking else "BUILT"
    manifest = {
        "schema_version": config.versions["schema_version"],
        "task_package_version": config.versions["task_package_version"],
        "task_id": task_id,
        "book_id": project.book_id,
        "chapter_id": group.chapter_id,
        "source_chapter_ids": list(group.source_chapter_ids),
        "target_chapter_ids": list(group.target_chapter_ids),
        "relation": group.relation,
        "package_fingerprint": fingerprint,
        "input_sha256": sha256_text(json.dumps(input_payload, ensure_ascii=False, sort_keys=True)),
        "created_at": utc_now(),
        "processing_mode": "whole",
        "status": "PENDING",
        "package_status": package_status,
        "requires_chunking": requires_chunking,
        "chunking_reason": list(chunk_warnings),
        "chunks": [
            {
                "chunk_id": chunk["chunk_id"],
                "path": str((task_dir / "chunks" / f"{chunk['chunk_id']}.json").relative_to(project.path.book_dir)).replace("\\", "/"),
                "output_path": chunk["output_path"],
                "estimated_tokens": chunk["estimated_tokens"],
            }
            for chunk in chunks
        ],
        "merge_required_if_chunked": bool(requires_chunking),
        "source_characters": sum(
            text_length(paragraph.normalized_text)
            for chapter in source_chapters
            for paragraph in chapter.paragraphs
        ),
        "target_characters": sum(
            text_length(paragraph.normalized_text)
            for chapter in target_chapters
            for paragraph in chapter.paragraphs
        ),
        "source_cjk_characters": sum(
            cjk_char_count(paragraph.normalized_text)
            for chapter in source_chapters
            for paragraph in chapter.paragraphs
        ),
        "target_cjk_characters": sum(
            cjk_char_count(paragraph.normalized_text)
            for chapter in target_chapters
            for paragraph in chapter.paragraphs
        ),
        "source_paragraph_count": len(source_ids),
        "target_paragraph_count": len(target_ids),
        "estimated_tokens": estimated_tokens,
        "max_estimated_tokens": max_tokens,
        "estimated_bytes": estimated_bytes,
        "max_input_bytes": max_bytes,
        "files": {
            "input": "input.json",
            "source": "source.txt",
            "target": "target.txt",
            "alignment": "alignment.json",
            "locations": "locations.json",
            "context": "context.json",
            "agent_result_template": "agent_result.template.json",
        },
        "output_path": "agent_result.json",
        "output_path_absolute": str(agent_result_path),
        "schema_path": "schemas/audit_result.schema.json",
        "schema_path_absolute": str(config.schema_dir / "audit_result.schema.json"),
        "context_path": str(project.path.book_dir / "context").replace("\\", "/"),
        "rules": {
            "severity_rules_version": config.severity_rules.get("version"),
            "category_rules_version": config.category_rules.get("version"),
            "schema_version": config.versions["schema_version"],
            "config_version": config.versions["config_version"],
        },
        "warnings": chunk_warnings,
    }
    atomic_write_json(task_dir / "task_manifest.json", manifest)
    had_agent_result = agent_result_path.exists()
    task_manager.set_package_status(
        group.chapter_id,
        package_status,
        input_sha256=fingerprint,
        reason="task package rebuilt" + ("; existing agent result preserved" if had_agent_result else ""),
        needs_review=had_agent_result,
    )
    return PackageResult(
        chapter_id=group.chapter_id,
        task_id=task_id,
        task_dir=task_dir,
        requires_chunking=requires_chunking,
        estimated_tokens=estimated_tokens,
        estimated_bytes=estimated_bytes,
        warnings=chunk_warnings,
    )
