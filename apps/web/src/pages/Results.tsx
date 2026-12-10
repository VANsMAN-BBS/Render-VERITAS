import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { api, download } from "../api/client";
import type { ContextSide, Issue, ReportDataset, Run } from "../api/types";
import { useI18n } from "../i18n";
import { Badge, Button, Card, EmptyState, ErrorState, Loading, PageHeader } from "../components/ui";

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

function mergeRanges(ranges: Array<[number, number]>): Array<[number, number]> {
  const sorted = [...ranges].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const merged: Array<[number, number]> = [];
  for (const range of sorted) {
    const last = merged[merged.length - 1];
    if (last && range[0] <= last[1]) {
      last[1] = Math.max(last[1], range[1]);
    } else {
      merged.push([range[0], range[1]]);
    }
  }
  return merged;
}

function HighlightedText({ text, quotes }: { text: string; quotes: string[] }) {
  const ranges: Array<[number, number]> = [];
  for (const quote of quotes) {
    if (!quote) continue;
    let cursor = 0;
    while (cursor < text.length) {
      const index = text.indexOf(quote, cursor);
      if (index < 0) break;
      ranges.push([index, index + quote.length]);
      cursor = index + Math.max(1, quote.length);
    }
  }
  const merged = mergeRanges(ranges);
  if (!merged.length) return <>{text}</>;
  const parts: Array<string | ReactNode> = [];
  let cursor = 0;
  merged.forEach(([start, end], index) => {
    if (start > cursor) parts.push(text.slice(cursor, start));
    parts.push(<mark key={`hl-${index}`} className="ta-issue-highlight">{text.slice(start, end)}</mark>);
    cursor = end;
  });
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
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

export function ResultsPage() {
  const { t, language, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const { projectId = "", runId = "" } = useParams();
  const [severity, setSeverity] = useState<number | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const run = useQuery({
    queryKey: ["run", projectId, runId],
    queryFn: () => api<Run>(`/api/projects/${projectId}/runs/${runId}`),
    enabled: Boolean(projectId && runId),
    retry: false,
  });
  const report = useQuery({
    queryKey: ["report-dataset", projectId, runId],
    queryFn: () => api<ReportDataset>(`/api/projects/${projectId}/runs/${runId}/report-dataset`),
    enabled: Boolean(projectId && runId),
    retry: false,
  });
  const issues = report.data?.issues || [];
  const filtered = useMemo(
    () => (severity == null ? issues : issues.filter((issue) => issue.severity === severity)),
    [issues, severity],
  );
  useEffect(() => {
    if (!selectedId && filtered.length) setSelectedId(filtered[0].issue_id);
    if (selectedId && !filtered.some((issue) => issue.issue_id === selectedId)) {
      setSelectedId(filtered[0]?.issue_id || null);
    }
  }, [filtered, selectedId]);
  const selected = filtered.find((issue) => issue.issue_id === selectedId) || null;

  const exportReport = async (format: "json" | "md") => {
    try {
      setDownloadError(null);
      await download(`/api/projects/${projectId}/runs/${runId}/report/${format}`, `${runId}_report.${format}`);
    } catch (error) {
      setDownloadError(error instanceof Error ? error.message : t("error.generic"));
    }
  };

  if (report.isLoading) return <Loading />;
  if (report.isError) return <ErrorState message={t("results.noRun")} onRetry={() => report.refetch()} />;

  return (
    <>
      <PageHeader
        title={t("results.title")}
        subtitle={`${run.data?.chapter_id || ""} · ${run.data?.model || ""}`}
        actions={
          <>
            <Button variant="secondary" onClick={() => exportReport("json")}>{t("results.exportJson")}</Button>
            <Button variant="secondary" onClick={() => exportReport("md")}>{t("results.exportMarkdown")}</Button>
            <Link className="ta-button ta-button-ghost" to={`/runs/${projectId}/${runId}`}>{t("results.backToRun")}</Link>
          </>
        }
      />
      {downloadError ? <ErrorState message={downloadError} /> : null}
      {issues.length === 0 ? (
        <EmptyState title={t("results.noIssues")} />
      ) : (
        <div className="ta-results-layout">
          <Card
            title={`${t("results.issues")} · ${formatNumber(filtered.length)}`}
            actions={
              <select value={severity ?? ""} onChange={(event) => setSeverity(event.target.value ? Number(event.target.value) : null)}>
                <option value="">{t("results.allSeverities")}</option>
                {[1, 2, 3, 4, 5].map((level) => <option key={level} value={level}>{level}</option>)}
              </select>
            }
          >
            <div className="ta-issue-list">
              {filtered.map((issue) => (
                <button
                  key={issue.issue_id}
                  className={`ta-issue-row ${selectedId === issue.issue_id ? "active" : ""}`}
                  onClick={() => setSelectedId(issue.issue_id)}
                >
                  <span className={`ta-severity severity-${issue.severity}`}>{issue.severity}</span>
                  <span>
                    <strong>{localizedLabel(CATEGORY_LABELS, issue.normalized_category || issue.original_category, zh)}</strong>
                    <small>{localizedLabel(SUBTYPE_LABELS, issue.normalized_subtype || issue.original_subtype, zh)}</small>
                  </span>
                  <Badge tone={issue.text_intervention_candidate ? "warning" : "neutral"}>{Math.round(issue.confidence * 100)}%</Badge>
                </button>
              ))}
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
                    <span className={`ta-severity severity-${selected.severity}`}>{selected.severity}</span>
                    <Badge tone="neutral">{t("results.confidence")}: {Math.round(selected.confidence * 100)}%</Badge>
                    {!selected.language_status ? <Badge tone="neutral">{zh ? "历史结果" : "Historical"}</Badge> : null}
                  </div>
                </div>
                <div className="ta-issue-meta">
                  <Badge tone="accent">{localizedLabel(CATEGORY_LABELS, selected.normalized_category || selected.original_category, zh)}</Badge>
                  <Badge tone="neutral">{localizedLabel(SUBTYPE_LABELS, selected.normalized_subtype || selected.original_subtype, zh)}</Badge>
                  {selected.model_severity != null && selected.calibrated_severity != null && selected.model_severity !== selected.calibrated_severity ? (
                    <Badge tone="warning">{zh ? `模型 ${selected.model_severity} → 校准 ${selected.calibrated_severity}` : `model ${selected.model_severity} → calibrated ${selected.calibrated_severity}`}</Badge>
                  ) : null}
                  {(selected.risk_flags || []).map((flag) => (
                    <Badge key={flag} tone="danger">{flag}</Badge>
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
                        return (
                          <p className="ta-impact-empty">
                            {zh ? "未记录显著影响维度" : "No significant impact dimensions recorded"}
                          </p>
                        );
                      }
                      return (
                        <ul className="ta-impact-list">
                          {visible.map(([name, value]) => {
                            const level = String(value?.level || "NONE").toUpperCase();
                            const evidence = (value?.evidence || []).filter(Boolean);
                            return (
                              <li key={name} className="ta-impact-row">
                                <div className="ta-impact-head">
                                  <span className="ta-impact-name">{impactDimensionLabel(name, zh)}</span>
                                  <Badge tone={IMPACT_LEVEL_TONE[level] || "neutral"}>
                                    {impactLevelLabel(level, zh)}
                                  </Badge>
                                </div>
                                {evidence.length > 0 ? (
                                  <ul className="ta-impact-factors">
                                    {evidence.map((item, index) => (
                                      <li key={`${name}-factor-${index}`}>{String(item)}</li>
                                    ))}
                                  </ul>
                                ) : (
                                  <p className="ta-impact-evidence-empty">
                                    {zh ? "无附加依据" : "No additional evidence"}
                                  </p>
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
                    <ul className="ta-political-list">
                      {(selected.political_integrity.entities || []).map((item, index) => (
                        <li key={`entity-${index}`}>
                          <strong>{String(item.canonical || item.entity_id || "entity")}</strong>
                          {item.source_alias ? ` · source: ${String(item.source_alias)}` : ""}
                          {Array.isArray(item.target_entities) && item.target_entities.length > 0
                            ? ` · target: ${item.target_entities.join(", ")}`
                            : ""}
                          {item.kind ? ` · ${String(item.kind)}` : ""}
                        </li>
                      ))}
                      {(selected.political_integrity.concepts || []).map((item, index) => (
                        <li key={`concept-${index}`}>
                          <strong>{String(item.concept_id || "concept")}</strong>
                          {item.source_alias ? ` · ${String(item.source_alias)}` : ""}
                          {Array.isArray(item.target_concepts) && item.target_concepts.length > 0
                            ? ` · target: ${item.target_concepts.join(", ")}`
                            : ""}
                        </li>
                      ))}
                      {(selected.political_integrity.actors || []).map((item, index) => (
                        <li key={`actor-${index}`}>
                          <strong>{String(item.actor_id || "actor")}</strong>
                          {item.source_alias ? ` · ${String(item.source_alias)}` : ""}
                          {Array.isArray(item.target_actors) && item.target_actors.length > 0
                            ? ` · target: ${item.target_actors.join(", ")}`
                            : ""}
                        </li>
                      ))}
                    </ul>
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
  );
}
