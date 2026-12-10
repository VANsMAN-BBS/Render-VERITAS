"""Stage 10 compatibility tests for the 78 historical Stage 8 issues."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from translation_audit.services.errors import ReportDatasetError
from translation_audit.services.report_dataset_service import ReportDatasetService
from translation_audit.services.runtime import RuntimeConfig

ROOT = Path(__file__).resolve().parents[1]
STAGE8_DATA = ROOT / "workspace" / "real_epub_test" / "stage8" / "data"
STAGE8_SCHEMA = ROOT / "schemas" / "stage8_issue.schema.json"


def test_all_78_stage8_issues_load_and_preserve_fields() -> None:
    raw = json.loads((STAGE8_DATA / "issues.json").read_text(encoding="utf-8"))
    dataset = ReportDatasetService(STAGE8_DATA, STAGE8_SCHEMA).load()

    assert len(dataset.issues) == 78
    assert dataset.metadata["issue_count"] == 78
    assert dataset.metadata["schema_valid"] is True
    assert dataset.metadata["dataset_dir_configured"] is True
    dumped_dataset = dataset.model_dump()
    assert dumped_dataset["classification_version"] == raw["classification_version"]
    assert dumped_dataset["human_verification"] == raw["human_verification"]

    by_id = {issue.issue_id: issue for issue in dataset.issues}
    assert len(by_id) == 78
    for original in raw["issues"]:
        issue = by_id[original["issue_id"]]
        dumped = issue.model_dump()
        missing_keys = set(original) - set(dumped)
        assert not missing_keys, f"{original['issue_id']} lost fields: {missing_keys}"
        for key in (
            "issue_id",
            "chapter_id",
            "severity",
            "confidence",
            "original_category",
            "normalized_category",
            "suggested_revision",
            "human_verification_status",
            "text_intervention_candidate",
            "related_issue_ids",
            "pattern_ids",
            "terminology_refs",
        ):
            assert dumped[key] == original[key]
        assert len(dumped["source_evidence"]) == len(original["source_evidence"])
        assert len(dumped["target_evidence"]) == len(original["target_evidence"])
        assert dumped["location"] == original["location"]

    # Historical aggregates must remain available without reinterpretation.
    assert len(dataset.patterns) == 8
    assert dataset.terminology["term_count"] == 17
    assert dataset.completeness["counts"]["omission_candidates"] == 15
    assert dataset.completeness["counts"]["addition_candidates"] == 3
    assert dataset.intervention["case_count"] == 14
    assert len(dataset.intervention["cases"]) == 14
    assert dataset.alignments
    assert dataset.source_run_id


def test_absent_and_intervention_evidence_is_retained() -> None:
    dataset = ReportDatasetService(STAGE8_DATA, STAGE8_SCHEMA).load()
    absent_count = sum(
        1
        for issue in dataset.issues
        for evidence in list(issue.source_evidence) + list(issue.target_evidence)
        if evidence.status == "ABSENT"
    )
    assert absent_count == 4
    flagged = [issue for issue in dataset.issues if issue.text_intervention_candidate]
    assert len(flagged) == 14
    assert all(issue.text_intervention_caveat for issue in flagged)
    assert any(issue.related_issue_ids for issue in dataset.issues)


def test_dataset_can_load_from_any_working_directory(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    dataset = ReportDatasetService(STAGE8_DATA, STAGE8_SCHEMA).load()
    assert len(dataset.issues) == 78


def test_runtime_without_dataset_is_rejected(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path / "data", api_token="token")
    with pytest.raises(ReportDatasetError):
        ReportDatasetService.from_runtime(config)
    with pytest.raises(ReportDatasetError):
        ReportDatasetService(tmp_path / "missing").load()


def test_invalid_historical_issue_fails_schema_validation(tmp_path: Path) -> None:
    dataset_dir = tmp_path / "dataset"
    dataset_dir.mkdir()
    (dataset_dir / "issues.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "generated_at": "2026-01-01T00:00:00Z",
                "issues": [{"issue_id": "ISS_BROKEN", "chapter_id": "CH001"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ReportDatasetError) as excinfo:
        ReportDatasetService(dataset_dir, STAGE8_SCHEMA).load()
    assert excinfo.value.details["error_count"] >= 1


def test_malformed_dataset_file_is_reported(tmp_path: Path) -> None:
    dataset_dir = tmp_path / "dataset"
    dataset_dir.mkdir()
    (dataset_dir / "issues.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ReportDatasetError):
        ReportDatasetService(dataset_dir, STAGE8_SCHEMA).load()
