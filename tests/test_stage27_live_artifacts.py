"""Stage 27 live-run artifact invariants.

These tests never call a Provider. They validate the archived result of the
authorized CH021 live run. If the artifacts are absent, the tests skip.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STAGE27 = ROOT / "artifacts" / "stage27"
ANALYSIS = STAGE27 / "live_run_analysis.json"
REPORT = STAGE27 / "live_run_report_dataset.json"


@pytest.mark.skipif(not ANALYSIS.is_file(), reason="Stage 27 live artifacts are not available")
def test_live_run_recovery_usage_and_duplicates() -> None:
    analysis = json.loads(ANALYSIS.read_text(encoding="utf-8"))
    summary = analysis["summary"]
    assert analysis["run_id"] == "RUN_4c09d75d4e6647af"
    assert analysis["run"]["status"] == "COMPLETED_WITH_ERRORS"
    assert summary["task_count"] == 36
    assert summary["original_task_count"] == 24
    assert summary["recovery_child_count"] == 12
    assert summary["statuses"] == {
        "SUCCEEDED": 24,
        "PARTIALLY_COMPLETED": 11,
        "FAILED": 1,
    }
    assert summary["truncation_events"] >= 1
    assert summary["split_events"] == 6
    assert summary["duplicate_issue_signatures"] == 0
    assert summary["reasoning_tokens"] + summary["visible_output_tokens_known"] == summary[
        "output_tokens"
    ]
    assert summary["reasoning_unknown_tasks"] == []
    split = analysis["truncation"]["split_parents"]
    assert len(split) == 6
    assert any(item["failed_children"] for item in split.values())
    assert any(item["partial_children"] for item in split.values())
    assert all(
        item["children"] for item in split.values()
    )


@pytest.mark.skipif(not REPORT.is_file(), reason="Stage 27 live report is not available")
def test_live_issues_have_calibration_and_no_automatic_five() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    issues = report["issues"]
    assert len(issues) == 130
    upgraded = 0
    for issue in issues:
        assert 1 <= int(issue["severity"]) <= 5
        assert 0.0 <= float(issue["confidence"]) <= 1.0
        assert "model_severity" in issue
        assert "calibrated_severity" in issue
        assert "impact_dimensions" in issue
        assert "risk_flags" in issue
        assert issue["severity_calibration_version"] == "IMPACT_CALIBRATION_V1"
        if int(issue["calibrated_severity"]) > int(issue["model_severity"]):
            upgraded += 1
        if int(issue["model_severity"]) < 5:
            assert int(issue["calibrated_severity"]) <= 4
    assert upgraded >= 1
