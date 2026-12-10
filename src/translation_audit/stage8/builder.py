"""Build the Stage 8 offline audit report package."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .analysis import analyze
from .assets import CSS, JS
from .normalize import normalize_issues
from .render import (
    render_index,
    render_markdown_issues,
    render_markdown_overview,
    render_markdown_recommendations,
    render_readme,
)


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_json(path: Path, payload: Any) -> None:
    write(path, json.dumps(payload, ensure_ascii=False, indent=2))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def table_structure(stage7: Path) -> dict[str, Any]:
    task_path = stage7 / "tasks" / "alignment" / "ALIGN_CH015_W001" / "input.json"
    if not task_path.exists():
        return {}
    task = load(task_path)
    blocks = {block["block_id"]: block for block in [*task["source_blocks"], *task["target_blocks"]]}

    def rows(block_id: str) -> list[dict[str, Any]]:
        block = blocks.get(block_id)
        if not block:
            return []
        ids = block["ordered_paragraph_ids"]
        parts = block["normalized_text"].split("\n")
        texts = parts if len(parts) == len(ids) else [block["normalized_text"]] * len(ids)
        return [{"paragraph_id": pid, "text": text} for pid, text in zip(ids, texts)]

    return {
        "source_block_id": "S_CH014_B0004",
        "target_block_id": "T_CH016_B0006",
        "source_rows": rows("S_CH014_B0004"),
        "target_rows": rows("T_CH016_B0006"),
    }


def build_stage8_report(
    stage7_dir: str | Path,
    stage71_dir: str | Path,
    output_dir: str | Path,
    data_dir: str | Path | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    stage7 = Path(stage7_dir)
    stage71 = Path(stage71_dir)
    output = Path(output_dir)
    data_root = output / "data"
    extra_data_root = Path(data_dir) if data_dir else None
    if not (stage7 / "results" / "audit_results.json").exists():
        raise FileNotFoundError(f"Stage 7 audit_results.json not found under {stage7}")
    if not (stage71 / "alignment" / "repaired_alignment.json").exists():
        raise FileNotFoundError(f"Stage 7.1 repaired_alignment.json not found under {stage71}")

    issues, alignments, evidence, relations, manifest, validation = normalize_issues(stage7, stage71)
    if run_id and manifest.get("source_stage7_run_id") != run_id:
        raise ValueError(
            f"requested run {run_id} does not match Stage 7 data "
            f"{manifest.get('source_stage7_run_id')}"
        )
    analysis = analyze(issues, stage71)
    completeness = analysis["completeness"]
    completeness["table_structure"] = table_structure(stage7)
    p1_path = stage71 / "regression" / "ch014_p1_003" / "validation.json"
    completeness["p1_003_regression"] = load(p1_path) if p1_path.exists() else {"status": "NOT_TESTED"}

    data = {
        "issues": issues,
        "alignments": alignments,
        "evidence": evidence,
        "relations": relations,
        "patterns": analysis["patterns"],
        "terminology": analysis["terminology"],
        "completeness": completeness,
        "intervention": analysis["intervention"],
        "manifest": manifest,
        "validation": validation,
    }

    write_json(
        data_root / "issues.json",
        {
            "schema_version": "1.0.0",
            "generated_at": manifest["generated_at"],
            "classification_version": manifest["classification_version"],
            "human_verification": manifest["human_verification"],
            "issues": issues,
        },
    )
    write_json(
        data_root / "alignments.json",
        {"schema_version": "1.0.0", "generated_at": manifest["generated_at"], "alignments": alignments},
    )
    write_json(
        data_root / "evidence.json",
        {"schema_version": "1.0.0", "generated_at": manifest["generated_at"], "evidence": evidence},
    )
    write_json(
        data_root / "issue_relations.json",
        {"schema_version": "1.0.0", "generated_at": manifest["generated_at"], "relations": relations},
    )
    write_json(
        data_root / "patterns.json",
        {"generated_at": manifest["generated_at"], "patterns": analysis["patterns"], "pattern_count": len(analysis["patterns"])},
    )
    write_json(data_root / "terminology.json", analysis["terminology"])
    write_json(data_root / "completeness.json", completeness)
    write_json(data_root / "intervention.json", analysis["intervention"])
    write_json(data_root / "audit_manifest.json", manifest)
    write_json(data_root / "data_validation.json", validation)
    write_json(
        data_root / "report_data.json",
        {
            "schema_version": "1.0.0",
            "generated_at": manifest["generated_at"],
            "manifest": manifest,
            "validation": validation,
            "issues": issues,
            "alignments": alignments,
            "patterns": analysis["patterns"],
            "terminology": analysis["terminology"],
            "completeness": completeness,
            "intervention": analysis["intervention"],
        },
    )

    html = render_index(data)
    write(output / "index.html", html)
    write(output / "assets" / "styles.css", CSS)
    write(output / "assets" / "app.js", JS)
    write(output / "README.html", render_readme())
    write(output / "markdown" / "overview.md", render_markdown_overview(data))
    write(output / "markdown" / "issues.md", render_markdown_issues(data))
    write(output / "markdown" / "recommendations.md", render_markdown_recommendations(data))

    issue_ids = [issue["issue_id"] for issue in issues]
    report_checks = {
        "issue_count_expected": len(issues),
        "issue_detail_blocks": html.count('<article class="issue-detail"'),
        "issue_list_items": html.count('class="issue-item"'),
        "all_issue_ids_in_html": all(issue_id in html for issue_id in issue_ids),
        "duplicate_issue_ids": len(issue_ids) - len(set(issue_ids)),
        "human_verification_warning": "Human verification: Not performed" in html,
        "absent_target_issues": sum(
            1 for issue in issues if issue["target_evidence"][0].get("status") == "ABSENT"
        ),
        "poetry_issues": sum(
            1
            for issue in issues
            if issue["location"].get("source_region") == "POETRY"
            or issue["location"].get("target_region") == "POETRY"
        ),
        "table_source_rows": len(completeness.get("table_structure", {}).get("source_rows", [])),
        "table_target_rows": len(completeness.get("table_structure", {}).get("target_rows", [])),
        "offline_local_assets_only": not any(
            marker in html for marker in ('src="http', "src='http", 'href="http', "href='http")
        )
        and not any(marker in CSS for marker in ("@import url(", "http://", "https://")),
        "patterns": len(analysis["patterns"]),
        "terms": analysis["terminology"]["term_count"],
        "intervention_candidates": analysis["intervention"]["case_count"],
    }
    report_checks["status"] = (
        "PASS"
        if report_checks["issue_detail_blocks"] == len(issues)
        and report_checks["issue_list_items"] == len(issues)
        and report_checks["all_issue_ids_in_html"]
        and report_checks["duplicate_issue_ids"] == 0
        and report_checks["human_verification_warning"]
        and report_checks["offline_local_assets_only"]
        else "FAIL"
    )
    validation["report_checks"] = report_checks
    validation["report_status"] = report_checks["status"]
    write_json(data_root / "data_validation.json", validation)
    write_json(
        data_root / "report_data.json",
        {
            "schema_version": "1.0.0",
            "generated_at": manifest["generated_at"],
            "manifest": manifest,
            "validation": validation,
            "issues": issues,
            "alignments": alignments,
            "patterns": analysis["patterns"],
            "terminology": analysis["terminology"],
            "completeness": completeness,
            "intervention": analysis["intervention"],
        },
    )

    if extra_data_root is not None and extra_data_root.resolve() != data_root.resolve():
        extra_data_root.mkdir(parents=True, exist_ok=True)
        for path in sorted(data_root.glob("*.json")):
            write_json(extra_data_root / path.name, load(path))

    files = [
        path
        for path in sorted(output.rglob("*"))
        if path.is_file() and path.name != "report_manifest.json"
    ]
    report_manifest = {
        "schema_version": "1.0.0",
        "stage": "8",
        "generated_at": now(),
        "source_stage7_run_id": manifest.get("source_stage7_run_id"),
        "book_id": manifest.get("book_id"),
        "status": report_checks["status"],
        "human_verification": "Not performed",
        "file_count": len(files),
        "files": {
            str(path.relative_to(output)).replace("\\", "/"): sha256(path)
            for path in files
        },
        "limits": [
            "No single quality score or ranking",
            "No translator-intent or censorship conclusion",
            "No external model API called",
            "No EPUB modification",
        ],
    }
    write_json(output / "report_manifest.json", report_manifest)
    return {
        "output": str(output),
        "data": str(data_root),
        "issue_count": len(issues),
        "report_status": report_checks["status"],
        "report_checks": report_checks,
        "file_count": len(files) + 1,
        "human_verification": "Not performed",
    }
