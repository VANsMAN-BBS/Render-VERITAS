import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { Issue, Project, Provider, ReportDataset, Run } from "../api/types";
import { useI18n } from "../i18n";
import { originLabel, relationTypeLabel, statusLabel } from "../i18n/status";
import { issueParagraphIds, parseParagraphIds, resultsIssueLink } from "../issueLinks";
import { IssueHighlightedText, type IssueHighlightMark } from "../components/HighlightedText";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Loading, Mono } from "../components/ui";

type Relation = {
  alignment_id: string;
  relation_type: string;
  origin: string;
  status: string;
  confidence: number;
  locked: boolean;
  method: string;
  rationale?: string | null;
  ai_task_id?: string | null;
  chapter_mapping_id?: string | null;
  extraction_set_id?: string | null;
  source_extraction_version_id?: string | null;
  target_extraction_version_id?: string | null;
  source_paragraphs: { paragraph_id: string; text: string; node_type?: string; ordinal?: number }[];
  target_paragraphs: { paragraph_id: string; text: string; node_type?: string; ordinal?: number }[];
};

type ViewResponse = {
  project_id: string;
  chapter_id: string;
  chapter: {
    chapter_id: string;
    source_chapter_ids: string[];
    target_chapter_ids: string[];
    relation?: string;
    status?: string;
    source_title: string;
    target_title: string;
  };
  relations: Relation[];
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
  stats: Record<string, number>;
  chapters: { chapter_id: string; source_chapter_ids: string[]; target_chapter_ids: string[]; relation?: string; status?: string; relation_count: number }[];
};

function originTone(origin: string) {
  if (origin === "MANUAL") return "warning";
  if (origin === "AI" || origin === "AI_ACCEPTED") return "accent";
  return "neutral";
}

function relationTone(type: string) {
  if (type === "UNMATCHED_SOURCE" || type === "UNMATCHED_TARGET") return "danger";
  if (type === "UNRESOLVED") return "warning";
  if (type === "ONE_TO_MANY" || type === "MANY_TO_ONE" || type === "MANY_TO_MANY") return "accent";
  return "success";
}

const LOCATE_FLASH_MS = 1750;

function isMissingAlignmentError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const value = error as { code?: string; message?: string };
  const message = String(value.message || "");
  return (
    value.code === "ALIGNMENT_EDIT_ERROR" &&
    (message === "rule alignment is not available for this project" ||
      message.startsWith("chapter group not found"))
  );
}

