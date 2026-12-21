import { useEffect, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { clearSessionForTests } from "../api/client";
import { alignmentLink, issueSourceParagraphId } from "../issueLinks";
import { AlignmentEditorPage } from "../pages/AlignmentEditor";
import { ResultsPage } from "../pages/Results";
import { App } from "../App";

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

function NavigateCapture({ onNavigate }: { onNavigate: (fn: ReturnType<typeof useNavigate>) => void }) {
  const navigate = useNavigate();
  useEffect(() => {
    onNavigate(navigate);
  }, [navigate, onNavigate]);
  return null;
}

const session = { token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" };
const project = {
  project_id: "PRJ_1",
  name: "Project",
  status: "EXTRACTED",
  created_at: "2026-12-10T00:00:00Z",
  updated_at: "2026-12-10T00:00:00Z",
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
  issue_count: 2,
  provider_id: "PRV_1",
  provider_name: "Provider",
  model: "model",
  prompt_id: "translation_audit.chapter_audit",
  prompt_version: "1.3.0",
  created_at: "2026-12-10T00:00:00Z",
};

function relation(
  index: number,
  source: { id: string; text: string; node_type?: string; ordinal?: number }[],
  target: { id: string; text: string; node_type?: string; ordinal?: number }[],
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

function viewResponse(
  relations: ReturnType<typeof relation>[],
  chapterId = "CH001",
  sourceTitle = "Chapter One",
  targetTitle = "第 1 章",
  chapters?: { chapter_id: string; source_chapter_ids: string[]; target_chapter_ids: string[]; relation?: string; status?: string; relation_count: number }[],
) {
  return {
    project_id: "PRJ_1",
    chapter_id: chapterId,
    chapter: {
      chapter_id: chapterId,
      source_chapter_ids: [`S_${chapterId}`],
      target_chapter_ids: [`T_${chapterId}`],
      source_title: sourceTitle,
      target_title: targetTitle,
      relation: "ONE_TO_ONE",
      status: "HIGH",
    },
    relations,
    total: relations.length,
    offset: 0,
    limit: relations.length,
    has_more: false,
    stats: {},
    chapters:
      chapters ||
      [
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

function makeOneToOne(count: number, chapterId = "CH001", sourceTitle = "Chapter One", targetTitle = "第 1 章") {
  const relations = Array.from({ length: count }, (_, index) => {
    const ordinal = index + 1;
    const suffix = String(ordinal).padStart(4, "0");
    const sourceText = chapterId === "CH001" && ordinal === 1
      ? "First chapter source [1]."
      : chapterId === "CH002" && ordinal === 1
        ? "Second chapter source [1]."
        : `Source paragraph ${ordinal} [note].`;
    return relation(
      ordinal,
      [{ id: `S_${chapterId}_P${suffix}`, text: sourceText, ordinal }],
      [{ id: `T_${chapterId}_P${suffix}`, text: `Target paragraph ${ordinal} [注]。`, ordinal }],
    );
  });
  return viewResponse(relations, chapterId, sourceTitle, targetTitle);
}

function standardFetch(options: {
  view?: unknown | ((url: string) => unknown);
  runs?: unknown[];
  report?: unknown;
}) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/session") return json(session);
    if (url === "/api/projects/PRJ_1") return json(project);
    if (url === "/api/providers") return json([]);
    if (url === "/api/projects/PRJ_1/runs") return json(options.runs || []);
    if (url.includes("/alignment/view")) {
      const view = options.view;
      return json(typeof view === "function" ? (view as (value: string) => unknown)(url) : view);
    }
    if (url.endsWith("/alignment/manual/history")) return json({ history: [] });
    if (url.endsWith("/alignment/ai/realign/status")) return json({ status: "IDLE" });
    if (url.includes("/alignment/manual/change") && (init?.method || "GET") === "POST") {
      return json({ chapter_id: "CH001" });
    }
    if (url.endsWith("/report-dataset")) {
      return json(
        options.report || {
          schema_version: "1.0.0",
          generated_at: null,
          source_run_id: "RUN_1",
          human_verification: "Not performed",
          metadata: {},
          issues: [],
        },
      );
    }
    return json({});
  });
}

describe("Stage 40 source & translation reader", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("uses the unified page name and exposes contextual calibration actions only when selected", async () => {
    const fetchMock = standardFetch({ view: makeOneToOne(2) });
    vi.stubGlobal("fetch", fetchMock);
    const rendered = renderWithProviders(
      <Routes>
        <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
      </Routes>,
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    const bodyText = rendered.container.textContent || "";
    expect(bodyText).not.toMatch(/对齐校准|对照阅读|规则 \d|1→N|N→1|未匹配原文 2|已定位|上一页|下一页/);
    expect(screen.getByLabelText("章节")).toBeInTheDocument();
    expect(screen.getByText("Chapter One")).toBeInTheDocument();
    expect(screen.getByText("第 1 章")).toBeInTheDocument();
    expect(screen.queryByTestId("reader-filters")).toBeNull();
    expect(screen.queryByTestId("reader-tools")).toBeNull();
    expect(screen.queryByTestId("reader-context-actions")).toBeNull();
    expect(rendered.container.querySelector(".ta-reader-relation.active")).toBeNull();
    expect(rendered.container.textContent || "").not.toContain("AL_CH001_0001");

    fireEvent.click(rendered.container.querySelector(".ta-reader-relation") as HTMLElement);
    expect(await screen.findByTestId("reader-context-actions")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "解除关系" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "标记未匹配" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "标记待确认" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "解除关系" }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) =>
            String(url).endsWith("/alignment/manual/change") &&
            (init?.method || "GET") === "POST",
        ),
      ).toBe(true),
    );
    const changeCall = fetchMock.mock.calls.find(([url]) =>
      String(url).endsWith("/alignment/manual/change"),
    );
    expect(JSON.parse(String(changeCall?.[1]?.body))).toMatchObject({
      action: "unlink",
      chapter_id: "CH001",
      alignment_id: "AL_CH001_0001",
    });

    fireEvent.click(screen.getByRole("button", { name: "校准工具" }));
    expect(await screen.findByTestId("reader-tools")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "修改历史" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "撤销最近一次" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "建立人工关系" }));
    expect(screen.getByRole("button", { name: "建立关系" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "局部 AI 重新对齐" }));
    expect(screen.getByRole("button", { name: "规划局部 AI 任务" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "运行 AI 重新对齐" })).toBeInTheDocument();
  });

  it.each([30, 150, 500])(
    "renders all %i chapter paragraphs in one continuous flow without pagination",
    async (count) => {
      const view = makeOneToOne(count);
      const fetchMock = standardFetch({ view });
      vi.stubGlobal("fetch", fetchMock);
      const rendered = renderWithProviders(
        <Routes>
          <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        </Routes>,
        "/projects/PRJ_1/alignment?chapter=CH001",
      );
      expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
      await waitFor(
        () =>
          expect(rendered.container.querySelectorAll(".ta-reader-relation").length).toBe(count),
        { timeout: 5000 },
      );
      const sourceNodes = rendered.container.querySelectorAll(
        '.ta-reader-paragraph[data-side="source"]',
      );
      const targetNodes = rendered.container.querySelectorAll(
        '.ta-reader-paragraph[data-side="target"]',
      );
      expect(sourceNodes.length).toBe(count);
      expect(targetNodes.length).toBe(count);
      const sourceIds = Array.from(sourceNodes).map((node) => node.getAttribute("data-paragraph-id"));
      expect(new Set(sourceIds).size).toBe(count);
      expect(sourceIds[0]).toBe("S_CH001_P0001");
      expect(sourceIds[sourceIds.length - 1]).toBe(`S_CH001_P${String(count).padStart(4, "0")}`);
      expect(rendered.container.querySelector(".ta-reader-relation:last-child")?.textContent).toContain(
        `Target paragraph ${count} [注]。`,
      );
      expect(screen.queryByRole("button", { name: "上一页" })).toBeNull();
      expect(screen.queryByRole("button", { name: "下一页" })).toBeNull();
      expect(rendered.container.querySelector(".ta-reader-list.ta-paged")).toBeNull();
      // One full-chapter request family, never an offset-paged UI.
      const viewCalls = fetchMock.mock.calls
        .map(([url]) => String(url))
        .filter((url) => url.includes("/alignment/view"));
      expect(viewCalls.every((url) => new URL(url, "http://local").searchParams.get("offset") === "0")).toBe(true);
    },
    15000,
  );

  it("loads every API page when a chapter is larger than the 500-group page cap", async () => {
    const all = makeOneToOne(7).relations;
    const offsets: number[] = [];
    const fetchMock = standardFetch({
      view: (url: string) => {
        const offset = Number(new URL(url, "http://local").searchParams.get("offset") || "0");
        offsets.push(offset);
        const page = all.slice(offset, Math.min(all.length, offset + (offset === 0 ? 5 : 5)));
        return {
          ...viewResponse(page),
          relations: page,
          total: all.length,
          offset,
          limit: page.length,
          has_more: offset + page.length < all.length,
        };
      },
    });
    vi.stubGlobal("fetch", fetchMock);
    const rendered = renderWithProviders(
      <Routes>
        <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
      </Routes>,
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    await waitFor(() =>
      expect(rendered.container.querySelectorAll(".ta-reader-relation").length).toBe(7),
    );
    expect(offsets).toEqual([0, 5]);
    expect(rendered.container.querySelector(".ta-reader-relation:last-child")?.textContent).toContain(
      "Target paragraph 7 [注]。",
    );
  });

  it("keeps one-to-many, many-to-one, unmatched source and unmatched target relations intact", async () => {
    const relations = [
      relation(
        1,
        [{ id: "S_CH001_P0001", text: "One source for two targets." }],
        [
          { id: "T_CH001_P0001", text: "目标一。" },
          { id: "T_CH001_P0002", text: "目标二。" },
        ],
        { relation_type: "ONE_TO_MANY", status: "MEDIUM", origin: "AI" },
      ),
      relation(
        2,
        [
          { id: "S_CH001_P0002", text: "Source two A." },
          { id: "S_CH001_P0003", text: "Source two B." },
        ],
        [{ id: "T_CH001_P0003", text: "Two sources for one target." }],
        { relation_type: "MANY_TO_ONE", status: "HIGH" },
      ),
      relation(
        3,
        [{ id: "S_CH001_P0004", text: "Only in source." }],
        [],
        { relation_type: "UNMATCHED_SOURCE", status: "UNRESOLVED" },
      ),
      relation(
        4,
        [],
        [{ id: "T_CH001_P0004", text: "Only in target." }],
        { relation_type: "UNMATCHED_TARGET", status: "UNRESOLVED" },
      ),
    ];
    vi.stubGlobal("fetch", standardFetch({ view: viewResponse(relations) }));
    const rendered = renderWithProviders(
      <Routes>
        <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
      </Routes>,
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    await waitFor(() =>
      expect(rendered.container.querySelectorAll(".ta-reader-relation").length).toBe(4),
    );
    const rows = rendered.container.querySelectorAll(".ta-reader-relation");
    expect(rows[0].querySelectorAll(".ta-reader-pane.source .ta-reader-paragraph").length).toBe(1);
    expect(rows[0].querySelectorAll(".ta-reader-pane.target .ta-reader-paragraph").length).toBe(2);
    expect(rows[0].textContent).toContain("目标一。");
    expect(rows[0].textContent).toContain("目标二。");
    expect(rows[1].querySelectorAll(".ta-reader-pane.source .ta-reader-paragraph").length).toBe(2);
    expect(rows[1].querySelectorAll(".ta-reader-pane.target .ta-reader-paragraph").length).toBe(1);
    expect(rows[1].textContent).toContain("Source two A.");
    expect(rows[1].textContent).toContain("Source two B.");
    expect(rows[2].textContent).toContain("Only in source.");
    expect(rows[2].textContent).toContain("未匹配原文");
    expect(rows[3].textContent).toContain("Only in target.");
    expect(rows[3].textContent).toContain("未匹配译文");
    expect(rows[0].textContent).toContain("一对多");
    expect(rows[1].textContent).toContain("多对一");
  });

  it("loads the selected chapter without stale content and supports back/forward chapter history", async () => {
    const chapters = [
      { chapter_id: "CH001", source_chapter_ids: ["S_CH001"], target_chapter_ids: ["T_CH001"], relation: "ONE_TO_ONE", status: "HIGH", relation_count: 1 },
      { chapter_id: "CH002", source_chapter_ids: ["S_CH002"], target_chapter_ids: ["T_CH002"], relation: "ONE_TO_ONE", status: "HIGH", relation_count: 1 },
    ];
    const view1 = viewResponse(makeOneToOne(1, "CH001").relations, "CH001", "Chapter One", "第 1 章", chapters);
    const view2 = viewResponse(makeOneToOne(1, "CH002").relations, "CH002", "Chapter Two", "第 2 章", chapters);
    vi.stubGlobal(
      "fetch",
      standardFetch({
        view: (url: string) => (url.includes("chapter_id=CH002") ? view2 : view1),
      }),
    );
    let navigateFn: ReturnType<typeof useNavigate> | null = null;
    const rendered = renderWithProviders(
      <>
        <LocationProbe />
        <NavigateCapture onNavigate={(fn) => { navigateFn = fn; }} />
        <Routes>
          <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        </Routes>
      </>,
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect(await screen.findByText("First chapter source [1].")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("章节"), { target: { value: "CH002" } });
    expect(await screen.findByText("Second chapter source [1].")).toBeInTheDocument();
    expect(screen.queryByText("First chapter source [1].")).toBeNull();
    expect(screen.getByText("Chapter Two")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("chapter=CH002"));

    act(() => {
      navigateFn?.(-1);
    });
    expect(await screen.findByText("First chapter source [1].")).toBeInTheDocument();
    expect(screen.queryByText("Second chapter source [1].")).toBeNull();
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("chapter=CH001"));

    act(() => {
      navigateFn?.(1);
    });
    expect(await screen.findByText("Second chapter source [1].")).toBeInTheDocument();
    expect(rendered.container.querySelector(".ta-reader-relation")?.textContent).toContain("Target paragraph 1 [注]。");
  });
});

