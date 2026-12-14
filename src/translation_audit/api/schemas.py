"""Pydantic DTOs for the local FastAPI service."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..services.concurrency import DEFAULT_CONCURRENCY, MAX_CONCURRENCY, MIN_CONCURRENCY

CONCURRENCY_FIELD = Field(
    default=DEFAULT_CONCURRENCY,
    ge=MIN_CONCURRENCY,
    le=MAX_CONCURRENCY,
    strict=True,
)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source_language: str | None = None
    target_language: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    source_language: str | None = None
    target_language: str | None = None


class AnomalyWindowStatusRequest(BaseModel):
    status: str = Field(min_length=1, max_length=32)
    reason: str = Field(min_length=1, max_length=2000)
    actor_id: str | None = Field(default=None, max_length=200)


class RecoveryTaskCreateRequest(BaseModel):
    window_id: str = Field(min_length=1, max_length=200)
    search_level: str = Field(default="L1", min_length=1, max_length=8)
    provider_id: str = Field(default="TEST_FIXTURE", min_length=1, max_length=200)
    model_id: str = Field(default="local-recovery-fixture", min_length=1, max_length=200)
    escalation_reason: str | None = Field(default=None, max_length=2000)
    parent_task_id: str | None = Field(default=None, max_length=200)
    is_test_fixture: bool = True
    max_attempts: int = Field(default=1, ge=1, le=5)
    max_output_tokens: int | None = Field(default=4096, ge=128, le=32768)


class RecoveryTaskRunRequest(BaseModel):
    fixture_scenario: str = Field(
        default="insufficient_evidence", min_length=1, max_length=100
    )
    fixture_response: dict[str, Any] | None = None


class RecoveryRealRunRequest(BaseModel):
    authorized: bool = False
    reason: str = Field(min_length=1, max_length=2000)
    actor_id: str = Field(default="LOCAL_USER", min_length=1, max_length=200)


class RecoverySuggestionReviewRequest(BaseModel):
    action: str = Field(min_length=1, max_length=20)
    reason: str = Field(default="", max_length=2000)
    actor_id: str = Field(default="LOCAL_USER", min_length=1, max_length=200)
    revised_suggestion: dict[str, Any] | None = None


class RecoveryChangesetCreateRequest(BaseModel):
    change_type: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=1, max_length=2000)
    changes: list[dict[str, Any]] = Field(min_length=1)
    scan_id: str | None = Field(default=None, max_length=200)
    window_id: str | None = Field(default=None, max_length=200)
    recovery_search_task_id: str | None = Field(default=None, max_length=200)
    suggestion_id: str | None = Field(default=None, max_length=200)
    expected_snapshot_id: str | None = Field(default=None, max_length=200)
    expected_overlay_version: int | None = Field(default=None, ge=0)
    chapter_id: str | None = Field(default=None, max_length=200)
    is_test_fixture: bool = True


class RecoveryChangesetDecisionRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)
    actor_id: str = Field(default="LOCAL_USER", min_length=1, max_length=200)
    authorized: bool = False


class FileResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    side: str
    original_filename: str
    stored_filename: str
    format: str
    sha256: str
    size_bytes: int
    encoding: str | None = None
    imported_at: str


class ProjectResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    project_id: str
    name: str
    status: str
    source_language: str | None = None
    target_language: str | None = None
    created_at: str
    updated_at: str
    last_used_at: str
    files: list[FileResponse] = Field(default_factory=list)
    extraction: dict[str, Any] = Field(default_factory=dict)
    runs: list[dict[str, Any]] = Field(default_factory=list)


class ExtractionRequest(BaseModel):
    side: str | None = None
    encoding: str | None = None
    chapter_separator: str | None = None
    paragraph_separator: str | None = None


class ExtractionResponse(BaseModel):
    project_id: str
    sides: dict[str, Any]


class HealthResponse(BaseModel):
    status: str
    version: str
    product_version: str | None = None
    data_dir_writable: bool
    app_db_ready: bool
    report_dataset_configured: bool
    project_count: int = 0
    api_build: str = "unknown"
    service_started_at: str | None = None


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody


class DeleteResponse(BaseModel):
    deleted: bool
    project_id: str


class ProviderResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    provider_id: str
    name: str
    provider_type: str
    provider_kind: str = "CUSTOM_OPENAI"
    protocol: str = "OPENAI_CHAT"
    base_url: str
    model: str
    temperature: float
    top_p: float | None = None
    max_output_tokens: int
    timeout_seconds: float
    input_cost_per_million: float | None = None
    output_cost_per_million: float | None = None
    enabled: bool = True
    has_api_key: bool = False
    created_at: str | None = None
    updated_at: str | None = None
    last_test_at: str | None = None
    last_test_status: str | None = None
    last_test_message: str | None = None


class ProviderModelResponse(BaseModel):
    model_id: str
    display_name: str | None = None
    protocols: list[str] = Field(default_factory=list)
    context_window: int | None = None
    max_output_tokens: int | None = None
    capabilities: dict[str, str] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    source: str = "CATALOG"


class ProviderModelsResponse(BaseModel):
    provider_id: str
    provider_kind: str
    protocol: str
    source: str
    catalog_version: str
    models: list[ProviderModelResponse] = Field(default_factory=list)
    warning: str | None = None


class ProviderPresetResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    preset_id: str
    name: str
    provider_kind: str
    description: str = ""
    base_url: str
    default_protocol: str
    protocols: list[str] = Field(default_factory=list)
    model_discovery: bool = True
    editable_base_url: bool = True
    requires_api_key: bool = True
    docs_url: str | None = None
    catalog_version: str = ""
    models: list[ProviderModelResponse] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ProviderPresetsResponse(BaseModel):
    schema_version: str
    catalog_version: str
    source_urls: list[str] = Field(default_factory=list)
    presets: list[ProviderPresetResponse] = Field(default_factory=list)


class ProviderUsageMeterResponse(BaseModel):
    status: str
    percent: int = 0
    resets_at: str | None = None


class ProviderUsageResponse(BaseModel):
    usage: dict[str, ProviderUsageMeterResponse] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)


class ProviderTestResponse(BaseModel):
    ok: bool
    message: str
    model: str | None = None
    latency_ms: float | None = None
    models_available: list[str] = Field(default_factory=list)


class PromptResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    prompt_id: str
    version: str
    name: str
    description: str = ""
    template_file: str
    output_schema: str = ""
    categories: list[str] = Field(default_factory=list)
    created_at: str = ""
    status: str = "ACTIVE"
    template_sha256: str
    template_text: str | None = None


class RunCreateRequest(BaseModel):
    chapter_id: str = Field(min_length=1, max_length=64)
    provider_id: str = Field(min_length=1, max_length=64)
    prompt_id: str = "translation_audit.chapter_audit"
    prompt_version: str = "1.3.0"
    max_task_tokens: int = Field(default=12_000, ge=500, le=1_000_000)
    concurrency: int = CONCURRENCY_FIELD


class RunEstimateRequest(BaseModel):
    chapter_id: str = Field(min_length=1, max_length=64)
    prompt_id: str = "translation_audit.chapter_audit"
    prompt_version: str = "1.3.0"
    max_task_tokens: int = Field(default=12_000, ge=500, le=1_000_000)


class RunEstimateResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    chapter_id: str
    source_chapter_id: str
    target_chapter_id: str
    task_count: int
    source_paragraph_count: int
    target_paragraph_count: int
    alignment_group_count: int
    estimated_input_tokens: int
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    v2_shadow_coverage: dict[str, Any] = Field(default_factory=dict)


class RunResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    project_id: str
    chapter_id: str
    status: str
    task_count: int
    succeeded_tasks: int = 0
    failed_tasks: int = 0
    validation_failures: int = 0
    issue_count: int = 0
    provider_id: str
    model: str
    prompt_id: str
    prompt_version: str
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    report_path: str | None = None


class TaskResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    task_id: str
    run_id: str
    chapter_id: str
    window_id: str
    status: str
    attempt: int = 0
    source_paragraph_ids: list[str] = Field(default_factory=list)
    target_paragraph_ids: list[str] = Field(default_factory=list)
    input_hash: str
    response_path: str | None = None
    validated_path: str | None = None
    error_message: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    provider_model: str | None = None
    failure_stage: str | None = None
    failure_code: str | None = None
    retryable: bool | None = None
    cancel_requested: bool = False


class RunListResponse(BaseModel):
    runs: list[RunResponse]


class TaskListResponse(BaseModel):
    tasks: list[TaskResponse]


class ProviderDeleteResponse(BaseModel):
    deleted: bool
    provider_id: str


class AiAlignmentPlanRequest(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    prompt_id: str = "translation_audit.alignment"
    prompt_version: str = "1.0.0"
    max_task_tokens: int = Field(default=12_000, ge=500, le=1_000_000)
    confidence_threshold: float = Field(default=0.62, ge=0.0, le=1.0)
    groups_per_window: int = Field(default=2, ge=1, le=8)
    max_candidate_characters: int = Field(default=2_500, ge=200, le=50_000)


class AiAlignmentRunRequest(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    task_ids: list[str] | None = None
    prompt_id: str = "translation_audit.alignment"
    prompt_version: str = "1.0.0"
    max_attempts: int = Field(default=2, ge=1, le=10)
    concurrency: int = CONCURRENCY_FIELD


class AiAlignmentRetryRequest(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    prompt_id: str = "translation_audit.alignment"
    prompt_version: str = "1.0.0"
    max_attempts: int = Field(default=2, ge=1, le=10)
    concurrency: int = CONCURRENCY_FIELD


class AlignmentManualChangeRequest(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    chapter_id: str = Field(min_length=1, max_length=64)
    alignment_id: str | None = None
    source_paragraph_ids: list[str] = Field(default_factory=list)
    target_paragraph_ids: list[str] = Field(default_factory=list)
    status: str = "HIGH"
    note: str = ""
    allow_cross_chapter: bool = False


class AlignmentRealignRequest(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    chapter_ids: list[str] | None = None
    alignment_ids: list[str] | None = None
    source_paragraph_ids: list[str] | None = None
    target_paragraph_ids: list[str] | None = None
    include_unresolved: bool = False
    include_low_confidence: bool = False
    confidence_threshold: float = Field(default=0.62, ge=0.0, le=1.0)
    max_candidates_per_task: int = Field(default=2, ge=1, le=100)
    prompt_id: str = "translation_audit.alignment"
    prompt_version: str = "1.0.0"


class AlignmentRealignRunRequest(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    task_ids: list[str] | None = None
    prompt_id: str = "translation_audit.alignment"
    prompt_version: str = "1.0.0"
    max_attempts: int = Field(default=2, ge=1, le=10)
    concurrency: int = CONCURRENCY_FIELD


class AlignmentSuggestionActionRequest(BaseModel):
    alignment_ids: list[str] | None = None


class ReviewBatchCreateRequest(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    chapter_ids: list[str] | None = None
    prompt_id: str = "translation_audit.chapter_audit"
    prompt_version: str = "1.3.0"
    max_task_tokens: int = Field(default=12_000, ge=500, le=1_000_000)
    concurrency: int = CONCURRENCY_FIELD


class ReviewBatchEstimateRequest(BaseModel):
    chapter_ids: list[str] | None = None
    prompt_id: str = "translation_audit.chapter_audit"
    prompt_version: str = "1.3.0"
    max_task_tokens: int = Field(default=12_000, ge=500, le=1_000_000)
