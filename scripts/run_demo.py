"""Run the complete synthetic Translation Audit demonstration.

This script exercises the whole MVP closed loop:
import -> extract -> align -> package -> ingest synthetic agent output ->
validate -> high-severity review task -> ingest review -> revalidate -> report.

It does not call a model, does not evaluate a real translation, and the
synthetic issue is only a workflow fixture.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from translation_audit.cli import main as cli_main  # noqa: E402
from translation_audit.config import AppConfig, Project, Workspace, utc_now  # noqa: E402
from translation_audit.epub.reader import load_chapters  # noqa: E402
from translation_audit.models.alignment import ChapterAlignment  # noqa: E402
from translation_audit.utils.paths import read_json  # noqa: E402

from make_demo_epubs import make_demo_epubs  # noqa: E402


def _run(args: list[str]) -> None:
    code = cli_main(args)
    if code != 0:
        raise RuntimeError(f"command failed ({code}): {' '.join(args)}")


def _project(workspace: Path) -> Project:
    config = AppConfig.load()
    config.raw["workspace_root"] = str(workspace)
    return Workspace.from_config(config).load_project(config)


def _result_for(
    project: Project,
    group: ChapterAlignment,
    *,
    run_id: str,
    issues: list[dict] | None = None,
) -> dict:
    data = json.loads(
        project.path.task_file(group.chapter_id, "agent_result.template.json").read_text(
            encoding="utf-8"
        )
    )
    data["book_id"] = project.book_id
    data["agent"] = {
        "name": "SyntheticDemoAgent",
        "run_id": run_id,
        "model": None,
        "started_at": None,
        "completed_at": utc_now(),
    }
    data["reviewed_source_paragraph_ids"] = data["review_scope"]["source_paragraph_ids"]
    data["reviewed_target_paragraph_ids"] = data["review_scope"]["target_paragraph_ids"]
    data["issues"] = issues or []
    data["chapter_summary"] = {
        "overall_assessment": "Synthetic demonstration result; not a real audit.",
        "notes": ["This result exists only to exercise the validation workflow."],
    }
    data["notes"] = ["Synthetic demo data. Do not treat as a translation finding."]
    return data


def _groups(project: Project) -> list[ChapterAlignment]:
    data = read_json(project.path.chapter_alignment_index)
    return [ChapterAlignment.from_dict(item) for item in data["groups"]]


def run_demo(workspace: Path) -> int:
    if workspace.exists() and any(workspace.iterdir()):
        raise SystemExit(f"demo workspace already exists: {workspace} (use --force)")
    workspace.mkdir(parents=True, exist_ok=True)
    epub_dir = workspace / "epubs"
    result_dir = workspace / "submissions"
    result_dir.mkdir(parents=True, exist_ok=True)
    source_epub, target_epub = make_demo_epubs(epub_dir)
    base = ["--workspace", str(workspace)]
    _run([*base, "init"])
    _run(
        [
            *base,
            "import",
            "--source",
            str(source_epub),
            "--target",
            str(target_epub),
        ]
    )
    _run([*base, "extract"])
    _run([*base, "align"])
    _run([*base, "package", "--all"])
    project = _project(workspace)
    groups = _groups(project)
    source_chapters = load_chapters(project, "source")
    target_chapters = load_chapters(project, "target")
    first = groups[0]
    source_paragraph = source_chapters[first.source_chapter_ids[0]].paragraphs[1]
    target_paragraph = target_chapters[first.target_chapter_ids[0]].paragraphs[1]
    synthetic_issue = {
        "issue_id": "ISS_CH001_DEMO",
        "chapter_id": first.chapter_id,
        "category": "CONTENT_COMPLETENESS",
        "subtype": "PARTIAL_OMISSION",
        "severity": 4,
        "confidence": 0.9,
        "source_evidence": {
            "paragraph_id": source_paragraph.paragraph_id,
            "quote": source_paragraph.normalized_text,
            "status": "PRESENT",
        },
        "target_evidence": {
            "paragraph_id": target_paragraph.paragraph_id,
            "quote": target_paragraph.normalized_text,
            "status": "PRESENT",
        },
        "description": (
            "SYNTHETIC DEMO ONLY: this is not a real translation finding. It exists to "
            "exercise evidence, coverage and high-severity review handling."
        ),
        "semantic_difference": "Synthetic demonstration value.",
        "suggested_translation": "Synthetic demonstration suggestion.",
        "intent_assessment": {
            "level": "POSSIBLE",
            "rationale": "Synthetic rationale used only for workflow testing.",
        },
        "verification": {
            "self_check": "Synthetic self-check.",
            "evidence_complete": True,
            "notes": [],
        },
        "tags": ["synthetic-demo"],
    }
    for index, group in enumerate(groups):
        issues = [synthetic_issue] if index == 0 else []
        result = _result_for(project, group, run_id=f"demo-{group.chapter_id}", issues=issues)
        path = result_dir / f"{group.chapter_id}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        _run(
            [
                *base,
                "ingest",
                "--chapter",
                group.chapter_id,
                "--file",
                str(path),
            ]
        )
    _run([*base, "validate", "--all"])
    _run([*base, "verify", "--chapter", "CH001"])
    review = {
        "schema_version": "1.0.0",
        "review_id": "REV_ISS_CH001_DEMO",
        "chapter_id": "CH001",
        "issue_id": "ISS_CH001_DEMO",
        "original_severity": 4,
        "verdict": "CONFIRMED",
        "confirmed_severity": 4,
        "rationale": "Synthetic independent review for workflow demonstration.",
        "reviewer": {
            "name": "SyntheticReviewAgent",
            "run_id": "demo-review-001",
            "model": None,
        },
        "reviewed_at": utc_now(),
        "notes": ["Synthetic demonstration review."],
    }
    review_path = result_dir / "CH001.review.json"
    review_path.write_text(
        json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _run(
        [
            *base,
            "ingest-review",
            "--chapter",
            "CH001",
            "--file",
            str(review_path),
        ]
    )
    _run([*base, "validate", "--chapter", "CH001"])
    _run([*base, "report", "--all"])
    _run([*base, "progress"])
    consolidated = read_json(project.path.reports_dir / "consolidated_report.json")
    print("")
    print(f"book: {project.book_id}")
    print(f"completion: {consolidated['completion_status']}")
    print(f"workspace: {workspace}")
    print(f"consolidated report: {project.path.reports_dir / 'consolidated_report.md'}")
    print(f"critical issues: {project.path.reports_dir / 'critical_issues.md'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", default=str(ROOT / "workspace" / "demo_run"))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    workspace = Path(args.workspace)
    if args.force and workspace.exists():
        shutil.rmtree(workspace)
    return run_demo(workspace)


if __name__ == "__main__":
    raise SystemExit(main())
