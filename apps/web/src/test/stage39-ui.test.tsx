import { useEffect } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import {
  MemoryRouter,
  Route,
  Routes,
  useNavigate,
} from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { clearSessionForTests } from "../api/client";
import { ResultsPage } from "../pages/Results";
import { AiMonitorPage } from "../pages/AiMonitor";
import { App } from "../App";

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const session = {
  token: "t",
  csrf_token: "c",
  api_version: "0.2",
  origin_protection: "loopback",
};

const project = {
  project_id: "PRJ_1",
  name: "Bracket Project",
  status: "ALIGNED",
  source_language: "en",
  target_language: "zh-CN",
  created_at: "2026-12-18T09:00:00Z",
  updated_at: "2026-12-18T09:00:00Z",
};

const runDone = {
  run_id: "RUN_DONE",
  project_id: "PRJ_1",
  chapter_id: "CH001",
  status: "COMPLETED",
  task_count: 1,
  succeeded_tasks: 1,
  failed_tasks: 0,
  validation_failures: 0,
  issue_count: 1,
  provider_id: "PRV_1",
  provider_name: "Synthetic",
  model: "model-a",
  prompt_id: "translation_audit.chapter_audit",
  prompt_version: "1.3.0",
  created_at: "2026-12-18T10:00:00Z",
  started_at: "2026-12-18T10:00:05Z",
  finished_at: "2026-12-18T10:01:00Z",
};

const runLive = {
  ...runDone,
  run_id: "RUN_LIVE",
  chapter_id: "CH002",
  status: "RUNNING",
  task_count: 2,
  succeeded_tasks: 0,
  failed_tasks: 0,
  issue_count: 0,
  model: "model-b",
  created_at: "2026-12-18T11:00:00Z",
  finished_at: null,
};

function reportWithIssue() {
  return {
    schema_version: "1.0.0",
    generated_at: "2026-12-18T10:01:00Z",
    source_run_id: "RUN_DONE",
    human_verification: "Not performed",
    metadata: { prompt_version: "1.3.0" },
    issues: [
      {
        issue_id: "ISS_BRACKET_1",
        chapter_id: "CH001",
        severity: 2,
        confidence: 0.88,
        normalized_category: "SEMANTIC_ACCURACY",
        normalized_subtype: "MISINTERPRETATION",
        description: "alpha bracket [Note] issue",
        semantic_difference: "brackets preserved",
        suggested_revision: "保留[方括号]的参考修订",
        language_status: "ZH_CN",
        source_evidence: [
          {
            paragraph_id: "S_CH001_P0001",
            quote: "He said [quietly] and left.",
            status: "PRESENT",
          },
        ],
        target_evidence: [
          {
            paragraph_id: "T_CH001_P0001",
            quote: "他[轻声地]说完便离开了。",
            status: "PRESENT",
          },
        ],
      },
    ],
  };
}

const emptyReport = {
  schema_version: "1.0.0",
  generated_at: null,
  source_run_id: "RUN_LIVE",
  human_verification: "Not performed",
  metadata: { prompt_version: "1.3.0" },
  issues: [],
};

function renderResults(initialEntries: string[]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={initialEntries}>
          <Routes>
            <Route path="/projects/:projectId/results" element={<ResultsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </I18nProvider>,
  );
}

function resultsFetch() {
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/session") return json(session);
    if (url === "/api/projects/PRJ_1/runs") return json([runLive, runDone]);
    if (url === "/api/projects/PRJ_1/runs/RUN_DONE") return json(runDone);
    if (url === "/api/projects/PRJ_1/runs/RUN_LIVE") return json(runLive);
    if (url.endsWith("/runs/RUN_DONE/report-dataset")) return json(reportWithIssue());
    if (url.endsWith("/runs/RUN_LIVE/report-dataset")) return json(emptyReport);
    return json({});
  });
}

