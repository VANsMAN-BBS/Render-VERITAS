import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { api, download } from "../api/client";
import type { Run, RunTask } from "../api/types";
import { useI18n } from "../i18n";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, EmptyState, ErrorState, Loading, PageHeader, ProgressBar, StatusBadge } from "../components/ui";

export function RunProgressPage() {
  const { t, language, formatDate, formatNumber } = useI18n();
  const label = (z: string, e: string) => (language === "zh-CN" ? z : e);
  const failureLabel = (stage?: string | null) => {
    const mapping: Record<string, [string, string]> = {
      provider_connection: ["Provider 连接失败", "Provider connection failed"],
      provider_timeout: ["Provider 超时", "Provider timeout"],
      provider_rate_limited: ["Provider 限流", "Provider rate limited"],
      provider_auth: ["Provider 认证失败", "Provider authentication failed"],
      provider_response: ["Provider 响应无效", "Invalid provider response"],
      content_empty: ["模型未返回内容", "Model returned no content"],
      output_truncated: ["输出被截断（Token 预算耗尽）", "Output truncated (token budget exhausted)"],
      repair_output_truncated: ["修复输出被截断", "Repair output truncated"],
      json_parse: ["JSON 解析失败", "JSON parse failed"],
      schema_validation: ["Schema 校验失败", "Schema validation failed"],
      semantic_validation: ["语义/证据校验失败", "Semantic/evidence validation failed"],
      validation: ["结果校验失败", "Validation failed"],
      task_error: ["任务执行失败", "Task execution failed"],
    };
    if (!stage) return "—";
    const entry = mapping[stage];
    return entry ? label(entry[0], entry[1]) : stage;
  };
  const { projectId = "", runId = "" } = useParams();
  const queryClient = useQueryClient();
  const setLastRunId = useAppStore((state) => state.setLastRunId);
  const run = useQuery({
    queryKey: ["run", projectId, runId],
    queryFn: () => api<Run>(`/api/projects/${projectId}/runs/${runId}`),
    enabled: Boolean(projectId && runId),
    refetchInterval: 1500,
    retry: false,
  });
  const tasks = useQuery({
    queryKey: ["run-tasks", projectId, runId],
    queryFn: () => api<{ tasks: RunTask[] }>(`/api/projects/${projectId}/runs/${runId}/tasks`),
    enabled: Boolean(projectId && runId),
    refetchInterval: 1500,
    retry: false,
  });
  useEffect(() => {
    if (runId) setLastRunId(runId, projectId);
  }, [projectId, runId, setLastRunId]);

  const action = (name: "start" | "cancel" | "resume") =>
    api<Run>(`/api/projects/${projectId}/runs/${runId}/${name}`, { method: "POST", body: "{}" });
  const start = useMutation({
    mutationFn: () => action("start"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["run", projectId, runId] }),
  });
  const cancel = useMutation({
    mutationFn: () => action("cancel"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["run", projectId, runId] }),
  });
  const resume = useMutation({
    mutationFn: () => action("resume"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["run", projectId, runId] }),
  });

  if (run.isLoading) return <Loading />;
  if (run.isError || !run.data) return <ErrorState message={t("run.noRun")} onRetry={() => run.refetch()} />;
  const data = run.data;
  const taskItems = tasks.data?.tasks || [];
  const manifest = (data.manifest || {}) as Record<string, any>;
  const cancellation = manifest.cancellation || null;
  const cancelledTasks = Number(manifest.final_task_counts?.cancelled || 0);
  const partialTasks = Number(
    data.partially_completed_tasks ??
      manifest.final_task_counts?.partially_completed ??
      0
  );
  const invalidatedTasks = Number(
    data.invalidated_tasks ?? manifest.final_task_counts?.invalidated ?? 0
  );
  const finished = data.succeeded_tasks + partialTasks + data.failed_tasks + cancelledTasks;
  const progress = data.task_count ? (finished / data.task_count) * 100 : 0;
  const started = data.started_at ? new Date(data.started_at).getTime() : null;
  const ended = data.finished_at ? new Date(data.finished_at).getTime() : Date.now();
  const elapsed = started ? Math.max(0, Math.round((ended - started) / 1000)) : null;
  const canStart = data.status === "CREATED";
  const canResume = ["INTERRUPTED", "FAILED", "COMPLETED_WITH_ERRORS", "CANCELLED"].includes(data.status)
    && !cancellation?.after_start;
  const canCancel = ["CREATED", "RUNNING", "INTERRUPTED"].includes(data.status);
  const error = start.error || cancel.error || resume.error;

  return (
    <>
      <PageHeader
        title={t("run.title")}
        subtitle={`${data.chapter_id} · ${data.model} · ${data.run_id}`}
        actions={
          <>
            <Link className="ta-button ta-button-secondary" to={`/projects/${projectId}/results?runId=${runId}`}>{t("run.openResults")}</Link>
            <Link className="ta-button ta-button-ghost" to={`/projects/${projectId}/ai-monitor/${runId}`}>
              {label("执行监控", "AI monitor")}
            </Link>
          </>
        }
      />
      <div className="ta-summary-bar">
        <StatusBadge value={data.status} />
        <Badge tone={data.issue_count ? "warning" : "neutral"}>{t("results.issues")}: {formatNumber(data.issue_count)}</Badge>
        {invalidatedTasks ? <Badge tone="warning">{label("已失效（已重新拆分）", "Invalidated (split)")}: {formatNumber(invalidatedTasks)}</Badge> : null}
        {cancellation ? <Badge tone="warning">{label("用户已取消", "Cancelled by user")} · {String(cancellation.requested_at || "")}</Badge> : null}
        {cancellation?.after_start ? <Badge tone="warning">{label("任务启动后取消，需重新规划", "Cancelled after start; rebuild required")}</Badge> : null}
      </div>
      <Card title={`${t("run.progress")} · ${Math.round(progress)}%`}>
        <ProgressBar value={progress} />
        <div className="ta-batch-steps">
          <div className="ta-batch-step done"><span>✓</span><strong>{label("任务创建", "Tasks created")}</strong></div>
          <div className={`ta-batch-step ${["COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "CANCELLED"].includes(data.status) ? "done" : "running"}`}><span>{["COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "CANCELLED"].includes(data.status) ? "✓" : "…"}</span><strong>{label("章节审校", "Chapter review")}</strong></div>
          <div className={`ta-batch-step ${["COMPLETED", "COMPLETED_WITH_ERRORS"].includes(data.status) ? "done" : "waiting"}`}><span>{["COMPLETED", "COMPLETED_WITH_ERRORS"].includes(data.status) ? "✓" : "○"}</span><strong>{label("结果校验与报告", "Validation and report")}</strong></div>
        </div>
        <div className="ta-kv-list ta-kv-grid">
          <div className="ta-kv"><span>{t("run.tasks")}</span><strong>{finished} / {data.task_count}</strong></div>
          <div className="ta-kv"><span>{t("run.started")}</span><strong>{formatDate(data.started_at)}</strong></div>
          <div className="ta-kv"><span>{t("run.finished")}</span><strong>{formatDate(data.finished_at)}</strong></div>
          <div className="ta-kv"><span>{t("run.elapsed")}</span><strong>{elapsed == null ? "—" : `${elapsed}s`}</strong></div>
        </div>
        <div className="ta-form-actions">
          {canStart ? (
            <Button
              disabled={start.isPending}
              onClick={() => {
                if (window.confirm(t("review.confirmStart"))) start.mutate();
              }}
            >
              {start.isPending ? t("run.starting") : t("run.start")}
            </Button>
          ) : null}
          {canCancel ? <Button variant="danger" disabled={cancel.isPending} onClick={() => cancel.mutate()}>{cancel.isPending ? t("run.cancelling") : t("run.cancel")}</Button> : null}
          {canResume ? <Button variant="secondary" disabled={resume.isPending} onClick={() => resume.mutate()}>{resume.isPending ? t("run.resuming") : t("run.resume")}</Button> : null}
          {cancellation?.after_start ? <span className="ta-muted">{label("该审校任务已取消，需新建任务。", "This run was cancelled; create a new run.")}</span> : null}
          <Link className="ta-button ta-button-ghost" to={`/logs?project_id=${projectId}&run_id=${runId}`}>{label("查看日志", "View logs")}</Link>
          <Button variant="ghost" onClick={() => download(`/api/projects/${projectId}/runs/${runId}/diagnostics.zip`, `${runId}_diagnostics.zip`)}>{label("下载诊断包", "Download diagnostics")}</Button>
          <Button variant="ghost" onClick={() => { run.refetch(); tasks.refetch(); }}>{t("run.refresh")}</Button>
        </div>
        {error ? <ErrorState message={(error as Error).message} /> : null}
      </Card>
      <Card title={t("run.tasks")}>
        {taskItems.length === 0 ? <EmptyState title={t("run.noTasks")} /> : (
          <div className="ta-table-wrap">
            <table className="ta-table">
              <thead><tr><th>{t("run.window")}</th><th>{t("common.status")}</th><th>{t("run.attempt")}</th><th>{t("run.tokens")}</th><th>{label("失败阶段", "Failure stage")}</th><th>{t("run.errors")}</th></tr></thead>
              <tbody>
                {taskItems.map((task) => (
                  <tr key={task.task_id}>
                    <td><code className="ta-mono">{task.window_id}</code><br /><small>{task.task_id}</small>{task.parent_task_id ? <><br /><small>{label("拆分自", "Split from")} {task.parent_task_id}</small></> : null}</td>
                    <td><StatusBadge value={task.status} /></td>
                    <td>{task.attempt}{task.cancel_requested ? <><br /><small>{label("取消请求中", "cancel requested")}</small></> : null}</td>
                    <td>{formatNumber(task.input_tokens)} / {formatNumber(task.output_tokens)}</td>
                    <td><small>{failureLabel(task.failure_stage)}</small>{task.failure_code ? <><br /><code className="ta-mono">{task.failure_code}</code></> : null}</td>
                    <td>{task.error_message ? <span className="ta-danger-text">{task.error_message}</span> : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
