import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { AiMonitorPage } from "../pages/AiMonitor";
import { clearSessionForTests } from "../api/client";

function json(data: unknown): Response {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

const session = { token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" };

const monitor = {
  schema_version: "1.0.0",
  project_id: "PRJ_1",
  run_id: "RUN_1",
  run: {
    run_id: "RUN_1",
    chapter_id: "CH001",
    status: "RUNNING",
    provider_id: "PRV_1",
    provider_name: "Provider",
    model: "model",
    prompt_id: "translation_audit.chapter_audit",
    prompt_version: "1.1.0",
    task_count: 2,
    issue_count: 0,
    input_tokens: 10,
    output_tokens: 2,
    created_at: "2026-12-09T00:00:00Z",
    started_at: "2026-12-09T00:00:00Z",
    finished_at: null,
    concurrency: 2,
  },
  summary: {
    total_tasks: 2,
    queued_tasks: 0,
    active_tasks: 1,
    succeeded_tasks: 1,
    failed_tasks: 0,
    cancelled_tasks: 0,
    configured_concurrency: 2,
    actual_concurrency: 1,
    peak_concurrency: 2,
    input_tokens: 10,
    output_tokens: 2,
    elapsed_ms: 1200,
  },
  tasks: [
    {
      task_id: "T1",
      chapter_id: "CH001",
      window_id: "W001",
      status: "RUNNING",
      attempt: 1,
      max_attempts: 2,
      worker: "audit-task_0",
      started_at: "2026-12-09T00:00:00Z",
      finished_at: null,
      input_tokens: 10,
      output_tokens: 2,
      streaming: { used: true, first_token_ms: 120, preview_path: "responses/T1.attempt1.preview.json" },
      attempts: [],
    },
    {
      task_id: "T2",
      chapter_id: "CH002",
      window_id: "W002",
      status: "SUCCEEDED",
      attempt: 1,
      max_attempts: 2,
      input_tokens: 8,
      output_tokens: 4,
      streaming: { used: false },
      attempts: [],
    },
  ],
  events: [
    {
      sequence: 1,
      event_id: "EVT_1",
      run_id: "RUN_1",
      task_id: "T1",
      event_type: "REQUEST_SENT",
      message: "provider request sent",
      payload: {},
      created_at: "2026-12-09T00:00:00Z",
    },
    {
      sequence: 2,
      event_id: "EVT_2",
      run_id: "RUN_1",
      task_id: "T1",
      event_type: "RESPONSE_DELTA",
      message: "response content is streaming",
      payload: { received_chars: 24 },
      created_at: "2026-12-09T00:00:01Z",
    },
  ],
  next_cursor: 2,
  server_time: "2026-12-09T00:00:02Z",
};

const detail = {
  schema_version: "1.0.0",
  project_id: "PRJ_1",
  run_id: "RUN_1",
  task: { task_id: "T1", run_id: "RUN_1", status: "RUNNING" },
  request: { worker: "audit-task_0" },
  attempts: [
    {
      attempt: 1,
      preview: {
        content: '{"issues": [',
        content_length: 12,
        complete: false,
        phase: "streaming",
        first_token_at: "2026-12-09T00:00:00Z",
      },
      raw_response: null,
      error: null,
      validation_failure: null,
      repairs: [],
    },
  ],
  validated_result: null,
  server_time: "2026-12-09T00:00:02Z",
};

describe("AI monitor page", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("renders run summary, tasks, streaming preview and timeline", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url.includes("/monitor?") || url.endsWith("/monitor")) return json(monitor);
      if (url.includes("/monitor/tasks/T1")) return json(detail);
      return json({});
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <I18nProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/projects/PRJ_1/ai-monitor/RUN_1"]}>
            <Routes>
              <Route path="/projects/:projectId/ai-monitor/:runId" element={<AiMonitorPage />} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );
    expect(await screen.findByText("AI 执行监控")).toBeInTheDocument();
    expect(await screen.findAllByText("W001")).not.toHaveLength(0);
    expect(await screen.findByText('{"issues": [')).toBeInTheDocument();
    expect(screen.getByText("实时预览（未验证）")).toBeInTheDocument();
    expect(screen.getByText("RESPONSE_DELTA")).toBeInTheDocument();
    expect(screen.getAllByText("audit-task_0").length).toBeGreaterThan(0);
    expect(screen.queryByText(/reasoning_content/)).not.toBeInTheDocument();
  });
});