describe("Stage 39 results toolbar and task switching", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("keeps every toolbar control visible for an unfinished task without issues and restores filters per task", async () => {
    vi.stubGlobal("fetch", resultsFetch());
    renderResults(["/projects/PRJ_1/results?runId=RUN_LIVE"]);

    const taskSelect = (await screen.findByLabelText("审校任务")) as HTMLSelectElement;
    expect((screen.getByLabelText("严重程度") as HTMLSelectElement)).toBeInTheDocument();
    expect((screen.getByLabelText("类别") as HTMLSelectElement)).toBeInTheDocument();
    expect((screen.getByLabelText("搜索") as HTMLInputElement)).toBeInTheDocument();
    expect(await screen.findByText("没有通过验证的问题。")).toBeInTheDocument();
    expect((screen.getByLabelText("类别") as HTMLSelectElement).disabled).toBe(true);
    expect(taskSelect.value).toBe("RUN_LIVE");

    fireEvent.change(taskSelect, { target: { value: "RUN_DONE" } });
    await waitFor(() =>
      expect((screen.getByLabelText("审校任务") as HTMLSelectElement).value).toBe("RUN_DONE"),
    );
    await waitFor(() =>
      expect((screen.getByLabelText("类别") as HTMLSelectElement).disabled).toBe(false),
    );

    fireEvent.change(screen.getByLabelText("严重程度"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("类别"), {
      target: { value: "SEMANTIC_ACCURACY" },
    });
    fireEvent.change(screen.getByLabelText("搜索"), { target: { value: "alpha" } });
    expect((screen.getByLabelText("搜索") as HTMLInputElement).value).toBe("alpha");
    expect(screen.getByText(/1 \/ 1 问题/)).toBeInTheDocument();

    // Switching to the unfinished run keeps all controls and clears incompatible filters.
    fireEvent.change(screen.getByLabelText("审校任务"), { target: { value: "RUN_LIVE" } });
    await waitFor(() =>
      expect((screen.getByLabelText("审校任务") as HTMLSelectElement).value).toBe("RUN_LIVE"),
    );
    expect(screen.getByLabelText("严重程度")).toBeInTheDocument();
    expect(screen.getByLabelText("类别")).toBeInTheDocument();
    expect(screen.getByLabelText("搜索")).toBeInTheDocument();
    expect((screen.getByLabelText("严重程度") as HTMLSelectElement).value).toBe("");
    expect((screen.getByLabelText("搜索") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("类别") as HTMLSelectElement).value).toBe("");
    expect((screen.getByLabelText("搜索") as HTMLInputElement)).toBeInTheDocument();

    // Returning to the original run restores that run's filters.
    fireEvent.change(screen.getByLabelText("审校任务"), { target: { value: "RUN_DONE" } });
    await waitFor(() =>
      expect((screen.getByLabelText("搜索") as HTMLInputElement).value).toBe("alpha"),
    );
    await waitFor(() =>
      expect((screen.getByLabelText("类别") as HTMLSelectElement).value).toBe(
        "SEMANTIC_ACCURACY",
      ),
    );
    expect((screen.getByLabelText("严重程度") as HTMLSelectElement).value).toBe("2");
    expect(screen.getByLabelText("审校任务")).toBeInTheDocument();
    expect(screen.getByText(/1 \/ 1 问题/)).toBeInTheDocument();
  });

  it("restores filters and task from URL query after refresh", async () => {
    vi.stubGlobal("fetch", resultsFetch());
    renderResults([
      "/projects/PRJ_1/results?runId=RUN_DONE&severity=2&category=SEMANTIC_ACCURACY&q=alpha",
    ]);
    await waitFor(() =>
      expect((screen.getByLabelText("搜索") as HTMLInputElement).value).toBe("alpha"),
    );
    await waitFor(() =>
      expect((screen.getByLabelText("类别") as HTMLSelectElement).disabled).toBe(false),
    );
    expect((screen.getByLabelText("审校任务") as HTMLSelectElement).value).toBe("RUN_DONE");
    expect((screen.getByLabelText("严重程度") as HTMLSelectElement).value).toBe("2");
    expect((screen.getByLabelText("类别") as HTMLSelectElement).value).toBe(
      "SEMANTIC_ACCURACY",
    );
    expect(screen.getByText(/1 \/ 1 问题/)).toBeInTheDocument();
  });

  it("supports browser back and forward across task switching without losing the toolbar", async () => {
    vi.stubGlobal("fetch", resultsFetch());
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    let navigateFn: ReturnType<typeof useNavigate> | null = null;
    function NavigateProbe() {
      const navigate = useNavigate();
      useEffect(() => {
        navigateFn = navigate;
      }, [navigate]);
      return null;
    }
    render(
      <I18nProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/projects/PRJ_1/results?runId=RUN_DONE"]}>
            <NavigateProbe />
            <Routes>
              <Route path="/projects/:projectId/results" element={<ResultsPage />} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );
    await waitFor(() =>
      expect((screen.getByLabelText("类别") as HTMLSelectElement).disabled).toBe(false),
    );
    fireEvent.change(screen.getByLabelText("搜索"), { target: { value: "alpha" } });
    fireEvent.change(screen.getByLabelText("审校任务"), { target: { value: "RUN_LIVE" } });
    await waitFor(() =>
      expect((screen.getByLabelText("审校任务") as HTMLSelectElement).value).toBe("RUN_LIVE"),
    );
    expect(screen.getByTestId("results-toolbar")).toBeInTheDocument();

    act(() => {
      navigateFn?.(-1);
    });
    await waitFor(() =>
      expect((screen.getByLabelText("审校任务") as HTMLSelectElement).value).toBe("RUN_DONE"),
    );
    expect(screen.getByTestId("results-toolbar")).toBeInTheDocument();
    expect((screen.getByLabelText("搜索") as HTMLInputElement).value).toBe("alpha");
    expect(screen.getByLabelText("严重程度")).toBeInTheDocument();
    expect(screen.getByLabelText("类别")).toBeInTheDocument();

    act(() => {
      navigateFn?.(1);
    });
    await waitFor(() =>
      expect((screen.getByLabelText("审校任务") as HTMLSelectElement).value).toBe("RUN_LIVE"),
    );
    expect(screen.getByTestId("results-toolbar")).toBeInTheDocument();
  });
});

