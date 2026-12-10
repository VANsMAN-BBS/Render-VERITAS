"""Command-line interface for the Translation Audit Framework."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .alignment.pipeline import run_alignment
from .config import AppConfig, ConfigError, Project, ProjectError, Workspace
from .epub.container import EpubError
from .epub.reader import (
    EpubReader,
    extraction_summary,
    load_book,
    load_chapter,
    load_chapters,
    persist_extraction,
)
from .models.alignment import ChapterAlignment, ChapterRelation, ParagraphAlignment
from .models.task import ChapterStatus
from .reports.book_report import build_book_report
from .reports.chapter_report import build_chapter_report
from .tasks.package_builder import build_packages, resolve_group
from .tasks.recovery import run_recovery
from .tasks.result_ingest import import_agent_result
from .tasks.review_manager import build_review_index, ingest_review
from .tasks.state_manager import StateError, load_status_file
from .tasks.task_manager import TaskManager
from .utils.logging import configure_logging
from .utils.paths import read_json
from .validation.result_validator import (
    load_result,
    validate_and_store,
)
from .validation.schema_validator import SchemaValidationError
from .v2.blocks import build_block_sets
from .v2.regions import build_region_maps
from .v2.shadow import build_shadow_results
from .v2.tasks import build_alignment_tasks
from .v2.validator import validate_alignment_run, validate_chapter_run

LOGGER = logging.getLogger("translation_audit")

EXPECTED_ERRORS = (
    ConfigError,
    ProjectError,
    EpubError,
    StateError,
    SchemaValidationError,
    ValueError,
    FileNotFoundError,
    FileExistsError,
    OSError,
    json.JSONDecodeError,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="taudit",
        description=(
            "Deterministic EPUB bilingual translation-audit preprocessing and validation. "
            "No model API is called."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", help="optional config overlay JSON")
    parser.add_argument("--workspace", help="workspace root override")
    parser.add_argument("--book", help="book ID; defaults to the active imported book")
    parser.add_argument("--verbose", "-v", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create the workspace directory")

    import_parser = sub.add_parser("import", help="import source and target EPUBs")
    import_parser.add_argument("--source", required=True)
    import_parser.add_argument("--target", required=True)
    import_parser.add_argument("--book-id")

    extract_parser = sub.add_parser("extract", help="parse both EPUBs")
    extract_parser.add_argument("--force", action="store_true")

    align_parser = sub.add_parser("align", help="match chapters and paragraphs")
    align_parser.add_argument("--force", action="store_true")

    sub.add_parser("chapters", help="list chapter groups and status")

    package_parser = sub.add_parser("package", help="build chapter task packages")
    package_parser.add_argument("--chapter")
    package_parser.add_argument("--all", action="store_true")
    package_parser.add_argument("--force", action="store_true")

    validate_parser = sub.add_parser("validate", help="validate agent results")
    validate_parser.add_argument("--chapter")
    validate_parser.add_argument("--all", action="store_true")

    verify_parser = sub.add_parser("verify", help="generate severity 4-5 review tasks")
    verify_parser.add_argument("--chapter")
    verify_parser.add_argument("--all", action="store_true")

    ingest_parser = sub.add_parser("ingest", help="import an agent result JSON file")
    ingest_parser.add_argument("--chapter", required=True)
    ingest_parser.add_argument("--file", required=True)
    ingest_parser.add_argument("--chunk", help="chunk ID for a chunked task package")
    ingest_parser.add_argument("--force", action="store_true")

    ingest_review_parser = sub.add_parser(
        "ingest-review", help="import an independent high-severity review JSON file"
    )
    ingest_review_parser.add_argument("--chapter", required=True)
    ingest_review_parser.add_argument("--file", required=True)
    ingest_review_parser.add_argument("--force", action="store_true")

    status_parser = sub.add_parser("status", help="show chapter task status")
    status_parser.add_argument("--chapter", required=True)

    report_parser = sub.add_parser("report", help="generate Markdown/JSON reports")
    report_parser.add_argument("--chapter")
    report_parser.add_argument("--all", action="store_true")

    sub.add_parser("progress", help="show overall progress")
    sub.add_parser("recover", help="rebuild task status from durable files")

    v2_parser = sub.add_parser(
        "v2",
        help="additive shadow semantic block alignment (legacy remains unchanged)",
    )
    v2_sub = v2_parser.add_subparsers(dest="v2_command", required=True)
    v2_build = v2_sub.add_parser("build", help="build v2 regions, structures, blocks and tasks")
    v2_build.add_argument("--all", action="store_true")
    v2_shadow = v2_sub.add_parser("shadow", help="generate deterministic shadow baseline results")
    v2_shadow.add_argument("--all", action="store_true")
    v2_shadow.add_argument("--force", action="store_true")
    v2_validate = v2_sub.add_parser("validate", help="validate v2 shadow results")
    v2_validate.add_argument("--chapter")
    v2_validate.add_argument("--all", action="store_true")
    v2_sub.add_parser("status", help="show v2 shadow status")

    stage8_parser = sub.add_parser(
        "stage8",
        help="Stage 8 translation issue audit productization",
    )
    stage8_sub = stage8_parser.add_subparsers(dest="stage8_command", required=True)
    stage8_build = stage8_sub.add_parser(
        "build-report",
        help="build an offline HTML/Markdown/JSON translation issue report",
    )
    stage8_build.add_argument("--output", required=True, help="output report directory")
    stage8_build.add_argument("--data-dir", help="optional additional normalized data directory")
    stage8_build.add_argument("--run", help="expected Stage 7 run ID")
    stage8_build.add_argument("--stage7-dir", help="Stage 7 workspace directory")
    stage8_build.add_argument("--stage71-dir", help="Stage 7.1 workspace directory")

    return parser


def _config(args: argparse.Namespace) -> AppConfig:
    config = AppConfig.load(args.config)
    if args.workspace:
        config.raw["workspace_root"] = str(Path(args.workspace).expanduser().resolve())
    return config


def _project(config: AppConfig, args: argparse.Namespace) -> Project:
    workspace = Workspace.from_config(config)
    return workspace.load_project(config, args.book)


def _groups(project: Project) -> list[ChapterAlignment]:
    path = project.path.chapter_alignment_index
    if not path.exists():
        raise FileNotFoundError("alignment has not been built; run 'taudit align' first")
    data = read_json(path)
    return [ChapterAlignment.from_dict(item) for item in data.get("groups", [])]


def _select_groups(
    project: Project, chapter: str | None, all_chapters: bool
) -> list[ChapterAlignment]:
    groups = _groups(project)
    if chapter and all_chapters:
        raise ValueError("choose --chapter or --all, not both")
    if chapter:
        data = read_json(project.path.chapter_alignment_index)
        return [resolve_group(data, chapter)]
    if all_chapters:
        return groups
    raise ValueError("specify --chapter or --all")


def _group_data(
    project: Project, group: ChapterAlignment
) -> tuple[list[Any], list[Any], ParagraphAlignment]:
    if not group.source_chapter_ids or not group.target_chapter_ids:
        raise ValueError(f"chapter group {group.chapter_id} is unmatched")
    source_map = load_chapters(project, "source")
    target_map = load_chapters(project, "target")
    alignment_path = project.path.paragraph_alignment(group.chapter_id)
    if not alignment_path.exists():
        raise FileNotFoundError(
            f"paragraph alignment missing for {group.chapter_id}: {alignment_path}"
        )
    alignment = ParagraphAlignment.from_dict(read_json(alignment_path))
    return (
        [source_map[chapter_id] for chapter_id in group.source_chapter_ids],
        [target_map[chapter_id] for chapter_id in group.target_chapter_ids],
        alignment,
    )


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def cmd_init(args: argparse.Namespace) -> int:
    config = _config(args)
    workspace = Workspace.from_config(config)
    path = workspace.initialize()
    print(f"workspace ready: {path}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    config = _config(args)
    workspace = Workspace.from_config(config)
    project = Project.create(
        config,
        workspace,
        args.source,
        args.target,
        book_id=args.book_id,
    )
    print(f"book_id: {project.book_id}")
    print(f"project: {project.path.book_dir}")
    print(f"active project: {workspace.active_file}")
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    project.verify_inputs()
    source_exists = project.path.side_book("source").exists()
    target_exists = project.path.side_book("target").exists()
    if source_exists and target_exists and not args.force:
        print("extraction already exists; use --force to re-read both EPUBs")
        return 0
    reader = EpubReader(config)
    print(f"extracting source: {project.path.source_epub}")
    source_result = reader.read(project.path.source_epub, project.book_id, "source")
    print(f"extracting target: {project.path.target_epub}")
    target_result = reader.read(project.path.target_epub, project.book_id, "target")
    persist_extraction(project, source_result)
    persist_extraction(project, target_result)
    project.manifest["source_title"] = source_result.book.metadata.title
    project.manifest["target_title"] = target_result.book.metadata.title
    project.manifest["source_author"] = ", ".join(source_result.book.metadata.creators)
    project.manifest["target_author"] = ", ".join(target_result.book.metadata.creators)
    project.update_status("EXTRACTED", extraction_complete=True)
    print("source:", json.dumps(extraction_summary(source_result.book), ensure_ascii=False))
    print("target:", json.dumps(extraction_summary(target_result.book), ensure_ascii=False))
    warnings = source_result.warnings + target_result.warnings
    if warnings:
        print(f"warnings: {len(warnings)} (see extracted book parse_report)")
        for warning in warnings[:20]:
            print(f"  - {warning}")
    if args.force:
        print("re-extracted with --force; run 'taudit align --force' and rebuild packages")
    return 0


def cmd_align(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    if not project.path.side_book("source").exists() or not project.path.side_book("target").exists():
        raise FileNotFoundError("extraction missing; run 'taudit extract' first")
    if project.path.chapter_alignment_index.exists() and not args.force:
        print("alignment already exists; use --force to rebuild")
        return 0
    result = run_alignment(project, config)
    project.update_status("ALIGNED")
    index = result["index"]
    print(f"chapter groups: {len(index['groups'])}")
    for group in index["groups"]:
        marker = "matched" if group["source_chapter_ids"] and group["target_chapter_ids"] else "UNMATCHED"
        print(
            f"  {group['chapter_id']}  {group['relation']:<14} {group['status']:<10} "
            f"{marker}  s={','.join(group['source_chapter_ids']) or '-'} "
            f"t={','.join(group['target_chapter_ids']) or '-'}"
        )
    if index.get("unmatched_source") or index.get("unmatched_target"):
        print(
            f"unmatched source: {index.get('unmatched_source')}; "
            f"unmatched target: {index.get('unmatched_target')}"
        )
    return 0


def cmd_chapters(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    groups = _groups(project)
    if not groups:
        print("no chapter groups")
        return 0
    print("chapter  relation        status        package                 agent_result  reviews")
    print("-------  --------------  ------------  ----------------------  ------------  -------")
    with TaskManager(project, config) as manager:
        for group in groups:
            record = manager.get(group.chapter_id) or load_status_file(project, group.chapter_id)
            task_dir = project.path.task_dir(group.chapter_id)
            agent = "yes" if (task_dir / "agent_result.json").exists() else "no"
            review = record.verification_status if record else "NOT_REQUIRED"
            status = record.status if record else (
                "UNMATCHED_ALIGNMENT" if not group.source_chapter_ids or not group.target_chapter_ids else "PENDING"
            )
            package = record.package_status if record else "NOT_BUILT"
            print(
                f"{group.chapter_id:<8} {group.relation:<15} {status:<13} {package:<23} "
                f"{agent:<13} {review}"
            )
    return 0


def cmd_package(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    results = build_packages(
        project,
        config,
        chapter=args.chapter,
        all_chapters=args.all,
        force=args.force,
    )
    if not results:
        print("no matched chapter packages were built")
        return 0
    for result in results:
        print(
            f"{result.chapter_id}: tokens={result.estimated_tokens} "
            f"bytes={result.estimated_bytes} chunking={result.requires_chunking} "
            f"reused={result.reused}"
        )
        if result.warnings:
            for warning in result.warnings:
                print(f"  warning: {warning}")
    return 0


def _validate_one(
    project: Project,
    config: AppConfig,
    group: ChapterAlignment,
    manager: TaskManager,
) -> dict[str, Any]:
    source_chapters, target_chapters, alignment = _group_data(project, group)
    result_path = project.path.task_file(group.chapter_id, "agent_result.json")
    if not result_path.exists():
        raise FileNotFoundError(
            f"agent result missing for {group.chapter_id}: {result_path}"
        )
    result = load_result(result_path)
    return validate_and_store(
        project,
        config,
        group,
        source_chapters,
        target_chapters,
        alignment,
        result,
        manager,
    )


def cmd_validate(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    groups = _select_groups(project, args.chapter, args.all)
    failed = 0
    with TaskManager(project, config) as manager:
        for group in groups:
            if not group.source_chapter_ids or not group.target_chapter_ids:
                print(f"{group.chapter_id}: unmatched chapter group; no agent task")
                failed += 1
                continue
            if not project.path.task_file(group.chapter_id, "agent_result.json").exists():
                print(f"{group.chapter_id}: agent_result.json missing; skipped")
                if args.chapter:
                    failed += 1
                continue
            try:
                report = _validate_one(project, config, group, manager)
            except (ValueError, OSError, json.JSONDecodeError) as exc:
                record = manager.get(group.chapter_id)
                if record is not None:
                    manager.mark_validation(
                        group.chapter_id,
                        "FAILED",
                        status=ChapterStatus.FAILED,
                        reason=f"validation exception: {exc}",
                        error=str(exc),
                    )
                print(f"{group.chapter_id}: VALIDATION ERROR: {exc}")
                failed += 1
                continue
            checks = report.get("checks", {})
            bad = [
                name
                for name, check in checks.items()
                if isinstance(check, dict) and check.get("valid") is False
            ]
            coverage = report.get("coverage", {})
            reviews = report.get("high_severity_review", {})
            print(
                f"{group.chapter_id}: {report['completion_status']} "
                f"(validation={report['overall_status']}, "
                f"issues={report.get('issue_summary', {}).get('total_issues', 0)}, "
                f"unreviewed={coverage.get('unreviewed_source_nodes', 0) + coverage.get('unreviewed_target_nodes', 0)}, "
                f"reviews={reviews.get('status')})"
            )
            if bad:
                print(f"  failed checks: {', '.join(bad)}")
                failed += 1
    return 1 if failed else 0


def cmd_verify(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    groups = _select_groups(project, args.chapter, args.all)
    failures = 0
    with TaskManager(project, config) as manager:
        for group in groups:
            audit_path = project.path.task_file(group.chapter_id, "audit.json")
            result_path = project.path.task_file(group.chapter_id, "agent_result.json")
            if not audit_path.exists() or not result_path.exists():
                print(f"{group.chapter_id}: validated audit/result missing; skipped")
                if args.chapter:
                    failures += 1
                continue
            audit = read_json(audit_path)
            result = load_result(result_path)
            index = build_review_index(project, config, group, result)
            manager.mark_verification(
                group.chapter_id,
                str(index["verification_status"]),
                reason="high-severity review tasks generated/refreshed",
            )
            print(
                f"{group.chapter_id}: reviews={index['verification_status']} "
                f"{index['completed_count']}/{index['required_count']} complete"
            )
            for review in index.get("reviews", []):
                if review["status"] == "PENDING":
                    print(
                        f"  pending {review['issue_id']} -> {review['output_path']}"
                    )
            try:
                _validate_one(project, config, group, manager)
            except (ValueError, OSError, json.JSONDecodeError) as exc:
                print(f"{group.chapter_id}: revalidation after verify failed: {exc}")
                failures += 1
    return 1 if failures else 0


def cmd_ingest(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    group = resolve_group(read_json(project.path.chapter_alignment_index), args.chapter)
    result = import_agent_result(
        project,
        config,
        group,
        args.file,
        chunk_id=args.chunk,
        force=args.force,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result.get("merged") and args.chunk:
        print("chunk imported; ingest remaining chunks to create agent_result.json")
    else:
        print("agent result ingested; run 'taudit validate --chapter ...'")
    return 0


def cmd_ingest_review(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    group = resolve_group(read_json(project.path.chapter_alignment_index), args.chapter)
    result = load_result(project.path.task_file(group.chapter_id, "agent_result.json"))
    review_payload = load_result(Path(args.file))
    output = ingest_review(
        project,
        config,
        group,
        result,
        review_payload,
        force=args.force,
    )
    print(f"review stored: {output['result_path']}")
    with TaskManager(project, config) as manager:
        report = _validate_one(project, config, group, manager)
    print(
        f"{group.chapter_id}: {report['completion_status']} "
        f"(reviews={report.get('high_severity_review', {}).get('status')})"
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    group = resolve_group(read_json(project.path.chapter_alignment_index), args.chapter)
    record = load_status_file(project, group.chapter_id)
    if record is None:
        print(f"{group.chapter_id}: no task state yet")
        return 0
    _print_json(record.to_dict())
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    if args.chapter and args.all:
        raise ValueError("choose --chapter or --all, not both")
    if args.chapter:
        group = resolve_group(read_json(project.path.chapter_alignment_index), args.chapter)
        path = build_chapter_report(project, config, group)
        print(f"chapter report: {path}")
        return 0
    if not args.all:
        raise ValueError("specify --chapter or --all")
    paths = build_book_report(project, config)
    for name, path in paths.items():
        print(f"{name}: {path}")
    return 0


def cmd_progress(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    groups = _groups(project)
    counts: dict[str, int] = {}
    pending: list[str] = []
    with TaskManager(project, config) as manager:
        for group in groups:
            record = manager.get(group.chapter_id)
            status = record.status if record else "PENDING"
            counts[status] = counts.get(status, 0) + 1
            if status != ChapterStatus.VERIFIED:
                pending.append(group.chapter_id)
    print(f"book: {project.book_id}")
    print(f"chapter groups: {len(groups)}")
    for status in sorted(counts):
        print(f"  {status}: {counts[status]}")
    if pending:
        print(f"pending: {', '.join(pending)}")
    else:
        print("all chapter groups verified")
    return 0


def cmd_recover(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    result = run_recovery(project, config)
    _print_json(result)
    return 0


def cmd_v2_build(args: argparse.Namespace) -> int:
    if not args.all:
        raise ValueError("v2 build currently requires --all")
    config = _config(args)
    project = _project(config, args)
    regions = build_region_maps(project, config, persist=True)
    blocks = build_block_sets(project, config, persist=True)
    tasks = build_alignment_tasks(project, config, persist=True)
    print(f"v2 regions: source={len(regions['source'])} target={len(regions['target'])}")
    print(f"v2 block groups: {len(blocks['groups'])}")
    print(
        f"v2 tasks: {len(tasks['tasks'])} "
        f"run={tasks['alignment_run_id']}"
    )
    for chapter_id, block_set in blocks["groups"].items():
        print(
            f"  {chapter_id}: body={block_set.body_eligible} "
            f"blocks={len(block_set.source_blocks)}/{len(block_set.target_blocks)} "
            f"excluded={block_set.excluded_reason or '-'}"
        )
    return 0


def cmd_v2_shadow(args: argparse.Namespace) -> int:
    if not args.all:
        raise ValueError("v2 shadow currently requires --all")
    config = _config(args)
    project = _project(config, args)
    result = build_shadow_results(project, config, force=args.force)
    print(f"v2 shadow run: {result['alignment_run_id']}")
    for item in result["results"]:
        print(f"  {item['task_id']}: {item['status']}")
    return 0


def cmd_v2_validate(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    if args.chapter:
        report = validate_chapter_run(project, config, args.chapter, persist=True)
        print(
            f"{report.chapter_id}: {report.status} "
            f"matched={report.coverage.get('body_matched', 0)} "
            f"unresolved={report.coverage.get('body_unresolved', 0)} "
            f"structural={report.coverage.get('body_structural_review', 0)} "
            f"unmatched={report.coverage.get('body_unmatched', 0)}"
        )
        return 0 if report.status != "FAIL" else 1
    if not args.all:
        raise ValueError("specify --chapter or --all")
    summary = validate_alignment_run(project, config, persist=True)
    print(f"v2 validation: {summary['status']} tasks={summary['task_count']}")
    for chapter_id, item in summary["chapters"].items():
        print(
            f"  {chapter_id}: {item['status']} "
            f"matched={item['coverage'].get('body_matched', 0)} "
            f"unresolved={item['coverage'].get('body_unresolved', 0)} "
            f"structural={item['coverage'].get('body_structural_review', 0)} "
            f"unmatched={item['coverage'].get('body_unmatched', 0)}"
        )
    return 0 if summary["status"] != "FAIL" else 1


def cmd_v2_status(args: argparse.Namespace) -> int:
    config = _config(args)
    project = _project(config, args)
    index_path = project.path.v2_tasks_dir / "index.json"
    if not index_path.exists():
        print("v2: not built")
        return 0
    index = read_json(index_path)
    print(f"v2 run: {index['alignment_run_id']}")
    print(f"v2 tasks: {index.get('task_count', 0)}")
    validation_path = project.path.v2_validation_dir / "index.json"
    if validation_path.exists():
        validation = read_json(validation_path)
        print(f"v2 validation: {validation.get('status')}")
        for chapter_id, item in validation.get("chapters", {}).items():
            print(
                f"  {chapter_id}: {item.get('status')} "
                f"coverage={item.get('coverage', {})}"
            )
    else:
        print("v2 validation: NOT_RUN")
    return 0


def cmd_stage8_build(args: argparse.Namespace) -> int:
    from .stage8.builder import build_stage8_report

    config = _config(args)
    workspace = Path(config.raw.get("workspace_root") or ".").resolve()
    real_root = workspace.parent
    stage7 = Path(args.stage7_dir).resolve() if args.stage7_dir else real_root / "stage7"
    stage71 = Path(args.stage71_dir).resolve() if args.stage71_dir else real_root / "stage7_1"
    result = build_stage8_report(
        stage7,
        stage71,
        Path(args.output).resolve(),
        data_dir=Path(args.data_dir).resolve() if args.data_dir else None,
        run_id=args.run,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("report_status") != "FAIL" else 1


def dispatch(args: argparse.Namespace) -> int:
    if args.command == "stage8":
        return cmd_stage8_build(args)
    if args.command == "v2":
        commands = {
            "build": cmd_v2_build,
            "shadow": cmd_v2_shadow,
            "validate": cmd_v2_validate,
            "status": cmd_v2_status,
        }
        return commands[args.v2_command](args)
    commands = {
        "init": cmd_init,
        "import": cmd_import,
        "extract": cmd_extract,
        "align": cmd_align,
        "chapters": cmd_chapters,
        "package": cmd_package,
        "validate": cmd_validate,
        "verify": cmd_verify,
        "ingest": cmd_ingest,
        "ingest-review": cmd_ingest_review,
        "status": cmd_status,
        "report": cmd_report,
        "progress": cmd_progress,
        "recover": cmd_recover,
    }
    return commands[args.command](args)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(bool(getattr(args, "verbose", False)))
    try:
        return dispatch(args)
    except KeyboardInterrupt:
        LOGGER.error("interrupted")
        return 130
    except EXPECTED_ERRORS as exc:
        LOGGER.error("%s: %s", type(exc).__name__, exc)
        return 2
    except Exception as exc:  # unexpected programming/IO error; context retained
        LOGGER.exception("unexpected failure: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
