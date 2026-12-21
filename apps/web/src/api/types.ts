export interface SessionResponse {
  token: string;
  csrf_token: string;
  api_version: string;
  origin_protection: string;
}

export interface Health {
  status: string;
  version: string;
  product_version?: string | null;
  data_dir_writable: boolean;
  app_db_ready: boolean;
  report_dataset_configured: boolean;
  project_count: number;
}

export interface FileRecord {
  side: string;
  original_filename: string;
  stored_filename: string;
  format: string;
  sha256: string;
  size_bytes: number;
  encoding?: string | null;
  imported_at: string;
}

export interface ExtractionSummary {
  side?: string;
  status?: string;
  format?: string;
  encoding?: string | null;
  chapter_count?: number;
  paragraph_count?: number;
  [key: string]: unknown;
}

export interface ChapterSummary {
  chapter_id: string;
  title: string;
  ordinal: number;
  paragraph_count: number;
  detection_method?: string;
  confidence?: number | null;
  [key: string]: unknown;
}

export interface Project {
  project_id: string;
  name: string;
  status: string;
  source_language?: string | null;
  target_language?: string | null;
  created_at: string;
  updated_at: string;
  last_used_at: string;
  files: FileRecord[];
  extraction: Record<string, ExtractionSummary>;
  runs?: Run[];
}

export interface ExtractionResponse {
  project_id: string;
  sides: Record<string, { status?: string; chapters?: ChapterSummary[]; summary?: ExtractionSummary } | null>;
}

export interface Provider {
  provider_id: string;
  name: string;
  provider_type: string;
  provider_kind: string;
  protocol: string;
  base_url: string;
  model: string;
  temperature: number;
  top_p?: number | null;
  max_output_tokens: number;
  timeout_seconds: number;
  input_cost_per_million?: number | null;
  output_cost_per_million?: number | null;
  enabled: boolean;
  has_api_key: boolean;
  created_at?: string | null;
  updated_at?: string | null;
  last_test_at?: string | null;
  last_test_status?: string | null;
  last_test_message?: string | null;
}

export interface ProviderModel {
  model_id: string;
  display_name?: string | null;
  protocols?: string[];
  context_window?: number | null;
  max_output_tokens?: number | null;
  capabilities?: Record<string, string>;
  limitations?: string[];
  source?: string;
}

export interface ProviderPreset {
  preset_id: string;
  name: string;
  provider_kind: string;
  description: string;
  base_url: string;
  default_protocol: string;
  protocols: string[];
  model_discovery: boolean;
  editable_base_url: boolean;
  requires_api_key: boolean;
  docs_url?: string | null;
  catalog_version: string;
  models: ProviderModel[];
  limitations: string[];
}

export interface ProviderPresets {
  schema_version: string;
  catalog_version: string;
  source_urls: string[];
  presets: ProviderPreset[];
}

export interface ProviderModelsResponse {
  provider_id: string;
  provider_kind: string;
  protocol: string;
  source: string;
  catalog_version: string;
  models: ProviderModel[];
  warning?: string | null;
}

export interface ProviderTestResult {
  ok: boolean;
  message: string;
  model?: string | null;
  latency_ms?: number | null;
  models_available: string[];
}

export interface ProviderUsage {
  usage: Record<string, { status: string; percent: number; resets_at?: string | null }>;
  raw: Record<string, unknown>;
}

export interface Prompt {
  prompt_id: string;
  version: string;
  name: string;
  description: string;
  template_sha256: string;
  categories: string[];
  status: string;
}

export interface Run {
  run_id: string;
  project_id: string;
  chapter_id: string;
  status: string;
  task_count: number;
  succeeded_tasks: number;
  partially_completed_tasks?: number;
  invalidated_tasks?: number;
  failed_tasks: number;
  validation_failures: number;
  issue_count: number;
  provider_id: string;
  provider_name?: string;
  model: string;
  prompt_id: string;
  prompt_version: string;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  report_path?: string | null;
  input_tokens?: number;
  output_tokens?: number;
  manifest?: Record<string, unknown>;
  error_message?: string | null;
}

