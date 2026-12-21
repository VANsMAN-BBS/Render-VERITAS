import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, download } from "../api/client";
import type { ContextSide, Issue, ReportDataset, Run } from "../api/types";
import { useI18n } from "../i18n";
import { statusLabel, riskFlagLabel } from "../i18n/status";
import { alignmentLink } from "../issueLinks";
import { HighlightedText } from "../components/HighlightedText";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, EmptyState, ErrorState, Loading, PageHeader, StatusBadge } from "../components/ui";

const CATEGORY_LABELS: Record<string, [string, string]> = {
  SEMANTIC_ACCURACY: ["语义准确性", "Semantic accuracy"],
  CONTENT_COMPLETENESS: ["内容完整性", "Content completeness"],
  LANGUAGE_EXPRESSION: ["语言表达", "Language expression"],
  LITERARY_STYLE: ["文学风格", "Literary style"],
  CULTURAL_LOCALIZATION: ["文化本地化", "Cultural localization"],
  SUBJECTIVE_INTERVENTION: ["主观干预", "Subjective intervention"],
};

const SUBTYPE_LABELS: Record<string, [string, string]> = {
  MISINTERPRETATION: ["误解", "Misinterpretation"],
  MEANING_SOFTENING: ["语义弱化", "Meaning softening"],
  MEANING_STRENGTHENING: ["语义强化", "Meaning strengthening"],
  NEGATION_REVERSAL: ["否定反转", "Negation reversal"],
  REFERENT_ERROR: ["指代错误", "Referent error"],
  MODALITY_SHIFT: ["情态变化", "Modality shift"],
  SCOPE_ERROR: ["范围错误", "Scope error"],
  TERM_MEANING_ERROR: ["术语含义错误", "Term meaning error"],
  MISSED_TRANSLATION: ["漏译", "Missed translation"],
  PARTIAL_OMISSION: ["部分漏译", "Partial omission"],
  UNJUSTIFIED_ADDITION: ["无依据增译", "Unjustified addition"],
  DUPLICATION: ["重复", "Duplication"],
  CONTENT_REORDERING: ["内容顺序变化", "Content reordering"],
  GRAMMAR_ERROR: ["语法错误", "Grammar error"],
  WORDING_ERROR: ["措辞问题", "Wording error"],
  COHESION_ERROR: ["衔接问题", "Cohesion error"],
  TERMINOLOGY_INCONSISTENCY: ["术语不一致", "Terminology inconsistency"],
  CULTURAL_MISINTERPRETATION: ["文化误解", "Cultural misinterpretation"],
  CULTURAL_REFERENCE_LOSS: ["文化指涉丢失", "Cultural reference loss"],
  TONE_DISTORTION: ["语气失真", "Tone distortion"],
  REGISTER_SHIFT: ["语域变化", "Register shift"],
  RHYTHM_LOSS: ["节奏损失", "Rhythm loss"],
  VOICE_LOSS: ["声音/视角损失", "Voice loss"],
  AGENCY_REMOVAL: ["施动性弱化", "Agency removal"],
  STANCE_SOFTENING: ["立场弱化", "Stance softening"],
  STANCE_REVERSAL: ["立场反转", "Stance reversal"],
  POLITICAL_OMISSION: ["政治性省略", "Political omission"],
  IDEOLOGICAL_SHIFT: ["意识形态偏移", "Ideological shift"],
  HISTORICAL_REFRAMING: ["历史重构", "Historical reframing"],
  SUBJECT_REPLACEMENT: ["主语替换", "Subject replacement"],
  RESPONSIBILITY_REMOVAL: ["责任主体弱化", "Responsibility removal"],
  SELF_CENSORSHIP_SIGNAL: ["自我审查信号", "Self-censorship signal"],
};

const IMPACT_DIMENSION_LABELS: Record<string, [string, string]> = {
  semantic_impact: ["语义影响", "Semantic impact"],
  information_loss: ["信息损失", "Information loss"],
  character_entity_impact: ["人物/实体影响", "Character/entity impact"],
  agency_impact: ["施动性影响", "Agency impact"],
  political_historical_impact: ["政治/历史影响", "Political/historical impact"],
  ideological_viewpoint_impact: ["意识形态/立场影响", "Ideological/viewpoint impact"],
  geographic_territorial_impact: ["地理/领土影响", "Geographic/territorial impact"],
  narrative_impact: ["叙事影响", "Narrative impact"],
  scope: ["影响范围", "Scope"],
};

