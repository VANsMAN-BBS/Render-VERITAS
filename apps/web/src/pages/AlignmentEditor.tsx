import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { Issue, Project, Provider, ReportDataset, Run } from "../api/types";
import { useI18n } from "../i18n";
import { originLabel, relationTypeLabel, statusLabel } from "../i18n/status";
import { issueParagraphIds, parseParagraphIds, resultsIssueLink } from "../issueLinks";
import { HighlightedText } from "../components/HighlightedText";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Loading, Mono, PageHeader } from "../components/ui";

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

export function AlignmentEditorPage() {
  const { projectId = "" } = useParams();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const linkedChapter = searchParams.get("chapter") || "";
  const linkedRunId = searchParams.get("run") || "";
  const linkedIssueId = searchParams.get("issue") || "";
  const linkedSourceParam = searchParams.get("source");
  const linkedTargetParam = searchParams.get("target");
  const linkedSource = useMemo(() => parseParagraphIds(linkedSourceParam), [linkedSourceParam]);
  const linkedTarget = useMemo(() => parseParagraphIds(linkedTargetParam), [linkedTargetParam]);
  const { language, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const queryClient = useQueryClient();
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);
  const [chapterId, setChapterId] = useState(linkedChapter);
  const relationRefs = useRef(new Map<string, HTMLDivElement>());
  const [statusFilter, setStatusFilter] = useState("");
  const [originFilter, setOriginFilter] = useState("");
  const [query, setQuery] = useState("");
  const [unmatchedOnly, setUnmatchedOnly] = useState(false);
  const [unresolvedOnly, setUnresolvedOnly] = useState(false);
  const [manualOnly, setManualOnly] = useState(false);
  const [aiOnly, setAiOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const [selectedId, setSelectedId] = useState("");
  const [sourceSelection, setSourceSelection] = useState<string[]>([]);
  const [targetSelection, setTargetSelection] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [providerId, setProviderId] = useState("");
  const [scopeMode, setScopeMode] = useState<"chapter" | "selected" | "unresolved" | "low">("chapter");
  const [suggestionTaskId, setSuggestionTaskId] = useState("");
  const [message, setMessage] = useState("");
  const [readerLocateFailed, setReaderLocateFailed] = useState(false);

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

  const view = useQuery({
    queryKey: ["alignment-view", projectId, chapterId, statusFilter, originFilter, query, unmatchedOnly, unresolvedOnly, manualOnly, aiOnly, offset],
    queryFn: () => {
      const params = new URLSearchParams();
      if (chapterId) params.set("chapter_id", chapterId);
      if (statusFilter) params.set("status", statusFilter);
      if (originFilter) params.set("origin", originFilter);
      if (query) params.set("q", query);
      if (unmatchedOnly) params.set("unmatched_only", "true");
      if (unresolvedOnly) params.set("unresolved_only", "true");
      if (manualOnly) params.set("manual_only", "true");
      if (aiOnly) params.set("ai_only", "true");
      params.set("offset", String(offset));
      params.set("limit", "50");
      return api<ViewResponse>(`/api/projects/${projectId}/alignment/view?${params.toString()}`);
    },
    enabled: Boolean(projectId),
    retry: false,
  });
  const runChoices = Array.isArray(projectRuns.data) ? projectRuns.data : [];
  const effectiveChapterId = chapterId || view.data?.chapter_id || "";
  const defaultRun = useMemo(() => {
    const candidates = runChoices.filter((item) => !effectiveChapterId || item.chapter_id === effectiveChapterId);
    const sorted = [...candidates].sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")));
    return sorted.find((item) => (item.issue_count || 0) > 0) || sorted[0] || null;
  }, [runChoices, effectiveChapterId]);
  const linkedRun = runChoices.find((item) => item.run_id === linkedRunId);
  const linkedRunMatchesChapter =
    !runChoices.length || Boolean(linkedRun && (!effectiveChapterId || linkedRun.chapter_id === effectiveChapterId));
  const deepLinkActive = Boolean(
    linkedRunId &&
    linkedRunMatchesChapter &&
    (!linkedChapter || linkedChapter === effectiveChapterId),
  );
  const effectiveRunId = (linkedRunMatchesChapter ? linkedRunId : "") || defaultRun?.run_id || "";
  const focusSource = deepLinkActive ? linkedSource : [];
  const focusTarget = deepLinkActive ? linkedTarget : [];
  const allView = useQuery({
    queryKey: ["alignment-view-all", projectId, chapterId],
    queryFn: () => {
      const params = new URLSearchParams();
      if (chapterId) params.set("chapter_id", chapterId);
      params.set("limit", "500");
      return api<ViewResponse>(`/api/projects/${projectId}/alignment/view?${params.toString()}`);
    },
    enabled: Boolean(projectId && chapterId),
    retry: false,
  });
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
    queryFn: () => api<any>(`/api/projects/${projectId}/alignment/ai/realign/suggestions/${suggestionTaskId}`),
    enabled: Boolean(projectId && suggestionTaskId),
    retry: false,
  });
  const linkedReport = useQuery({
    queryKey: ["report-dataset", projectId, effectiveRunId],
    queryFn: () => api<ReportDataset>(`/api/projects/${projectId}/runs/${effectiveRunId}/report-dataset`),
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
    if (!chapterId && view.data?.chapter_id) setChapterId(view.data.chapter_id);
  }, [chapterId, view.data?.chapter_id]);
  useEffect(() => {
    setOffset(0);
    setSelectedId("");
    setSourceSelection([]);
    setTargetSelection([]);
    setSuggestionTaskId("");
  }, [chapterId, statusFilter, originFilter, query, unmatchedOnly, unresolvedOnly, manualOnly, aiOnly]);

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["alignment-view"] });
    queryClient.invalidateQueries({ queryKey: ["alignment-view-all"] });
    queryClient.invalidateQueries({ queryKey: ["alignment-history"] });
  };
  const change = useMutation({
    mutationFn: (payload: any) => api<any>(`/api/projects/${projectId}/alignment/manual/change`, { method: "POST", body: JSON.stringify(payload) }),
    onSuccess: (data) => {
      setMessage(label("已保存人工校准", "Manual calibration saved"));
      setSourceSelection([]);
      setTargetSelection([]);
      setNote("");
      refresh();
      if (data?.chapter_id) setChapterId(data.chapter_id);
    },
  });
  const undo = useMutation({
    mutationFn: () => api<any>(`/api/projects/${projectId}/alignment/manual/undo`, { method: "POST", body: "{}" }),
    onSuccess: () => { setMessage(label("已撤销最近一次修改", "Last change undone")); refresh(); },
  });
  const planRealign = useMutation({
    mutationFn: () => {
      const body: any = { provider_id: providerId, chapter_ids: [chapterId], max_candidates_per_task: 10 };
      if (scopeMode === "selected" && selectedId) body.alignment_ids = [selectedId];
      if (scopeMode === "unresolved") body.include_unresolved = true;
      if (scopeMode === "low") body.include_low_confidence = true;
      return api<any>(`/api/projects/${projectId}/alignment/ai/realign`, { method: "POST", body: JSON.stringify(body) });
    },
    onSuccess: (data) => {
      setMessage(label(`已规划 ${data.task_count} 个局部 AI 任务`, `Planned ${data.task_count} scoped AI ${data.task_count === 1 ? "task" : "tasks"}`));
      queryClient.invalidateQueries({ queryKey: ["alignment-realign", projectId] });
    },
  });
  const runRealign = useMutation({
    mutationFn: () => api<any>(`/api/projects/${projectId}/alignment/ai/realign/run`, { method: "POST", body: JSON.stringify({ provider_id: providerId }) }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["alignment-realign", projectId] }),
  });
  const acceptSuggestion = useMutation({
    mutationFn: (payload: { taskId: string; alignmentIds: string[] }) =>
      api<any>(`/api/projects/${projectId}/alignment/ai/realign/suggestions/${payload.taskId}/accept`, { method: "POST", body: JSON.stringify({ alignment_ids: payload.alignmentIds }) }),
    onSuccess: (data) => {
      setMessage(label(`已接受 ${data.accepted} 条，跳过 ${data.skipped} 条`, `Accepted ${data.accepted}, skipped ${data.skipped}`));
      refresh();
      queryClient.invalidateQueries({ queryKey: ["alignment-suggestions", projectId, suggestionTaskId] });
    },
  });
  const rejectSuggestion = useMutation({
    mutationFn: (payload: { taskId: string; alignmentIds: string[] }) =>
      api<any>(`/api/projects/${projectId}/alignment/ai/realign/suggestions/${payload.taskId}/reject`, { method: "POST", body: JSON.stringify({ alignment_ids: payload.alignmentIds }) }),
    onSuccess: () => setMessage(label("已拒绝建议", "Suggestion rejected")),
  });

  const selected = useMemo(() => view.data?.relations.find((item) => item.alignment_id === selectedId), [view.data?.relations, selectedId]);
  const allSource = useMemo(() => {
    const map = new Map<string, any>();
    for (const relation of allView.data?.relations || []) for (const paragraph of relation.source_paragraphs) map.set(paragraph.paragraph_id, paragraph);
    return [...map.values()];
  }, [allView.data?.relations]);
  const allTarget = useMemo(() => {
    const map = new Map<string, any>();
    for (const relation of allView.data?.relations || []) for (const paragraph of relation.target_paragraphs) map.set(paragraph.paragraph_id, paragraph);
    return [...map.values()];
  }, [allView.data?.relations]);
  const linkedIssues = useMemo(
    () => {
      const chapterIds = new Set<string>([
        chapterId,
        view.data?.chapter_id || "",
        ...(view.data?.chapter.source_chapter_ids || []),
        ...(view.data?.chapter.target_chapter_ids || []),
      ].filter(Boolean));
      return (linkedReport.data?.issues || []).filter(
        (issue) => chapterIds.size === 0 || chapterIds.has(issue.chapter_id),
      );
    },
    [linkedReport.data?.issues, chapterId, view.data?.chapter_id, view.data?.chapter.source_chapter_ids, view.data?.chapter.target_chapter_ids],
  );
  const activeLinkedIssue = useMemo(
    () => (deepLinkActive ? linkedIssues.find((issue) => issue.issue_id === linkedIssueId) || null : null),
    [deepLinkActive, linkedIssues, linkedIssueId],
  );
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
  const activeSourceIds = useMemo(() => {
    const ids = new Set(focusSource);
    if (activeLinkedIssue) for (const paragraphId of issueParagraphIds(activeLinkedIssue).source) ids.add(paragraphId);
    return ids;
  }, [focusSource, activeLinkedIssue]);
  const activeTargetIds = useMemo(() => {
    const ids = new Set(focusTarget);
    if (activeLinkedIssue) for (const paragraphId of issueParagraphIds(activeLinkedIssue).target) ids.add(paragraphId);
    return ids;
  }, [focusTarget, activeLinkedIssue]);
  const linkedParagraphIds = useMemo(() => new Set([...activeSourceIds, ...activeTargetIds]), [activeSourceIds, activeTargetIds]);

  useEffect(() => {
    if (!view.data || linkedParagraphIds.size === 0) {
      setReaderLocateFailed(false);
      return;
    }
    const relations = allView.data?.relations?.length ? allView.data.relations : view.data.relations;
    const index = relations.findIndex(
      (relation) =>
        relation.source_paragraphs.some((paragraph) => linkedParagraphIds.has(paragraph.paragraph_id)) ||
        relation.target_paragraphs.some((paragraph) => linkedParagraphIds.has(paragraph.paragraph_id)),
    );
    if (index < 0) {
      setReaderLocateFailed(true);
      return;
    }
    setReaderLocateFailed(false);
    const targetOffset = Math.floor(index / 50) * 50;
    if (targetOffset !== offset) {
      setOffset(targetOffset);
      return;
    }
    const relation = relations[index];
    setSelectedId(relation.alignment_id);
    const element = relationRefs.current.get(relation.alignment_id);
    if (element && typeof element.scrollIntoView === "function") {
      element.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [allView.data?.relations, view.data, offset, linkedParagraphIds]);

  const quoteFor = (paragraphId: string, side: "source" | "target") => {
    const quotes: string[] = [];
    for (const issue of issueParagraphMap.get(paragraphId) || []) {
      const evidence = side === "source" ? issue.source_evidence || [] : issue.target_evidence || [];
      for (const item of evidence) {
        if (item.paragraph_id === paragraphId && item.quote) quotes.push(item.quote);
      }
    }
    return quotes;
  };
  const stats = view.data?.stats || {};
  const canPrev = (view.data?.offset || 0) > 0;
  const canNext = Boolean(view.data?.has_more);

  if (project.isLoading || view.isLoading) return <Loading />;
  if (view.isError) return <ErrorState message={(view.error as Error).message} onRetry={() => view.refetch()} />;
  if (!view.data) return <EmptyState title={label("暂无对齐数据", "No alignment data")} hint={label("请先运行规则对齐", "Run rule alignment first")} />;

  const toggle = (value: string, list: string[], setter: (next: string[]) => void) => {
    setter(list.includes(value) ? list.filter((item) => item !== value) : [...list, value]);
  };

  return (
    <>
      <PageHeader
        title={label("对齐校准", "Alignment calibration")}
        subtitle={`${project.data?.name || projectId} · ${view.data.chapter.chapter_id}`}
        actions={<Link className="ta-button ta-button-secondary" to={`/projects/${projectId}`}>{label("返回项目", "Back to project")}</Link>}
      />
      <div className="ta-summary-bar">
        <Badge tone="accent">{label("规则", "Rule")} {formatNumber(stats.one_to_one || 0)}</Badge>
        <Badge tone="accent">{label("一对多", "1→N")} {formatNumber(stats.one_to_many || 0)}</Badge>
        <Badge tone="accent">{label("多对一", "N→1")} {formatNumber(stats.many_to_one || 0)}</Badge>
        <Badge tone="danger">{label("未匹配原文", "Unmatched source")} {formatNumber(stats.unmatched_source || 0)}</Badge>
        <Badge tone="danger">{label("未匹配译文", "Unmatched target")} {formatNumber(stats.unmatched_target || 0)}</Badge>
        <Badge tone="warning">{label("待确认", "Pending review")} {formatNumber(stats.unresolved || 0)}</Badge>
        <Badge tone="warning">{label("人工锁定", "Manual locked")} {formatNumber(stats.manual || 0)}</Badge>
      </div>
      <Card title={label("章节与筛选", "Chapter and filters")}>
        <div className="ta-form-grid ta-alignment-filter-grid">
          <Field label={label("章节", "Chapter")}>
            <select value={chapterId} onChange={(event) => setChapterId(event.target.value)}>
              {(view.data.chapters || []).map((chapter) => (
                <option key={chapter.chapter_id} value={chapter.chapter_id}>
                  {chapter.chapter_id} · {chapter.source_chapter_ids.join(",")} → {chapter.target_chapter_ids.join(",")} · {chapter.relation || "—"}
                </option>
              ))}
            </select>
          </Field>
          <Field label={label("状态", "Status")}>
            <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="">{label("全部", "All")}</option>
              {["HIGH", "MEDIUM", "LOW", "UNRESOLVED", "UNMATCHED_SOURCE", "UNMATCHED_TARGET"].map((value) => <option key={value} value={value} title={value}>{statusLabel(value, language)}</option>)}
            </select>
          </Field>
          <Field label={label("来源", "Origin")}>
            <select value={originFilter} onChange={(event) => setOriginFilter(event.target.value)}>
              <option value="">{label("全部", "All")}</option>
              {["RULE", "AI", "MANUAL", "AI_ACCEPTED"].map((value) => <option key={value} value={value} title={value}>{originLabel(value, language)}</option>)}
            </select>
          </Field>
          <Field label={label("搜索", "Search")}>
            <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder={label("段落内容…", "Paragraph text…")} />
          </Field>
        </div>
        <div className="ta-form-actions">
          <label className="ta-check-row"><input type="checkbox" checked={unmatchedOnly} onChange={(event) => setUnmatchedOnly(event.target.checked)} /> {label("仅未匹配", "Unmatched only")}</label>
          <label className="ta-check-row"><input type="checkbox" checked={unresolvedOnly} onChange={(event) => setUnresolvedOnly(event.target.checked)} /> {label("仅待确认", "Pending only")}</label>
          <label className="ta-check-row"><input type="checkbox" checked={manualOnly} onChange={(event) => setManualOnly(event.target.checked)} /> {label("仅人工锁定", "Manual locked")}</label>
          <label className="ta-check-row"><input type="checkbox" checked={aiOnly} onChange={(event) => setAiOnly(event.target.checked)} /> {label("仅 AI", "AI only")}</label>
          <Button variant="ghost" onClick={() => { setStatusFilter(""); setOriginFilter(""); setQuery(""); setUnmatchedOnly(false); setUnresolvedOnly(false); setManualOnly(false); setAiOnly(false); }}>{label("清除筛选", "Clear filters")}</Button>
        </div>
      </Card>

      {message ? <div className="ta-callout ta-callout-info">{message}</div> : null}
      {change.error ? <ErrorState message={(change.error as Error).message} /> : null}
      {undo.error ? <ErrorState message={(undo.error as Error).message} /> : null}

      <Card
        className="ta-reader-card"
        title={`${label("对照阅读", "Bilingual reader")}（${formatNumber(view.data.total)}）`}
        actions={
          <div className="ta-form-actions">
            <Button variant="secondary" disabled={!canPrev} onClick={() => setOffset(Math.max(0, offset - 50))}>{label("上一页", "Prev")}</Button>
            <Button variant="secondary" disabled={!canNext} onClick={() => setOffset(offset + 50)}>{label("下一页", "Next")}</Button>
            <Button variant="secondary" disabled={undo.isPending || !history.data?.history?.length} onClick={() => undo.mutate()}>{label("撤销", "Undo")}</Button>
          </div>
        }
      >
        {effectiveRunId && (linkedIssues.length > 0 || activeLinkedIssue) ? (
          <div className={`ta-reader-banner ${activeLinkedIssue && linkedParagraphIds.size && !readerLocateFailed ? "ta-reader-banner-info" : activeLinkedIssue ? "ta-reader-banner-warning" : "ta-reader-banner-info"}`}>
            <div>
              <strong>
                {activeLinkedIssue && linkedParagraphIds.size && !readerLocateFailed
                  ? `${label("已定位", "Located")}：${activeLinkedIssue.issue_id}`
                  : activeLinkedIssue
                    ? label("已找到问题，但未定位到对应对齐段落", "Issue found but its alignment paragraph could not be located")
                    : deepLinkActive && linkedIssueId
                      ? label("未找到该问题段落，已显示本章全部关联高亮", "Issue paragraph not found; showing all linked highlights in this chapter")
                      : label(`已加载 ${linkedIssues.length} 条关联质检`, `${linkedIssues.length} linked issue(s) loaded`)}
              </strong>
              <small>
                {label("章节", "Chapter")} {chapterId || "—"} · {label("任务", "Run")} {effectiveRunId}
                {activeLinkedIssue ? ` · ${label("严重程度", "Severity")} ${activeLinkedIssue.severity} · ${Math.round(activeLinkedIssue.confidence * 100)}%` : ""}
              </small>
            </div>
            <div className="ta-form-actions">
              <Link
                className="ta-button ta-button-secondary ta-button-compact"
                to={activeLinkedIssue ? resultsIssueLink(projectId, effectiveRunId, activeLinkedIssue.issue_id) : `/results/${projectId}/${effectiveRunId}`}
              >
                {activeLinkedIssue ? label("查看问题", "Open issue") : label("查看质检结果", "Open results")}
              </Link>
            </div>
          </div>
        ) : null}
        <div className="ta-reader-toolbar">
          <div className="ta-reader-stats">
            <strong>{view.data.chapter.source_title || chapterId || "—"}</strong>
            <span>{formatNumber(view.data.total)} {label("组", "groups")}</span>
            {linkedIssues.length ? <span>{formatNumber(linkedIssues.length)} {label("个问题", "issues")}</span> : null}
          </div>
          {selected ? (
            <div className="ta-reader-selection">
              <Mono title={selected.alignment_id}>{selected.alignment_id}</Mono>
              <Badge tone={relationTone(selected.relation_type)} title={selected.relation_type}>{relationTypeLabel(selected.relation_type, language)}</Badge>
              <Badge tone={originTone(selected.origin)} title={selected.origin}>{originLabel(selected.origin, language)}</Badge>
              <Badge tone={selected.status === "HIGH" ? "success" : selected.status === "LOW" || selected.status === "UNRESOLVED" ? "warning" : "neutral"} title={selected.status}>{statusLabel(selected.status, language)}</Badge>
              <span className="ta-reader-confidence">{Math.round((selected.confidence || 0) * 100)}%</span>
              {selected.locked ? <Badge tone="warning">{label("锁定", "locked")}</Badge> : null}
              <div className="ta-reader-actions">
                <Button variant="secondary" onClick={() => change.mutate({ action: "unlink", chapter_id: view.data.chapter_id, alignment_id: selected.alignment_id, note })}>{label("解除关系", "Unlink")}</Button>
                <Button variant="secondary" onClick={() => change.mutate({ action: "mark_unmatched", chapter_id: view.data.chapter_id, alignment_id: selected.alignment_id, note })}>{label("标记未匹配", "Mark unmatched")}</Button>
                <Button variant="secondary" onClick={() => change.mutate({ action: "mark_unresolved", chapter_id: view.data.chapter_id, alignment_id: selected.alignment_id, note })}>{label("标记待确认", "Mark pending")}</Button>
              </div>
            </div>
          ) : null}
        </div>
        <div className="ta-reader-columns-head">
          <span>{label("原文", "Source")}</span>
          <span>{label("译文", "Target")}</span>
        </div>
        {view.data.relations.length === 0 ? <EmptyState title={label("没有匹配的关系", "No matching relations")} /> : (
          <div className="ta-reader-list">
            {view.data.relations.map((relation) => {
              const active = selectedId === relation.alignment_id;
              const renderParagraph = (paragraph: Relation["source_paragraphs"][number], side: "source" | "target") => {
                const issues = issueParagraphMap.get(paragraph.paragraph_id) || [];
                const isLinked = issues.length > 0;
                const isActive = (side === "source" ? activeSourceIds : activeTargetIds).has(paragraph.paragraph_id);
                const quotes = quoteFor(paragraph.paragraph_id, side);
                const firstIssue = issues[0];
                const nodeType = (paragraph.node_type || "BODY_PARAGRAPH").toUpperCase();
                const openIssue = () => {
                  setSelectedId(relation.alignment_id);
                  if (effectiveRunId && firstIssue) {
                    navigate(resultsIssueLink(projectId, effectiveRunId, firstIssue.issue_id));
                  }
                };
                const content = <HighlightedText text={paragraph.text} quotes={quotes} />;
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
                    key={paragraph.paragraph_id}
                    className={`ta-reader-paragraph node-${nodeType.toLowerCase()} ${isLinked ? "issue-linked" : ""} ${isActive ? "active" : ""}`}
                    title={isLinked ? issues.map((issue) => issue.issue_id).join(", ") : paragraph.paragraph_id}
                    data-paragraph-id={paragraph.paragraph_id}
                    role={isLinked ? "button" : undefined}
                    tabIndex={isLinked ? 0 : undefined}
                    aria-label={isLinked ? `${paragraph.paragraph_id}: ${issues.map((issue) => issue.issue_id).join(", ")}` : paragraph.paragraph_id}
                    onClick={(event) => {
                      event.stopPropagation();
                      if ((window.getSelection()?.toString() || "").trim()) return;
                      if (isLinked) openIssue();
                      else setSelectedId(relation.alignment_id);
                    }}
                    onKeyDown={(event) => {
                      if (isLinked && (event.key === "Enter" || event.key === " ")) {
                        event.preventDefault();
                        openIssue();
                      }
                    }}
                  >
                    {body}
                  </div>
                );
              };
              return (
                <div
                  key={relation.alignment_id}
                  ref={(element) => {
                    if (element) relationRefs.current.set(relation.alignment_id, element);
                    else relationRefs.current.delete(relation.alignment_id);
                  }}
                  className={`ta-reader-relation ${active ? "active" : ""}`}
                  onClick={() => setSelectedId(relation.alignment_id)}
                >
                  <div className="ta-reader-panes">
                    <div className="ta-reader-pane source">
                      <span className="ta-reader-pane-label">{label("原文", "Source")}</span>
                      {relation.source_paragraphs.length === 0 ? <p className="ta-muted">—</p> : relation.source_paragraphs.map((paragraph) => renderParagraph(paragraph, "source"))}
                    </div>
                    <div className="ta-reader-pane target">
                      <span className="ta-reader-pane-label">{label("译文", "Target")}</span>
                      {relation.target_paragraphs.length === 0 ? <p className="ta-muted">—</p> : relation.target_paragraphs.map((paragraph) => renderParagraph(paragraph, "target"))}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      <Card
        title={label("修改历史", "Change history")}
        actions={<Button variant="secondary" disabled={undo.isPending || !history.data?.history?.length} onClick={() => undo.mutate()}>{label("撤销最近一次", "Undo last change")}</Button>}
      >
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
      </Card>

      <Card title={label("建立人工关系", "Create a manual relation")}>
        <p className="ta-muted">{label("选择原文和译文段落，系统会从原关系中移除这些段落并建立新关系；不会覆盖原始提取或规则/AI 产物。", "Select source and target paragraphs. They are moved out of their current relations into a new manual relation; base artifacts are not overwritten.")}</p>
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
      </Card>

      <Card title={label("局部 AI 重新对齐", "Scoped AI re-alignment")}>
        <p className="ta-muted">{label("只处理选定范围；人工锁定关系不会被自动覆盖。AI 结果先进入待确认状态。", "Only the selected scope is processed. Locked manual relations are protected. AI results remain pending until you accept them.")}</p>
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
              {(providers.data || []).map((provider) => <option key={provider.provider_id} value={provider.provider_id}>{provider.name} · {provider.model}</option>)}
            </select>
          </Field>
        </div>
        <div className="ta-form-actions">
          <Button variant="secondary" disabled={!providerId || !chapterId || planRealign.isPending} onClick={() => planRealign.mutate()}>{label("规划局部 AI 任务", "Plan scoped AI tasks")}</Button>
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
                    <td>{task.status === "SUCCEEDED" ? <Button variant="secondary" onClick={() => setSuggestionTaskId(task.task_id)}>{label("查看建议", "View suggestions")}</Button> : "—"}</td>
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
                  <Button variant="secondary" onClick={() => acceptSuggestion.mutate({ taskId: suggestionTaskId, alignmentIds: suggestions.data.relations.map((item: any) => item.alignment_id) })}>{label("接受全部", "Accept all")}</Button>
                  <Button variant="ghost" onClick={() => rejectSuggestion.mutate({ taskId: suggestionTaskId, alignmentIds: suggestions.data.relations.map((item: any) => item.alignment_id) })}>{label("拒绝全部", "Reject all")}</Button>
                </div>
                {suggestions.data.relations.map((item: any) => (
                  <div key={item.alignment_id} className="ta-suggestion-row">
                    <div>
                      <Mono>{item.alignment_id}</Mono>
                      <Badge tone="accent" title={item.status}>{statusLabel(item.status, language)}</Badge>
                      <span className="ta-muted">{Math.round((item.confidence || 0) * 100)}%</span>
                      <p>{item.rationale || "—"}</p>
                      <small>{item.source_paragraph_ids?.join(", ")} → {item.target_paragraph_ids?.join(", ")}</small>
                    </div>
                    <div className="ta-form-actions">
                      <Button variant="secondary" onClick={() => acceptSuggestion.mutate({ taskId: suggestionTaskId, alignmentIds: [item.alignment_id] })}>{label("接受", "Accept")}</Button>
                      <Button variant="ghost" onClick={() => rejectSuggestion.mutate({ taskId: suggestionTaskId, alignmentIds: [item.alignment_id] })}>{label("拒绝", "Reject")}</Button>
                      <Button variant="ghost" onClick={() => setMessage(label("已暂缓该建议，仍保留为待确认", "Suggestion deferred; it remains pending"))}>{label("暂缓", "Defer")}</Button>
                    </div>
                  </div>
                ))}
              </>
            ) : <p className="ta-muted">{label("没有有效建议", "No valid suggestions")}</p>}
          </div>
        ) : null}
      </Card>
    </>
  );
}
