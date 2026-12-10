import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { RecoveryReviewPage } from "../pages/RecoveryReview";
import { clearSessionForTests } from "../api/client";

const session = { token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" };

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

const scan = {
  scan_id: "SCAN_1",
  project_id: "PRJ_TEST",
  snapshot_id: "ALSNAP_1",
  semantic_snapshot_hash: "SEMHASH",
  input_digest: "DIGEST",
  scanner_version: "1.0.0",
  rule_set_version: "RULES",
  overlay_version: 5,
  extraction_set_id: "EXS_1",
  source_extraction_version_id: "EXV_S_1",
  target_extraction_version_id: "EXV_T_1",
  created_at: "2026-12-08T00:00:00Z",
  anomaly_count: 4,
  scan_status: "VERIFIED",
  window_count: 1,
  validity: { valid: true, differences: [] },
};

const anomalies = [
  { anomaly_id: "ANOM_1", scan_id: "SCAN_1", project_id: "PRJ_TEST", snapshot_id: "ALSNAP_1", chapter_id: "CH025", anomaly_type: "CASCADE_SUSPICION", severity_class: "MEDIUM", classification: "STRUCTURAL_SUSPICION", confidence: 0.55, related_alignment_ids: ["A1"], source_paragraph_ids: ["S_CH025_P1"], target_paragraph_ids: ["T_CH025_P1"], left_context_ids: [], right_context_ids: [], evidence: {}, context_reference: {}, protected_manual_relations: [], manual_protected: false, lifecycle_status: "OPEN" },
  { anomaly_id: "ANOM_2", scan_id: "SCAN_1", project_id: "PRJ_TEST", snapshot_id: "ALSNAP_1", chapter_id: "CH025", anomaly_type: "EXPECTED_UNRESOLVED", severity_class: "INFO", classification: "EXPECTED_UNRESOLVED", confidence: 1, related_alignment_ids: [], source_paragraph_ids: [], target_paragraph_ids: [], left_context_ids: [], right_context_ids: [], evidence: {}, context_reference: {}, protected_manual_relations: [], manual_protected: false, lifecycle_status: "NEW" },
];

const window = {
  window_id: "AWIN_1",
  scan_id: "SCAN_1",
  project_id: "PRJ_TEST",
  snapshot_id: "ALSNAP_1",
  chapter_id: "CH025",
  chapter_mapping_id: "CM_025",
  member_anomaly_ids: ["ANOM_1"],
  source_paragraph_range: { ids: ["S_CH025_P1"], min_ordinal: 1, max_ordinal: 1, chapter_ids: ["S_CH025"] },
  target_paragraph_range: { ids: ["T_CH025_P1"], min_ordinal: 1, max_ordinal: 1, chapter_ids: ["T_CH025"] },
  related_alignment_ids: ["A1"],
  context_window: {},
  primary_anomaly_type: "CASCADE_SUSPICION",
  classification: "STRUCTURAL_SUSPICION",
  lifecycle_status: "OPEN",
  protected_manual_relations: ["A1"],
  grouping_version: "1.0.0",
  group_fingerprint: "FP",
  created_at: "2026-12-08T00:00:00Z",
  updated_at: "2026-12-08T00:00:00Z",
  anomalies: [anomalies[0]],
  validity: { valid: true, differences: [] },
  history: [{ event_id: "E1", entity_type: "WINDOW", entity_id: "AWIN_1", from_status: "NEW", to_status: "OPEN", actor_type: "LOCAL_USER", actor_id: "LOCAL_USER", reason: "open", created_at: "2026-12-08T00:00:00Z" }],
};

const alignmentView = {
  project_id: "PRJ_TEST",
  chapter_id: "CH025",
  chapter: { chapter_id: "CH025", source_chapter_ids: ["S_CH025"], target_chapter_ids: ["T_CH025"] },
  relations: [
    {
      alignment_id: "A1",
      relation_type: "ONE_TO_ONE",
      status: "HIGH",
      origin: "MANUAL",
      confidence: 0.55,
      locked: true,
      source_paragraphs: [{ paragraph_id: "S_CH025_P1", text: "Source paragraph text", ordinal: 1, node_type: "BODY_PARAGRAPH" }],
      target_paragraphs: [{ paragraph_id: "T_CH025_P1", text: "Target paragraph text", ordinal: 1, node_type: "BODY_PARAGRAPH" }],
    },
  ],
  total: 1,
};

const task = {
  task_id: "RST_1",
  project_id: "PRJ_TEST",
  window_id: "AWIN_1",
  scan_id: "SCAN_1",
  snapshot_id: "ALSNAP_1",
  search_level: "L1",
  task_status: "COMPLETED",
  prompt_id: "translation_audit.local_recovery",
  prompt_version: "1.0.0",
  provider_id: "TEST_FIXTURE",
  model_id: "fixture",
  attempt_count: 1,
  suggestion_count: 1,
  acceptable_suggestion_count: 1,
  candidate_summary: { count: 2, by_direction: { SOURCE_TO_TARGET: 1, TARGET_TO_SOURCE: 1 } },
  budget: {},
  input_hash: "INHASH",
  created_at: "2026-12-08T00:00:00Z",
  is_test_fixture: true,
  validity: { valid: true, differences: [] },
};

const suggestion = {
  suggestion_id: "SUG_1",
  task_id: "RST_1",
  window_id: "AWIN_1",
  attempt_id: "ATT_1",
  hypothesis_type: "REPLACE_RELATION",
  schema_valid: true,
  program_valid: true,
  structural_validity: "VALID",
  semantic_confidence: 0.4,
  status: "ACCEPTABLE",
  validation_errors: [],
  warnings: [],
  is_test_fixture: true,
  created_at: "2026-12-08T00:00:00Z",
  suggestion: {
    suggestion_id: "SUG_1",
    hypothesis_type: "REPLACE_RELATION",
    current_relations: [{ alignment_id: "A1", source_paragraph_ids: ["S_CH025_P1"], target_paragraph_ids: ["T_CH025_P1"], status: "HIGH" }],
    proposed_relations: [{ alignment_id: null, source_paragraph_ids: ["S_CH025_P1"], target_paragraph_ids: ["T_CH025_P2"], status: "HIGH" }],
    affected_source_paragraph_ids: ["S_CH025_P1"],
    affected_target_paragraph_ids: ["T_CH025_P1"],
    preserved_relations: [],
    unresolved_relations: [],
    evidence: [{ observation: "fixture evidence" }],
    reasoning: "fixture reasoning",
    confidence: 0.4,
    alternative_explanations: [],
    limitations: ["fixture"],
  },
};

function changeset(status = "VALIDATED") {
  return {
    changeset_id: "CHG_1",
    project_id: "PRJ_TEST",
    snapshot_id: "ALSNAP_1",
    semantic_snapshot_hash: "SEMHASH",
    input_digest: "DIGEST",
    scan_id: "SCAN_1",
    window_id: "AWIN_1",
    recovery_search_task_id: "RST_1",
    suggestion_id: "SUG_1",
    chapter_id: "CH025",
    change_type: "REPLACE_RELATION",
    expected_overlay_version: 5,
    changes: [{
      change_type: "REPLACE_RELATION",
      before_relations: [{ alignment_id: "A1", source_paragraph_ids: ["S_CH025_P1"], target_paragraph_ids: ["T_CH025_P1"], status: "HIGH" }],
      after_relations: [{ alignment_id: null, source_paragraph_ids: ["S_CH025_P1"], target_paragraph_ids: ["T_CH025_P2"], status: "HIGH" }],
      affected_source_paragraph_ids: ["S_CH025_P1"],
      affected_target_paragraph_ids: ["T_CH025_P1", "T_CH025_P2"],
      preserved_relations: [],
      reason: "fixture",
    }],
    affected_paragraph_ids: ["S_CH025_P1", "T_CH025_P1", "T_CH025_P2"],
    affected_alignment_ids: ["A1"],
    status,
    reason: "fixture",
    created_at: "2026-12-08T00:00:00Z",
    updated_at: "2026-12-08T00:00:00Z",
    validated_at: status === "VALIDATED" ? "2026-12-08T00:01:00Z" : null,
    approved_at: null,
    applied_at: null,
    undone_at: null,
    validation_result: { valid: status === "VALIDATED", errors: status === "CONFLICTED" ? ["ORDER_REVERSAL"] : [], warnings: [], pre_scan: { hard_error_count: 0 } },
    apply_record: {},
    undo_record: {},
    events: [
      { event_id: "E1", changeset_id: "CHG_1", to_status: "DRAFT", actor_type: "LOCAL_USER", actor_id: "LOCAL_USER", reason: "created", created_at: "2026-12-08T00:00:00Z", details: {} },
      { event_id: "E2", changeset_id: "CHG_1", from_status: "DRAFT", to_status: status, actor_type: "LOCAL_USER", actor_id: "LOCAL_USER", reason: "validated", created_at: "2026-12-08T00:01:00Z", details: {} },
    ],
    conflicts: [],
    operations: [],
    is_test_fixture: true,
  };
}

function capability(readOnly: boolean) {
  return {
    project_id: "PRJ_TEST",
    read_only: readOnly,
    write_enabled: !readOnly,
    recovery_enabled: !readOnly,
    changeset_enabled: !readOnly,
    approval_enabled: !readOnly,
    apply_enabled: !readOnly,
    undo_enabled: !readOnly,
    protected: readOnly,
    test_project: !readOnly,
    reason: readOnly ? "authorized working project is read-only" : "explicitly authorized isolated test project",
  };
}

function makeFetch(options: { readOnly?: boolean; changesetStatus?: string; failPath?: string } = {}) {
  const calls: { url: string; method: string; body?: string }[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method || "GET").toUpperCase();
    calls.push({ url, method, body: init?.body as string | undefined });
    if (options.failPath && url.includes(options.failPath)) return json({ error: { code: "CHANGESET_CONFLICT", message: "rejected by backend" } }, 409);
    if (url === "/api/session") return json(session);
    if (url === "/api/providers") return json([{ provider_id: "PRV_REAL", name: "Real Provider", provider_type: "OPENAI_COMPATIBLE", provider_kind: "CUSTOM_OPENAI", protocol: "OPENAI_CHAT", base_url: "https://example.invalid", model: "real-model", temperature: 0.2, max_output_tokens: 4096, timeout_seconds: 60, enabled: true, has_api_key: true }]);
    if (url === "/api/projects/PRJ_TEST") return json({ project_id: "PRJ_TEST", name: "CH025 Project", status: "READY", created_at: "", updated_at: "", last_used_at: "", files: [], extraction: {} });
    if (url.endsWith("/recovery-capability")) return json(capability(Boolean(options.readOnly)));
    if (url.includes("/integrity-scans?limit=50")) return json({ scans: [scan], total: 1, limit: 50, offset: 0 });
    if (url.includes("/integrity-scans/SCAN_1/anomalies")) return json({ anomalies, total: anomalies.length, limit: 500, offset: 0 });
    if (url.includes("/anomaly-windows?scan_id=SCAN_1")) return json({ windows: [window], total: 1, limit: 500, offset: 0 });
    if (url.includes("/anomaly-windows/AWIN_1") && method === "GET") return json(window);
    if (url.includes("/anomaly-windows/AWIN_1/status")) return json({ ...window, lifecycle_status: "DEFERRED" });
    if (url.includes("/alignment/view")) return json(alignmentView);
    if (url.includes("/recovery-tasks?window_id=AWIN_1")) return json({ tasks: [task], total: 1 });
    if (url === "/api/projects/PRJ_TEST/recovery-tasks" && method === "POST") return json({ ...task, task_id: "RST_REAL", is_test_fixture: false, task_status: "CREATED", attempt_count: 0, suggestion_count: 0 });
    if (url.includes("/recovery-tasks/RST_REAL/run-real")) return json({ ...task, task_id: "RST_REAL", is_test_fixture: false, task_status: "COMPLETED", attempt_count: 1, validation_status: "VALID" });
    if (url.includes("/suggestions/") && url.endsWith("/review")) return json({ ...suggestion, status: "ACCEPTED" });
    if (url.includes("/recovery-tasks/RST_1/suggestions")) return json({ task_id: "RST_1", suggestions: [suggestion], count: 1 });
    if (url.includes("/recovery-tasks/RST_1/candidates")) return json({ task_id: "RST_1", candidates: [{ candidate_id: "C1", task_id: "RST_1", window_id: "AWIN_1", direction: "SOURCE_TO_TARGET", rank: 1, source_ids: ["S_CH025_P1"], target_ids: ["T_CH025_P2"], score: 0.7, basis: {} }], count: 1 });
    if (url.includes("/recovery-tasks/RST_1/attempts")) return json({ task_id: "RST_1", attempts: [{ attempt_id: "ATT_1", task_id: "RST_1", attempt_number: 1, provider_id: "TEST_FIXTURE", model_id: "fixture", request_timestamp: "2026-12-08T00:00:00Z", validation_status: "VALID", validation_errors: [], usage_available: false, is_test_fixture: true }], count: 1 });
    if (url.includes("/recovery-changesets?window_id=AWIN_1")) return json({ changesets: [changeset(options.changesetStatus || "VALIDATED")], total: 1, limit: 200, offset: 0 });
    if (url.includes("/recovery-changesets/CHG_1") && method === "GET") return json(changeset(options.changesetStatus || "VALIDATED"));
    if (url.includes("/recovery-changesets/CHG_1/validate")) return json({ ...changeset("VALIDATED"), status: "VALIDATED" });
    if (url.includes("/recovery-changesets/CHG_1/approve")) return json({ ...changeset("APPROVED"), status: "APPROVED" });
    if (url.includes("/recovery-changesets/CHG_1/apply")) return json({ ...changeset("APPLIED"), status: "APPLIED", apply_record: { overlay_version_before: 5, overlay_version_after: 6, post_scan: { hard_error_count: 0, verdict: "PASS_WITH_REVIEW" }, anomaly_lifecycle: { new: [], resolved: [], changed: [] } } });
    if (url.includes("/recovery-changesets/CHG_1/undo")) return json({ ...changeset("UNDONE"), status: "UNDONE" });
    if (url.includes("/recovery-changesets/CHG_1/reject")) return json({ ...changeset("REJECTED"), status: "REJECTED" });
    if (url === "/api/projects/PRJ_TEST/recovery-changesets" && method === "POST") return json({ ...changeset("DRAFT"), changeset_id: "CHG_NEW", status: "DRAFT" });
    return json({});
  });
  return { fetchMock, calls };
}