const IMPACT_LEVEL_LABELS: Record<string, [string, string]> = {
  NONE: ["无", "None"],
  LOW: ["低", "Low"],
  MEDIUM: ["中", "Medium"],
  HIGH: ["高", "High"],
  CRITICAL: ["严重", "Critical"],
  UNKNOWN: ["未知", "Unknown"],
  UNRESOLVED: ["待确认", "Unresolved"],
};

const IMPACT_LEVEL_TONE: Record<string, "neutral" | "success" | "warning" | "danger" | "accent"> = {
  LOW: "neutral",
  MEDIUM: "accent",
  HIGH: "warning",
  CRITICAL: "danger",
};

function impactLevelLabel(level: string, zh: boolean): string {
  const entry = IMPACT_LEVEL_LABELS[level];
  return entry ? (zh ? entry[0] : entry[1]) : humanize(level);
}

function impactDimensionLabel(name: string, zh: boolean): string {
  const entry = IMPACT_DIMENSION_LABELS[name];
  return entry ? (zh ? entry[0] : entry[1]) : humanize(name);
}

function humanize(code?: string | null): string {
  if (!code) return "—";
  return code
    .toLowerCase()
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function localizedLabel(
  mapping: Record<string, [string, string]>,
  code: string | null | undefined,
  zh: boolean,
): string {
  if (!code) return "—";
  const entry = mapping[code];
  return entry ? (zh ? entry[0] : entry[1]) : humanize(code);
}

const TARGET_STATUS: Record<string, [string, string, "neutral" | "success" | "warning"]> = {
  TARGET_EVIDENCE_PRESENT: ["", "", "neutral"],
  TARGET_EVIDENCE_ABSENT: ["未找到对应译文", "No target found", "warning"],
  TARGET_ALIGNMENT_UNRESOLVED: ["待确认对齐", "Alignment pending", "warning"],
  TARGET_CONTEXT_UNAVAILABLE: ["上下文不可用", "Context unavailable", "neutral"],
  PRESENT: ["", "", "neutral"],
  UNAVAILABLE: ["上下文不可用", "Context unavailable", "neutral"],
};

function statusBadge(side: ContextSide | undefined, zh: boolean) {
  if (!side) return null;
  const entry = TARGET_STATUS[side.status];
  if (!entry || !entry[0]) return null;
  return <Badge tone={entry[2]}>{zh ? entry[0] : entry[1]}</Badge>;
}

function evidenceQuotes(issue: Issue, side: "source" | "target", paragraphId: string): string[] {
  const list = side === "source" ? issue.source_evidence || [] : issue.target_evidence || [];
  return list
    .filter((item) => item.paragraph_id === paragraphId && typeof item.quote === "string" && item.quote)
    .map((item) => item.quote as string);
}

function ContextSideBlock({
  side,
  title,
  zh,
  issue,
  evidenceSide,
}: {
  side?: ContextSide;
  title: string;
  zh: boolean;
  issue: Issue;
  evidenceSide: "source" | "target";
}) {
  const paragraphs = side?.paragraphs || [];
  return (
    <section className="ta-issue-context-side">
      <div className="ta-issue-context-head">
        <strong>{title}</strong>
        {statusBadge(side, zh)}
      </div>
      {paragraphs.length === 0 ? (
        <p className="ta-issue-context-empty">{zh ? "无可用上下文" : "No context available"}</p>
      ) : (
        <div className="ta-issue-context-list">
          {paragraphs.map((paragraph) => (
            <div
              key={paragraph.paragraph_id}
              className={`ta-issue-context-paragraph ${paragraph.role || "after"}`}
              title={paragraph.paragraph_id}
            >
              <HighlightedText
                text={paragraph.text}
                quotes={
                  paragraph.role === "anchor"
                    ? evidenceQuotes(issue, evidenceSide, paragraph.paragraph_id)
                    : []
                }
              />
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function ContextBlock({ issue, zh }: { issue: Issue; zh: boolean }) {
  const context = issue.context_evidence;
  if (!context) return null;
  return (
    <div className="ta-issue-context">
      <h3>{zh ? "原文与译文上下文" : "Source and target context"}</h3>
      <div className="ta-issue-context-grid">
        <ContextSideBlock side={context.source} title={zh ? "原文" : "Source"} zh={zh} issue={issue} evidenceSide="source" />
        <ContextSideBlock side={context.target} title={zh ? "译文" : "Target"} zh={zh} issue={issue} evidenceSide="target" />
      </div>
    </div>
  );
}

function EvidenceBlock({ issue, side, zh }: { issue: Issue; side: "source" | "target"; zh: boolean }) {
  const evidence = side === "source" ? issue.source_evidence || [] : issue.target_evidence || [];
  return (
    <div className={`ta-evidence-block ${side}`}>
      <small>{side === "source" ? (zh ? "原文证据" : "Source evidence") : (zh ? "译文证据" : "Target evidence")}</small>
      {evidence.length === 0 ? <p className="ta-muted">—</p> : null}
      {evidence.map((item, index) => (
        <div key={`${side}-${index}`} className="ta-evidence-item">
          {item.status === "ABSENT" ? (
            <span className="ta-muted">—</span>
          ) : (
            <blockquote>{item.quote || item.text || "—"}</blockquote>
          )}
        </div>
      ))}
    </div>
  );
}

function categoryCode(issue: Issue): string {
  return issue.normalized_category || issue.original_category || "";
}

function severityText(level: number, zh: boolean): string {
  const zhLabels: Record<number, string> = { 1: "1 · 轻微", 2: "2 · 较低", 3: "3 · 中等", 4: "4 · 较高", 5: "5 · 严重" };
  const enLabels: Record<number, string> = { 1: "1 · Minor", 2: "2 · Low", 3: "3 · Medium", 4: "4 · High", 5: "5 · Critical" };
  return (zh ? zhLabels : enLabels)[level] || String(level);
}

function parseSeverityParam(value: string | null): number | null {
  if (!value) return null;
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed >= 1 && parsed <= 5 ? parsed : null;
}

interface RunFilterState {
  severity: number | null;
  category: string;
  q: string;
}

function ResultsOverview({
  run,
  issues,
  zh,
  severity,
  category,
  onSeverity,
  onCategory,
  formatNumber,
}: {
  run?: Run;
  issues: Issue[];
  zh: boolean;
  severity: number | null;
  category: string;
  onSeverity: (value: number | null) => void;
  onCategory: (value: string) => void;
  formatNumber: (value?: number | null) => string;
}) {
  const severityCounts = useMemo(() => {
    const counts = new Map<number, number>();
    for (const issue of issues) counts.set(issue.severity, (counts.get(issue.severity) || 0) + 1);
    return counts;
  }, [issues]);
  const categoryCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const issue of issues) {
      const code = categoryCode(issue);
      if (code) counts.set(code, (counts.get(code) || 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6);
  }, [issues]);
  const averageConfidence = issues.length
    ? issues.reduce((sum, issue) => sum + (Number.isFinite(issue.confidence) ? issue.confidence : 0), 0) / issues.length
    : 0;
  const maxSeverity = issues.reduce((max, issue) => Math.max(max, issue.severity || 0), 0);
  const partial = run?.partially_completed_tasks || 0;

  return (
    <section className="ta-result-overview-strip">
      <div className="ta-result-overview-line">
        <div className="ta-result-overview-title">
          <strong>{zh ? "任务概览" : "Task overview"}</strong>
          <small>
            {run?.run_id || "—"} · {run?.chapter_id || "—"} · {run?.model || "—"} · {run?.prompt_id || "—"} v{run?.prompt_version || "—"}
          </small>
        </div>
        <StatusBadge value={run?.status} />
        <span className={`ta-issue-count severity-${maxSeverity || 1}`}>
          {formatNumber(issues.length)} {zh ? "个问题" : "issues"}
        </span>
        <div className="ta-result-kpis-inline">
          <span><b>{formatNumber(run?.task_count || 0)}</b>{zh ? "任务" : "tasks"}</span>
          <span className="success"><b>{formatNumber(run?.succeeded_tasks || 0)}</b>{zh ? "完成" : "done"}</span>
          <span className="warning"><b>{formatNumber(partial)}</b>{zh ? "部分" : "partial"}</span>
          <span className="danger"><b>{formatNumber(run?.failed_tasks || 0)}</b>{zh ? "失败" : "failed"}</span>
          <span><b>{formatNumber(run?.validation_failures || 0)}</b>{zh ? "校验失败" : "validation"}</span>
          <span><b>{Math.round(averageConfidence * 100)}%</b>{zh ? "置信度" : "confidence"}</span>
        </div>
      </div>
      <div className="ta-result-overview-line secondary">
        <div className="ta-result-inline-group">
          <span className="ta-result-inline-label">{zh ? "严重程度" : "Severity"}</span>
          <button
            type="button"
            className={`ta-result-chip ${severity == null ? "active" : ""}`}
            onClick={() => onSeverity(null)}
          >
            {zh ? "全部" : "All"} <span>{formatNumber(issues.length)}</span>
          </button>
          {[1, 2, 3, 4, 5].map((level) => (
            <button
              key={level}
              type="button"
              className={`ta-result-chip severity-${level} ${severity === level ? "active" : ""}`}
              onClick={() => onSeverity(severity === level ? null : level)}
            >
              {severityText(level, zh)} <span>{formatNumber(severityCounts.get(level) || 0)}</span>
            </button>
          ))}
        </div>
        <div className="ta-result-inline-group">
          <span className="ta-result-inline-label">{zh ? "主要类别" : "Top categories"}</span>
          {categoryCounts.length === 0 ? <span className="ta-muted">—</span> : categoryCounts.map(([code, count]) => (
            <button
              key={code}
              type="button"
              className={`ta-result-chip ${category === code ? "active" : ""}`}
              onClick={() => onCategory(category === code ? "" : code)}
              title={code}
            >
              {localizedLabel(CATEGORY_LABELS, code, zh)} <span>{formatNumber(count)}</span>
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}

export function ResultsPage() {
  const { t, language, formatNumber, formatDate } = useI18n();
  const zh = language === "zh-CN";
  const { projectId = "", runId: routeRunId = "" } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);
  const setLastRunId = useAppStore((state) => state.setLastRunId);
  const [searchParams, setSearchParams] = useSearchParams();
  const routeIsLegacyResults = location.pathname.startsWith("/results/");
  const queryRunId = searchParams.get("runId") || "";
  const requestedIssue = searchParams.get("issue");
  const severity = parseSeverityParam(searchParams.get("severity"));
  const category = searchParams.get("category") || "";
  const query = searchParams.get("q") || "";
  const lastRequestedIssue = useRef<string | null>(null);
  const filtersByRun = useRef<Record<string, RunFilterState>>({});
  const [selectedId, setSelectedId] = useState<string | null>(requestedIssue);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const projectRuns = useQuery({
    queryKey: ["runs", projectId],
    queryFn: () => api<Run[]>(`/api/projects/${projectId}/runs`),
    enabled: Boolean(projectId),
    retry: false,
  });
  const projectRunChoices = Array.isArray(projectRuns.data) ? projectRuns.data : [];
  const effectiveRunId =
    routeRunId || queryRunId || projectRunChoices[0]?.run_id || "";
  const run = useQuery({
    queryKey: ["run", projectId, effectiveRunId],
    queryFn: () => api<Run>(`/api/projects/${projectId}/runs/${effectiveRunId}`),
    enabled: Boolean(projectId && effectiveRunId),
    retry: false,
  });
  const runChoices = projectRunChoices.length
    ? projectRunChoices
    : run.data
      ? [run.data]
      : [];
  const report = useQuery({
    queryKey: ["report-dataset", projectId, effectiveRunId],
    queryFn: () =>
      api<ReportDataset>(
        `/api/projects/${projectId}/runs/${effectiveRunId}/report-dataset`,
      ),
    enabled: Boolean(projectId && effectiveRunId),
    retry: false,
  });
  const issues = report.data?.issues || [];
  const categories = useMemo(() => {
    const values = new Set<string>();
    for (const issue of issues) {
      const code = categoryCode(issue);
      if (code) values.add(code);
    }
    return [...values].sort();
  }, [issues]);
  const filtered = useMemo(
    () =>
      issues.filter((issue) => {
        if (severity != null && issue.severity !== severity) return false;
        if (category && categoryCode(issue) !== category) return false;
        if (query.trim()) {
          const needle = query.trim().toLowerCase();
          const haystack = [
            issue.issue_id,
            issue.description,
            issue.semantic_difference,
            issue.explanation,
            issue.suggested_revision,
            issue.normalized_category,
            issue.normalized_subtype,
            ...(issue.source_evidence || []).map((item) => item.quote || item.text || ""),
            ...(issue.target_evidence || []).map((item) => item.quote || item.text || ""),
          ]
            .filter(Boolean)
            .join(" ")
            .toLowerCase();
          if (!haystack.includes(needle)) return false;
        }
        return true;
      }),
    [issues, severity, category, query],
  );

  const writeParams = (
    changes: Record<string, string | null>,
    options: { replace?: boolean } = { replace: true },
  ) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(changes)) {
      if (value == null || value === "") next.delete(key);
      else next.set(key, value);
    }
    setSearchParams(next, { replace: options.replace ?? true });
  };

  useEffect(() => {
    if (projectId) setCurrentProjectId(projectId);
    if (projectId && effectiveRunId) setLastRunId(effectiveRunId, projectId);
  }, [projectId, effectiveRunId, setCurrentProjectId, setLastRunId]);

  // Keep the project-scoped route bookmarkable with an explicit runId.
  useEffect(() => {
    if (!effectiveRunId || routeRunId || queryRunId) return;
    const next = new URLSearchParams(searchParams);
    next.set("runId", effectiveRunId);
    setSearchParams(next, { replace: true });
  }, [effectiveRunId, routeRunId, queryRunId, searchParams, setSearchParams]);

  useEffect(() => {
    if (!effectiveRunId) return;
    filtersByRun.current[effectiveRunId] = { severity, category, q: query };
  }, [effectiveRunId, severity, category, query]);

  // Switching tasks must not keep a category that has no options in the new run.
  useEffect(() => {
    if (!report.data || !category) return;
    if (!categories.includes(category)) {
      writeParams({ category: null });
    }
  }, [report.data, categories, category]);

  useEffect(() => {
    const issueParam = searchParams.get("issue");
    setSelectedId(issueParam);
    lastRequestedIssue.current = issueParam;
  }, [effectiveRunId]);

  useEffect(() => {
    if (!requestedIssue || requestedIssue === lastRequestedIssue.current) return;
    lastRequestedIssue.current = requestedIssue;
    if (issues.some((issue) => issue.issue_id === requestedIssue)) setSelectedId(requestedIssue);
  }, [requestedIssue, issues]);

  useEffect(() => {
    if (!selectedId && filtered.length) setSelectedId(filtered[0].issue_id);
    if (selectedId && !filtered.some((issue) => issue.issue_id === selectedId)) {
      setSelectedId(filtered[0]?.issue_id || null);
    }
  }, [filtered, selectedId]);

  const selected = filtered.find((issue) => issue.issue_id === selectedId) || null;
  const maxFilteredSeverity = filtered.reduce((max, issue) => Math.max(max, issue.severity || 0), 0);

  const selectRun = (nextRunId: string) => {
    if (!nextRunId || nextRunId === effectiveRunId) return;
    if (effectiveRunId) {
      filtersByRun.current[effectiveRunId] = { severity, category, q: query };
    }
    const saved = filtersByRun.current[nextRunId] || {
      severity: null,
      category: "",
      q: "",
    };
    const next = new URLSearchParams();
    if (routeIsLegacyResults) {
      if (saved.severity != null) next.set("severity", String(saved.severity));
      if (saved.category) next.set("category", saved.category);
      if (saved.q) next.set("q", saved.q);
      navigate(
        `/results/${projectId}/${nextRunId}${next.toString() ? `?${next.toString()}` : ""}`,
      );
      return;
    }
    next.set("runId", nextRunId);
    if (saved.severity != null) next.set("severity", String(saved.severity));
    if (saved.category) next.set("category", saved.category);
    if (saved.q) next.set("q", saved.q);
    navigate(`/projects/${projectId}/results?${next.toString()}`);
  };

  const selectIssue = (issueId: string) => {
    setSelectedId(issueId);
    writeParams({ issue: issueId }, { replace: true });
  };

  const exportReport = async (format: "json" | "md") => {
    if (!effectiveRunId) return;
    try {
      setDownloadError(null);
      await download(
        `/api/projects/${projectId}/runs/${effectiveRunId}/report/${format}`,
        `${effectiveRunId}_report.${format}`,
      );
    } catch (error) {
      setDownloadError(error instanceof Error ? error.message : t("error.generic"));
    }
  };

  const hasSelectedRunChoice = runChoices.some(
    (item) => item.run_id === effectiveRunId,
  );

  const toolbar = (
    <div className="ta-results-toolbar" data-testid="results-toolbar">
      <div className="ta-results-toolbar-fields">
        <label className="ta-results-control">
          <span>{t("results.task")}</span>
          <select
            aria-label={t("results.task")}
            value={effectiveRunId}
            disabled={!runChoices.length}
            onChange={(event) => selectRun(event.target.value)}
          >
            {!runChoices.length ? (
              <option value="">{zh ? "暂无审校任务" : "No audit runs"}</option>
            ) : null}
            {effectiveRunId && !hasSelectedRunChoice ? (
              <option value={effectiveRunId}>{effectiveRunId}</option>
            ) : null}
            {runChoices.map((item) => (
              <option key={item.run_id} value={item.run_id}>
                {item.run_id} · {item.chapter_id} · {statusLabel(item.status, language)}
                {item.created_at ? ` · ${formatDate(item.created_at)}` : ""}
              </option>
            ))}
          </select>
        </label>
        <label className="ta-results-control">
          <span>{t("results.severity")}</span>
          <select
            aria-label={t("results.severity")}
            value={severity ?? ""}
            disabled={!effectiveRunId}
            onChange={(event) =>
              writeParams({ severity: event.target.value || null })
            }
          >
            <option value="">{t("results.allSeverities")}</option>
            {[1, 2, 3, 4, 5].map((level) => (
              <option key={level} value={level}>
                {severityText(level, zh)}
              </option>
            ))}
          </select>
        </label>
        <label className="ta-results-control">
          <span>{t("results.category")}</span>
          <select
            aria-label={t("results.category")}
            value={category}
            disabled={!effectiveRunId || categories.length === 0}
            onChange={(event) =>
              writeParams({ category: event.target.value || null })
            }
          >
            <option value="">{t("common.all")}</option>
            {category && !categories.includes(category) ? (
              <option value={category}>
                {localizedLabel(CATEGORY_LABELS, category, zh)}
              </option>
            ) : null}
            {categories.map((code) => (
              <option key={code} value={code}>
                {localizedLabel(CATEGORY_LABELS, code, zh)}
              </option>
            ))}
          </select>
        </label>
        <label className="ta-results-control ta-results-search">
          <span>{t("common.search")}</span>
          <input
            aria-label={t("common.search")}
            value={query}
            disabled={!effectiveRunId}
            onChange={(event) => writeParams({ q: event.target.value || null })}
            placeholder={t("results.searchPlaceholder")}
          />
        </label>
      </div>
      <span className="ta-results-count">
        {formatNumber(filtered.length)} / {formatNumber(issues.length)} {t("results.issues")}
      </span>
    </div>
  );

  return (
    <>
      <PageHeader
        title={t("results.title")}
        subtitle={
          run.data
            ? `${run.data.chapter_id} · ${run.data.model}`
            : effectiveRunId
              ? effectiveRunId
              : zh
                ? "选择审校任务查看结果"
                : "Select an audit run to view results"
        }
        actions={
          <>
            <Button
              variant="secondary"
              disabled={!effectiveRunId}
              onClick={() => exportReport("json")}
            >
              {t("results.exportJson")}
            </Button>
            <Button
              variant="secondary"
              disabled={!effectiveRunId}
              onClick={() => exportReport("md")}
            >
              {t("results.exportMarkdown")}
            </Button>
            {effectiveRunId ? (
              <Link
                className="ta-button ta-button-ghost"
                to={`/runs/${projectId}/${effectiveRunId}`}
              >
                {t("results.backToRun")}
              </Link>
            ) : null}
          </>
        }
      />
      {toolbar}
      {downloadError ? <ErrorState message={downloadError} /> : null}
      {!effectiveRunId ? (
        projectRuns.isLoading ? (
          <Loading />
        ) : projectRuns.isError ? (
          <ErrorState
            message={t("results.noRun")}
            onRetry={() => projectRuns.refetch()}
          />
        ) : (
          <EmptyState
            title={t("results.noRun")}
            hint={zh ? "该项目还没有审校任务。" : "This project has no audit runs yet."}
          />
        )
      ) : report.isLoading ? (
        <Loading />
      ) : report.isError ? (
        <ErrorState message={t("results.noRun")} onRetry={() => report.refetch()} />
      ) : (
        <>
          <ResultsOverview
            run={run.data}
            issues={issues}
            zh={zh}
            severity={severity}
            category={category}
            onSeverity={(value) =>
              writeParams({ severity: value == null ? null : String(value) })
            }
            onCategory={(value) =>
              writeParams({ category: value || null })
            }
            formatNumber={formatNumber}
          />
          {issues.length === 0 ? (
            <EmptyState title={t("results.noIssues")} />
          ) : (
            <div className="ta-results-layout">
              <Card
                title={
                  <span className={`ta-issue-count severity-${maxFilteredSeverity || 1}`}>
                    {formatNumber(filtered.length)} {zh ? "个问题" : "issues"}
                  </span>
                }
              >
              <div className="ta-issue-list">
                {filtered.map((issue) => (
                  <button
                    key={issue.issue_id}
                    className={`ta-issue-row ${selectedId === issue.issue_id ? "active" : ""}`}
                    onClick={() => selectIssue(issue.issue_id)}
                  >
                    <span className={`ta-severity severity-${issue.severity}`} title={`${zh ? "严重程度" : "Severity"} ${issue.severity}`}>{issue.severity}</span>
                    <span>
                      <strong>{localizedLabel(CATEGORY_LABELS, issue.normalized_category || issue.original_category, zh)}</strong>
                      <small>{localizedLabel(SUBTYPE_LABELS, issue.normalized_subtype || issue.original_subtype, zh)}</small>
                    </span>
                    <Badge tone={issue.text_intervention_candidate ? "warning" : "neutral"}>{Math.round(issue.confidence * 100)}%</Badge>
                  </button>
                ))}
                {filtered.length === 0 ? <EmptyState title={t("results.noFilteredIssues")} /> : null}
              </div>
            </Card>
            <Card title={t("results.selectedIssue")}>
              {selected ? (
                <div className="ta-issue-detail">
                  <div className="ta-issue-title">
                    <div>
                      <h2>{selected.issue_id}</h2>
                      <small>{selected.chapter_id}</small>
                    </div>
                    <div className="ta-inline-badges">
                      <span className={`ta-severity severity-${selected.severity}`} title={`${zh ? "严重程度" : "Severity"} ${selected.severity}`}>{selected.severity}</span>
                      <Badge tone="neutral">{t("results.confidence")}: {Math.round(selected.confidence * 100)}%</Badge>
                      {!selected.language_status ? <Badge tone="neutral">{zh ? "历史结果" : "Historical"}</Badge> : null}
                      <Link className="ta-button ta-button-ghost ta-button-compact" to={alignmentLink(projectId, effectiveRunId, selected)}>
                        {zh ? "在原文里查看" : "View in source"}
                      </Link>
                    </div>
                  </div>
                <div className="ta-issue-meta">
                  <Badge tone="accent">{localizedLabel(CATEGORY_LABELS, selected.normalized_category || selected.original_category, zh)}</Badge>
                  <Badge tone="neutral">{localizedLabel(SUBTYPE_LABELS, selected.normalized_subtype || selected.original_subtype, zh)}</Badge>
                  {selected.model_severity != null && selected.calibrated_severity != null && selected.model_severity !== selected.calibrated_severity ? (
                    <Badge tone="warning">{zh ? `模型 ${selected.model_severity} → 校准 ${selected.calibrated_severity}` : `model ${selected.model_severity} → calibrated ${selected.calibrated_severity}`}</Badge>
                  ) : null}
                  {(selected.risk_flags || []).map((flag) => (
                    <Badge key={flag} tone="danger" title={flag}>{riskFlagLabel(flag, language)}</Badge>
                  ))}
                </div>
                {selected.impact_dimensions && Object.keys(selected.impact_dimensions).length > 0 ? (
                  <div className="ta-issue-field">
                    <h3>{zh ? "影响维度" : "Impact dimensions"}</h3>
                    {(() => {
                      const visible = Object.entries(selected.impact_dimensions).filter(
                        ([, value]) => value?.level && value.level !== "NONE",
                      );
                      if (visible.length === 0) {
                        return <p className="ta-impact-empty">{zh ? "无显著影响维度" : "No significant impact dimensions"}</p>;
                      }
                      return (
                        <ul className="ta-impact-list ta-impact-list-compact">
                          {visible.map(([name, value]) => {
                            const level = String(value?.level || "NONE").toUpperCase();
                            const evidence = (value?.evidence || []).filter(Boolean).map(String);
                            return (
                              <li
                                key={name}
                                className="ta-impact-row"
                                title={evidence.length ? evidence.join("\n") : undefined}
                              >
                                <span className="ta-impact-name">{impactDimensionLabel(name, zh)}</span>
                                <Badge tone={IMPACT_LEVEL_TONE[level] || "neutral"}>
                                  {impactLevelLabel(level, zh)}
                                </Badge>
                                {evidence.length > 0 ? (
                                  <span className="ta-impact-evidence-count">
                                    {evidence.length} {zh ? "项依据" : "items"}
                                  </span>
                                ) : (
                                  <span className="ta-impact-evidence-empty">{zh ? "无依据" : "No evidence"}</span>
                                )}
                              </li>
                            );
                          })}
                        </ul>
                      );
                    })()}
                  </div>
                ) : null}
                {selected.political_integrity &&
                ((selected.political_integrity.entities || []).length > 0 ||
                  (selected.political_integrity.concepts || []).length > 0 ||
                  (selected.political_integrity.actors || []).length > 0) ? (
                  <div className="ta-issue-field">
                    <h3>{zh ? "政治与地缘实体" : "Political & geopolitical entities"}</h3>
                    <div className="ta-political-chips">
                      {(selected.political_integrity.entities || []).map((item, index) => {
                        const name = String(item.canonical || item.entity_id || "entity");
                        const detail = [
                          item.source_alias ? `${zh ? "原文" : "source"}: ${String(item.source_alias)}` : "",
                          Array.isArray(item.target_entities) && item.target_entities.length ? `${zh ? "译文" : "target"}: ${item.target_entities.join(", ")}` : "",
                          item.kind ? String(item.kind) : "",
                        ].filter(Boolean).join(" · ");
                        return (
                          <span key={`entity-${index}`} className="ta-political-chip" title={detail || name}>
                            <strong>{name}</strong>
                            {detail ? <small>{detail}</small> : null}
                          </span>
                        );
                      })}
                      {(selected.political_integrity.concepts || []).map((item, index) => {
                        const name = String(item.concept_id || item.source_alias || "concept");
                        const detail = [
                          item.source_alias ? `${zh ? "原文" : "source"}: ${String(item.source_alias)}` : "",
                          Array.isArray(item.target_concepts) && item.target_concepts.length ? `${zh ? "译文" : "target"}: ${item.target_concepts.join(", ")}` : "",
                        ].filter(Boolean).join(" · ");
                        return (
                          <span key={`concept-${index}`} className="ta-political-chip" title={detail || name}>
                            <strong>{name}</strong>
                            {detail ? <small>{detail}</small> : null}
                          </span>
                        );
                      })}
                      {(selected.political_integrity.actors || []).map((item, index) => {
                        const name = String(item.actor_id || item.source_alias || "actor");
                        const detail = [
                          item.source_alias ? `${zh ? "原文" : "source"}: ${String(item.source_alias)}` : "",
                          Array.isArray(item.target_actors) && item.target_actors.length ? `${zh ? "译文" : "target"}: ${item.target_actors.join(", ")}` : "",
                        ].filter(Boolean).join(" · ");
                        return (
                          <span key={`actor-${index}`} className="ta-political-chip" title={detail || name}>
                            <strong>{name}</strong>
                            {detail ? <small>{detail}</small> : null}
                          </span>
                        );
                      })}
                    </div>
                  </div>
                ) : null}
                <div className="ta-issue-field">
                  <h3>{t("results.description")}</h3>
                  <p>{selected.description || selected.explanation || "—"}</p>
                </div>
                <ContextBlock issue={selected} zh={zh} />
                <div className="ta-evidence-grid">
                  <EvidenceBlock issue={selected} side="source" zh={zh} />
                  <EvidenceBlock issue={selected} side="target" zh={zh} />
                </div>
                <div className="ta-issue-field">
                  <h3>{t("results.semanticDifference")}</h3>
                  <p>{selected.semantic_difference || "—"}</p>
                </div>
                <div className="ta-issue-field">
                  <h3>{t("results.suggestedRevision")}</h3>
                  <div className="ta-revision">{selected.suggested_revision || `— (${t("common.none")})`}</div>
                </div>
              </div>
            ) : <EmptyState title={t("results.selectedIssue")} />}
          </Card>
            </div>
          )}
        </>
      )}
    </>
  );
}