function monitorResponse(
  runId: string,
  status: string,
  task: Record<string, unknown>,
  eventType = "TASK_STARTED",
) {
  return {
    schema_version: "1.0.0",
    project_id: "PRJ_1",
    run_id: runId,
    run: {
      run_id: runId,
      chapter_id: task.chapter_id,
      status,
      provider_id: "PRV_1",
      provider_name: "Synthetic",
      provider_type: "OPENAI_COMPATIBLE",
      model: task.window_id === "W_A" ? "model-a" : "model-b",
      prompt_id: "translation_audit.chapter_audit",
      prompt_version: "1.3.0",
      task_count: 1,
      issue_count: 0,
      input_tokens: 10,
      output_tokens: 2,
      created_at: "2026-12-18T10:00:00Z",
      started_at: "2026-12-18T10:00:05Z",
      finished_at: null,
      concurrency: 1,
    },
    summary: {
      total_tasks: 1,
      queued_tasks: 0,
      active_tasks: status === "RUNNING" ? 1 : 0,
      succeeded_tasks: status === "COMPLETED" ? 1 : 0,
      failed_tasks: 0,
      cancelled_tasks: 0,
      invalidated_tasks: 0,
      configured_concurrency: 1,
      actual_concurrency: status === "RUNNING" ? 1 : 0,
      peak_concurrency: 1,
      input_tokens: 10,
      output_tokens: 2,
      elapsed_ms: 1200,
    },
    tasks: [
      {
        attempt: 1,
        max_attempts: 3,
        input_tokens: 10,
        output_tokens: 2,
        streaming: { used: false },
        attempts: [],
        ...task,
      },
    ],
    events: [
      {
        sequence: 1,
        event_id: `EVT_${runId}`,
        run_id: runId,
        task_id: task.task_id,
        event_type: eventType,
        message: `synthetic event for ${runId}`,
        payload: {},
        created_at: "2026-12-18T10:00:06Z",
      },
    ],
    next_cursor: 1,
    server_time: "2026-12-18T10:00:07Z",
  };
}

