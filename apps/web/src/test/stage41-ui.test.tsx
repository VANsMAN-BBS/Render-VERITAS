import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { clearSessionForTests } from "../api/client";
import { App } from "../App";
import { ProjectNav } from "../components/ProjectNav";
import { IssueHighlightedText, segmentIssueHighlights } from "../components/HighlightedText";
import { AlignmentEditorPage } from "../pages/AlignmentEditor";
import { useAppStore } from "../store/appStore";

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

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}{location.search}</div>;
}

const session = { token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" };
const project = {
  project_id: "PRJ_1",
  name: "Stage 41 Synthetic Project",
  status: "ALIGNED",
  created_at: "2026-12-10T00:00:00Z",
  updated_at: "2026-12-10T00:00:00Z",
  files: [],
};
const projectDetail = {
  ...project,
  last_used_at: "2026-12-10T00:00:00Z",
  files: [],
  extraction: {},
};
const provider = {
  provider_id: "PRV_1",
  name: "Synthetic Provider",
  provider_type: "OPENAI_COMPATIBLE",
  provider_kind: "OPENCODE_GO",
  protocol: "OPENAI_CHAT",
  base_url: "https://example.test",
  model: "synthetic-model",
  temperature: 0.2,
  max_output_tokens: 4096,
  timeout_seconds: 180,
  enabled: true,
  has_api_key: true,
};
const health = {
  status: "ok",
  version: "0.2",
  data_dir_writable: true,
  app_db_ready: true,
  report_dataset_configured: true,
  project_count: 1,
};
const run = {
  run_id: "RUN_1",
  project_id: "PRJ_1",
  chapter_id: "CH001",
  status: "COMPLETED",
  task_count: 1,
  succeeded_tasks: 1,
  failed_tasks: 0,
  validation_failures: 0,
  issue_count: 1,
  provider_id: "PRV_1",
  provider_name: "Synthetic Provider",
  model: "synthetic-model",
  prompt_id: "translation_audit.chapter_audit",
  prompt_version: "1.3.0",
  created_at: "2026-12-10T00:00:00Z",
};

type ParagraphInput = { id: string; text: string; node_type?: string; ordinal?: number };

function relation(
  index: number,
  source: ParagraphInput[],
  target: ParagraphInput[],
  opts: Partial<{
    relation_type: string;
    origin: string;
    status: string;
    confidence: number;
    locked: boolean;
    alignment_id: string;
  }> = {},
) {
  return {
    alignment_id: opts.alignment_id || `AL_CH001_${String(index).padStart(4, "0")}`,
    relation_type: opts.relation_type || "ONE_TO_ONE",
    origin: opts.origin || "RULE",
    status: opts.status || "HIGH",
    confidence: opts.confidence ?? 0.9,
    locked: opts.locked ?? false,
    method: "RULE",
    source_paragraphs: source.map((item, position) => ({
      paragraph_id: item.id,
      text: item.text,
      node_type: item.node_type || "BODY_PARAGRAPH",
      ordinal: item.ordinal ?? position + 1,
    })),
    target_paragraphs: target.map((item, position) => ({
      paragraph_id: item.id,
      text: item.text,
      node_type: item.node_type || "BODY_PARAGRAPH",
      ordinal: item.ordinal ?? position + 1,
    })),
  };
}

function viewResponse(relations: ReturnType<typeof relation>[], chapterId = "CH001") {
  return {
    project_id: "PRJ_1",
    chapter_id: chapterId,
    chapter: {
      chapter_id: chapterId,
      source_chapter_ids: [`S_${chapterId}`],
      target_chapter_ids: [`T_${chapterId}`],
      source_title: "Chapter One",
      target_title: "第 1 章",
      relation: "ONE_TO_ONE",
      status: "HIGH",
    },
    relations,
    total: relations.length,
    offset: 0,
    limit: relations.length,
    has_more: false,
    stats: {},
    chapters: [
      {
        chapter_id: chapterId,
        source_chapter_ids: [`S_${chapterId}`],
        target_chapter_ids: [`T_${chapterId}`],
        relation: "ONE_TO_ONE",
        status: "HIGH",
        relation_count: relations.length,
      },
    ],
  };
}

function issue(
  issueId: string,
  quotes: Array<{ side: "source" | "target"; paragraphId: string; quote: string }>,
  chapterId = "CH001",
) {
  return {
    issue_id: issueId,
    chapter_id: chapterId,
    severity: 2,
    confidence: 0.8,
    normalized_category: "SEMANTIC_ACCURACY",
    normalized_subtype: "MISINTERPRETATION",
    description: `Synthetic issue ${issueId}`,
    semantic_difference: "差异。",
    suggested_revision: "修订。",
    source_evidence: quotes
      .filter((item) => item.side === "source")
      .map((item) => ({ paragraph_id: item.paragraphId, quote: item.quote, status: "PRESENT" })),
    target_evidence: quotes
      .filter((item) => item.side === "target")
      .map((item) => ({ paragraph_id: item.paragraphId, quote: item.quote, status: "PRESENT" })),
  };
}

function sampleRows() {
  return [relation(1, [{ id: "S_CH001_P0001", text: "First source paragraph." }], [{ id: "T_CH001_P0001", text: "第一段译文。" }])];
}

function appFetch(options: {
  alignmentView?: unknown;
  alignmentError?: { status: number; message: string } | null;
  issues?: unknown[];
} = {}) {
  const calls: Array<{ url: string; method: string; body?: string }> = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method || "GET").toUpperCase();
    calls.push({ url, method, body: init?.body ? String(init.body) : undefined });
    if (url === "/api/session") return json(session);
    if (url === "/api/health") return json(health);
    if (url === "/api/projects") return json([project]);
    if (url === "/api/providers") return json([provider]);
    if (url === "/api/providers/presets") {
      return json({ schema_version: "1.0.0", catalog_version: "2026.12.07", source_urls: [], presets: [] });
    }
    if (url === "/api/review-batches") return json([]);
    if (url === "/api/projects/PRJ_1") return json(projectDetail);
    if (url === "/api/projects/PRJ_1/runs") return json([run]);
    if (url === "/api/projects/PRJ_1/runs/RUN_1") return json(run);
    if (url.includes("/runs/RUN_1/monitor")) return json({ events: [], next_cursor: 0 });
    if (url === "/api/projects/PRJ_1/runs/RUN_1/tasks") return json({ tasks: [] });
    if (url.endsWith("/report-dataset")) {
      return json({
        schema_version: "1.0.0",
        generated_at: null,
        source_run_id: "RUN_1",
        human_verification: "Not performed",
        metadata: {},
        issues: options.issues || [],
      });
    }
    if (url.includes("/alignment/view")) {
      if (options.alignmentError) {
        return json(
          { error: { code: "ALIGNMENT_EDIT_ERROR", message: options.alignmentError.message } },
          options.alignmentError.status,
        );
      }
      return json(options.alignmentView || viewResponse(sampleRows()));
    }
    if (url.endsWith("/alignment/manual/history")) return json({ history: [] });
    if (url.endsWith("/alignment/ai/realign/status")) return json({ status: "IDLE" });
    if (url.endsWith("/alignment/ai/status")) return json({ status: "IDLE", task_count: 0 });
    if (url.endsWith("/alignment/stats")) return json({ status: "ALIGNED", job: { status: "DONE" } });
    if (url.endsWith("/alignment/chapters")) return json({ groups: [] });
    if (url === "/api/projects/PRJ_1/extraction") return json({ sides: {} });
    if (url === "/api/projects/PRJ_1/extraction/versions") return json({ versions: [] });
    return json({});
  });
  return { fetchMock, calls };
}