describe("Stage 40 one-time source navigation", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
    clearSessionForTests();
  });

  const issues = [
    {
      issue_id: "ISS_1",
      chapter_id: "CH001",
      severity: 2,
      confidence: 0.8,
      normalized_category: "SEMANTIC_ACCURACY",
      normalized_subtype: "MISINTERPRETATION",
      description: "First synthetic issue.",
      semantic_difference: "差异一。",
      suggested_revision: "修订一。",
      source_evidence: [
        { paragraph_id: "S_CH001_P0002", quote: "Located source paragraph two.", status: "PRESENT" },
        { paragraph_id: "S_CH001_P0003", quote: "Neighbor source paragraph three.", status: "PRESENT" },
      ],
      target_evidence: [{ paragraph_id: "T_CH001_P0001", quote: "目标译文一。", status: "PRESENT" }],
    },
    {
      issue_id: "ISS_2",
      chapter_id: "CH001",
      severity: 3,
      confidence: 0.7,
      normalized_category: "CONTENT_COMPLETENESS",
      normalized_subtype: "PARTIAL_OMISSION",
      description: "Second synthetic issue.",
      semantic_difference: "差异二。",
      suggested_revision: "修订二。",
      source_evidence: [{ paragraph_id: "S_CH001_P0004", quote: "Located source paragraph four.", status: "PRESENT" }],
      target_evidence: [{ paragraph_id: "T_CH001_P0004", quote: "目标译文四。", status: "PRESENT" }],
    },
  ];

  function navigationRelations() {
    return [
      relation(1, [{ id: "S_CH001_P0001", text: "Source one." }], [{ id: "T_CH001_P0001", text: "目标译文一。" }]),
      relation(
        2,
        [
          { id: "S_CH001_P0002", text: "Located source paragraph two." },
          { id: "S_CH001_P0003", text: "Neighbor source paragraph three." },
        ],
        [{ id: "T_CH001_P0002", text: "目标译文二。" }],
        { relation_type: "MANY_TO_ONE", status: "MEDIUM" },
      ),
      relation(3, [{ id: "S_CH001_P0003", text: "Neighbor source paragraph three." }], [{ id: "T_CH001_P0003", text: "目标译文三。" }]),
      relation(4, [{ id: "S_CH001_P0004", text: "Located source paragraph four." }], [{ id: "T_CH001_P0004", text: "目标译文四。" }]),
    ];
  }

  function navigationFetch() {
    const calls: { url: string; method: string; body?: string }[] = [];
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
      if (url === "/api/projects/PRJ_1/runs") return json([run]);
      if (url === "/api/projects/PRJ_1/runs/RUN_1") return json(run);
      if (url.includes("/report-dataset")) return json(report);
      if (url.includes("/alignment/view")) return json(viewResponse(navigationRelations()));
      if (url.endsWith("/alignment/manual/history")) return json({ history: [] });
      if (url.endsWith("/alignment/ai/realign/status")) return json({ status: "IDLE" });
      return json({});
    });
    return { fetchMock, calls };
  }

  function stubScrollIntoView() {
    const scrolled: HTMLElement[] = [];
    const spy = vi.fn(function (this: HTMLElement, _options?: ScrollIntoViewOptions) {
      scrolled.push(this);
    });
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
      configurable: true,
      value: spy,
    });
    return { scrolled, spy };
  }

  it("uses source evidence deterministically and never falls back to a target paragraph", () => {
    expect(issueSourceParagraphId(issues[0] as any)).toBe("S_CH001_P0002");
    expect(
      issueSourceParagraphId({
        ...issues[0],
        source_evidence: [],
        context_evidence: { source: { anchor_paragraph_ids: ["S_CONTEXT_ANCHOR"], paragraphs: [] } },
      } as any),
    ).toBe("S_CONTEXT_ANCHOR");
    expect(
      issueSourceParagraphId({
        ...issues[0],
        source_evidence: [],
        context_evidence: undefined,
      } as any),
    ).toBeNull();
    const link = alignmentLink("PRJ_1", "RUN_1", issues[1] as any);
    const parsed = new URL(link, "http://localhost");
    expect(parsed.pathname).toBe("/projects/PRJ_1/alignment");
    expect(parsed.searchParams.get("chapter")).toBe("CH001");
    expect(parsed.searchParams.get("locate")).toBe("source");
    expect(parsed.searchParams.get("paragraph")).toBe("S_CH001_P0004");
    expect(parsed.searchParams.get("target")).toBeNull();
    expect(parsed.searchParams.get("issue")).toBeNull();
  });

  it("opens from results, centers and flashes the source paragraph twice, cleans params and never mutates alignment", async () => {
    const { fetchMock, calls } = navigationFetch();
    const { scrolled, spy } = stubScrollIntoView();
    vi.stubGlobal("fetch", fetchMock);
    const rendered = renderWithProviders(
      <>
        <LocationProbe />
        <Routes>
          <Route path="/results/:projectId/:runId" element={<ResultsPage />} />
          <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        </Routes>
      </>,
      "/results/PRJ_1/RUN_1",
    );
    const link = await screen.findByRole("link", { name: "在原文里查看" });
    expect(link.getAttribute("href")).toContain("/projects/PRJ_1/alignment?");
    expect(link.getAttribute("href")).toContain("locate=source");
    expect(link.getAttribute("href")).toContain("paragraph=S_CH001_P0002");
    fireEvent.click(link);

    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    await waitFor(() =>
      expect(
        rendered.container.querySelector('[data-locate-flash="S_CH001_P0002"]'),
      ).not.toBeNull(),
    );
    // Source side P0002 is used instead of target T0001; the many-to-one
    // relation stays intact and no relation becomes selected/locked.
    expect(scrolled.length).toBe(1);
    const target = scrolled[0];
    expect(target.getAttribute("data-paragraph-id")).toBe("S_CH001_P0002");
    expect(target.getAttribute("data-side")).toBe("source");
    expect(target.closest(".ta-reader-pane.source")).not.toBeNull();
    expect(spy.mock.calls[0][0]).toMatchObject({ block: "center" });
    expect(rendered.container.querySelectorAll(".ta-reader-locate-flash").length).toBe(1);
    expect(rendered.container.querySelector('[data-locate-flash="T_CH001_P0001"]')).toBeNull();
    expect(rendered.container.querySelector(".ta-reader-relation.active")).toBeNull();
    const manyToOneRow = rendered.container.querySelector('[data-alignment-id="AL_CH001_0002"]');
    expect(manyToOneRow).not.toBeNull();
    expect(manyToOneRow?.querySelectorAll(".ta-reader-pane.source .ta-reader-paragraph").length).toBe(2);
    expect(manyToOneRow?.querySelectorAll(".ta-reader-pane.target .ta-reader-paragraph").length).toBe(1);
    expect(screen.queryByTestId("reader-context-actions")).toBeNull();
    expect(rendered.container.textContent || "").not.toContain("已定位");

    await waitFor(() => {
      const locationText = screen.getByTestId("location").textContent || "";
      expect(locationText).toContain("chapter=CH001");
      expect(locationText).toContain("run=RUN_1");
      expect(locationText).not.toContain("locate=");
      expect(locationText).not.toContain("paragraph=");
      expect(locationText).not.toContain("nonce=");
      expect(locationText).not.toContain("issue=");
      expect(locationText).not.toContain("source=");
      expect(locationText).not.toContain("target=");
    });

    expect(calls.filter((call) => call.method !== "GET")).toEqual([]);
    expect(
      calls.some((call) =>
        /\/manual\/change|\/manual\/undo|\/alignment\/ai\/run|\/runs\/[^/]+\/(start|cancel|resume)/.test(
          call.url,
        ),
      ),
    ).toBe(false);
    const viewCalls = calls.filter((call) => call.url.includes("/alignment/view"));
    expect(viewCalls.length).toBeGreaterThan(0);
    expect(calls.filter((call) => call.url.startsWith("/api/providers"))).toHaveLength(1);

    // Animation state is temporary and restores ordinary paragraph structure.
    await waitFor(
      () => expect(rendered.container.querySelector(".ta-reader-locate-flash")).toBeNull(),
      { timeout: 3000 },
    );
    expect(rendered.container.querySelector('[data-paragraph-id="S_CH001_P0002"][data-side="source"]')).not.toBeNull();
    expect(rendered.container.querySelectorAll(".ta-reader-relation.active").length).toBe(0);
  });

  it("handles consecutive different issue destinations with distinct targets", async () => {
    const { fetchMock, calls } = navigationFetch();
    const { scrolled } = stubScrollIntoView();
    vi.stubGlobal("fetch", fetchMock);
    let navigateFn: ReturnType<typeof useNavigate> | null = null;
    const rendered = renderWithProviders(
      <>
        <LocationProbe />
        <NavigateCapture onNavigate={(fn) => { navigateFn = fn; }} />
        <Routes>
          <Route path="/results/:projectId/:runId" element={<ResultsPage />} />
          <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        </Routes>
      </>,
      "/results/PRJ_1/RUN_1",
    );
    const firstLink = await screen.findByRole("link", { name: "在原文里查看" });
    fireEvent.click(firstLink);
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    await waitFor(() =>
      expect(rendered.container.querySelector('[data-locate-flash="S_CH001_P0002"]')).not.toBeNull(),
    );
    expect(scrolled[scrolled.length - 1].getAttribute("data-paragraph-id")).toBe("S_CH001_P0002");

    // Back to Results, pick the second issue, then jump to its own source paragraph.
    act(() => {
      navigateFn?.(-1);
    });
    const rows = await waitFor(() => {
      const items = rendered.container.querySelectorAll(".ta-issue-row");
      expect(items.length).toBe(2);
      return items;
    });
    fireEvent.click(rows[1]);
    await waitFor(() =>
      expect(
        screen.getByRole("link", { name: "在原文里查看" }).getAttribute("href"),
      ).toContain("paragraph=S_CH001_P0004"),
    );
    fireEvent.click(screen.getByRole("link", { name: "在原文里查看" }));
    await waitFor(() =>
      expect(rendered.container.querySelector('[data-locate-flash="S_CH001_P0004"]')).not.toBeNull(),
    );
    expect(rendered.container.querySelector('[data-locate-flash="S_CH001_P0002"]')).toBeNull();
    expect(scrolled[scrolled.length - 1].getAttribute("data-paragraph-id")).toBe("S_CH001_P0004");
    expect(rendered.container.querySelector(".ta-reader-relation.active")).toBeNull();
    expect(calls.filter((call) => call.method !== "GET")).toEqual([]);
  });

  it("leaves the chapter unchanged and shows a notice for an invalid target paragraph without writes", async () => {
    const fetchMock = standardFetch({ view: viewResponse(navigationRelations()) });
    vi.stubGlobal("fetch", fetchMock);
    const { spy } = stubScrollIntoView();
    const rendered = renderWithProviders(
      <>
        <LocationProbe />
        <Routes>
          <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        </Routes>
      </>,
      "/projects/PRJ_1/alignment?chapter=CH001&locate=source&paragraph=S_MISSING&nonce=bad",
    );
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    expect(
      await screen.findByText(/未找到该问题对应的原文段落/),
    ).toBeInTheDocument();
    expect(spy).not.toHaveBeenCalled();
    expect(rendered.container.querySelector(".ta-reader-locate-flash")).toBeNull();
    expect(screen.queryByTestId("reader-context-actions")).toBeNull();
    expect(screen.getByText("Located source paragraph two.")).toBeInTheDocument();
    await waitFor(() => {
      const locationText = screen.getByTestId("location").textContent || "";
      expect(locationText).toContain("chapter=CH001");
      expect(locationText).not.toContain("locate=");
      expect(locationText).not.toContain("paragraph=");
    });
    expect(fetchMock.mock.calls.some(([, init]) => (init?.method || "GET") !== "GET")).toBe(false);
  });

  it("respects prefers-reduced-motion by centering without flashing", async () => {
    const fetchMock = standardFetch({ view: viewResponse(navigationRelations()) });
    vi.stubGlobal("fetch", fetchMock);
    const { spy } = stubScrollIntoView();
    const originalMatchMedia = window.matchMedia;
    window.matchMedia = vi.fn().mockReturnValue({ matches: true }) as unknown as typeof window.matchMedia;
    try {
      const rendered = renderWithProviders(
        <Routes>
          <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        </Routes>,
        "/projects/PRJ_1/alignment?chapter=CH001&locate=source&paragraph=S_CH001_P0002&nonce=motion",
      );
      expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
      await waitFor(() => expect(spy).toHaveBeenCalled());
      expect(spy.mock.calls[0][0]).toEqual({ behavior: "auto", block: "center" });
      expect(rendered.container.querySelector(".ta-reader-locate-flash")).toBeNull();
      expect(rendered.container.querySelector('[data-paragraph-id="S_CH001_P0002"][data-side="source"]')).not.toBeNull();
    } finally {
      window.matchMedia = originalMatchMedia;
    }
  });
});