export interface RunTask {
  task_id: string;
  run_id: string;
  chapter_id: string;
  window_id: string;
  status: string;
  attempt: number;
  source_paragraph_ids: string[];
  target_paragraph_ids: string[];
  input_hash: string;
  response_path?: string | null;
  validated_path?: string | null;
  error_message?: string | null;
  input_tokens: number;
  output_tokens: number;
  provider_model?: string | null;
  failure_stage?: string | null;
  failure_code?: string | null;
  failure_category?: string | null;
  retryable?: boolean | null;
  cancel_requested?: boolean;
  invalidated?: boolean;
  parent_task_id?: string | null;
  recovery?: Record<string, unknown>;
}

export interface MonitorPreviewMeta {
  attempt: number;
  content_length: number;
  complete: boolean;
  phase?: string | null;
  first_token_at?: string | null;
  updated_at?: string | null;
  path?: string | null;
}

export interface MonitorAttempt {
  attempt: number;
  attempt_id?: string | null;
  validation_result?: string | null;
  retry_decision?: string | null;
  retry_reason?: string | null;
  error_category?: string | null;
  output_truncated?: boolean;
  provider_finish_reason?: string | null;
  usage: Record<string, unknown>;
  cancelled: boolean;
  failure: Record<string, unknown>;
  recorded_at?: string | null;
  preview?: MonitorPreviewMeta | null;
}

export interface MonitorTask {
  task_id: string;
  chapter_id: string;
  window_id: string;
  status: string;
  attempt: number;
  max_attempts: number;
  worker?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  input_tokens: number;
  output_tokens: number;
  provider_model?: string | null;
  error_message?: string | null;
  failure_stage?: string | null;
  failure_code?: string | null;
  failure_category?: string | null;
  retryable?: boolean | null;
  cancel_requested: boolean;
  invalidated?: boolean;
  parent_task_id?: string | null;
  recovery?: Record<string, unknown>;
  response_path?: string | null;
  validated_path?: string | null;
  streaming: {
    used?: boolean;
    first_token_ms?: number | null;
    preview_path?: string | null;
  };
  structural_window?: {
    planner?: string;
    group_count?: number;
    alignment_group_start?: string | null;
    alignment_group_end?: string | null;
    groups_per_window?: number;
    admission?: string;
  } | null;
  partial?: boolean;
  accepted_issue_count?: number;
  rejected_issue_count?: number;
  validation_warnings?: Record<string, unknown>[];
  attempts: MonitorAttempt[];
}