async function renderAppAt(
  route: string,
  options: Parameters<typeof appFetch>[0] = {},
) {
  const { fetchMock, calls } = appFetch(options);
  vi.stubGlobal("fetch", fetchMock);
  const rendered = renderWithProviders(
    <>
      <LocationProbe />
      <App />
    </>,
    route,
  );
  return { rendered, fetchMock, calls };
}

describe("Stage 41 global topbar three-zone layout", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
    useAppStore.setState({ currentProjectId: null, lastRunId: null, lastRunProjectId: null });
  });

  it("keeps the same three topbar zones and right actions outside a project", async () => {
    for (const route of ["/", "/projects", "/providers"]) {
      const { rendered: view } = await renderAppAt(route);
      const topbar = await waitFor(() => {
        const node = view.container.querySelector(".ta-topbar") as HTMLElement | null;
        expect(node).not.toBeNull();
        return node as HTMLElement;
      });
      await within(topbar).findByText("已配置 AI 服务商");
      expect(view.container.querySelectorAll(".ta-topbar").length).toBe(1);
      expect(topbar.querySelectorAll("header").length).toBe(0);
      const zones = Array.from(topbar.children) as HTMLElement[];
      expect(zones.map((node) => node.className)).toEqual([
        "ta-topbar-context",
        "ta-topbar-middle",
        "ta-topbar-actions",
      ]);
      const middle = topbar.querySelector('[data-testid="topbar-middle"]') as HTMLElement;
      expect(middle.className).toBe("ta-topbar-middle");
      expect(middle.childNodes.length).toBe(0);
      expect(view.container.querySelector('[data-testid="project-nav"]')).toBeNull();
      const actions = zones[2];
      expect(actions).toBe(topbar.lastElementChild);
      expect(within(actions).getByText("已配置 AI 服务商")).toBeInTheDocument();
      expect(within(actions).getByRole("button", { name: "English" })).toBeInTheDocument();
      expect(within(actions).getByRole("button", { name: "设置" })).toBeInTheDocument();
      expect(within(actions).getAllByRole("button")).toHaveLength(2);
      expect(view.container.querySelector(".ta-project-nav")).toBeNull();
      view.unmount();
    }
  });

  it("keeps the same three-zone topbar with project navigation inside a project", async () => {
    const routes = [
      "/projects/PRJ_1",
      "/projects/PRJ_1/alignment?chapter=CH001",
      "/projects/PRJ_1/tasks",
      "/projects/PRJ_1/ai-monitor",
      "/projects/PRJ_1/results",
      "/projects/PRJ_1/reports",
    ];
    for (const route of routes) {
      const { rendered: view } = await renderAppAt(route);
      const topbar = await waitFor(() => {
        const node = view.container.querySelector(".ta-topbar") as HTMLElement | null;
        expect(node).not.toBeNull();
        return node as HTMLElement;
      });
      const nav = await within(topbar).findByTestId("project-nav");
      await within(topbar).findByText("Stage 41 Synthetic Project");
      expect(view.container.querySelectorAll(".ta-topbar").length).toBe(1);
      const zones = Array.from(topbar.children) as HTMLElement[];
      expect(zones.map((node) => node.className)).toEqual([
        "ta-topbar-context",
        "ta-topbar-middle",
        "ta-topbar-actions",
      ]);
      const middle = topbar.querySelector('[data-testid="topbar-middle"]') as HTMLElement;
      expect(middle.contains(nav)).toBe(true);
      expect(topbar.querySelectorAll('[data-testid="project-nav"]').length).toBe(1);
      expect(view.container.querySelector(".ta-content [data-testid='project-nav']")).toBeNull();
      expect(view.container.querySelector(".ta-project-nav")).toBeNull();
      expect(within(nav).getAllByRole("link")).toHaveLength(5);
      const actions = zones[2];
      expect(actions).toBe(topbar.lastElementChild);
      expect(within(actions).getByText("已配置 AI 服务商")).toBeInTheDocument();
      expect(within(actions).getByRole("button", { name: "English" })).toBeInTheDocument();
      expect(within(actions).getByRole("button", { name: "设置" })).toBeInTheDocument();
      for (const link of within(nav).getAllByRole("link")) {
        expect(link.getAttribute("href")).toContain("/projects/PRJ_1/");
      }
      view.unmount();
    }
  });

  it("lists five project navigation entries in the required order", () => {
    const view = renderWithProviders(
      <ProjectNav projectId="PRJ_1" />,
      "/projects/PRJ_1/tasks",
    );
    const nav = screen.getByTestId("project-nav");
    const links = within(nav).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("data-nav"))).toEqual([
      "tasks",
      "monitor",
      "reader",
      "results",
      "reports",
    ]);
    expect(links.map((link) => link.textContent)).toEqual([
      "审校任务进度",
      "执行监控",
      "原译对照",
      "质检结果",
      "质检报告",
    ]);
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/projects/PRJ_1/tasks",
      "/projects/PRJ_1/ai-monitor",
      "/projects/PRJ_1/alignment",
      "/projects/PRJ_1/results",
      "/projects/PRJ_1/reports",
    ]);
    view.unmount();
  });

  it("marks reader active only on alignment routes and preserves legacy active rules", () => {
    const cases: Array<[string, string[]]> = [
      ["/projects/PRJ_1/tasks", ["tasks"]],
      ["/projects/PRJ_1/ai-monitor", ["monitor"]],
      ["/projects/PRJ_1/alignment", ["reader"]],
      ["/projects/PRJ_1/alignment?chapter=CH001&run=RUN_1", ["reader"]],
      [
        "/projects/PRJ_1/alignment?chapter=CH001&run=RUN_1&locate=source&paragraph=S_CH001_P0001&nonce=x",
        ["reader"],
      ],
      ["/projects/PRJ_1/alignment/preview", ["reader"]],
      ["/projects/PRJ_1/alignment-monitor", []],
      ["/projects/PRJ_1/results", ["results"]],
      ["/projects/PRJ_1/reports", ["reports"]],
      ["/results/PRJ_1/RUN_1", ["results"]],
      ["/runs/PRJ_1/RUN_1", ["tasks"]],
      ["/batches/PRJ_1/BATCH_1", ["tasks"]],
      ["/projects/PRJ_2/alignment", []],
    ];
    for (const [route, activeKeys] of cases) {
      const view = renderWithProviders(<ProjectNav projectId="PRJ_1" />, route);
      const nav = view.container.querySelector('[data-testid="project-nav"]') as HTMLElement;
      const active = Array.from(nav.querySelectorAll("a[aria-current='page']")).map((link) =>
        link.getAttribute("data-nav"),
      );
      expect(active).toEqual(activeKeys);
      if (route === "/projects/PRJ_1/alignment?chapter=CH001&run=RUN_1") {
        expect(nav.querySelector("[data-nav='reader']")?.getAttribute("aria-current")).toBe("page");
        expect(nav.querySelector("[data-nav='results']")?.getAttribute("aria-current")).toBeNull();
      }
      view.unmount();
    }
  });

  it("opens the reader from the fifth nav entry with project id and no legacy locate params", async () => {
    const { rendered: view, calls } = await renderAppAt("/projects/PRJ_1/tasks");
    const nav = await screen.findByTestId("project-nav");
    fireEvent.click(within(nav).getByRole("link", { name: "原译对照" }));
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    await waitFor(() => {
      const location = screen.getByTestId("location").textContent || "";
      expect(location).toBe("/projects/PRJ_1/alignment");
    });
    await waitFor(() =>
      expect(
        within(screen.getByTestId("project-nav")).getByRole("link", { name: "原译对照" }),
      ).toHaveAttribute("aria-current", "page"),
    );
    expect(
      within(screen.getByTestId("project-nav"))
        .getByRole("link", { name: "审校任务进度" })
        .getAttribute("aria-current"),
    ).toBeNull();
    expect(calls.some((call) => call.url.includes("/alignment/view"))).toBe(true);
    expect(calls.filter((call) => call.method !== "GET")).toEqual([]);
  });

  it.each([
    "rule alignment is not available for this project",
    "chapter group not found: CH999",
  ])("keeps the reader frame with a guided empty state when alignment data is missing (%s)", async (message) => {
    const { rendered: view, calls } = await renderAppAt("/projects/PRJ_1/alignment", {
      alignmentError: { status: 400, message },
    });
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    expect(await screen.findByText("暂无可对照的章节")).toBeInTheDocument();
    expect(view.container.querySelector('[data-testid="reader-topline"]')).not.toBeNull();
    expect(view.container.querySelector(".ta-reader-card")).not.toBeNull();
    expect(screen.getByRole("link", { name: "前往项目详情" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1",
    );
    expect(screen.getByRole("link", { name: "返回项目" })).toHaveAttribute("href", "/projects/PRJ_1");
    expect(screen.queryByText("出错了")).toBeNull();
    expect(screen.queryByText(message)).toBeNull();
    expect(screen.getByTestId("project-nav")).toBeInTheDocument();
    await waitFor(() =>
      expect(
        within(screen.getByTestId("project-nav")).getByRole("link", { name: "原译对照" }),
      ).toHaveAttribute("aria-current", "page"),
    );
    expect(calls.filter((call) => call.method !== "GET")).toEqual([]);
  });
});

