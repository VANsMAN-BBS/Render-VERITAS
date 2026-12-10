from __future__ import annotations

import json
from pathlib import Path

from translation_audit.cli import main
from translation_audit.config import AppConfig, Workspace
from translation_audit.models.alignment import ChapterAlignment
from translation_audit.utils.paths import read_json
from tests.helpers import agent_result_from_template, build_basic_pair


def test_full_cli_flow(tmp_path: Path, config, capsys) -> None:
    source, target = build_basic_pair(tmp_path)
    workspace = tmp_path / "cli_workspace"
    assert main(["--workspace", str(workspace), "init"]) == 0
    assert main(
        [
            "--workspace",
            str(workspace),
            "import",
            "--source",
            str(source),
            "--target",
            str(target),
        ]
    ) == 0
    assert main(["--workspace", str(workspace), "extract"]) == 0
    assert main(["--workspace", str(workspace), "align"]) == 0
    assert main(["--workspace", str(workspace), "package", "--all"]) == 0
    runtime_config = AppConfig.load()
    runtime_config.raw["workspace_root"] = str(workspace)
    project = Workspace.from_config(runtime_config).load_project(runtime_config)
    data = read_json(project.path.chapter_alignment_index)
    groups = [ChapterAlignment.from_dict(item) for item in data["groups"]]
    assert len(groups) == 2
    for index, group in enumerate(groups):
        result = agent_result_from_template(
            project, group.chapter_id, run_id=f"cli-run-{index}"
        )
        result["agent"]["name"] = "CLITestAgent"
        path = tmp_path / f"result_{group.chapter_id}.json"
        path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        assert main(
            [
                "--workspace",
                str(workspace),
                "ingest",
                "--chapter",
                group.chapter_id,
                "--file",
                str(path),
            ]
        ) == 0
    assert main(["--workspace", str(workspace), "validate", "--all"]) == 0
    assert main(["--workspace", str(workspace), "report", "--all"]) == 0
    assert main(["--workspace", str(workspace), "progress"]) == 0
    consolidated = read_json(project.path.reports_dir / "consolidated_report.json")
    assert consolidated["completion_status"] == "COMPLETE"
    assert consolidated["totals"]["chapters_verified"] == 2
    assert all(
        (project.path.task_file(group.chapter_id, "report.md")).exists()
        for group in groups
    )
    captured = capsys.readouterr()
    assert "chapter groups: 2" in captured.out
    assert "COMPLETE" in captured.out or "all chapter groups verified" in captured.out