export interface MonitorEvent {
  sequence: number;
  event_id: string;
  run_id: string;
  task_id?: string | null;
  event_type: string;
  message: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface MonitorResponse {
  schema_version: string;
  project_id: string;
  run_id: string;
  run: {
    run_id: string;
    chapter_id: string;
    status: string;
    provider_id: string;
    provider_name?: string;
    provider_type?: string;
    model: string;
    prompt_id: string;
    prompt_version: string;
    task_count: number;
    issue_count: number;
    input_tokens: number;
    output_tokens: number;
    created_at: string;
    started_at?: string | null;
    finished_at?: string | null;
    error_message?: string | null;
    report_path?: string | null;
    concurrency: number;
    cancellation?: Record<string, unknown> | null;
  };
  summary: {
    total_tasks: number;
    raw_total_tasks?: number;
    invalidated_tasks?: number;
    queued_tasks: number;
    active_tasks: number;
    succeeded_tasks: number;
    partially_completed_tasks?: number;
    failed_tasks: number;
    cancelled_tasks: number;
    configured_concurrency: number;
    actual_concurrency: number;
    peak_concurrency: number;
    input_tokens: number;
    output_tokens: number;
    elapsed_ms?: number | null;
  };
  tasks: MonitorTask[];
  events: MonitorEvent[];
  next_cursor: number;
  server_time: string;
}

export interface MonitorPreviewContent {
  content: string;
  content_length: number;
  complete: boolean;
  phase?: string | null;
  first_token_at?: string | null;
  updated_at?: string | null;
}

export interface MonitorTaskDetail {
  schema_version: string;
  project_id: string;
  run_id: string;
  task: Record<string, unknown>;
  request: Record<string, unknown>;
  attempts: {
    attempt: number;
    preview: MonitorPreviewContent;
    raw_response: Record<string, unknown> | null;
    error: Record<string, unknown> | null;
    validation_failure: Record<string, unknown> | null;
    repairs: {
      repair_index: number;
      response: Record<string, unknown> | null;
      preview: MonitorPreviewContent | null;
    }[];
  }[];
  validated_result: Record<string, unknown> | null;
  server_time: string;
}

export interface RunEstimate {
  chapter_id: string;
  source_chapter_id: string;
  target_chapter_id: string;
  task_count: number;
  source_paragraph_count: number;
  target_paragraph_count: number;
  alignment_group_count: number;
  estimated_input_tokens: number;
  tasks: { task_id: string; window_id: string; estimated_input_tokens: number }[];
  v2_shadow_coverage: Record<string, unknown>;
}

export interface Evidence {
  paragraph_id?: string | null;
  quote?: string | null;
  status?: string;
  text?: string | null;
  side?: string;
  locator?: Record<string, unknown>;
  absence?: Record<string, unknown>;
}

export interface ContextParagraph {
  paragraph_id: string;
  text: string;
  node_type?: string | null;
  role?: "anchor" | "before" | "after" | string;
}

export interface ContextSide {
  status: string;
  chapter_id?: string | null;
  paragraphs?: ContextParagraph[];
  anchor_paragraph_ids?: string[];
  checked_paragraph_ids?: string[];
  note?: string;
}

export interface IssueContext {
  schema_version: string;
  status: string;
  window?: { before?: number; after?: number };
  alignment_id?: string | null;
  source?: ContextSide;
  target?: ContextSide;
  binding?: Record<string, unknown>;
}

export interface Issue {
  issue_id: string;
  chapter_id: string;
  severity: number;
  confidence: number;
  normalized_category?: string;
  normalized_subtype?: string;
  original_category?: string;
  original_subtype?: string;
  description?: string;
  semantic_difference?: string;
  explanation?: string;
  suggested_revision?: string | null;
  source_evidence?: Evidence[];
  target_evidence?: Evidence[];
  location?: Record<string, unknown>;
  human_verification_status?: string;
  ai_verification_status?: string;
  language_status?: string | null;
  context_evidence?: IssueContext;
  tags?: string[];
  text_intervention_candidate?: boolean;
  model_severity?: number;
  calibrated_severity?: number;
  severity_basis?: string[];
  impact_dimensions?: Record<string, { level?: string; evidence?: string[] }>;
  risk_flags?: string[];
  review_status?: string;
  enrichment_status?: string;
  severity_calibration_version?: string;
  political_integrity?: {
    version?: string;
    risk_flags?: string[];
    concepts?: Array<Record<string, unknown>>;
    entities?: Array<Record<string, unknown>>;
    actors?: Array<Record<string, unknown>>;
    severity_floor?: number;
    severity_basis?: string[];
    review_required?: boolean;
  };
}

export interface ReportDataset {
  schema_version: string;
  generated_at: string;
  source_run_id?: string | null;
  human_verification: string;
  issues: Issue[];
  metadata: Record<string, unknown>;
}

export interface ReviewBatchSummary {
  batch_id: string;
  project_id: string;
  project_name?: string | null;
  status?: string | null;
  phase?: string | null;
  chapter_count?: number;
  run_count?: number;
  run_ids?: string[];
  task_total?: number;
  task_succeeded?: number;
  task_partially_completed?: number;
  task_failed?: number;
  task_cancelled?: number;
  issue_count?: number;
  error_summary?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ApiErrorPayload {
  error?: {
    code?: string;
    message?: string;
    details?: unknown;
  };
  code?: string;
  message?: string;
  details?: unknown;
}

// ---------------------------------------------------------------------------
// Stage 16F-pre Phase C/D/E recovery review types

export interface RecoveryCapability {
  project_id: string;
  read_only: boolean;
  write_enabled: boolean;
  recovery_enabled?: boolean;
  changeset_enabled?: boolean;
  approval_enabled?: boolean;
  apply_enabled: boolean;
  undo_enabled: boolean;
  protected: boolean;
  test_project: boolean;
  reason: string;
}

export interface ScanRecord {
  scan_id: string;
  project_id: string;
  snapshot_id: string;
  semantic_snapshot_hash: string;
  input_digest: string;
  scanner_version: string;
  rule_set_version: string;
  overlay_version: number;
  extraction_set_id: string;
  source_extraction_version_id: string;
  target_extraction_version_id: string;
  created_at: string;
  anomaly_count: number;
  scan_status: string;
  window_count?: number;
  imported_anomaly_count?: number;
  validity?: { valid: boolean; differences: string[] };
  metadata?: Record<string, unknown>;
}

export interface ScanListResponse {
  scans: ScanRecord[];
  total: number;
  limit: number;
  offset: number;
}

export interface RecoveryAnomaly {
  anomaly_id: string;
  scan_id: string;
  project_id: string;
  snapshot_id: string;
  chapter_id?: string | null;
  chapter_mapping_id?: string | null;
  anomaly_type: string;
  severity_class: string;
  classification: string;
  confidence: number;
  related_alignment_ids: string[];
  source_paragraph_ids: string[];
  target_paragraph_ids: string[];
  left_context_ids: string[];
  right_context_ids: string[];
  evidence: Record<string, unknown>;
  context_reference: Record<string, unknown>;
  protected_manual_relations: string[];
  manual_protected: boolean;
  lifecycle_status: string;
  [key: string]: unknown;
}

export interface AnomalyListResponse {
  anomalies: RecoveryAnomaly[];
  total: number;
  limit: number;
  offset: number;
}

export interface AnomalyWindow {
  window_id: string;
  scan_id: string;
  project_id: string;
  snapshot_id: string;
  chapter_id?: string | null;
  chapter_mapping_id?: string | null;
  member_anomaly_ids: string[];
  source_paragraph_range: {
    ids: string[];
    min_ordinal: number | null;
    max_ordinal: number | null;
    chapter_ids: string[];
  };
  target_paragraph_range: {
    ids: string[];
    min_ordinal: number | null;
    max_ordinal: number | null;
    chapter_ids: string[];
  };
  related_alignment_ids: string[];
  context_window: Record<string, string[]>;
  primary_anomaly_type: string;
  classification: string;
  lifecycle_status: string;
  protected_manual_relations: string[];
  grouping_version: string;
  group_fingerprint: string;
  created_at: string;
  updated_at: string;
  anomalies: RecoveryAnomaly[];
  validity?: { valid: boolean; differences: string[] };
  scan_provenance?: Record<string, unknown>;
  history?: RecoveryLifecycleEvent[];
  members?: Record<string, unknown>[];
  [key: string]: unknown;
}

export interface WindowListResponse {
  windows: AnomalyWindow[];
  total: number;
  limit: number;
  offset: number;
}

export interface RecoveryLifecycleEvent {
  event_id: string;
  entity_type: string;
  entity_id: string;
  window_id?: string | null;
  from_status?: string | null;
  to_status: string;
  actor_type: string;
  actor_id: string;
  reason: string;
  created_at: string;
  details?: Record<string, unknown>;
}

export interface AlignmentParagraph {
  paragraph_id: string;
  text: string;
  node_type?: string;
  ordinal?: number;
}

export interface AlignmentRelation {
  alignment_id: string;
  relation_type: string;
  status: string;
  origin: string;
  confidence: number;
  locked: boolean;
  method?: string;
  rationale?: string | null;
  source_paragraphs: AlignmentParagraph[];
  target_paragraphs: AlignmentParagraph[];
}

export interface AlignmentViewResponse {
  project_id: string;
  chapter_id: string;
  chapter: {
    chapter_id: string;
    source_chapter_ids: string[];
    target_chapter_ids: string[];
    source_title?: string;
    target_title?: string;
    [key: string]: unknown;
  };
  relations: AlignmentRelation[];
  total: number;
}

export interface RecoveryRelation {
  alignment_id?: string | null;
  source_paragraph_ids: string[];
  target_paragraph_ids: string[];
  status?: string | null;
  confidence?: number | null;
  origin?: string | null;
  locked?: boolean | null;
  rationale?: string | null;
}

export interface RecoverySuggestion {
  suggestion_id: string;
  task_id: string;
  window_id: string;
  attempt_id: string;
  hypothesis_type: string;
  suggestion_json?: Record<string, unknown>;
  suggestion: {
    suggestion_id: string;
    hypothesis_type: string;
    current_relations: RecoveryRelation[];
    proposed_relations: RecoveryRelation[];
    affected_source_paragraph_ids: string[];
    affected_target_paragraph_ids: string[];
    preserved_relations: RecoveryRelation[];
    unresolved_relations: RecoveryRelation[];
    evidence: { observation: string; paragraph_ids?: string[]; alignment_ids?: string[] }[];
    reasoning: string;
    confidence: number;
    alternative_explanations: string[];
    limitations: string[];
  };
  schema_valid: boolean;
  program_valid: boolean;
  structural_validity: string;
  semantic_confidence: number;
  status: string;
  validation_errors: string[];
  warnings: string[];
  is_test_fixture: boolean;
  created_at: string;
}

export interface RecoveryCandidate {
  candidate_id: string;
  task_id: string;
  window_id: string;
  direction: string;
  rank: number;
  source_ids: string[];
  target_ids: string[];
  score: number;
  basis: Record<string, unknown>;
}

export interface RecoveryAttempt {
  attempt_id: string;
  task_id: string;
  attempt_number: number;
  provider_id: string;
  model_id: string;
  request_timestamp: string;
  response_timestamp?: string | null;
  validation_status: string;
  validation_errors: string[];
  usage_available: boolean;
  is_test_fixture: boolean;
  attempt_path?: string | null;
  response_path?: string | null;
  raw_response?: Record<string, unknown> | null;
}

export interface RecoveryTask {
  task_id: string;
  project_id: string;
  window_id: string;
  scan_id: string;
  snapshot_id: string;
  search_level: string;
  task_status: string;
  prompt_id: string;
  prompt_version: string;
  provider_id: string;
  model_id: string;
  attempt_count: number;
  suggestion_count: number;
  acceptable_suggestion_count: number;
  candidate_summary: {
    count?: number;
    by_direction?: Record<string, number>;
    top?: Record<string, unknown>[];
  };
  budget: Record<string, unknown>;
  input_hash: string;
  created_at: string;
  completed_at?: string | null;
  is_test_fixture: boolean;
  validity?: { valid: boolean; differences: string[] };
}

export interface RecoveryTaskListResponse {
  tasks: RecoveryTask[];
  total: number;
}

export interface RecoveryChangeItem {
  change_type?: string | null;
  before_relations: RecoveryRelation[];
  after_relations: RecoveryRelation[];
  affected_source_paragraph_ids: string[];
  affected_target_paragraph_ids: string[];
  preserved_relations: RecoveryRelation[];
  reason: string;
  originating_suggestion_id?: string | null;
}

export interface RecoveryChangeSet {
  changeset_id: string;
  project_id: string;
  snapshot_id: string;
  semantic_snapshot_hash: string;
  input_digest: string;
  scan_id?: string | null;
  window_id?: string | null;
  recovery_search_task_id?: string | null;
  suggestion_id: string;
  chapter_id: string;
  chapter_mapping_id?: string | null;
  change_type: string;
  expected_overlay_version: number;
  changes: RecoveryChangeItem[];
  affected_paragraph_ids: string[];
  affected_alignment_ids: string[];
  status: string;
  reason: string;
  created_at: string;
  updated_at: string;
  validated_at?: string | null;
  approved_at?: string | null;
  applied_at?: string | null;
  undone_at?: string | null;
  approved_by?: string | null;
  applied_by?: string | null;
  undone_by?: string | null;
  validation_result: {
    valid?: boolean;
    stale?: boolean;
    errors?: string[];
    warnings?: string[];
    conflicts?: Record<string, unknown>[];
    composed_relations?: RecoveryRelation[];
    affected_paragraph_ids?: string[];
    affected_alignment_ids?: string[];
    pre_scan?: Record<string, unknown>;
    validated_at?: string;
  };
  apply_record: Record<string, unknown>;
  undo_record: Record<string, unknown>;
  events: RecoveryChangeSetEvent[];
  conflicts: Record<string, unknown>[];
  operations?: RecoveryOperation[];
  is_test_fixture: boolean;
}

export interface RecoveryChangeSetEvent {
  event_id: string;
  changeset_id: string;
  from_status?: string | null;
  to_status: string;
  actor_type: string;
  actor_id: string;
  reason: string;
  created_at: string;
  details: Record<string, unknown>;
}

export interface RecoveryOperation {
  operation_id: string;
  operation_type: string;
  overlay_version_before: number;
  overlay_version_after: number;
  overlay_sha256_before?: string | null;
  overlay_sha256_after?: string | null;
  before_overlay: Record<string, unknown>;
  after_overlay: Record<string, unknown>;
  scan: Record<string, unknown>;
  actor_id: string;
  reason: string;
  created_at: string;
}

export interface RecoveryChangeSetListResponse {
  changesets: RecoveryChangeSet[];
  total: number;
  limit: number;
  offset: number;
}