describe("Stage 41 paragraph selection vs issue highlight clicks", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
    useAppStore.setState({ currentProjectId: null, lastRunId: null, lastRunProjectId: null });
  });

  function readerFetch(options: { view: unknown; issues?: unknown[]; runs?: unknown[] }) {
    const calls: Array<{ url: string; method: string; body?: string }> = [];
    const issues = options.issues || [];
    const runs = options.runs || [{ ...run, issue_count: issues.length }];
    const report = {
      schema_version: "1.0.0",
      generated_at: null,
      source_run_id: "RUN_1",
      human_verification: "Not performed",
      metadata: {},
      issues,
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method || "GET").toUpperCase();
      calls.push({ url, method, body: init?.body ? String(init.body) : undefined });
      if (url === "/api/session") return json(session);
      if (url === "/api/projects/PRJ_1") return json(project);
      if (url === "/api/providers") return json([]);
      if (url === "/api/projects/PRJ_1/runs") return json(runs);
      if (url.includes("/alignment/view")) return json(options.view);
      if (url.endsWith("/alignment/manual/history")) return json({ history: [] });
      if (url.endsWith("/alignment/ai/realign/status")) return json({ status: "IDLE" });
      if (url.includes("/alignment/manual/change")) return json({ chapter_id: "CH001" });
      if (url.endsWith("/report-dataset")) return json(report);
      return json({});
    });
    return { fetchMock, calls };
  }

  async function renderReader(options: { view: unknown; issues?: unknown[]; runs?: unknown[] }) {
    const { fetchMock, calls } = readerFetch(options);
    vi.stubGlobal("fetch", fetchMock);
    const view = renderWithProviders(
      <>
        <LocationProbe />
        <Routes>
          <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
          <Route path="/results/:projectId/:runId" element={<div>results route</div>} />
        </Routes>
      </>,
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    await waitFor(() =>
      expect(view.container.querySelector(".ta-reader-paragraph")).not.toBeNull(),
    );
    return { ...view, fetchMock, calls };
  }

  function paragraphElement(container: HTMLElement, paragraphId: string, side = "source") {
    const node = container.querySelector(
      `[data-paragraph-id="${paragraphId}"][data-side="${side}"]`,
    ) as HTMLElement | null;
    if (!node) throw new Error(`paragraph not found: ${paragraphId} (${side})`);
    return node;
  }

  function bodyElement(paragraph: HTMLElement) {
    const body = paragraph.querySelector("p") as HTMLElement | null;
    if (!body) throw new Error("paragraph body <p> missing");
    return body;
  }

  function exactTextNode(root: HTMLElement, expected: string) {
    const node = Array.from(root.childNodes).find(
      (item) => item.nodeType === Node.TEXT_NODE && (item.textContent || "") === expected,
    );
    if (!node) {
      const current = Array.from(root.childNodes)
        .map((item) => `${item.nodeName}:${item.textContent || ""}`)
        .join(" | ");
      throw new Error(`text node not found: ${JSON.stringify(expected)}; got ${current}`);
    }
    return node;
  }

  async function waitForIssueMarks(container: HTMLElement, count: number) {
    await waitFor(() =>
      expect(container.querySelectorAll("mark.ta-issue-highlight-action").length).toBe(count),
    );
  }

  it("selects the relation from plain text before and after a middle issue sentence, while only the highlight jumps", async () => {
    const text = "普通文字 A。这里是存在质检问题的句子。普通文字 B。";
    const quote = "这里是存在质检问题的句子。";
    const view = viewResponse([
      relation(
        1,
        [{ id: "S_CH001_P0001", text }],
        [{ id: "T_CH001_P0001", text: "译文段落。" }],
      ),
    ]);
    const issues = [issue("ISS_MID", [{ side: "source", paragraphId: "S_CH001_P0001", quote }])];

    // Click plain text A: selects the relation, shows actions, never navigates.
    const first = await renderReader({ view, issues });
    await waitForIssueMarks(first.container, 1);
    const paragraphA = paragraphElement(first.container, "S_CH001_P0001");
    const bodyA = bodyElement(paragraphA);
    expect(paragraphA.getAttribute("role")).toBeNull();
    expect(paragraphA.classList.contains("issue-linked")).toBe(true);
    const markA = bodyA.querySelector("mark.ta-issue-highlight-action") as HTMLElement;
    expect(markA.textContent).toBe(quote);
    expect(markA.getAttribute("data-issue-id")).toBe("ISS_MID");
    fireEvent.click(exactTextNode(bodyA, "普通文字 A。"));
    expect(
      first.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    expect(first.container.querySelectorAll('[data-testid="reader-context-actions"]').length).toBe(1);
    expect(screen.getByTestId("location").textContent).toBe(
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect(first.calls.filter((call) => call.method !== "GET")).toEqual([]);
    first.unmount();

    // Click plain text B: selects the same relation and still never navigates.
    const second = await renderReader({ view, issues });
    await waitForIssueMarks(second.container, 1);
    const bodyB = bodyElement(paragraphElement(second.container, "S_CH001_P0001"));
    fireEvent.click(exactTextNode(bodyB, "普通文字 B。"));
    expect(
      second.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    expect(second.container.querySelectorAll('[data-testid="reader-context-actions"]').length).toBe(1);
    expect(screen.getByTestId("location").textContent).toBe(
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect(second.calls.filter((call) => call.method !== "GET")).toEqual([]);
    second.unmount();

    // Click the actual highlighted sentence: jumps to the correct issue only.
    const third = await renderReader({ view, issues });
    await waitForIssueMarks(third.container, 1);
    const markC = third.container.querySelector("mark.ta-issue-highlight-action") as HTMLElement;
    fireEvent.click(markC);
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_MID",
    );
    expect(third.calls.filter((call) => call.method !== "GET")).toEqual([]);
    third.unmount();
  });

  it("distinguishes a leading highlighted sentence from the plain text that follows it", async () => {
    const text = "开头的问题句。后面的普通文字。";
    const quote = "开头的问题句。";
    const view = viewResponse([
      relation(1, [{ id: "S_CH001_P0001", text }], [{ id: "T_CH001_P0001", text: "译文。" }]),
    ]);
    const issues = [issue("ISS_START", [{ side: "source", paragraphId: "S_CH001_P0001", quote }])];

    const navigation = await renderReader({ view, issues });
    await waitForIssueMarks(navigation.container, 1);
    fireEvent.click(navigation.container.querySelector("mark.ta-issue-highlight-action") as HTMLElement);
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_START",
    );
    navigation.unmount();

    const selection = await renderReader({ view, issues });
    await waitForIssueMarks(selection.container, 1);
    const body = bodyElement(paragraphElement(selection.container, "S_CH001_P0001"));
    fireEvent.click(exactTextNode(body, "后面的普通文字。"));
    expect(
      selection.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    expect(screen.getByTestId("location").textContent).toBe(
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    selection.unmount();
  });

  it("distinguishes a trailing highlighted sentence from the plain text before it", async () => {
    const text = "前面的普通文字。末尾的问题句。";
    const quote = "末尾的问题句。";
    const view = viewResponse([
      relation(1, [{ id: "S_CH001_P0001", text }], [{ id: "T_CH001_P0001", text: "译文。" }]),
    ]);
    const issues = [issue("ISS_END", [{ side: "source", paragraphId: "S_CH001_P0001", quote }])];

    const selection = await renderReader({ view, issues });
    await waitForIssueMarks(selection.container, 1);
    const body = bodyElement(paragraphElement(selection.container, "S_CH001_P0001"));
    fireEvent.click(exactTextNode(body, "前面的普通文字。"));
    expect(
      selection.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    expect(screen.getByTestId("location").textContent).toBe(
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    selection.unmount();

    const navigation = await renderReader({ view, issues });
    await waitForIssueMarks(navigation.container, 1);
    fireEvent.click(navigation.container.querySelector("mark.ta-issue-highlight-action") as HTMLElement);
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_END",
    );
    navigation.unmount();
  });

  it("jumps from each of two different issue regions in the same paragraph to its own issue", async () => {
    const text = "普通开头。第一个问题句。中间普通文字。第二个问题句。普通结尾。";
    const view = viewResponse([
      relation(1, [{ id: "S_CH001_P0001", text }], [{ id: "T_CH001_P0001", text: "译文。" }]),
    ]);
    const issues = [
      issue("ISS_A", [{ side: "source", paragraphId: "S_CH001_P0001", quote: "第一个问题句。" }]),
      issue("ISS_B", [{ side: "source", paragraphId: "S_CH001_P0001", quote: "第二个问题句。" }]),
    ];

    const probe = await renderReader({ view, issues });
    await waitForIssueMarks(probe.container, 2);
    const marks = Array.from(probe.container.querySelectorAll("mark.ta-issue-highlight-action"));
    expect(marks.map((mark) => mark.getAttribute("data-issue-id"))).toEqual(["ISS_A", "ISS_B"]);
    expect(marks.map((mark) => mark.textContent)).toEqual(["第一个问题句。", "第二个问题句。"]);
    const body = bodyElement(paragraphElement(probe.container, "S_CH001_P0001"));
    fireEvent.click(exactTextNode(body, "中间普通文字。"));
    expect(probe.container.querySelectorAll(".ta-reader-relation.active").length).toBe(1);
    expect(screen.getByTestId("location").textContent).toBe(
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    probe.unmount();

    const first = await renderReader({ view, issues });
    await waitForIssueMarks(first.container, 2);
    fireEvent.click(
      first.container.querySelector("mark.ta-issue-highlight-action[data-issue-id='ISS_A']") as HTMLElement,
    );
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_A",
    );
    first.unmount();

    const second = await renderReader({ view, issues });
    await waitForIssueMarks(second.container, 2);
    fireEvent.click(
      second.container.querySelector("mark.ta-issue-highlight-action[data-issue-id='ISS_B']") as HTMLElement,
    );
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_B",
    );
    second.unmount();
  });

  it("keeps boundaries exact when highlighted sentences are adjacent to plain text or other issues", async () => {
    const adjacentText = "相邻第一问题。相邻第二问题。";
    const adjacentView = viewResponse([
      relation(
        1,
        [{ id: "S_CH001_P0001", text: "紧邻前文。紧邻问题句。紧邻后文。" }],
        [{ id: "T_CH001_P0001", text: "译文。" }],
      ),
      relation(
        2,
        [{ id: "S_CH001_P0002", text: adjacentText }],
        [{ id: "T_CH001_P0002", text: "译文二。" }],
      ),
    ]);
    const adjacentIssues = [
      issue("ISS_TOUCH_A", [
        { side: "source", paragraphId: "S_CH001_P0002", quote: "相邻第一问题。" },
      ]),
      issue("ISS_TOUCH_B", [
        { side: "source", paragraphId: "S_CH001_P0002", quote: "相邻第二问题。" },
      ]),
    ];
    const allIssues = [
      issue("ISS_ADJ", [{ side: "source", paragraphId: "S_CH001_P0001", quote: "紧邻问题句。" }]),
      ...adjacentIssues,
    ];

    // Plain text before and after the highlight remain separate selectable text nodes.
    const selection = await renderReader({ view: adjacentView, issues: allIssues });
    await waitForIssueMarks(selection.container, 3);
    const body = bodyElement(paragraphElement(selection.container, "S_CH001_P0001"));
    expect(Array.from(body.childNodes).map((node) => node.textContent)).toEqual([
      "紧邻前文。",
      "紧邻问题句。",
      "紧邻后文。",
    ]);
    fireEvent.click(exactTextNode(body, "紧邻前文。"));
    expect(
      selection.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    expect(screen.getByTestId("location").textContent).toBe(
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    selection.unmount();

    // The text immediately following the highlight also selects the relation.
    const after = await renderReader({ view: adjacentView, issues: allIssues });
    await waitForIssueMarks(after.container, 3);
    const afterBody = bodyElement(paragraphElement(after.container, "S_CH001_P0001"));
    fireEvent.click(exactTextNode(afterBody, "紧邻后文。"));
    expect(
      after.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    after.unmount();

    // The highlight itself navigates.
    const nav = await renderReader({ view: adjacentView, issues: allIssues });
    await waitForIssueMarks(nav.container, 3);
    fireEvent.click(
      nav.container.querySelector(
        "[data-paragraph-id='S_CH001_P0001'] mark.ta-issue-highlight-action",
      ) as HTMLElement,
    );
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_ADJ",
    );
    nav.unmount();

    // Two adjacent issue highlights are discrete click targets.
    const touching = await renderReader({ view: adjacentView, issues: allIssues });
    await waitForIssueMarks(touching.container, 3);
    const touchingMarks = Array.from(
      touching.container.querySelectorAll(
        "[data-paragraph-id='S_CH001_P0002'] mark.ta-issue-highlight-action",
      ),
    );
    expect(touchingMarks.map((mark) => mark.textContent)).toEqual([
      "相邻第一问题。",
      "相邻第二问题。",
    ]);
    expect(touchingMarks.map((mark) => mark.getAttribute("data-issue-id"))).toEqual([
      "ISS_TOUCH_A",
      "ISS_TOUCH_B",
    ]);
    fireEvent.click(touchingMarks[1]);
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_TOUCH_B",
    );
    touching.unmount();
  });

  it("resolves overlapping issue highlights deterministically using the issue order", () => {
    const segments = segmentIssueHighlights("前文。重叠问题句。后文。", [
      { issueId: "ISS_FIRST", quotes: ["重叠问题句。"] },
      { issueId: "ISS_SECOND", quotes: ["重叠问题句。"] },
    ]);
    expect(segments.map((segment) => [segment.text, segment.issueIds])).toEqual([
      ["前文。", []],
      ["重叠问题句。", ["ISS_FIRST", "ISS_SECOND"]],
      ["后文。", []],
    ]);
  });

  it("keeps issue highlight clicks isolated from parent paragraph clicks", () => {
    const onParentClick = vi.fn();
    const onIssueActivate = vi.fn();
    const view = render(
      <div data-testid="parent" onClick={onParentClick}>
        <IssueHighlightedText
          text="普通前文。问题句。普通后文。"
          marks={[{ issueId: "ISS_ISOLATED", quotes: ["问题句。"] }]}
          onIssueActivate={onIssueActivate}
        />
      </div>,
    );
    const parent = view.getByTestId("parent");
    const plain = Array.from(parent.childNodes).find(
      (node) => node.nodeType === Node.TEXT_NODE && node.textContent === "普通前文。",
    ) as Node;
    fireEvent.click(plain);
    expect(onParentClick).toHaveBeenCalledTimes(1);
    expect(onIssueActivate).not.toHaveBeenCalled();
    onParentClick.mockClear();

    const mark = view.getByRole("button", { name: "ISS_ISOLATED" });
    fireEvent.click(mark);
    expect(onIssueActivate).toHaveBeenCalledWith("ISS_ISOLATED");
    expect(onParentClick).not.toHaveBeenCalled();
    onIssueActivate.mockClear();

    fireEvent.keyDown(mark, { key: "Enter" });
    expect(onIssueActivate).toHaveBeenCalledWith("ISS_ISOLATED");
    fireEvent.keyDown(mark, { key: " " });
    expect(onIssueActivate).toHaveBeenCalledTimes(2);
    expect(onParentClick).not.toHaveBeenCalled();
  });

  it("keeps ordinary paragraph selection for paragraphs without issues", async () => {
    const view = viewResponse([
      relation(
        1,
        [{ id: "S_CH001_P0001", text: "完全没有质检问题的普通段落。" }],
        [{ id: "T_CH001_P0001", text: "普通译文。" }],
      ),
    ]);
    const reader = await renderReader({ view, issues: [] });
    await waitFor(() =>
      expect(
        reader.calls.some((call) => call.url.endsWith("/report-dataset")),
      ).toBe(true),
    );
    expect(reader.container.querySelectorAll("mark.ta-issue-highlight-action").length).toBe(0);
    const paragraph = paragraphElement(reader.container, "S_CH001_P0001");
    expect(paragraph.classList.contains("issue-linked")).toBe(false);
    const body = bodyElement(paragraph);
    expect(body.querySelectorAll("mark").length).toBe(0);
    fireEvent.click(paragraph);
    expect(
      reader.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    expect(reader.container.querySelectorAll('[data-testid="reader-context-actions"]').length).toBe(1);
    expect(screen.getByRole("button", { name: "解除关系" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "标记未匹配" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "标记待确认" })).toBeInTheDocument();
    expect(screen.getByTestId("location").textContent).toBe(
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect(reader.calls.filter((call) => call.method !== "GET")).toEqual([]);
  });

  it("selects the complete one-to-many and many-to-one relation from plain text", async () => {
    const view = viewResponse([
      relation(
        1,
        [{ id: "S_CH001_P0001", text: "一对多关系的原文普通文字。" }],
        [
          { id: "T_CH001_P0001", text: "一对多译文一。" },
          { id: "T_CH001_P0002", text: "一对多译文二。" },
        ],
        { relation_type: "ONE_TO_MANY", status: "MEDIUM", confidence: 0.7 },
      ),
      relation(
        2,
        [
          { id: "S_CH001_P0002", text: "多对一原文一，普通文字。" },
          { id: "S_CH001_P0003", text: "多对一原文二，普通文字。" },
        ],
        [{ id: "T_CH001_P0003", text: "多对一译文。" }],
        { relation_type: "MANY_TO_ONE", status: "HIGH" },
      ),
    ]);
    const reader = await renderReader({ view, issues: [] });
    await waitFor(() =>
      expect(reader.calls.some((call) => call.url.endsWith("/report-dataset"))).toBe(true),
    );
    const oneToMany = paragraphElement(reader.container, "S_CH001_P0001");
    fireEvent.click(oneToMany);
    expect(
      reader.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    expect(reader.container.querySelectorAll(".ta-reader-relation.active").length).toBe(1);
    const oneToManyRow = reader.container.querySelector(
      '[data-alignment-id="AL_CH001_0001"]',
    ) as HTMLElement;
    expect(oneToManyRow.querySelectorAll(".ta-reader-pane.source .ta-reader-paragraph").length).toBe(1);
    expect(oneToManyRow.querySelectorAll(".ta-reader-pane.target .ta-reader-paragraph").length).toBe(2);
    expect(within(oneToManyRow).getByText("一对多")).toBeInTheDocument();

    const manyToOneSecondSource = paragraphElement(reader.container, "S_CH001_P0003");
    fireEvent.click(manyToOneSecondSource);
    expect(
      reader.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0002");
    expect(reader.container.querySelectorAll(".ta-reader-relation.active").length).toBe(1);
    const manyToOneRow = reader.container.querySelector(
      '[data-alignment-id="AL_CH001_0002"]',
    ) as HTMLElement;
    expect(manyToOneRow.querySelectorAll(".ta-reader-pane.source .ta-reader-paragraph").length).toBe(2);
    expect(manyToOneRow.querySelectorAll(".ta-reader-pane.target .ta-reader-paragraph").length).toBe(1);
    expect(within(manyToOneRow).getByText("多对一")).toBeInTheDocument();
    expect(reader.container.querySelectorAll('[data-testid="reader-context-actions"]').length).toBe(1);
    expect(screen.getByTestId("location").textContent).toBe(
      "/projects/PRJ_1/alignment?chapter=CH001",
    );

    // The calibration action is bound to the full selected relation.
    fireEvent.click(screen.getByRole("button", { name: "解除关系" }));
    await waitFor(() =>
      expect(
        reader.calls.some(
          (call) =>
            call.url.endsWith("/alignment/manual/change") && call.method === "POST",
        ),
      ).toBe(true),
    );
    const changeCall = reader.calls.find((call) =>
      call.url.endsWith("/alignment/manual/change"),
    );
    expect(JSON.parse(changeCall?.body || "{}")).toMatchObject({
      action: "unlink",
      chapter_id: "CH001",
      alignment_id: "AL_CH001_0002",
    });
  });

  it("jumps from highlighted target text and still selects the relation from target plain text", async () => {
    const view = viewResponse([
      relation(
        1,
        [{ id: "S_CH001_P0001", text: "源文普通段落。" }],
        [{ id: "T_CH001_P0001", text: "译文普通前文。译文问题句。译文普通后文。" }],
      ),
    ]);
    const issues = [
      issue("ISS_TARGET", [{ side: "target", paragraphId: "T_CH001_P0001", quote: "译文问题句。" }]),
    ];
    const selection = await renderReader({ view, issues });
    await waitForIssueMarks(selection.container, 1);
    const targetParagraph = paragraphElement(selection.container, "T_CH001_P0001", "target");
    const targetBody = bodyElement(targetParagraph);
    expect(targetBody.querySelector("mark.ta-issue-highlight-action")?.getAttribute("data-issue-id")).toBe(
      "ISS_TARGET",
    );
    fireEvent.click(exactTextNode(targetBody, "译文普通前文。"));
    expect(
      selection.container
        .querySelector(".ta-reader-relation.active")
        ?.getAttribute("data-alignment-id"),
    ).toBe("AL_CH001_0001");
    selection.unmount();

    const navigation = await renderReader({ view, issues });
    await waitForIssueMarks(navigation.container, 1);
    fireEvent.click(navigation.container.querySelector("mark.ta-issue-highlight-action") as HTMLElement);
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_TARGET",
    );
  });

  it("navigates to the issue result on keyboard activation at the location boundary", async () => {
    const view = viewResponse([
      relation(
        1,
        [{ id: "S_CH001_P0001", text: "中间定位文本。开头问题句。末尾问题句。" }],
        [{ id: "T_CH001_P0001", text: "译文。" }],
      ),
    ]);
    const issues = [
      issue("ISS_KEYBOARD", [
        { side: "source", paragraphId: "S_CH001_P0001", quote: "开头问题句。" },
      ]),
    ];
    const reader = await renderReader({ view, issues });
    await waitForIssueMarks(reader.container, 1);
    const mark = reader.container.querySelector("mark.ta-issue-highlight-action") as HTMLElement;
    fireEvent.keyDown(mark, { key: " " });
    expect(await screen.findByTestId("location")).toHaveTextContent(
      "/results/PRJ_1/RUN_1?issue=ISS_KEYBOARD",
    );
    expect(reader.calls.filter((call) => call.method !== "GET")).toEqual([]);
  });

  it("keeps the Stage 40 one-time locate behavior intact", async () => {
    const text = "定位目标原文段落。";
    const view = viewResponse([
      relation(
        1,
        [{ id: "S_CH001_P0001", text }],
        [{ id: "T_CH001_P0001", text: "定位目标译文。" }],
      ),
    ]);
    const issues = [
      issue("ISS_LOCATE", [{ side: "source", paragraphId: "S_CH001_P0001", quote: "定位目标原文段落。" }]),
    ];
    const { fetchMock, calls } = readerFetch({ view, issues });
    vi.stubGlobal("fetch", fetchMock);
    const rendered = renderWithProviders(
      <>
        <LocationProbe />
        <Routes>
          <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        </Routes>
      </>,
      "/projects/PRJ_1/alignment?chapter=CH001&run=RUN_1&locate=source&paragraph=S_CH001_P0001&nonce=stage41",
    );
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    await waitFor(() =>
      expect(
        rendered.container.querySelector('[data-locate-flash="S_CH001_P0001"]'),
      ).not.toBeNull(),
    );
    await waitFor(() => {
      const location = screen.getByTestId("location").textContent || "";
      expect(location).toContain("chapter=CH001");
      expect(location).toContain("run=RUN_1");
      expect(location).not.toContain("locate=");
      expect(location).not.toContain("paragraph=");
      expect(location).not.toContain("nonce=");
    });
    expect(rendered.container.querySelectorAll(".ta-reader-relation.active").length).toBe(0);
    expect(rendered.container.querySelectorAll('[data-testid="reader-context-actions"]').length).toBe(0);
    expect(calls.filter((call) => call.method !== "GET")).toEqual([]);
    expect(
      rendered.container.querySelector(
        '[data-paragraph-id="S_CH001_P0001"][data-side="source"]',
      ),
    ).not.toBeNull();
  });
});