function monitorDetail(runId: string, taskId: string) {
  return {
    schema_version: "1.0.0",
    project_id: "PRJ_1",
    run_id: runId,
    task: { task_id: taskId, run_id: runId, status: "SUCCEEDED" },
    request: {},
    attempts: [],
    validated_result: null,
    server_time: "2026-12-18T10:00:07Z",
  };
}

describe("Stage 39 execution monitor task selector", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  function monitorFetch() {
    const runA = { ...runDone, run_id: "RUN_A", chapter_id: "CH001", status: "RUNNING", task_count: 1, succeeded_tasks: 0, model: "model-a", created_at: "2026-12-18T10:00:00Z" };
    const runB = { ...runDone, run_id: "RUN_B", chapter_id: "CH002", status: "COMPLETED", task_count: 1, succeeded_tasks: 1, model: "model-b", created_at: "2026-12-18T11:00:00Z" };
    return vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects/PRJ_1/runs") return json([runA, runB]);
      if (url.includes("/runs/RUN_A/monitor/tasks/")) return json(monitorDetail("RUN_A", "T_A"));
      if (url.includes("/runs/RUN_B/monitor/tasks/")) return json(monitorDetail("RUN_B", "T_B"));
      if (url.includes("/runs/RUN_A/monitor")) {
        return json(
          monitorResponse("RUN_A", "RUNNING", {
            task_id: "T_A",
            chapter_id: "CH001",
            window_id: "W_A",
            status: "RUNNING",
            cancel_requested: false,
          }),
        );
      }
      if (url.includes("/runs/RUN_B/monitor")) {
        return json(
          monitorResponse(
            "RUN_B",
            "COMPLETED",
            {
              task_id: "T_B",
              chapter_id: "CH002",
              window_id: "W_B",
              status: "SUCCEEDED",
              cancel_requested: false,
            },
            "TASK_COMPLETED",
          ),
        );
      }
      return json({});
    });
  }

  it("switches audit runs within the project and never mixes their tasks or events", async () => {
    const fetchMock = monitorFetch();
    vi.stubGlobal("fetch", fetchMock);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <I18nProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/projects/PRJ_1/ai-monitor"]}>
            <Routes>
              <Route path="/projects/:projectId/ai-monitor" element={<AiMonitorPage />} />
              <Route path="/projects/:projectId/ai-monitor/:runId" element={<AiMonitorPage />} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );

    const runSelect = (await screen.findByLabelText("当前审校任务")) as HTMLSelectElement;
    await waitFor(() => expect(runSelect.value).toBe("RUN_A"));
    expect(await screen.findByText("W_A")).toBeInTheDocument();
    const optionB = within(runSelect).getByRole("option", { name: /RUN_B/ }) as HTMLOptionElement;
    const optionText = optionB.textContent || "";
    expect(optionText).toContain("CH002");
    expect(optionText).toContain("model-b");
    expect(optionText).toContain("已完成");
    expect(optionText).toMatch(/2026/);

    fireEvent.change(runSelect, { target: { value: "RUN_B" } });
    await waitFor(() =>
      expect((screen.getByLabelText("当前审校任务") as HTMLSelectElement).value).toBe("RUN_B"),
    );
    expect(await screen.findByText("W_B")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("W_A")).not.toBeInTheDocument());
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/runs/RUN_A/monitor"))).toBe(true);
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/runs/RUN_B/monitor"))).toBe(true);
    expect(screen.queryByText("synthetic event for RUN_A")).not.toBeInTheDocument();
  });

  it("shows the selector and an empty state when the project has no runs", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/session") return json(session);
        if (url === "/api/projects/PRJ_1/runs") return json([]);
        return json({});
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <I18nProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/projects/PRJ_1/ai-monitor"]}>
            <Routes>
              <Route path="/projects/:projectId/ai-monitor" element={<AiMonitorPage />} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );
    expect(await screen.findByText("执行监控")).toBeInTheDocument();
    const runSelect = screen.getByLabelText("当前审校任务") as HTMLSelectElement;
    expect(runSelect).toBeInTheDocument();
    expect(runSelect.disabled).toBe(true);
    expect(await screen.findByText("还没有审校任务")).toBeInTheDocument();
  });
});

