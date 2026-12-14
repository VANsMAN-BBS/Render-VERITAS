import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { ProjectsPage } from "../pages/Projects";
import { ProvidersPage } from "../pages/Providers";
import { ReportsPage } from "../pages/Reports";
import { ResultsPage } from "../pages/Results";
import { ReviewPage } from "../pages/Review";
import { RunProgressPage } from "../pages/RunProgress";
import { clearSessionForTests } from "../api/client";

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

function renderWithProviders(element: ReactNode, route = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]}>{element}</MemoryRouter>
      </QueryClientProvider>
    </I18nProvider>,
  );
}

const session = { token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" };

const preset = {
  preset_id: "OPENCODE_GO",
  name: "OpenCode Go",
  provider_kind: "OPENCODE_GO",
  description: "OpenCode Go endpoint",
  base_url: "https://opencode.ai/inference/go/v1",
  default_protocol: "OPENAI_CHAT",
  protocols: ["OPENAI_CHAT", "OPENAI_RESPONSES"],
  model_discovery: true,
  editable_base_url: true,
  requires_api_key: true,
  docs_url: "https://opencode.ai/docs/console/go/",
  catalog_version: "2026.12.07",
  models: [{ model_id: "deepseek-v4.1-flash", display_name: "DeepSeek V4.1 Flash", protocols: ["OPENAI_CHAT"], capabilities: { structured_json: "UNKNOWN" }, limitations: [], source: "SEED" }],
  limitations: ["Models change; discover them."],
};

describe("key product screens", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("renders the project empty state", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects") return json([]);
      return json({});
    }));
    renderWithProviders(<ProjectsPage />);
    expect(await screen.findByText("还没有项目")).toBeInTheDocument();
    expect(screen.getByText("创建项目并导入 EPUB/TXT。")).toBeInTheDocument();
  });

  it("shows OpenCode Go preset and masks the API key input", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/providers/presets") return json({ schema_version: "1.0.0", catalog_version: "2026.12.07", source_urls: [], presets: [preset] });
      if (url === "/api/providers" && (init?.method || "GET") === "GET") return json([]);
      if (url === "/api/providers" && init?.method === "POST") {
        return json({ provider_id: "PRV_1", name: "OpenCode Go", provider_type: "OPENAI_COMPATIBLE", provider_kind: "OPENCODE_GO", protocol: "OPENAI_CHAT", base_url: preset.base_url, model: "deepseek-v4.1-flash", temperature: 0.2, max_output_tokens: 4096, timeout_seconds: 180, enabled: true, has_api_key: true });
      }
      return json({});
    }));
    renderWithProviders(<ProvidersPage />);
    expect(await screen.findAllByText("OpenCode Go")).not.toHaveLength(0);
    const keyInput = screen.getByLabelText(/API Key/) as HTMLInputElement;
    expect(keyInput.type).toBe("password");
    expect(window.localStorage.getItem("sk-test")).toBeNull();
    fireEvent.change(keyInput, { target: { value: "sk-test-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "保存 Provider" }));
    await waitFor(() => expect(keyInput.value).toBe(""));
    expect(window.localStorage.getItem("sk-test-secret")).toBeNull();
    expect(window.localStorage.getItem("ta.apiKey")).toBeNull();
  });

  it("renders persisted run progress from API data", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url.endsWith("/runs/RUN_1")) {
        return json({ run_id: "RUN_1", project_id: "PRJ_1", chapter_id: "CH010", status: "RUNNING", task_count: 4, succeeded_tasks: 3, failed_tasks: 0, validation_failures: 0, issue_count: 1, provider_id: "PRV_1", model: "model", prompt_id: "p", prompt_version: "1", created_at: "2026-12-07T00:00:00Z", started_at: "2026-12-07T00:00:00Z", input_tokens: 100, output_tokens: 20 });
      }
      if (url.endsWith("/tasks")) return json({ tasks: [{ task_id: "T1", run_id: "RUN_1", chapter_id: "CH010", window_id: "W001", status: "SUCCEEDED", attempt: 1, source_paragraph_ids: [], target_paragraph_ids: [], input_hash: "h", input_tokens: 100, output_tokens: 20 }] });
      return json({});
    }));
    renderWithProviders(
      <Routes><Route path="/runs/:projectId/:runId" element={<RunProgressPage />} /></Routes>,
      "/runs/PRJ_1/RUN_1",
    );
    expect(await screen.findByText(/75%/)).toBeInTheDocument();
    expect(screen.getAllByText("运行中").length).toBeGreaterThan(0);
  });

  it("shows bilingual context for ABSENT and no human-verification prompts", async () => {
    const report = {
      schema_version: "1.0.0",
      generated_at: "2026-12-09T00:00:00Z",
      source_run_id: "RUN_1",
      human_verification: "Not performed",
      metadata: { prompt_version: "1.1.0" },
      issues: [
        {
          issue_id: "ISS_1",
          chapter_id: "CH001",
          severity: 2,
          confidence: 0.85,
          normalized_category: "CONTENT_COMPLETENESS",
          normalized_subtype: "PARTIAL_OMISSION",
          description: "源段的时间状语在译文中没有对应表达。",
          semantic_difference: "原文强调惯常频率，译文只呈现一次动作。",
          suggested_revision: "每天傍晚，守塔人都会爬上楼梯点亮灯。",
          language_status: "ZH_CN",
          tags: ["HUMAN_REVIEW_REQUIRED"],
          source_evidence: [{ paragraph_id: "S_CH001_P0002", quote: "Every evening the keeper climbed the stairs.", status: "PRESENT", text: "Every evening the keeper climbed the stairs." }],
          target_evidence: [{ paragraph_id: null, quote: null, status: "ABSENT", absence: { checked_paragraph_ids: ["T_CH001_P0002"], rationale: "未找到。" } }],
          context_evidence: {
            schema_version: "1.0.0",
            status: "TARGET_EVIDENCE_ABSENT",
            source: {
              status: "PRESENT",
              chapter_id: "S_CH001",
              note: "原文问题句及其上下文来自当前 Run 绑定的提取段落。",
              paragraphs: [
                { paragraph_id: "S_CH001_P0001", text: "A Small Test Chapter", role: "before" },
                { paragraph_id: "S_CH001_P0002", text: "Every evening the keeper climbed the stairs.", role: "anchor" },
              ],
            },
            target: {
              status: "TARGET_EVIDENCE_ABSENT",
              chapter_id: "T_CH001",
              note: "未找到直接对应译文。以下为同一对齐关系下已检查的目标段落及相邻正文。",
              checked_paragraph_ids: ["T_CH001_P0002"],
              paragraphs: [
                { paragraph_id: "T_CH001_P0002", text: "守塔人爬上楼梯点亮灯。", role: "anchor" },
              ],
            },
          },
        },
      ],
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url.endsWith("/runs/RUN_1")) {
        return json({ run_id: "RUN_1", project_id: "PRJ_1", chapter_id: "CH001", status: "COMPLETED", task_count: 1, succeeded_tasks: 1, failed_tasks: 0, validation_failures: 0, issue_count: 1, provider_id: "PRV_1", model: "model", prompt_id: "p", prompt_version: "1.1.0", created_at: "2026-12-09T00:00:00Z", input_tokens: 1, output_tokens: 1 });
      }
      if (url.endsWith("/report-dataset")) return json(report);
      return json({});
    }));
    renderWithProviders(
      <Routes><Route path="/results/:projectId/:runId" element={<ResultsPage />} /></Routes>,
      "/results/PRJ_1/RUN_1",
    );
    expect(await screen.findByText("原文与译文上下文")).toBeInTheDocument();
    expect(screen.getAllByText("未找到对应译文").length).toBeGreaterThan(0);
    expect(screen.getByText("守塔人爬上楼梯点亮灯。")).toBeInTheDocument();
    expect(screen.getAllByText("内容完整性").length).toBeGreaterThan(0);
    expect(screen.queryByText(/人工验证/)).not.toBeInTheDocument();
    expect(screen.queryByText("HUMAN_REVIEW_REQUIRED")).not.toBeInTheDocument();
    expect(screen.queryByText(/旧版 Prompt/)).not.toBeInTheDocument();
  });

  it("renders continuous multi-paragraph context with multiple highlights", async () => {
    const report = {
      schema_version: "1.0.0",
      generated_at: "2026-12-09T00:00:00Z",
      source_run_id: "RUN_1",
      human_verification: "Not performed",
      metadata: { prompt_version: "1.1.0" },
      issues: [
        {
          issue_id: "ISS_MULTI",
          chapter_id: "CH001",
          severity: 3,
          confidence: 0.8,
          normalized_category: "SEMANTIC_ACCURACY",
          normalized_subtype: "MISINTERPRETATION",
          description: "两处语义问题。",
          semantic_difference: "原文与译文存在两处差异。",
          suggested_revision: "参考修订。",
          language_status: "ZH_CN",
          source_evidence: [
            { paragraph_id: "S1", quote: "First problem.", status: "PRESENT" },
            { paragraph_id: "S2", quote: "Second problem.", status: "PRESENT" },
          ],
          target_evidence: [
            { paragraph_id: "T1", quote: "译文问题一。", status: "PRESENT" },
            { paragraph_id: "T2", quote: "译文问题二。", status: "PRESENT" },
          ],
          context_evidence: {
            schema_version: "1.0.0",
            status: "TARGET_EVIDENCE_PRESENT",
            source: {
              status: "PRESENT",
              chapter_id: "S_CH001",
              paragraphs: [
                { paragraph_id: "S0", text: "Before source.", role: "before" },
                { paragraph_id: "S1", text: "First problem.", role: "anchor" },
                { paragraph_id: "S2", text: "Second problem.", role: "anchor" },
                { paragraph_id: "S3", text: "After source.", role: "after" },
              ],
            },
            target: {
              status: "TARGET_EVIDENCE_PRESENT",
              chapter_id: "T_CH001",
              paragraphs: [
                { paragraph_id: "T0", text: "Before target.", role: "before" },
                { paragraph_id: "T1", text: "译文问题一。", role: "anchor" },
                { paragraph_id: "T2", text: "译文问题二。", role: "anchor" },
                { paragraph_id: "T3", text: "After target.", role: "after" },
              ],
            },
          },
        },
      ],
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url.endsWith("/runs/RUN_1")) {
        return json({ run_id: "RUN_1", project_id: "PRJ_1", chapter_id: "CH001", status: "COMPLETED", task_count: 1, succeeded_tasks: 1, failed_tasks: 0, validation_failures: 0, issue_count: 1, provider_id: "PRV_1", model: "model", prompt_id: "p", prompt_version: "1.1.0", created_at: "2026-12-09T00:00:00Z", input_tokens: 1, output_tokens: 1 });
      }
      if (url.endsWith("/report-dataset")) return json(report);
      return json({});
    }));
    const view = renderWithProviders(
      <Routes><Route path="/results/:projectId/:runId" element={<ResultsPage />} /></Routes>,
      "/results/PRJ_1/RUN_1",
    );
    await screen.findByText("原文与译文上下文");
    expect(view.container.querySelectorAll(".ta-issue-context-paragraph.anchor").length).toBe(4);
    expect(view.container.querySelectorAll(".ta-issue-highlight").length).toBe(4);
    expect(view.container.querySelectorAll(".ta-issue-context-side details").length).toBe(0);
    expect(view.container.querySelectorAll(".ta-issue-field h3").length).toBe(3);
    expect(view.container.querySelectorAll(".ta-issue-field").length).toBe(3);
  });

  it("renders impact dimensions and factors with a compact, consistent layout", async () => {
    const report = {
      schema_version: "1.0.0",
      generated_at: "2026-12-09T00:00:00Z",
      source_run_id: "RUN_1",
      human_verification: "Not performed",
      metadata: { prompt_version: "1.3.0" },
      issues: [
        {
          issue_id: "ISS_IMPACT",
          chapter_id: "CH001",
          severity: 4,
          confidence: 0.9,
          normalized_category: "SEMANTIC_ACCURACY",
          normalized_subtype: "MISINTERPRETATION",
          description: "核心政治概念被泛化。",
          semantic_difference: "coup 丢失。",
          suggested_revision: "这是一场不流血的政变。",
          language_status: "ZH_CN",
          source_evidence: [{ paragraph_id: "S1", quote: "It is a bloodless coup.", status: "PRESENT" }],
          target_evidence: [{ paragraph_id: "T1", quote: "这是一次成功。", status: "PRESENT" }],
          impact_dimensions: {
            semantic_impact: { level: "HIGH", evidence: ["concept coup", "event nature changed"] },
            geographic_territorial_impact: { level: "UNRESOLVED", evidence: [] },
            scope: { level: "NONE", evidence: [] },
          },
          risk_flags: ["POLITICAL_CONCEPT_GENERALIZATION"],
          review_status: "REVIEW_REQUIRED",
          political_integrity: {
            entities: [
              {
                canonical: "Hong Kong Luna",
                source_alias: "Hong Kong",
                target_entities: ["singapore"],
                kind: "SUBSTITUTION",
              },
            ],
            concepts: [{ concept_id: "coup", source_alias: "coup", target_concepts: [] }],
            actors: [],
          },
        },
      ],
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url.endsWith("/runs/RUN_1")) {
        return json({ run_id: "RUN_1", project_id: "PRJ_1", chapter_id: "CH001", status: "COMPLETED", task_count: 1, succeeded_tasks: 1, failed_tasks: 0, validation_failures: 0, issue_count: 1, provider_id: "PRV_1", model: "model", prompt_id: "p", prompt_version: "1.3.0", created_at: "2026-12-09T00:00:00Z", input_tokens: 1, output_tokens: 1 });
      }
      if (url.endsWith("/report-dataset")) return json(report);
      return json({});
    }));
    const view = renderWithProviders(
      <Routes><Route path="/results/:projectId/:runId" element={<ResultsPage />} /></Routes>,
      "/results/PRJ_1/RUN_1",
    );
    await screen.findByText("影响维度");
    // NONE dimensions stay hidden; HIGH and UNRESOLVED remain.
    expect(view.container.querySelectorAll(".ta-impact-row").length).toBe(2);
    expect(view.container.querySelectorAll(".ta-impact-factors li").length).toBe(0);
    expect(view.container.querySelectorAll(".ta-impact-evidence-count").length).toBe(1);
    expect(view.container.querySelectorAll(".ta-impact-evidence-empty").length).toBe(1);
    expect(screen.getByText("语义影响")).toBeInTheDocument();
    expect(screen.getByText("高")).toBeInTheDocument();
    expect(screen.getByText("待确认")).toBeInTheDocument();
    expect(view.container.querySelectorAll(".ta-political-chip").length).toBe(2);
    // Description, semantic difference, suggested revision, impact, political.
    expect(view.container.querySelectorAll(".ta-issue-field h3").length).toBe(5);
  });

  it("renders the whole-book option as a compact aligned check row", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects") {
        return json([{ project_id: "PRJ_1", name: "Project", status: "EXTRACTED", source_language: "en", target_language: "zh-CN", created_at: "2026-12-09T00:00:00Z", updated_at: "2026-12-09T00:00:00Z" }]);
      }
      if (url === "/api/providers") {
        return json([{ provider_id: "PRV_1", name: "Provider", provider_type: "OPENAI_COMPATIBLE", provider_kind: "OPENCODE_GO", protocol: "OPENAI_CHAT", base_url: "https://example.test", model: "model", temperature: 0.2, max_output_tokens: 4096, timeout_seconds: 180, enabled: true, has_api_key: true }]);
      }
      if (url === "/api/prompts") {
        return json([{ prompt_id: "translation_audit.chapter_audit", version: "1.1.0", name: "Audit" }]);
      }
      if (url.endsWith("/alignment/chapters")) {
        return json({ groups: [{ chapter_id: "CH001", source_chapter_ids: ["S1"], target_chapter_ids: ["T1"], relation: "ONE_TO_ONE" }] });
      }
      return json({});
    }));
    const view = renderWithProviders(<ReviewPage />, "/review");
    await screen.findByText(/可审校章节/);
    const checkRow = view.container.querySelector("label.ta-check-row");
    expect(checkRow).not.toBeNull();
    expect(checkRow?.querySelector('input[type="checkbox"]')).not.toBeNull();
    expect(view.container.querySelectorAll(".ta-form-actions > label.ta-check-row").length).toBe(1);
  });

  it("renders the report table with fixed columns and a table-cell action wrapper", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects") {
        return json([{ project_id: "PRJ_1", name: "Project", status: "EXTRACTED", source_language: "en", target_language: "zh-CN", created_at: "2026-12-09T00:00:00Z", updated_at: "2026-12-09T00:00:00Z" }]);
      }
      if (url.endsWith("/runs")) {
        return json([
          { run_id: "RUN_1", project_id: "PRJ_1", chapter_id: "CH001", status: "COMPLETED", task_count: 1, succeeded_tasks: 1, failed_tasks: 0, validation_failures: 0, issue_count: 2, provider_id: "PRV_1", model: "model", prompt_id: "p", prompt_version: "1.1.0", created_at: "2026-12-09T00:00:00Z", input_tokens: 1, output_tokens: 1 },
          { run_id: "RUN_2", project_id: "PRJ_1", chapter_id: "CH002", status: "COMPLETED", task_count: 1, succeeded_tasks: 1, failed_tasks: 0, validation_failures: 0, issue_count: 0, provider_id: "PRV_1", model: "model", prompt_id: "p", prompt_version: "1.1.0", created_at: "2026-12-09T00:00:00Z", input_tokens: 1, output_tokens: 1 },
        ]);
      }
      return json({});
    }));
    const view = renderWithProviders(<ReportsPage />);
    await screen.findByText("RUN_1");
    expect(view.container.querySelectorAll("table.ta-report-table").length).toBe(1);
    expect(view.container.querySelectorAll("table.ta-report-table colgroup col").length).toBe(5);
    expect(view.container.querySelectorAll("td.ta-row-actions").length).toBe(0);
    expect(view.container.querySelectorAll("td > .ta-row-actions").length).toBe(2);
  });
});