describe("Stage 40 global topbar integration", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("renders project navigation inside the single global topbar and hides it outside projects", async () => {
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
          <MemoryRouter initialEntries={["/projects/PRJ_1/results"]}>
            <App />
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );
    const topbar = rendered.container.querySelector(".ta-topbar") as HTMLElement;
    expect(topbar).not.toBeNull();
    expect(await within(topbar).findByText("Project")).toBeInTheDocument();
    const nav = await screen.findByTestId("project-nav");
    expect(topbar.contains(nav)).toBe(true);
    expect(rendered.container.querySelectorAll(".ta-topbar").length).toBe(1);
    expect(rendered.container.querySelectorAll(".ta-project-nav").length).toBe(0);
    expect(rendered.container.querySelectorAll("[data-testid='project-nav']").length).toBe(1);
    expect(within(nav).getAllByRole("link")).toHaveLength(5);
    expect(within(nav).getByRole("link", { name: "原译对照" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/alignment",
    );
    expect(within(nav).getByRole("link", { name: "质检结果" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(within(nav).queryByText("Project")).toBeNull();
    expect(within(topbar).getAllByText("Project")).toHaveLength(1);
    expect(rendered.container.querySelector(".ta-sidebar")).not.toBeNull();
    expect(within(nav).getByRole("link", { name: "执行监控" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/ai-monitor",
    );
    expect(within(nav).getByRole("link", { name: "审校任务进度" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/tasks",
    );
    expect(within(nav).getByRole("link", { name: "质检报告" })).toHaveAttribute(
      "href",
      "/projects/PRJ_1/reports",
    );

    fireEvent.click(within(nav).getByRole("link", { name: "执行监控" }));
    await waitFor(() =>
      expect(
        within(screen.getByTestId("project-nav")).getByRole("link", { name: "执行监控" }),
      ).toHaveAttribute("aria-current", "page"),
    );
  });

  it("does not render project navigation on non-project pages", async () => {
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
        if (url === "/api/providers/presets") {
          return json({ schema_version: "1.0.0", catalog_version: "2026.12.07", source_urls: [], presets: [] });
        }
        return json({});
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <I18nProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/providers"]}>
            <App />
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );
    expect(await screen.findByText("Provider 预设")).toBeInTheDocument();
    expect(screen.queryByTestId("project-nav")).toBeNull();
    expect(screen.getByText("我的项目")).toBeInTheDocument();
  });
});