function renderPage(route = "/projects/PRJ_TEST/recovery", options: { readOnly?: boolean; changesetStatus?: string; failPath?: string; fetchImpl?: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response> } = {}) {
  const { fetchMock, calls } = makeFetch(options);
  vi.stubGlobal("fetch", options.fetchImpl || fetchMock);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]}>
          <Routes><Route path="/projects/:projectId/recovery" element={<RecoveryReviewPage />} /></Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </I18nProvider>,
  );
  return calls;
}

describe("recovery review page", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("shows the empty scan state", async () => {
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url.endsWith("/recovery-capability")) return json(capability(true));
      if (url.includes("/integrity-scans")) return json({ scans: [], total: 0, limit: 50, offset: 0 });
      if (url === "/api/projects/PRJ_TEST") return json({ project_id: "PRJ_TEST", name: "Empty", status: "READY", created_at: "", updated_at: "", last_used_at: "", files: [], extraction: {} });
      return json({});
    });
    renderPage(undefined, { fetchImpl });
    expect(await screen.findByText(/尚无扫描记录|No integrity scans yet/)).toBeInTheDocument();
  });

  it("renders scan, window, bilingual context, suggestion and read-only capability", async () => {
    renderPage(undefined, { readOnly: true });
    expect((await screen.findAllByText("SCAN_1")).length).toBeGreaterThan(0);
    expect(await screen.findByText("Source paragraph text")).toBeInTheDocument();
    expect(screen.getAllByText("CH025").length).toBeGreaterThan(0);
    expect(screen.getAllByText("CH025").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/EXPECTED_UNRESOLVED/).length).toBeGreaterThan(0);
    expect(screen.getByText("Source paragraph text")).toBeInTheDocument();
    expect(screen.getByText("Target paragraph text")).toBeInTheDocument();
    expect(screen.getAllByText(/人工保护|Manual protected/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("REPLACE_RELATION").length).toBeGreaterThan(0);
    expect(screen.getByText(/authorized working project is read-only/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Apply ChangeSet" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Undo ChangeSet" })).toBeDisabled();
  });

  it("shows VALID without claiming the repair succeeded", async () => {
    renderPage();
    await screen.findByText("Source paragraph text");
    expect((await screen.findAllByText("VALID")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/repair success/i)).toBeNull();
  });

  it("shows stale status and blocks approval", async () => {
    renderPage("/projects/PRJ_TEST/recovery?scan=SCAN_1&window=AWIN_1&task=RST_1&changeset=CHG_1", { readOnly: false, changesetStatus: "STALE" });
    expect(await screen.findByText(/ChangeSet 已过期|This ChangeSet is stale/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /批准 ChangeSet|Approve ChangeSet/ })).toBeDisabled();
  });

  it("requires explicit review before approval and calls the backend", async () => {
    const calls = renderPage(undefined, { readOnly: false });
    const approve = await screen.findByRole("button", { name: /批准 ChangeSet|Approve ChangeSet/ });
    expect(approve).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/我已检查该 ChangeSet|I have reviewed the complete ChangeSet/));
    fireEvent.change(screen.getAllByPlaceholderText(/必填|Required/).at(-1)!, { target: { value: "reviewed" } });
    expect(approve).not.toBeDisabled();
    fireEvent.click(approve);
    await waitFor(() => expect(calls.some((call) => call.url.includes("/approve") && call.method === "POST")).toBe(true));
    const approveCall = calls.find((call) => call.url.includes("/approve"));
    expect(JSON.parse(approveCall?.body || "{}").reason).toBe("reviewed");
  });

  it("disables approval for CONFLICTED changesets", async () => {
    renderPage(undefined, { readOnly: false, changesetStatus: "CONFLICTED" });
    expect(await screen.findByText(/存在冲突或验证失败|This ChangeSet is conflicted/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /批准 ChangeSet|Approve ChangeSet/ })).toBeDisabled();
  });

  it("creates a ChangeSet from a suggestion on a writable test project", async () => {
    const calls = renderPage(undefined, { readOnly: false });
    fireEvent.click(await screen.findByRole("button", { name: /创建 ChangeSet|Create ChangeSet/ }));
    await waitFor(() => expect(calls.some((call) => call.method === "POST" && call.url.endsWith("/recovery-changesets"))).toBe(true));
    const createCall = calls.find((call) => call.method === "POST" && call.url.endsWith("/recovery-changesets"));
    const body = JSON.parse(createCall?.body || "{}");
    expect(body.change_type).toBe("REPLACE_RELATION");
    expect(body.suggestion_id).toBe("SUG_1");
  });

  it("validates a DRAFT changeset", async () => {
    const calls = renderPage(undefined, { readOnly: false, changesetStatus: "DRAFT" });
    fireEvent.click(await screen.findByRole("button", { name: /验证 ChangeSet|Validate ChangeSet/ }));
    await waitFor(() => expect(calls.some((call) => call.url.includes("/validate"))).toBe(true));
  });

  it("requires second confirmation before apply and undo", async () => {
    const calls = renderPage(undefined, { readOnly: false, changesetStatus: "APPROVED" });
    const apply = await screen.findByRole("button", { name: "Apply ChangeSet" });
    expect(screen.getAllByText("APPROVED").length).toBeGreaterThan(0);
    expect(screen.getByText(/explicitly authorized isolated test project/)).toBeInTheDocument();
    expect(apply).toBeDisabled();
    const applyCheckbox = screen.getByRole("checkbox", { name: /二次确认/ }) as HTMLInputElement;
    fireEvent.click(applyCheckbox);
    expect(applyCheckbox.checked).toBe(true);
    fireEvent.change(screen.getAllByPlaceholderText(/必填|Required/).at(-1)!, { target: { value: "apply" } });
    expect(screen.getByRole("button", { name: "Apply ChangeSet" })).not.toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Apply ChangeSet" }));
    await waitFor(() => expect(calls.some((call) => call.url.includes("/apply"))).toBe(true));
    const applyCall = calls.find((call) => call.url.includes("/apply"));
    expect(JSON.parse(applyCall?.body || "{}").authorized).toBe(true);
  });

  it("does not show a false success state when the backend fails", async () => {
    renderPage(undefined, { readOnly: false, changesetStatus: "DRAFT", failPath: "/validate" });
    fireEvent.click(await screen.findByRole("button", { name: /验证 ChangeSet|Validate ChangeSet/ }));
    expect(await screen.findByText("rejected by backend")).toBeInTheDocument();
    expect(screen.queryByText(/Apply 已完成|Apply completed/)).toBeNull();
  });

  it("restores page state from URL after re-entry", async () => {
    renderPage("/projects/PRJ_TEST/recovery?scan=SCAN_1&window=AWIN_1&task=RST_1&changeset=CHG_1");
    expect((await screen.findAllByText("CHG_1")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("AWIN_1").length).toBeGreaterThan(0);
  });

  it("requires explicit confirmation and reason before a real recovery request", async () => {
    const calls = renderPage(undefined, { readOnly: false });
    const start = await screen.findByRole("button", { name: "Start Real Recovery Test" });
    expect(start).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/我确认本次只发起一次真实/));
    fireEvent.change(screen.getByLabelText(/真实试运行原因|Real run reason/), { target: { value: "one real request" } });
    expect(start).not.toBeDisabled();
    fireEvent.click(start);
    await waitFor(() => expect(calls.some((call) => call.url.includes("/run-real"))).toBe(true));
    const createCall = calls.find((call) => call.method === "POST" && call.url.endsWith("/recovery-tasks"));
    expect(JSON.parse(createCall?.body || "{}").is_test_fixture).toBe(false);
    const runCall = calls.find((call) => call.url.includes("/run-real"));
    expect(JSON.parse(runCall?.body || "{}").authorized).toBe(true);
  });

  it("keeps real recovery disabled on a read-only project", async () => {
    renderPage(undefined, { readOnly: true });
    expect(await screen.findByText(/当前项目不允许真实 Recovery/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start Real Recovery Test" })).toBeDisabled();
  });
});