export function AlignmentEditorPage() {
  const { projectId = "" } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const linkedChapter = searchParams.get("chapter") || "";
  const linkedRunId = searchParams.get("run") || "";
  const locateMode = searchParams.get("locate") || "";
  const locateParagraphParam = searchParams.get("paragraph") || "";
  const locateNonceParam = searchParams.get("nonce") || "";
  const legacyIssueId = searchParams.get("issue") || "";
  const legacySource = useMemo(
    () => parseParagraphIds(searchParams.get("source")),
    [searchParams],
  );
  const legacyLocate = Boolean(legacyIssueId && legacySource.length);
  const locateParagraphId =
    locateMode === "source"
      ? locateParagraphParam
      : legacyLocate
        ? legacySource[0]
        : "";
  const locateRequested =
    Boolean(locateMode === "source" && locateParagraphParam) || legacyLocate;
  const locateNonce =
    locateNonceParam || legacyIssueId || locateParagraphId;
  const locateKey = locateRequested
    ? `${locateParagraphId}|${locateNonce}`
    : "";
  const { language, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const queryClient = useQueryClient();
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);

  const [chapterId, setChapterId] = useState(linkedChapter);
  const [statusFilter, setStatusFilter] = useState("");
  const [originFilter, setOriginFilter] = useState("");
  const [query, setQuery] = useState("");
  const [unmatchedOnly, setUnmatchedOnly] = useState(false);
  const [unresolvedOnly, setUnresolvedOnly] = useState(false);
  const [manualOnly, setManualOnly] = useState(false);
  const [aiOnly, setAiOnly] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [toolSection, setToolSection] = useState<"history" | "create" | "ai">("history");
  const [selectedId, setSelectedId] = useState("");
  const [sourceSelection, setSourceSelection] = useState<string[]>([]);
  const [targetSelection, setTargetSelection] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [providerId, setProviderId] = useState("");
  const [scopeMode, setScopeMode] = useState<"chapter" | "selected" | "unresolved" | "low">("chapter");
  const [suggestionTaskId, setSuggestionTaskId] = useState("");
  const [message, setMessage] = useState("");
  const [locateNotice, setLocateNotice] = useState("");
  const [locateFlash, setLocateFlash] = useState<{ paragraphId: string; nonce: string } | null>(null);
  const locateHandledRef = useRef("");
  const flashTimerRef = useRef<number | null>(null);
  const sourceParagraphRefs = useRef(new Map<string, HTMLElement>());

  const project = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api<Project>(`/api/projects/${projectId}`),
    enabled: Boolean(projectId),
  });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<Provider[]>("/api/providers") });
  const projectRuns = useQuery({
    queryKey: ["runs", projectId],
    queryFn: () => api<Run[]>(`/api/projects/${projectId}/runs`),
    enabled: Boolean(projectId),
    retry: false,
  });
  useEffect(() => {
    if (!providerId && providers.data?.length) setProviderId(providers.data[0].provider_id);
  }, [providerId, providers.data]);

  // Load the whole chapter once (API page cap is 500); the reader never pages.
  const view = useQuery({
    queryKey: ["alignment-view-all", projectId, chapterId],
    queryFn: async () => {
      let cursor = 0;
      let first: ViewResponse | null = null;
      const relations: Relation[] = [];
      while (true) {
        const params = new URLSearchParams();
        if (chapterId) params.set("chapter_id", chapterId);
        params.set("offset", String(cursor));
        params.set("limit", "500");
        const page = await api<ViewResponse>(
          `/api/projects/${projectId}/alignment/view?${params.toString()}`,
        );
        if (!first) first = page;
        relations.push(...page.relations);
        if (!page.has_more || page.relations.length === 0) break;
        cursor += page.relations.length;
      }
      if (!first) throw new Error("alignment view unavailable");
      return {
        ...first,
        relations,
        total: relations.length,
        offset: 0,
        limit: relations.length,
        has_more: false,
      };
    },
    enabled: Boolean(projectId),
    retry: false,
  });

  const relations = view.data?.relations || [];
  const effectiveChapterId = chapterId || view.data?.chapter_id || "";
  const runChoices = Array.isArray(projectRuns.data) ? projectRuns.data : [];
  const defaultRun = useMemo(() => {
    const candidates = runChoices.filter(
      (item) => !effectiveChapterId || item.chapter_id === effectiveChapterId,
    );
    const sorted = [...candidates].sort((a, b) =>
      String(b.created_at || "").localeCompare(String(a.created_at || "")),
    );
    return sorted.find((item) => (item.issue_count || 0) > 0) || sorted[0] || null;
  }, [runChoices, effectiveChapterId]);
  const linkedRun = runChoices.find((item) => item.run_id === linkedRunId);
  const linkedRunMatchesChapter =
    !runChoices.length ||
    Boolean(linkedRun && (!effectiveChapterId || linkedRun.chapter_id === effectiveChapterId));
  const effectiveRunId =
    (linkedRunMatchesChapter ? linkedRunId : "") || defaultRun?.run_id || "";

  const history = useQuery({
    queryKey: ["alignment-history", projectId],
    queryFn: () => api<any>(`/api/projects/${projectId}/alignment/manual/history`),
    enabled: Boolean(projectId),
    retry: false,
  });
  const realignStatus = useQuery({
    queryKey: ["alignment-realign", projectId],
    queryFn: () => api<any>(`/api/projects/${projectId}/alignment/ai/realign/status`),
    enabled: Boolean(projectId),
    retry: false,
    refetchInterval: (q) => ((q.state.data as any)?.status === "RUNNING" ? 2000 : false),
  });
  const suggestions = useQuery({
    queryKey: ["alignment-suggestions", projectId, suggestionTaskId],
    queryFn: () =>
      api<any>(`/api/projects/${projectId}/alignment/ai/realign/suggestions/${suggestionTaskId}`),
    enabled: Boolean(projectId && suggestionTaskId),
    retry: false,
  });
  const linkedReport = useQuery({
    queryKey: ["report-dataset", projectId, effectiveRunId],
    queryFn: () =>
      api<ReportDataset>(`/api/projects/${projectId}/runs/${effectiveRunId}/report-dataset`),
    enabled: Boolean(projectId && effectiveRunId),
    retry: false,
  });

  useEffect(() => {
    if (projectId) setCurrentProjectId(projectId);
  }, [projectId, setCurrentProjectId]);
  useEffect(() => {
    if (linkedChapter) setChapterId(linkedChapter);
  }, [linkedChapter]);
  useEffect(() => {
    setSelectedId("");
    setSourceSelection([]);
    setTargetSelection([]);
    setSuggestionTaskId("");
  }, [chapterId, statusFilter, originFilter, query, unmatchedOnly, unresolvedOnly, manualOnly, aiOnly]);
  useEffect(() => {
    setLocateNotice("");
    setLocateFlash(null);
    if (flashTimerRef.current !== null) {
      window.clearTimeout(flashTimerRef.current);
      flashTimerRef.current = null;
    }
  }, [chapterId]);
  useEffect(() => {
    if (!locateRequested) locateHandledRef.current = "";
  }, [locateRequested]);
  useEffect(
    () => () => {
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
      }
    },
    [],
  );

  const releaseSelection = () => {
    setSelectedId("");
  };
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["alignment-view-all"] });
    queryClient.invalidateQueries({ queryKey: ["alignment-history"] });
  };
  const change = useMutation({
    mutationFn: (payload: any) =>
      api<any>(`/api/projects/${projectId}/alignment/manual/change`, {
        method: "POST",
        body: JSON.stringify(payload),
      }),
    onSuccess: (data) => {
      setMessage(label("已保存人工校准", "Manual calibration saved"));
      releaseSelection();
      setSourceSelection([]);
      setTargetSelection([]);
      setNote("");
      refresh();
      if (data?.chapter_id) setChapterId(data.chapter_id);
    },
  });
  const undo = useMutation({
    mutationFn: () =>
      api<any>(`/api/projects/${projectId}/alignment/manual/undo`, { method: "POST", body: "{}" }),
    onSuccess: () => {
      setMessage(label("已撤销最近一次修改", "Last change undone"));
      releaseSelection();
      refresh();
    },
  });
  const planRealign = useMutation({
    mutationFn: () => {
      const body: any = { provider_id: providerId, chapter_ids: [effectiveChapterId || view.data?.chapter_id], max_candidates_per_task: 10 };
      if (scopeMode === "selected" && selectedId) body.alignment_ids = [selectedId];
      if (scopeMode === "unresolved") body.include_unresolved = true;
      if (scopeMode === "low") body.include_low_confidence = true;
      return api<any>(`/api/projects/${projectId}/alignment/ai/realign`, {
        method: "POST",
        body: JSON.stringify(body),
      });
    },
    onSuccess: (data) => {
      setMessage(
        label(
          `已规划 ${data.task_count} 个局部 AI 任务`,
          `Planned ${data.task_count} scoped AI ${data.task_count === 1 ? "task" : "tasks"}`,
        ),
      );
      queryClient.invalidateQueries({ queryKey: ["alignment-realign", projectId] });
    },
  });
  const runRealign = useMutation({
    mutationFn: () =>
      api<any>(`/api/projects/${projectId}/alignment/ai/realign/run`, {
        method: "POST",
        body: JSON.stringify({ provider_id: providerId }),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["alignment-realign", projectId] }),
  });
  const acceptSuggestion = useMutation({
    mutationFn: (payload: { taskId: string; alignmentIds: string[] }) =>
      api<any>(
        `/api/projects/${projectId}/alignment/ai/realign/suggestions/${payload.taskId}/accept`,
        { method: "POST", body: JSON.stringify({ alignment_ids: payload.alignmentIds }) },
      ),
    onSuccess: (data) => {
      setMessage(label(`已接受 ${data.accepted} 条，跳过 ${data.skipped} 条`, `Accepted ${data.accepted}, skipped ${data.skipped}`));
      refresh();
      queryClient.invalidateQueries({ queryKey: ["alignment-suggestions", projectId, suggestionTaskId] });
    },
  });
  const rejectSuggestion = useMutation({
    mutationFn: (payload: { taskId: string; alignmentIds: string[] }) =>
      api<any>(
        `/api/projects/${projectId}/alignment/ai/realign/suggestions/${payload.taskId}/reject`,
        { method: "POST", body: JSON.stringify({ alignment_ids: payload.alignmentIds }) },
      ),
    onSuccess: () => setMessage(label("已拒绝建议", "Suggestion rejected")),
  });

  const filteredRelations = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return relations.filter((relation) => {
      if (statusFilter && relation.status !== statusFilter) return false;
      if (originFilter && relation.origin !== originFilter) return false;
      if (unmatchedOnly && !["UNMATCHED_SOURCE", "UNMATCHED_TARGET"].includes(relation.relation_type)) {
        return false;
      }
      if (unresolvedOnly && relation.status !== "UNRESOLVED") return false;
      if (manualOnly && !relation.locked) return false;
      if (aiOnly && !["AI", "AI_ACCEPTED"].includes(relation.origin)) return false;
      if (needle) {
        const texts = [...relation.source_paragraphs, ...relation.target_paragraphs].map((paragraph) =>
          String(paragraph.text || "").toLowerCase(),
        );
        if (!texts.some((text) => text.includes(needle))) return false;
      }
      return true;
    });
  }, [relations, statusFilter, originFilter, query, unmatchedOnly, unresolvedOnly, manualOnly, aiOnly]);

  const selected = useMemo(
    () => filteredRelations.find((item) => item.alignment_id === selectedId) || null,
    [filteredRelations, selectedId],
  );
  const allSource = useMemo(() => {
    const map = new Map<string, Relation["source_paragraphs"][number]>();
    for (const relation of relations) {
      for (const paragraph of relation.source_paragraphs) map.set(paragraph.paragraph_id, paragraph);
    }
    return [...map.values()];
  }, [relations]);
  const allTarget = useMemo(() => {
    const map = new Map<string, Relation["target_paragraphs"][number]>();
    for (const relation of relations) {
      for (const paragraph of relation.target_paragraphs) map.set(paragraph.paragraph_id, paragraph);
    }
    return [...map.values()];
  }, [relations]);

  const linkedIssues = useMemo(() => {
    const chapterIds = new Set<string>(
      [
        effectiveChapterId,
        view.data?.chapter_id || "",
        ...(view.data?.chapter.source_chapter_ids || []),
        ...(view.data?.chapter.target_chapter_ids || []),
      ].filter(Boolean),
    );
    return (linkedReport.data?.issues || []).filter(
      (issue) => chapterIds.size === 0 || chapterIds.has(issue.chapter_id),
    );
  }, [
    linkedReport.data?.issues,
    effectiveChapterId,
    view.data?.chapter_id,
    view.data?.chapter.source_chapter_ids,
    view.data?.chapter.target_chapter_ids,
  ]);
  const issueParagraphMap = useMemo(() => {
    const map = new Map<string, Issue[]>();
    for (const issue of linkedIssues) {
      const ids = issueParagraphIds(issue);
      for (const paragraphId of [...ids.source, ...ids.target]) {
        const list = map.get(paragraphId) || [];
        list.push(issue);
        map.set(paragraphId, list);
      }
    }
    return map;
  }, [linkedIssues]);

  // One-time source paragraph location from a results issue. It never selects a
  // relation, never locks anything and cleans its navigation params immediately.
  useEffect(() => {
    if (!locateRequested || !locateParagraphId || !view.data) return;
    if (chapterId && view.data.chapter_id !== chapterId) return;
    if (locateHandledRef.current === locateKey) return;
    locateHandledRef.current = locateKey;

    const clearLocateParams = () => {
      const next = new URLSearchParams(searchParams);
      for (const key of ["locate", "paragraph", "nonce", "source", "target", "issue"]) {
        next.delete(key);
      }
      setSearchParams(next, { replace: true });
    };

    const targetElement = sourceParagraphRefs.current.get(locateParagraphId);
    if (!targetElement) {
      setLocateNotice(
        label(
          "未找到该问题对应的原文段落，请确认段落是否存在或章节是否正确。",
          "The source paragraph for this issue could not be found in this chapter.",
        ),
      );
      setLocateFlash(null);
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
        flashTimerRef.current = null;
      }
      clearLocateParams();
      return;
    }

    const reduceMotion =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    setLocateNotice("");
    if (typeof targetElement.scrollIntoView === "function") {
      targetElement.scrollIntoView({
        behavior: reduceMotion ? "auto" : "smooth",
        block: "center",
      });
    }
    if (reduceMotion) {
      setLocateFlash(null);
    } else {
      setLocateFlash({ paragraphId: locateParagraphId, nonce: locateNonce });
      if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
      flashTimerRef.current = window.setTimeout(() => {
        setLocateFlash(null);
        flashTimerRef.current = null;
      }, LOCATE_FLASH_MS);
    }
    clearLocateParams();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locateKey, locateRequested, locateParagraphId, locateNonce, view.data, chapterId]);

  const issueMarksFor = (paragraphId: string, side: "source" | "target"): IssueHighlightMark[] => {
    const marks: IssueHighlightMark[] = [];
    for (const issue of issueParagraphMap.get(paragraphId) || []) {
      const evidence = side === "source" ? issue.source_evidence || [] : issue.target_evidence || [];
      const quotes = evidence
        .filter((item) => item.paragraph_id === paragraphId && item.quote)
        .map((item) => String(item.quote));
      if (quotes.length) marks.push({ issueId: issue.issue_id, quotes });
    }
    return marks;
  };

  const renderNoAlignmentFrame = () => (
    <>
      <div className="ta-reader-topline" data-testid="reader-topline">
        <div className="ta-reader-topline-head">
          <h1>{label("原译对照", "Source & translation")}</h1>
          <Link className="ta-button ta-button-ghost ta-button-compact" to={`/projects/${projectId}`}>
            {label("返回项目", "Back to project")}
          </Link>
        </div>
      </div>
      <Card className="ta-reader-card">
        <EmptyState
          title={label("暂无可对照的章节", "No alignment data yet")}
          hint={label(
            "该项目尚未生成对齐数据。请先在项目详情页运行规则对齐，然后返回此页阅读原文与译文。",
            "This project has no alignment data yet. Run rule alignment from the project page, then return here to read source and translation.",
          )}
          action={
            <Link className="ta-button ta-button-secondary" to={`/projects/${projectId}`}>
              {label("前往项目详情", "Open project")}
            </Link>
          }
        />
      </Card>
    </>
  );

  if (project.isLoading || view.isLoading) return <Loading />;
  if (view.isError) {
    if (isMissingAlignmentError(view.error)) return renderNoAlignmentFrame();
    return <ErrorState message={(view.error as Error).message} onRetry={() => view.refetch()} />;
  }
  if (!view.data) return renderNoAlignmentFrame();

  const toggle = (value: string, list: string[], setter: (next: string[]) => void) => {
    setter(list.includes(value) ? list.filter((item) => item !== value) : [...list, value]);
  };
  const selectChapter = (nextChapterId: string) => {
    if (!nextChapterId || nextChapterId === (chapterId || view.data?.chapter_id || "")) return;
    setChapterId(nextChapterId);
    const next = new URLSearchParams(searchParams);
    next.set("chapter", nextChapterId);
    for (const key of ["locate", "paragraph", "nonce", "source", "target", "issue"]) {
      next.delete(key);
    }
    setSearchParams(next);
  };
  const activeFilters = Boolean(
    statusFilter || originFilter || query.trim() || unmatchedOnly || unresolvedOnly || manualOnly || aiOnly,
  );
  const currentChapterValue = chapterId || view.data.chapter_id || "";
  const chapterLabel = (chapter: ViewResponse["chapters"][number]) =>
    `${chapter.chapter_id}${chapter.relation ? ` · ${relationTypeLabel(chapter.relation, language)}` : ""}`;

  return (
    <>
      <div className="ta-reader-topline" data-testid="reader-topline">
        <div className="ta-reader-topline-head">
          <h1>{label("原译对照", "Source & translation")}</h1>
          <Link className="ta-button ta-button-ghost ta-button-compact" to={`/projects/${projectId}`}>
            {label("返回项目", "Back to project")}
          </Link>
        </div>
        <label className="ta-reader-chapter-select">
          <span>{label("章节", "Chapter")}</span>
          <select
            aria-label={label("章节", "Chapter")}
            value={currentChapterValue}
            onChange={(event) => selectChapter(event.target.value)}
          >
            {(view.data.chapters || []).map((chapter) => (
              <option key={chapter.chapter_id} value={chapter.chapter_id}>
                {chapterLabel(chapter)}
              </option>
            ))}
          </select>
        </label>
        <div className="ta-reader-side-titles">
          <span className="ta-reader-side-title source">
            <small>{label("原文", "Source")}</small>
            <strong title={view.data.chapter.source_title || view.data.chapter.source_chapter_ids?.join(", ") || ""}>
              {view.data.chapter.source_title || view.data.chapter.source_chapter_ids?.join(", ") || "—"}
            </strong>
          </span>
          <span className="ta-reader-side-arrow" aria-hidden="true">⇄</span>
          <span className="ta-reader-side-title target">
            <small>{label("译文", "Target")}</small>
            <strong title={view.data.chapter.target_title || view.data.chapter.target_chapter_ids?.join(", ") || ""}>
              {view.data.chapter.target_title || view.data.chapter.target_chapter_ids?.join(", ") || "—"}
            </strong>
          </span>
        </div>
        <div className="ta-reader-topline-actions">
          <Button
            variant={filtersOpen || activeFilters ? "secondary" : "ghost"}
            className="ta-button-compact"
            onClick={() => setFiltersOpen((value) => !value)}
          >
            {label("筛选", "Filters")}
          </Button>
          <Button
            variant={toolsOpen ? "secondary" : "ghost"}
            className="ta-button-compact"
            onClick={() => setToolsOpen((value) => !value)}
          >
            {label("校准工具", "Calibration tools")}
          </Button>
        </div>
      </div>

      {locateNotice ? (
        <div className="ta-reader-notice" role="status">
          <span>{locateNotice}</span>
          <button type="button" className="ta-reader-notice-close" onClick={() => setLocateNotice("")}>
            {label("关闭", "Close")}
          </button>
        </div>
      ) : null}
      {message ? <div className="ta-callout ta-callout-info">{message}</div> : null}
      {change.error ? <ErrorState message={(change.error as Error).message} /> : null}
      {undo.error ? <ErrorState message={(undo.error as Error).message} /> : null}

      {filtersOpen ? (
        <div className="ta-reader-panel ta-reader-filter-panel" data-testid="reader-filters">
          <div className="ta-form-grid ta-alignment-filter-grid">
            <Field label={label("状态", "Status")}>
              <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
                <option value="">{label("全部", "All")}</option>
                {["HIGH", "MEDIUM", "LOW", "UNRESOLVED", "UNMATCHED_SOURCE", "UNMATCHED_TARGET"].map((value) => (
                  <option key={value} value={value} title={value}>{statusLabel(value, language)}</option>
                ))}
              </select>
            </Field>
            <Field label={label("来源", "Origin")}>
              <select value={originFilter} onChange={(event) => setOriginFilter(event.target.value)}>
                <option value="">{label("全部", "All")}</option>
                {["RULE", "AI", "MANUAL", "AI_ACCEPTED"].map((value) => (
                  <option key={value} value={value} title={value}>{originLabel(value, language)}</option>
                ))}
              </select>
            </Field>
            <Field label={label("搜索", "Search")}>
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={label("段落内容…", "Paragraph text…")}
              />
            </Field>
          </div>
          <div className="ta-form-actions">
            <label className="ta-check-row"><input type="checkbox" checked={unmatchedOnly} onChange={(event) => setUnmatchedOnly(event.target.checked)} /> {label("仅未匹配", "Unmatched only")}</label>
            <label className="ta-check-row"><input type="checkbox" checked={unresolvedOnly} onChange={(event) => setUnresolvedOnly(event.target.checked)} /> {label("仅待确认", "Pending only")}</label>
            <label className="ta-check-row"><input type="checkbox" checked={manualOnly} onChange={(event) => setManualOnly(event.target.checked)} /> {label("仅人工锁定", "Manual locked")}</label>
            <label className="ta-check-row"><input type="checkbox" checked={aiOnly} onChange={(event) => setAiOnly(event.target.checked)} /> {label("仅 AI", "AI only")}</label>
            <Button
              variant="ghost"
              className="ta-button-compact"
              onClick={() => {
                setStatusFilter("");
                setOriginFilter("");
                setQuery("");
                setUnmatchedOnly(false);
                setUnresolvedOnly(false);
                setManualOnly(false);
                setAiOnly(false);
              }}
            >
              {label("清除筛选", "Clear filters")}
            </Button>
          </div>
        </div>
      ) : null}

      {toolsOpen ? (
        <div className="ta-reader-panel ta-reader-tools-panel" data-testid="reader-tools">
          <div className="ta-reader-tool-tabs" role="tablist">
            {([
              ["history", label("修改历史", "History")],
              ["create", label("建立人工关系", "Manual relation")],
              ["ai", label("局部 AI 重新对齐", "Scoped AI")],
            ] as const).map(([key, text]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={toolSection === key}
                className={`ta-reader-tool-tab ${toolSection === key ? "active" : ""}`}
                onClick={() => setToolSection(key)}
              >
                {text}
              </button>
            ))}
          </div>

          {toolSection === "history" ? (
            <div className="ta-reader-tool-section">
              <div className="ta-reader-tool-section-head">
                <Button
                  variant="secondary"
                  className="ta-button-compact"
                  disabled={undo.isPending || !history.data?.history?.length}
                  onClick={() => undo.mutate()}
                >
                  {label("撤销最近一次", "Undo last change")}
                </Button>
              </div>
              {history.data?.history?.length ? (
                <div className="ta-table-wrap">
                  <table className="ta-table">
                    <thead><tr><th>{label("版本", "Version")}</th><th>{label("操作", "Action")}</th><th>{label("章节", "Chapter")}</th><th>{label("时间", "Time")}</th><th>{label("状态", "State")}</th></tr></thead>
                    <tbody>
                      {history.data.history.slice(0, 10).map((entry: any) => (
                        <tr key={entry.operation_id}>
                          <td>{entry.version}</td>
                          <td><Mono>{entry.action}</Mono></td>
                          <td>{entry.chapter_id}</td>
                          <td>{entry.timestamp || "—"}</td>
                          <td>{entry.undone ? <Badge tone="neutral">{label("已撤销", "undone")}</Badge> : <Badge tone="success">{label("生效", "active")}</Badge>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <p className="ta-muted">{label("暂无人工修改", "No manual changes yet")}</p>}
            </div>
          ) : null}

          {toolSection === "create" ? (
            <div className="ta-reader-tool-section">
              <p className="ta-muted">{label("选择原文和译文段落，建立或调整人工对应关系；不会覆盖原始提取或规则/AI 产物。", "Select source and target paragraphs to create a manual relation; base artifacts are not overwritten.")}</p>
              <div className="ta-two-column">
                <div>
                  <h4>{label("原文段落", "Source paragraphs")}</h4>
                  <div className="ta-select-list">
                    {allSource.map((paragraph) => (
                      <label key={paragraph.paragraph_id} className="ta-select-row">
                        <input type="checkbox" checked={sourceSelection.includes(paragraph.paragraph_id)} onChange={() => toggle(paragraph.paragraph_id, sourceSelection, setSourceSelection)} />
                        <Mono>{paragraph.paragraph_id}</Mono>
                        <span>{paragraph.text.slice(0, 180)}</span>
                      </label>
                    ))}
                  </div>
                </div>
                <div>
                  <h4>{label("译文段落", "Target paragraphs")}</h4>
                  <div className="ta-select-list">
                    {allTarget.map((paragraph) => (
                      <label key={paragraph.paragraph_id} className="ta-select-row">
                        <input type="checkbox" checked={targetSelection.includes(paragraph.paragraph_id)} onChange={() => toggle(paragraph.paragraph_id, targetSelection, setTargetSelection)} />
                        <Mono>{paragraph.paragraph_id}</Mono>
                        <span>{paragraph.text.slice(0, 180)}</span>
                      </label>
                    ))}
                  </div>
                </div>
              </div>
              <Field label={label("备注", "Note")}>
                <input value={note} onChange={(event) => setNote(event.target.value)} />
              </Field>
              <div className="ta-form-actions">
                <Button
                  disabled={change.isPending || (!sourceSelection.length && !targetSelection.length)}
                  onClick={() => change.mutate({ action: "create", chapter_id: view.data.chapter_id, source_paragraph_ids: sourceSelection, target_paragraph_ids: targetSelection, status: "HIGH", note })}
                >
                  {label("建立关系", "Create relation")}
                </Button>
                <Button variant="ghost" onClick={() => { setSourceSelection([]); setTargetSelection([]); setNote(""); }}>{label("清除选择", "Clear selection")}</Button>
              </div>
            </div>
          ) : null}

          {toolSection === "ai" ? (
            <div className="ta-reader-tool-section">
              <p className="ta-muted">{label("只处理选定范围；人工锁定关系不会被自动覆盖。AI 结果先进入待确认状态。", "Only the selected scope is processed. Locked manual relations are protected. AI results remain pending until accepted.")}</p>
              <div className="ta-form">
                <Field label={label("范围", "Scope")}>
                  <select value={scopeMode} onChange={(event) => setScopeMode(event.target.value as any)}>
                    <option value="chapter">{label("当前章节", "Current chapter")}</option>
                    <option value="selected">{label("当前选中关系", "Selected relation")}</option>
                    <option value="unresolved">{label("当前筛选的待确认项", "Filtered pending items")}</option>
                    <option value="low">{label("当前筛选的低置信度", "Filtered low confidence")}</option>
                  </select>
                </Field>
                <Field label={label("服务商", "Provider")}>
                  <select value={providerId} onChange={(event) => setProviderId(event.target.value)}>
                    {(providers.data || []).map((provider) => (
                      <option key={provider.provider_id} value={provider.provider_id}>{provider.name} · {provider.model}</option>
                    ))}
                  </select>
                </Field>
              </div>
              <div className="ta-form-actions">
                <Button variant="secondary" disabled={!providerId || !effectiveChapterId || planRealign.isPending} onClick={() => planRealign.mutate()}>{label("规划局部 AI 任务", "Plan scoped AI tasks")}</Button>
                <Button disabled={!providerId || !realignStatus.data?.task_count || runRealign.isPending} onClick={() => runRealign.mutate()}>{label("运行 AI 重新对齐", "Run AI re-alignment")}</Button>
              </div>
              {planRealign.error ? <ErrorState message={(planRealign.error as Error).message} /> : null}
              {runRealign.error ? <ErrorState message={(runRealign.error as Error).message} /> : null}
              {realignStatus.data?.task_count ? (
                <div className="ta-kv-list">
                  <div className="ta-kv"><span>{label("状态", "Status")}</span><strong title={realignStatus.data.status}>{statusLabel(realignStatus.data.status, language)}</strong></div>
                  <div className="ta-kv"><span>{label("任务数", "Tasks")}</span><strong>{formatNumber(realignStatus.data.task_count)}</strong></div>
                  <div className="ta-kv"><span>{label("候选组", "Candidate groups")}</span><strong>{formatNumber(realignStatus.data.candidate_group_count || 0)}</strong></div>
                  <div className="ta-kv"><span>{label("实际用量", "Actual usage")}</span><strong>{realignStatus.data.usage?.usage_available ? `${formatNumber(realignStatus.data.usage.input_tokens)} / ${formatNumber(realignStatus.data.usage.output_tokens)}` : label("不可用", "unavailable")}</strong></div>
                </div>
              ) : null}
              {realignStatus.data?.tasks?.length ? (
                <div className="ta-table-wrap">
                  <table className="ta-table">
                    <thead><tr><th>{label("任务", "Task")}</th><th>{label("章节", "Chapter")}</th><th>{label("状态", "Status")}</th><th>{label("建议", "Suggestions")}</th></tr></thead>
                    <tbody>
                      {realignStatus.data.tasks.map((task: any) => (
                        <tr key={task.task_id}>
                          <td><Mono>{task.task_id}</Mono></td>
                          <td>{task.chapter_id}</td>
                          <td><Badge tone={task.status === "SUCCEEDED" ? "success" : task.status === "FAILED" ? "danger" : "accent"} title={task.status}>{statusLabel(task.status, language)}</Badge>{task.error ? <div className="ta-muted">{task.error}</div> : null}</td>
                          <td>{task.status === "SUCCEEDED" ? <Button variant="secondary" className="ta-button-compact" onClick={() => setSuggestionTaskId(task.task_id)}>{label("查看建议", "View suggestions")}</Button> : "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
              {suggestionTaskId && suggestions.data ? (
                <div className="ta-suggestion-panel">
                  <h4>{label("AI 建议（待确认）", "AI suggestions (pending)")}</h4>
                  {suggestions.data.relations?.length ? (
                    <>
                      <div className="ta-form-actions">
                        <Button variant="secondary" className="ta-button-compact" onClick={() => acceptSuggestion.mutate({ taskId: suggestionTaskId, alignmentIds: suggestions.data.relations.map((item: any) => item.alignment_id) })}>{label("接受全部", "Accept all")}</Button>
                        <Button variant="ghost" className="ta-button-compact" onClick={() => rejectSuggestion.mutate({ taskId: suggestionTaskId, alignmentIds: suggestions.data.relations.map((item: any) => item.alignment_id) })}>{label("拒绝全部", "Reject all")}</Button>
                      </div>
                      {suggestions.data.relations.map((item: any) => (
                        <div key={item.alignment_id} className="ta-suggestion-row">
                          <div>
                            <Mono title={item.alignment_id}>{String(item.alignment_id).slice(-12)}</Mono>
                            <Badge tone="accent" title={item.status}>{statusLabel(item.status, language)}</Badge>
                            <span className="ta-muted">{Math.round((item.confidence || 0) * 100)}%</span>
                            <p>{item.rationale || "—"}</p>
                            <small>{item.source_paragraph_ids?.join(", ")} → {item.target_paragraph_ids?.join(", ")}</small>
                          </div>
                          <div className="ta-form-actions">
                            <Button variant="secondary" className="ta-button-compact" onClick={() => acceptSuggestion.mutate({ taskId: suggestionTaskId, alignmentIds: [item.alignment_id] })}>{label("接受", "Accept")}</Button>
                            <Button variant="ghost" className="ta-button-compact" onClick={() => rejectSuggestion.mutate({ taskId: suggestionTaskId, alignmentIds: [item.alignment_id] })}>{label("拒绝", "Reject")}</Button>
                            <Button variant="ghost" className="ta-button-compact" onClick={() => setMessage(label("已暂缓该建议，仍保留为待确认", "Suggestion deferred; it remains pending"))}>{label("暂缓", "Defer")}</Button>
                          </div>
                        </div>
                      ))}
                    </>
                  ) : <p className="ta-muted">{label("没有有效建议", "No valid suggestions")}</p>}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      <Card className="ta-reader-card">
        <div className="ta-reader-columns-head">
          <span>{label("原文", "Source")}</span>
          <span>{label("译文", "Target")}</span>
        </div>
        {filteredRelations.length === 0 ? (
          <EmptyState
            title={
              activeFilters
                ? label("没有匹配的关系", "No matching relations")
                : label("本章节暂无可对照内容", "No aligned content in this chapter")
            }
            hint={
              activeFilters
                ? undefined
                : label(
                    "请先在项目详情页运行规则对齐，或切换章节后重试。",
                    "Run rule alignment from the project page or switch to another chapter.",
                  )
            }
            action={
              activeFilters ? undefined : (
                <Link className="ta-button ta-button-secondary" to={`/projects/${projectId}`}>
                  {label("前往项目详情", "Open project")}
                </Link>
              )
            }
          />
        ) : (
          <div className="ta-reader-list" data-testid="reader-relations">
            {filteredRelations.map((relation) => {
              const active = selectedId === relation.alignment_id;
              const renderParagraph = (
                paragraph: Relation["source_paragraphs"][number],
                side: "source" | "target",
              ) => {
                const issues = issueParagraphMap.get(paragraph.paragraph_id) || [];
                const isLinked = issues.length > 0;
                const issueMarks = issueMarksFor(paragraph.paragraph_id, side);
                const nodeType = (paragraph.node_type || "BODY_PARAGRAPH").toUpperCase();
                const openIssue = (issueId: string) => {
                  if (effectiveRunId) {
                    navigate(resultsIssueLink(projectId, effectiveRunId, issueId));
                  }
                };
                const isLocateFlash =
                  side === "source" &&
                  locateFlash !== null &&
                  locateFlash.paragraphId === paragraph.paragraph_id;
                const highlighted = (
                  <IssueHighlightedText
                    text={paragraph.text}
                    marks={issueMarks}
                    onIssueActivate={openIssue}
                  />
                );
                // During the one-time locate pulse use plain paragraph text so the
                // CSS animation is not masked by the persistent issue-quote mark.
                const content = isLocateFlash ? (
                  <mark
                    key={locateFlash.nonce}
                    className="ta-reader-locate-flash"
                    data-locate-flash={paragraph.paragraph_id}
                  >
                    {paragraph.text}
                  </mark>
                ) : (
                  highlighted
                );
                const body = nodeType === "CHAPTER_TITLE"
                  ? <h2>{content}</h2>
                  : nodeType === "SECTION_HEADING"
                    ? <h3>{content}</h3>
                    : nodeType === "BLOCKQUOTE"
                      ? <blockquote>{content}</blockquote>
                      : nodeType === "LIST_ITEM"
                        ? <p className="ta-reader-list-item"><span className="ta-reader-list-marker" aria-hidden="true">•</span>{content}</p>
                        : nodeType === "POETRY"
                          ? <p className="ta-reader-poetry">{content}</p>
                          : <p>{content}</p>;
                return (
                  <div
                    key={`${side}:${paragraph.paragraph_id}`}
                    ref={
                      side === "source"
                        ? (element) => {
                            if (element) sourceParagraphRefs.current.set(paragraph.paragraph_id, element);
                            else sourceParagraphRefs.current.delete(paragraph.paragraph_id);
                          }
                        : undefined
                    }
                    className={`ta-reader-paragraph node-${nodeType.toLowerCase()} ${isLinked ? "issue-linked" : ""}`}
                    title={paragraph.paragraph_id}
                    data-paragraph-id={paragraph.paragraph_id}
                    data-side={side}
                    onClick={(event) => {
                      event.stopPropagation();
                      if ((window.getSelection()?.toString() || "").trim()) return;
                      setSelectedId(relation.alignment_id);
                    }}
                  >
                    {body}
                  </div>
                );
              };
              return (
                <div
                  key={relation.alignment_id}
                  className={`ta-reader-relation ${active ? "active" : ""}`}
                  data-alignment-id={relation.alignment_id}
                  onClick={() => setSelectedId(relation.alignment_id)}
                >
                  {relation.relation_type !== "ONE_TO_ONE" && !active ? (
                    <div className="ta-reader-relation-label">
                      <Badge tone={relationTone(relation.relation_type)} title={relation.relation_type}>
                        {relationTypeLabel(relation.relation_type, language)}
                      </Badge>
                    </div>
                  ) : null}
                  <div className="ta-reader-panes">
                    <div className="ta-reader-pane source">
                      <span className="ta-reader-pane-label">{label("原文", "Source")}</span>
                      {relation.source_paragraphs.length === 0 ? (
                        <p className="ta-muted">—</p>
                      ) : (
                        relation.source_paragraphs.map((paragraph) => renderParagraph(paragraph, "source"))
                      )}
                    </div>
                    <div className="ta-reader-pane target">
                      <span className="ta-reader-pane-label">{label("译文", "Target")}</span>
                      {relation.target_paragraphs.length === 0 ? (
                        <p className="ta-muted">—</p>
                      ) : (
                        relation.target_paragraphs.map((paragraph) => renderParagraph(paragraph, "target"))
                      )}
                    </div>
                  </div>
                  {active ? (
                    <div
                      className="ta-reader-inline-actions"
                      data-testid="reader-context-actions"
                      onClick={(event) => event.stopPropagation()}
                    >
                      <div className="ta-reader-inline-meta">
                        <Badge tone={relationTone(relation.relation_type)} title={relation.relation_type}>
                          {relationTypeLabel(relation.relation_type, language)}
                        </Badge>
                        <Badge tone={originTone(relation.origin)} title={relation.origin}>
                          {originLabel(relation.origin, language)}
                        </Badge>
                        <Badge
                          tone={relation.status === "HIGH" ? "success" : relation.status === "LOW" || relation.status === "UNRESOLVED" ? "warning" : "neutral"}
                          title={relation.status}
                        >
                          {statusLabel(relation.status, language)}
                        </Badge>
                        {relation.locked ? <Badge tone="warning">{label("锁定", "Locked")}</Badge> : null}
                      </div>
                      <div className="ta-reader-actions">
                        <Button
                          variant="secondary"
                          className="ta-button-compact"
                          onClick={() => change.mutate({ action: "unlink", chapter_id: view.data.chapter_id, alignment_id: relation.alignment_id, note })}
                        >
                          {label("解除关系", "Unlink")}
                        </Button>
                        <Button
                          variant="secondary"
                          className="ta-button-compact"
                          onClick={() => change.mutate({ action: "mark_unmatched", chapter_id: view.data.chapter_id, alignment_id: relation.alignment_id, note })}
                        >
                          {label("标记未匹配", "Mark unmatched")}
                        </Button>
                        <Button
                          variant="secondary"
                          className="ta-button-compact"
                          onClick={() => change.mutate({ action: "mark_unresolved", chapter_id: view.data.chapter_id, alignment_id: relation.alignment_id, note })}
                        >
                          {label("标记待确认", "Mark pending")}
                        </Button>
                        <Button variant="ghost" className="ta-button-compact" onClick={releaseSelection}>
                          {label("取消选择", "Clear selection")}
                        </Button>
                      </div>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </Card>
    </>
  );
}
