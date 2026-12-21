import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { riskFlagLabel, statusLabel, structureTypeLabel, eventTypeLabel } from "../i18n/status";
import { PRODUCT_VERSION } from "../version";
import { ProjectsPage } from "../pages/Projects";
import { ResultsPage } from "../pages/Results";
import { WorkbenchPage } from "../pages/Workbench";
import { ProjectDetailPage } from "../pages/ProjectDetail";
import { AlignmentEditorPage } from "../pages/AlignmentEditor";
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

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}{location.search}</div>;
}

const session = { token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" };

const run = {
  run_id: "RUN_1",
  project_id: "PRJ_1",
  chapter_id: "CH001",
  status: "COMPLETED_WITH_ERRORS",
  task_count: 3,
  succeeded_tasks: 2,
  partially_completed_tasks: 0,
  failed_tasks: 1,
  validation_failures: 1,
  issue_count: 1,
  provider_id: "PRV_1",
  provider_name: "Provider",
  model: "model",
  prompt_id: "translation_audit.chapter_audit",
  prompt_version: "1.3.0",
  created_at: "2026-12-10T00:00:00Z",
};

const issue = {
  issue_id: "ISS_1",
  chapter_id: "CH001",
  severity: 3,
  confidence: 0.8,
  normalized_category: "SEMANTIC_ACCURACY",
  normalized_subtype: "MISINTERPRETATION",
  description: "测试问题。",
  semantic_difference: "语义差异。",
  suggested_revision: "参考修订。",
  source_evidence: [{ paragraph_id: "S_CH001_P0001", quote: "The keeper climbed the stairs.", status: "PRESENT" }],
  target_evidence: [{ paragraph_id: "T_CH001_P0001", quote: "守塔人爬上楼梯。", status: "PRESENT" }],
};

const alignmentView = {
  project_id: "PRJ_1",
  chapter_id: "CH001",
  chapter: {
    chapter_id: "CH001",
    source_chapter_ids: ["S_CH001"],
    target_chapter_ids: ["T_CH001"],
    source_title: "Chapter 1",
    target_title: "第 1 章",
    relation: "ONE_TO_ONE",
    status: "HIGH",
  },
  relations: [
    {
      alignment_id: "AL_CH001_0001",
      relation_type: "ONE_TO_ONE",
      origin: "RULE",
      status: "HIGH",
      confidence: 0.9,
      locked: false,
      method: "RULE",
      source_paragraphs: [{ paragraph_id: "S_CH001_P0001", text: "The keeper climbed the stairs.", ordinal: 1 }],
      target_paragraphs: [{ paragraph_id: "T_CH001_P0001", text: "守塔人爬上楼梯。", ordinal: 1 }],
    },
  ],
  total: 1,
  offset: 0,
  limit: 50,
  has_more: false,
  stats: { one_to_one: 1 },
  chapters: [
    {
      chapter_id: "CH001",
      source_chapter_ids: ["S_CH001"],
      target_chapter_ids: ["T_CH001"],
      relation: "ONE_TO_ONE",
      status: "HIGH",
      relation_count: 1,
    },
  ],
};

describe("Stage 35 UI", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("localizes built-in statuses and event labels without changing raw codes", () => {
    expect(statusLabel("COMPLETED_WITH_ERRORS", "zh-CN")).toBe("已完成（含错误）");
    expect(statusLabel("RUNNING", "zh-CN")).toBe("运行中");
    expect(statusLabel("UNMATCHED_TARGET", "zh-CN")).toBe("未匹配译文");
    expect(eventTypeLabel("RESPONSE_DELTA", "zh-CN")).toBe("流式响应片段");
    expect(eventTypeLabel("TASK_FAILED", "zh-CN")).toBe("任务执行失败");
    expect(structureTypeLabel("FRONT_MATTER", "zh-CN")).toBe("前置内容");
    expect(riskFlagLabel("GEOPOLITICAL_ENTITY_SUBSTITUTION", "zh-CN")).toBe("地缘实体替换");
    expect(riskFlagLabel("ACTION_SUBJECT_CHANGED", "zh-CN")).toBe("动作主体变更");
    expect(PRODUCT_VERSION).toBe("0.1.0-beta.4");
    expect(statusLabel("RUNNING", "en-US")).toBe("Running");
  });

  it("opens a properly structured create-project dialog", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects") return json([]);
      return json({});
    }));
    renderWithProviders(<ProjectsPage />);
    expect(await screen.findByText("还没有项目")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "新建项目" })[0]);
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveClass("ta-project-create-modal");
    expect(screen.getByLabelText(/项目名称/)).toHaveFocus();
    expect(screen.getByLabelText(/原文语言/)).toBeInTheDocument();
    expect(screen.getByLabelText(/译文语言/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("关闭"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("removes the redundant system-status card from the workbench", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/health") return json({ status: "ok", version: "0.2", data_dir_writable: true, app_db_ready: true, report_dataset_configured: true, project_count: 0 });
      if (url === "/api/projects") return json([]);
      if (url === "/api/providers") return json([]);
      if (url === "/api/review-batches") return json([]);
      return json({});
    }));
    renderWithProviders(<WorkbenchPage />);
    expect(await screen.findByText("工作台")).toBeInTheDocument();
    expect(screen.queryByText("系统状态")).not.toBeInTheDocument();
  });

  it("groups AI alignment settings and actions into separate compact control groups", async () => {
    let runBody: Record<string, unknown> | null = null;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/alignment/ai/run") && init?.body) {
        runBody = JSON.parse(String(init.body));
        return json({ status: "RUNNING" });
      }
      if (url === "/api/session") return json(session);
      if (url === "/api/projects/PRJ_1") {
        return json({
          project_id: "PRJ_1",
          name: "Project",
          status: "EXTRACTED",
          created_at: "2026-12-10T00:00:00Z",
          updated_at: "2026-12-10T00:00:00Z",
          last_used_at: "2026-12-10T00:00:00Z",
          files: [
            { side: "source", original_filename: "s.epub", stored_filename: "s.epub", format: "EPUB", sha256: "s", size_bytes: 1, imported_at: "2026-12-10T00:00:00Z" },
            { side: "target", original_filename: "t.epub", stored_filename: "t.epub", format: "EPUB", sha256: "t", size_bytes: 1, imported_at: "2026-12-10T00:00:00Z" },
          ],
          extraction: { source: { status: "EXTRACTED" }, target: { status: "EXTRACTED" } },
        });
      }
      if (url === "/api/projects/PRJ_1/extraction") {
        return json({
          project_id: "PRJ_1",
          sides: {
            source: { status: "EXTRACTED", chapters: [{ chapter_id: "CH001", title: "Chapter 1", ordinal: 1, paragraph_count: 10 }] },
            target: { status: "EXTRACTED", chapters: [{ chapter_id: "CH001", title: "第 1 章", ordinal: 1, paragraph_count: 10 }] },
          },
        });
      }
      if (url === "/api/projects/PRJ_1/extraction/versions") return json({ versions: [] });
      if (url === "/api/projects/PRJ_1/alignment/chapters") return json({ groups: [] });
      if (url === "/api/projects/PRJ_1/review-batches") return json([]);
      if (url === "/api/projects/PRJ_1/alignment/stats") {
        return json({ status: "ALIGNED", job: { status: "DONE" }, chapter_group_count: 1, matched_chapter_groups: 1, paragraph_group_count: 10 });
      }
      if (url === "/api/projects/PRJ_1/alignment/ai/status") {
        return json({ status: "SUCCEEDED", task_count: 2, estimated_input_tokens: 100, usage: { usage_available: true, input_tokens: 10, output_tokens: 5 } });
      }
      if (url === "/api/providers") {
        return json([{ provider_id: "PRV_1", name: "Provider", provider_type: "OPENAI_COMPATIBLE", provider_kind: "OPENCODE_GO", protocol: "OPENAI_CHAT", base_url: "https://example.test", model: "model", temperature: 0.2, max_output_tokens: 4096, timeout_seconds: 180, enabled: true, has_api_key: true }]);
      }
      return json({});
    }));
    const view = renderWithProviders(
      <Routes><Route path="/projects/:projectId" element={<ProjectDetailPage />} /></Routes>,
      "/projects/PRJ_1",
    );
    expect(await screen.findByText("执行配置")).toBeInTheDocument();
    expect(screen.getByText("执行操作")).toBeInTheDocument();
    expect(screen.getByLabelText(/每组候选数/)).toBeInTheDocument();
    const concurrencySelect = screen.getByLabelText(/对齐并发/) as HTMLSelectElement;
    expect(concurrencySelect.value).toBe("4");
    expect(Array.from(concurrencySelect.options).map((option) => option.value)).toEqual(["1", "2", "3", "4", "5", "6", "7", "8"]);
    expect(concurrencySelect.selectedOptions[0].textContent).toContain("默认");
    fireEvent.change(concurrencySelect, { target: { value: "8" } });
    expect(concurrencySelect.value).toBe("8");
    expect(screen.getByRole("button", { name: "规划 AI 任务" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "运行 AI 对齐" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "执行监控" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "运行 AI 对齐" }));
    await waitFor(() => expect(runBody?.concurrency).toBe(8));
    expect(view.container.querySelector(".ta-ai-controls")).not.toBeNull();
    expect(view.container.querySelectorAll(".ta-ai-group").length).toBe(2);
  });

  it("shows a task-level overview and links a selected issue to the reader", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects/PRJ_1/runs/RUN_1") return json(run);
      if (url === "/api/projects/PRJ_1/runs") return json([run]);
      if (url.endsWith("/report-dataset")) {
        return json({
          schema_version: "1.0.0",
          generated_at: "2026-12-10T00:00:00Z",
          human_verification: "Not performed",
          metadata: { prompt_version: "1.3.0" },
          issues: [issue],
        });
      }
      return json({});
    }));
    const view = renderWithProviders(
      <Routes><Route path="/results/:projectId/:runId" element={<ResultsPage />} /></Routes>,
      "/results/PRJ_1/RUN_1",
    );
    expect(await screen.findByText("任务概览")).toBeInTheDocument();
    expect(screen.getAllByText("严重程度").length).toBeGreaterThan(0);
    expect(screen.getByText("已完成（含错误）")).toBeInTheDocument();
    expect(screen.getByText("主要类别")).toBeInTheDocument();
    expect(view.container.querySelector(".ta-result-overview-strip")).not.toBeNull();
    expect(view.container.querySelector(".ta-result-overview-card")).toBeNull();
    expect(view.container.querySelector(".ta-issue-count.severity-3")).not.toBeNull();
    expect(view.container.querySelector(".ta-severity.severity-3")).not.toBeNull();
    const link = screen.getByRole("link", { name: "在原文里查看" });
    expect(link).toHaveAttribute("href");
    expect(link.getAttribute("href")).toContain("/projects/PRJ_1/alignment?");
    expect(link.getAttribute("href")).toContain("chapter=CH001");
    expect(link.getAttribute("href")).toContain("locate=source");
    expect(link.getAttribute("href")).toContain("paragraph=S_CH001_P0001");
    expect(link.getAttribute("href")).not.toContain("issue=ISS_1");
  });

  it("highlights linked issue paragraphs in the bilingual reader", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects/PRJ_1") {
        return json({
          project_id: "PRJ_1",
          name: "Project",
          status: "EXTRACTED",
          created_at: "2026-12-10T00:00:00Z",
          updated_at: "2026-12-10T00:00:00Z",
          last_used_at: "2026-12-10T00:00:00Z",
          files: [],
          extraction: {},
        });
      }
      if (url === "/api/providers") return json([]);
      if (url.includes("/alignment/view")) return json(alignmentView);
      if (url.endsWith("/alignment/manual/history")) return json({ history: [] });
      if (url.endsWith("/alignment/ai/realign/status")) return json({ status: "IDLE" });
      if (url.endsWith("/report-dataset")) {
        return json({
          schema_version: "1.0.0",
          generated_at: "2026-12-10T00:00:00Z",
          human_verification: "Not performed",
          metadata: {},
          issues: [issue],
        });
      }
      return json({});
    }));
    const view = renderWithProviders(
      <Routes>
        <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        <Route path="/results/:projectId/:runId" element={<LocationProbe />} />
      </Routes>,
      "/projects/PRJ_1/alignment?chapter=CH001&run=RUN_1&issue=ISS_1&source=S_CH001_P0001&target=T_CH001_P0001",
    );
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    expect(screen.queryByText(/已定位/)).not.toBeInTheDocument();
    expect(screen.queryByText("查看问题")).not.toBeInTheDocument();
    expect(view.container.querySelector('[data-locate-flash="S_CH001_P0001"]')).not.toBeNull();
    expect(view.container.querySelectorAll('[data-testid="reader-context-actions"]').length).toBe(0);
    expect(view.container.querySelectorAll(".ta-reader-paragraph.issue-linked").length).toBeGreaterThan(0);
    expect(view.container.querySelectorAll("mark.ta-issue-highlight").length).toBeGreaterThan(0);
    expect(view.container.querySelectorAll(".ta-reader-issue-chip").length).toBe(0);
    const readerParagraph = view.container.querySelector(".ta-reader-paragraph.issue-linked") as HTMLElement;
    expect(readerParagraph.getAttribute("role")).toBeNull();
    expect(readerParagraph.className).not.toContain("ta-alignment-paragraph");
    expect(readerParagraph.textContent || "").not.toContain("S_CH001_P0001");
    expect(view.container.textContent || "").not.toContain("条问题");
    expect(view.container.textContent || "").not.toContain("点击行内操作");
    expect(screen.queryByRole("button", { name: "上一页" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "下一页" })).not.toBeInTheDocument();
    const issueHighlight = view.container.querySelector(
      "mark.ta-issue-highlight-action",
    ) as HTMLElement;
    expect(issueHighlight.getAttribute("role")).toBe("button");
    expect(issueHighlight.getAttribute("data-issue-id")).toBe("ISS_1");
    fireEvent.keyDown(issueHighlight, { key: "Enter" });
    expect(await screen.findByTestId("location")).toHaveTextContent("/results/PRJ_1/RUN_1?issue=ISS_1");
  });

  it("loads the target chapter's own audit highlights after switching chapters", async () => {
    const issue2 = {
      ...issue,
      issue_id: "ISS_2",
      chapter_id: "CH002",
      source_evidence: [{ paragraph_id: "S_CH002_P0001", quote: "Second source sentence.", status: "PRESENT" }],
      target_evidence: [{ paragraph_id: "T_CH002_P0001", quote: "第二句译文。", status: "PRESENT" }],
    };
    const run2 = { ...run, run_id: "RUN_2", chapter_id: "CH002", created_at: "2026-12-11T00:00:00Z" };
    const viewFor = (chapter: string, sourceText: string, targetText: string) => ({
      ...alignmentView,
      chapter_id: chapter,
      chapter: {
        ...alignmentView.chapter,
        chapter_id: chapter,
        source_chapter_ids: [`S_${chapter}`],
        target_chapter_ids: [`T_${chapter}`],
      },
      relations: [
        {
          ...alignmentView.relations[0],
          alignment_id: `AL_${chapter}_0001`,
          source_paragraphs: [{ paragraph_id: `S_${chapter}_P0001`, text: sourceText, ordinal: 1 }],
          target_paragraphs: [{ paragraph_id: `T_${chapter}_P0001`, text: targetText, ordinal: 1 }],
        },
      ],
      chapters: [
        { chapter_id: "CH001", source_chapter_ids: ["S_CH001"], target_chapter_ids: ["T_CH001"], relation: "ONE_TO_ONE", status: "HIGH", relation_count: 1 },
        { chapter_id: "CH002", source_chapter_ids: ["S_CH002"], target_chapter_ids: ["T_CH002"], relation: "ONE_TO_ONE", status: "HIGH", relation_count: 1 },
      ],
    });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects/PRJ_1") {
        return json({
          project_id: "PRJ_1",
          name: "Project",
          status: "EXTRACTED",
          created_at: "2026-12-10T00:00:00Z",
          updated_at: "2026-12-10T00:00:00Z",
          last_used_at: "2026-12-10T00:00:00Z",
          files: [],
          extraction: {},
        });
      }
      if (url === "/api/providers") return json([]);
      if (url === "/api/projects/PRJ_1/runs") return json([run, run2]);
      if (url.includes("/alignment/view")) {
        return json(
          url.includes("chapter_id=CH002")
            ? viewFor("CH002", "Second source sentence.", "第二句译文。")
            : viewFor("CH001", "First source sentence.", "第一句译文。"),
        );
      }
      if (url.endsWith("/alignment/manual/history")) return json({ history: [] });
      if (url.endsWith("/alignment/ai/realign/status")) return json({ status: "IDLE" });
      if (url.endsWith("/report-dataset")) {
        return json({
          schema_version: "1.0.0",
          generated_at: "2026-12-10T00:00:00Z",
          human_verification: "Not performed",
          metadata: {},
          issues: url.includes("RUN_2") ? [issue2] : [{ ...issue, source_evidence: [{ paragraph_id: "S_CH001_P0001", quote: "First source sentence.", status: "PRESENT" }], target_evidence: [{ paragraph_id: "T_CH001_P0001", quote: "第一句译文。", status: "PRESENT" }] }],
        });
      }
      return json({});
    }));
    const view = renderWithProviders(
      <Routes>
        <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        <Route path="/results/:projectId/:runId" element={<LocationProbe />} />
      </Routes>,
      "/projects/PRJ_1/alignment?chapter=CH001&run=RUN_1&issue=ISS_1&source=S_CH001_P0001&target=T_CH001_P0001",
    );
    expect((await screen.findAllByText("First source sentence.")).length).toBeGreaterThan(0);
    const chapterSelect = screen.getByLabelText(/章节/) as HTMLSelectElement;
    fireEvent.change(chapterSelect, { target: { value: "CH002" } });
    expect((await screen.findAllByText("第二句译文。")).length).toBeGreaterThan(0);
    expect(screen.queryAllByText("First source sentence.").length).toBe(0);
    expect(view.container.querySelectorAll(".ta-reader-paragraph.issue-linked").length).toBeGreaterThan(0);
    expect(
      Array.from(view.container.querySelectorAll(".ta-reader-paragraph.issue-linked")).some((node) =>
        (node.textContent || "").includes("第二句译文。"),
      ),
    ).toBe(true);
  });

  it("renders continuous prose and preserves available semantic node types", async () => {
    const semanticView = {
      ...alignmentView,
      relations: [
        {
          ...alignmentView.relations[0],
          source_paragraphs: [
            { paragraph_id: "S_CH001_P0001", text: "Chapter One", node_type: "CHAPTER_TITLE", ordinal: 1 },
            { paragraph_id: "S_CH001_P0002", text: "An ordinary source paragraph.", node_type: "BODY_PARAGRAPH", ordinal: 2 },
            { paragraph_id: "S_CH001_P0003", text: "A quoted source passage.", node_type: "BLOCKQUOTE", ordinal: 3 },
            { paragraph_id: "S_CH001_P0004", text: "A source list item.", node_type: "LIST_ITEM", ordinal: 4 },
          ],
          target_paragraphs: [
            { paragraph_id: "T_CH001_P0001", text: "第一章", node_type: "CHAPTER_TITLE", ordinal: 1 },
            { paragraph_id: "T_CH001_P0002", text: "一段普通译文。", node_type: "BODY_PARAGRAPH", ordinal: 2 },
            { paragraph_id: "T_CH001_P0003", text: "一段引用译文。", node_type: "BLOCKQUOTE", ordinal: 3 },
            { paragraph_id: "T_CH001_P0004", text: "一条译文列表项。", node_type: "LIST_ITEM", ordinal: 4 },
          ],
        },
      ],
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects/PRJ_1") {
        return json({
          project_id: "PRJ_1",
          name: "Project",
          status: "EXTRACTED",
          created_at: "2026-12-10T00:00:00Z",
          updated_at: "2026-12-10T00:00:00Z",
          last_used_at: "2026-12-10T00:00:00Z",
          files: [],
          extraction: {},
        });
      }
      if (url === "/api/providers") return json([]);
      if (url === "/api/projects/PRJ_1/runs") return json([]);
      if (url.includes("/alignment/view")) return json(semanticView);
      if (url.endsWith("/alignment/manual/history")) return json({ history: [] });
      if (url.endsWith("/alignment/ai/realign/status")) return json({ status: "IDLE" });
      return json({});
    }));
    const view = renderWithProviders(
      <Routes><Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} /></Routes>,
      "/projects/PRJ_1/alignment?chapter=CH001",
    );
    expect((await screen.findAllByText("Chapter One")).length).toBeGreaterThan(0);
    expect(view.container.querySelector(".ta-reader-paragraph h2")?.textContent).toBe("Chapter One");
    expect(view.container.querySelector(".ta-reader-paragraph blockquote")?.textContent).toBe("A quoted source passage.");
    expect(view.container.querySelectorAll(".ta-reader-list-item").length).toBe(2);
    expect(view.container.querySelectorAll(".ta-reader-paragraph.issue-linked").length).toBe(0);
    expect(view.container.querySelector(".ta-reader-paragraph")?.textContent || "").not.toContain("S_CH001_P0001");
  });

  it("loads existing issue highlights by default, avoids the dash chain, and opens the issue from the sentence", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects/PRJ_1") {
        return json({
          project_id: "PRJ_1",
          name: "Project",
          status: "EXTRACTED",
          created_at: "2026-12-10T00:00:00Z",
          updated_at: "2026-12-10T00:00:00Z",
          last_used_at: "2026-12-10T00:00:00Z",
          files: [],
          extraction: {},
        });
      }
      if (url === "/api/providers") return json([]);
      if (url === "/api/projects/PRJ_1/runs") return json([run]);
      if (url.includes("/alignment/view")) return json(alignmentView);
      if (url.endsWith("/alignment/manual/history")) return json({ history: [] });
      if (url.endsWith("/alignment/ai/realign/status")) return json({ status: "IDLE" });
      if (url.endsWith("/report-dataset")) {
        return json({
          schema_version: "1.0.0",
          generated_at: "2026-12-10T00:00:00Z",
          human_verification: "Not performed",
          metadata: {},
          issues: [issue],
        });
      }
      return json({});
    }));
    const view = renderWithProviders(
      <Routes>
        <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        <Route path="/results/:projectId/:runId" element={<LocationProbe />} />
      </Routes>,
      "/projects/PRJ_1/alignment",
    );
    expect(await screen.findByRole("heading", { name: "原译对照" })).toBeInTheDocument();
    await waitFor(() =>
      expect(view.container.querySelectorAll(".ta-reader-paragraph.issue-linked").length).toBeGreaterThan(0),
    );
    expect(view.container.textContent || "").not.toContain("— · — · — → —");
    expect(view.container.querySelectorAll(".ta-reader-issue-chip").length).toBe(0);
    const highlight = view.container.querySelector(
      "mark.ta-issue-highlight-action",
    ) as HTMLElement;
    expect(highlight.getAttribute("data-issue-id")).toBe("ISS_1");
    fireEvent.click(highlight);
    expect(await screen.findByTestId("location")).toHaveTextContent("/results/PRJ_1/RUN_1?issue=ISS_1");
  });
});