describe("Stage 39 project-level navigation", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("keeps all four project pages reachable with project id and empty states", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/session") return json(session);
        if (url === "/api/health") {
          return json({
            status: "ok",
            version: "0.2",
            data_dir_writable: true,
            app_db_ready: true,
            report_dataset_configured: true,
            project_count: 1,
          });
        }
        if (url === "/api/projects") return json([project]);
        if (url === "/api/providers") return json([]);
        if (url === "/api/projects/PRJ_1/runs") return json([]);
        return json({});
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const rendered = render(
      <I18nProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/projects/PRJ_1/tasks"]}>
            <App />
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );

    const nav = await screen.findByTestId("project-nav");
    const links = within(nav).getAllByRole("link");
    expect(within(nav).getByRole("link", { name: "审校任务进度" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/tasks",
    );
    expect(within(nav).getByRole("link", { name: "执行监控" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/ai-monitor",
    );
    expect(within(nav).getByRole("link", { name: "原译对照" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/alignment",
    );
    expect(within(nav).getByRole("link", { name: "质检结果" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/results",
    );
    expect(within(nav).getByRole("link", { name: "质检报告" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/reports",
    );
    expect(links).toHaveLength(5);
    const topbar = rendered.container.querySelector(".ta-topbar");
    expect(topbar?.contains(nav)).toBe(true);
    expect(rendered.container.querySelector(".ta-content [data-testid='project-nav']")).toBeNull();
    expect(await within(topbar as HTMLElement).findByText("Bracket Project")).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "审校任务进度" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(await screen.findByText("还没有审校任务")).toBeInTheDocument();

    fireEvent.click(within(nav).getByRole("link", { name: "执行监控" }));
    expect(await screen.findByRole("heading", { name: "执行监控" })).toBeInTheDocument();
    await waitFor(() =>
      expect(within(screen.getByTestId("project-nav")).getByRole("link", { name: "执行监控" }))
        .toHaveAttribute("aria-current", "page"),
    );
    expect(screen.getByLabelText("当前审校任务")).toBeDisabled();
    expect(await screen.findByText("还没有审校任务")).toBeInTheDocument();

    fireEvent.click(
      within(screen.getByTestId("project-nav")).getByRole("link", { name: "质检结果" }),
    );
    expect(await screen.findByRole("heading", { name: "质检结果" })).toBeInTheDocument();
    await waitFor(() =>
      expect(within(screen.getByTestId("project-nav")).getByRole("link", { name: "质检结果" }))
        .toHaveAttribute("aria-current", "page"),
    );
    expect(screen.getByTestId("results-toolbar")).toBeInTheDocument();
    expect(screen.getByLabelText("审校任务")).toBeDisabled();
    expect(screen.getByLabelText("严重程度")).toBeInTheDocument();
    expect(screen.getByLabelText("类别")).toBeInTheDocument();
    expect(screen.getByLabelText("搜索")).toBeInTheDocument();
    expect(screen.getByText("没有可显示的结果。")).toBeInTheDocument();

    fireEvent.click(
      within(screen.getByTestId("project-nav")).getByRole("link", { name: "质检报告" }),
    );
    expect(await screen.findByRole("heading", { name: "质检报告" })).toBeInTheDocument();
    await waitFor(() =>
      expect(within(screen.getByTestId("project-nav")).getByRole("link", { name: "质检报告" }))
        .toHaveAttribute("aria-current", "page"),
    );
    expect(await screen.findByText("该项目还没有审校任务。")).toBeInTheDocument();

    fireEvent.click(
      within(screen.getByTestId("project-nav")).getByRole("link", { name: "审校任务进度" }),
    );
    expect(
      await screen.findByRole("heading", { name: "审校任务进度" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("project-nav")).toBeInTheDocument();
  });
});
