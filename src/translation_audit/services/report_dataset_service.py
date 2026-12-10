"""Stage 8 historical-report adapter for the unified ReportDataset DTO."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field

from ..config import AppConfig
from .errors import ReportDatasetError


class ReportEvidence(BaseModel):
    model_config = ConfigDict(extra="allow")
    evidence_id: str | None = None
    side: str | None = None
    status: str | None = None
    paragraph_id: str | None = None
    block_id: str | None = None
    region: str | None = None
    text: str | None = None
    quote: str | None = None
    locator: dict[str, Any] = Field(default_factory=dict)
    checked_paragraph_ids: list[str] = Field(default_factory=list)
    checked_target_paragraphs: list[dict[str, Any]] = Field(default_factory=list)


class ReportIssue(BaseModel):
    model_config = ConfigDict(extra="allow")
    issue_id: str
    task_id: str | None = None
    chapter_id: str
    source_chapter_id: str | None = None
    target_chapter_id: str | None = None
    original_category: str | None = None
    original_subtype: str | None = None
    normalized_category: str | None = None
    normalized_subtype: str | None = None
    mapping_basis: str | None = None
    mapping_confidence: float | None = None
    severity: int
    confidence: float
    description: str = ""
    semantic_difference: str = ""
    explanation: str = ""
    reference_revision: str | None = None
    suggested_revision: str | None = None
    source_evidence: list[ReportEvidence] = Field(default_factory=list)
    target_evidence: list[ReportEvidence] = Field(default_factory=list)
    context_evidence: dict[str, Any] = Field(default_factory=dict)
    alignment_refs: list[dict[str, Any]] = Field(default_factory=list)
    intent_assessment: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    ai_verification_status: str | None = None
    ai_verification: dict[str, Any] = Field(default_factory=dict)
    human_verification_status: str = "NOT_REVIEWED"
    human_verdict: str | None = None
    human_severity: int | None = None
    human_correction_verdict: str | None = None
    human_verification_note: str = "Human verification: Not performed"
    completeness_flags: list[str] = Field(default_factory=list)
    text_intervention_candidate: bool = False
    text_intervention_evidence_level: str | None = None
    text_intervention_caveat: str | None = None
    related_issue_ids: list[str] = Field(default_factory=list)
    pattern_ids: list[str] = Field(default_factory=list)
    terminology_refs: list[str] = Field(default_factory=list)
    location: dict[str, Any] = Field(default_factory=dict)
    checked_target_paragraphs: list[dict[str, Any]] = Field(default_factory=list)
    context_evidence: dict[str, Any] = Field(default_factory=dict)
    language_status: str | None = None


class ReportDataset(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: str
    generated_at: str
    source_run_id: str | None = None
    human_verification: str = "Not performed"
    issues: list[ReportIssue]
    patterns: list[dict[str, Any]] = Field(default_factory=list)
    terminology: dict[str, Any] = Field(default_factory=dict)
    completeness: dict[str, Any] = Field(default_factory=dict)
    intervention: dict[str, Any] = Field(default_factory=dict)
    alignments: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReportDatasetService:
    def __init__(self, data_dir: str | Path, schema_path: str | Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        if schema_path:
            self.schema_path = Path(schema_path)
        else:
            try:
                self.schema_path = AppConfig.load().schema_dir / "stage8_issue.schema.json"
            except Exception:
                self.schema_path = (
                    Path(__file__).resolve().parents[3]
                    / "schemas"
                    / "stage8_issue.schema.json"
                )

    @classmethod
    def from_runtime(cls, runtime, schema_path: str | Path | None = None) -> "ReportDatasetService":
        if not runtime.stage8_data_dir:
            raise ReportDatasetError(
                "no historical report dataset is configured; set "
                "TRANSLATION_AUDIT_STAGE8_DATA_DIR"
            )
        return cls(runtime.stage8_data_dir, schema_path)

    def _read(self, name: str, default: Any = None) -> Any:
        path = self.data_dir / name
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ReportDatasetError(
                f"cannot read historical dataset file {name}: {exc}"
            ) from exc

    def load(self) -> ReportDataset:
        issues_payload = self._read("issues.json")
        if not isinstance(issues_payload, dict) or "issues" not in issues_payload:
            raise ReportDatasetError(
                f"issues.json not found or invalid under configured dataset: {self.data_dir.name}"
            )
        if not self.schema_path.exists():
            raise ReportDatasetError(
                f"Stage 8 issue schema not found: {self.schema_path.name}"
            )
        schema = json.loads(self.schema_path.read_text(encoding="utf-8"))
        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(issues_payload), key=lambda error: list(error.path))
        if errors:
            raise ReportDatasetError(
                "historical issue dataset failed schema validation",
                details={
                    "error_count": len(errors),
                    "errors": [
                        {
                            "path": "/".join(str(part) for part in error.path),
                            "message": error.message,
                        }
                        for error in errors[:20]
                    ],
                },
            )
        audit_manifest = self._read("audit_manifest.json", {}) or {}
        alignments_payload = self._read("alignments.json", {}) or {}
        issues = [ReportIssue.model_validate(item) for item in issues_payload["issues"]]
        dataset_payload = dict(issues_payload)
        dataset_payload["issues"] = issues
        dataset_payload["patterns"] = list(
            self._read("patterns.json", {}).get("patterns", [])
        )
        dataset_payload["terminology"] = self._read("terminology.json", {}) or {}
        dataset_payload["completeness"] = self._read("completeness.json", {}) or {}
        dataset_payload["intervention"] = self._read("intervention.json", {}) or {}
        dataset_payload["alignments"] = list(
            alignments_payload.get("alignments", [])
        )
        dataset_payload["source_run_id"] = audit_manifest.get("source_stage7_run_id")
        dataset_payload.setdefault(
            "human_verification",
            issues_payload.get("human_verification", "Not performed"),
        )
        dataset_payload["metadata"] = {
            "dataset_name": "Stage 8 historical dataset",
            "dataset_dir_configured": True,
            "issue_count": len(issues),
            "schema_valid": True,
            "schema_path": self.schema_path.name,
            "files_present": {
                name: (self.data_dir / name).exists()
                for name in (
                    "issues.json",
                    "alignments.json",
                    "patterns.json",
                    "terminology.json",
                    "completeness.json",
                    "intervention.json",
                    "audit_manifest.json",
                )
            },
        }
        dataset = ReportDataset.model_validate(dataset_payload)
        return dataset

    def to_dict(self) -> dict[str, Any]:
        return self.load().model_dump()


__all__ = [
    "ReportDataset",
    "ReportDatasetService",
    "ReportEvidence",
    "ReportIssue",
]
