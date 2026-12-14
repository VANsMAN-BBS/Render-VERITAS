import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { api, download } from "../api/client";
import type { Project } from "../api/types";
import { useI18n } from "../i18n";
import { eventTypeLabel, statusLabel } from "../i18n/status";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Loading, Mono, PageHeader } from "../components/ui";

type EventItem = {
  timestamp: string;
  level: string;
  event_type: string;
  message: string;
  project_id?: string;
  task_id?: string;
  run_id?: string;
  stage?: string;
  details?: unknown;
  provider_id?: string;
  model?: string;
  chapter_id?: string;
  duration_ms?: number;
  error_type?: string;
  retry_count?: number;
};

function levelTone(level: string) {
  if (level === "ERROR") return "danger";
  if (level === "WARNING") return "warning";
  if (level === "DEBUG") return "neutral";
  return "success";
}

export function LogsPage() {
  const { language, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const stageLabel = (value: string) => ({
    import: label("导入", "Import"),
    extraction: label("提取", "Extraction"),
    alignment: label("对齐", "Alignment"),
    provider: label("服务商", "Provider"),
    validation: label("校验", "Validation"),
    audit: label("审校", "Audit"),
    service: label("服务", "Service"),
  } as Record<string, string>)[value] || value;
  const [params] = useSearchParams();
  const [level, setLevel] = useState(params.get("level") || "INFO");
  const [projectId, setProjectId] = useState(params.get("project_id") || "");
  const [taskId, setTaskId] = useState(params.get("task_id") || "");
  const [runId, setRunId] = useState(params.get("run_id") || "");
  const [stage, setStage] = useState(params.get("stage") || "");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<EventItem | null>(null);
  const [exportError, setExportError] = useState("");

  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/api/projects") });
  const events = useQuery({
    queryKey: ["logs", level, projectId, taskId, runId, stage, query, offset],
    queryFn: () => {
      const search = new URLSearchParams();
      if (level) search.set("level", level);
      if (projectId) search.set("project_id", projectId);
      if (taskId) search.set("task_id", taskId);
      if (runId) search.set("run_id", runId);
      if (stage) search.set("stage", stage);
      if (query) search.set("q", query);
      search.set("offset", String(offset));
      search.set("limit", "100");
      return api<{ events: EventItem[]; total: number; has_more: boolean }>(`/api/logs/events?${search.toString()}`);
    },
    refetchInterval: 2500,
    retry: false,
  });
  useEffect(() => {
    setOffset(0);
  }, [level, projectId, taskId, runId, stage, query]);

  const stages = useMemo(() => {
    const values = new Set<string>();
    for (const event of events.data?.events || []) if (event.stage) values.add(event.stage);
    return [...values].sort();
  }, [events.data?.events]);

  const exportEvents = async (format: "jsonl" | "csv") => {
    try {
      setExportError("");
      const search = new URLSearchParams();
      if (level) search.set("level", level);
      if (projectId) search.set("project_id", projectId);
      if (taskId) search.set("task_id", taskId);
      if (runId) search.set("run_id", runId);
      if (stage) search.set("stage", stage);
      if (query) search.set("q", query);
      await download(`/api/logs/export/${format}?${search.toString()}`, `translation-audit-events.${format}`);
    } catch (error) {
      setExportError(error instanceof Error ? error.message : label("导出失败", "Export failed"));
    }
  };
  const exportDiagnostic = async () => {
    try {
      setExportError("");
      const search = new URLSearchParams();
      if (projectId) search.set("project_id", projectId);
      if (runId) search.set("run_id", runId);
      await download(`/api/logs/diagnostic?${search.toString()}`, `diagnostic-${projectId || "global"}-${runId || "all"}.zip`);
    } catch (error) {
      setExportError(error instanceof Error ? error.message : label("导出失败", "Export failed"));
    }
  };

  return (
    <>
      <PageHeader
        title={label("运行记录", "Run logs")}
        subtitle={label("结构化事件与诊断导出", "Structured events and diagnostic export")}
        actions={
          <div className="ta-form-actions">
            <Button variant="secondary" onClick={() => exportEvents("jsonl")}>JSONL</Button>
            <Button variant="secondary" onClick={() => exportEvents("csv")}>CSV</Button>
            <Button onClick={exportDiagnostic}>{label("诊断包", "Diagnostic package")}</Button>
          </div>
        }
      />
      <Card title={label("筛选", "Filters")}>
        <div className="ta-form-grid ta-log-filter-grid">
          <Field label={label("级别", "Level")}>
            <select value={level} onChange={(event) => setLevel(event.target.value)}>
              <option value="">{label("全部", "All")}</option>
              <option value="DEBUG" title="DEBUG">{statusLabel("DEBUG", language)}</option>
              <option value="INFO" title="INFO">{statusLabel("INFO", language)}</option>
              <option value="WARNING" title="WARNING">{statusLabel("WARNING", language)}</option>
              <option value="ERROR" title="ERROR">{statusLabel("ERROR", language)}</option>
            </select>
          </Field>
          <Field label={label("项目", "Project")}>
            <select value={projectId} onChange={(event) => setProjectId(event.target.value)}>
              <option value="">{label("全部", "All")}</option>
              {(projects.data || []).map((project) => <option key={project.project_id} value={project.project_id}>{project.name}</option>)}
            </select>
          </Field>
          <Field label={label("阶段", "Stage")}>
            <select value={stage} onChange={(event) => setStage(event.target.value)}>
              <option value="">{label("全部", "All")}</option>
              {["import", "extraction", "alignment", "provider", "validation", "audit", "service"].map((value) => <option key={value} value={value}>{stageLabel(value)}</option>)}
              {stages.filter((value) => !["import", "extraction", "alignment", "provider", "validation", "audit", "service"].includes(value)).map((value) => <option key={value} value={value}>{stageLabel(value)}</option>)}
            </select>
          </Field>
          <Field label={label("任务 ID", "Task ID")}>
            <input value={taskId} onChange={(event) => setTaskId(event.target.value)} />
          </Field>
          <Field label={label("Run ID", "Run ID")}>
            <input value={runId} onChange={(event) => setRunId(event.target.value)} />
          </Field>
          <Field label={label("关键字", "Keyword")}>
            <input value={query} onChange={(event) => setQuery(event.target.value)} />
          </Field>
        </div>
        <div className="ta-form-actions">
          <Button variant="ghost" onClick={() => { setLevel("INFO"); setProjectId(""); setTaskId(""); setRunId(""); setStage(""); setQuery(""); }}>{label("清除筛选", "Clear filters")}</Button>
        </div>
        {exportError ? <ErrorState message={exportError} /> : null}
      </Card>
      {events.isError ? <ErrorState message={(events.error as Error).message} onRetry={() => events.refetch()} /> : null}
      <Card title={`${label("事件", "Events")} · ${formatNumber(events.data?.total || 0)}`}>
        {events.isLoading ? <Loading /> : null}
        {!events.isLoading && !events.data?.events.length ? <EmptyState title={label("暂无日志", "No events")} /> : null}
        {events.data?.events.length ? (
          <div className="ta-table-wrap">
            <table className="ta-table ta-log-table">
              <thead><tr><th>{label("时间", "Time")}</th><th>{label("级别", "Level")}</th><th>{label("事件", "Event")}</th><th>{label("阶段", "Stage")}</th><th>{label("信息", "Message")}</th><th>{label("关联", "Correlation")}</th></tr></thead>
              <tbody>
                {events.data.events.map((event, index) => (
                  <tr key={`${event.timestamp}-${index}`} onClick={() => setSelected(event)} className="ta-clickable-row">
                    <td><small>{event.timestamp}</small></td>
                    <td><Badge tone={levelTone(event.level)} title={event.level}>{statusLabel(event.level, language)}</Badge></td>
                    <td><Mono title={event.event_type}>{eventTypeLabel(event.event_type, language)}</Mono></td>
                    <td>{event.stage || "—"}</td>
                    <td>{event.message}</td>
                    <td><small>{[event.project_id, event.chapter_id, event.task_id, event.run_id].filter(Boolean).join(" / ") || "—"}</small></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
        <div className="ta-form-actions">
          <Button variant="secondary" disabled={offset <= 0} onClick={() => setOffset(Math.max(0, offset - 100))}>{label("上一页", "Prev")}</Button>
          <Button variant="secondary" disabled={!events.data?.has_more} onClick={() => setOffset(offset + 100)}>{label("下一页", "Next")}</Button>
        </div>
      </Card>
      {selected ? (
        <Card title={label("事件详情", "Event detail")} actions={<Button variant="ghost" onClick={() => setSelected(null)}>{label("关闭", "Close")}</Button>}>
          <div className="ta-kv-list">
            <div className="ta-kv"><span>{label("时间", "Time")}</span><strong>{selected.timestamp}</strong></div>
            <div className="ta-kv"><span>{label("级别", "Level")}</span><Badge tone={levelTone(selected.level)} title={selected.level}>{statusLabel(selected.level, language)}</Badge></div>
            <div className="ta-kv"><span>{label("事件", "Event")}</span><strong title={selected.event_type}>{eventTypeLabel(selected.event_type, language)}</strong></div>
            <div className="ta-kv"><span>{label("项目", "Project")}</span><strong>{selected.project_id || "—"}</strong></div>
            <div className="ta-kv"><span>{label("任务", "Task")}</span><strong>{selected.task_id || "—"}</strong></div>
            <div className="ta-kv"><span>{label("Run", "Run")}</span><strong>{selected.run_id || "—"}</strong></div>
            <div className="ta-kv"><span>{label("服务商", "Provider")}</span><strong>{selected.provider_id || "—"}</strong></div>
            <div className="ta-kv"><span>{label("模型", "Model")}</span><strong>{selected.model || "—"}</strong></div>
          </div>
          <pre>{JSON.stringify(selected.details || {}, null, 2)}</pre>
        </Card>
      ) : null}
    </>
  );
}
