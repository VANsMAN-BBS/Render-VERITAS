import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import { useI18n } from "../i18n";
import { Badge, Button, Card, EmptyState, ErrorState, Loading, PageHeader, ProgressBar, StatusBadge } from "../components/ui";

export function BatchProgressPage() {
  const { projectId = "", batchId = "" } = useParams();
  const { language, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const queryClient = useQueryClient();
  const batch = useQuery({
    queryKey: ["batch", projectId, batchId],
    queryFn: () => api<any>(`/api/projects/${projectId}/review-batches/${batchId}`),
    enabled: Boolean(projectId && batchId),
    refetchInterval: 2000,
    retry: false,
  });
  const start = useMutation({
    mutationFn: () => api<any>(`/api/projects/${projectId}/review-batches/${batchId}/start`, { method: "POST", body: "{}" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["batch", projectId, batchId] }),
  });
  const cancel = useMutation({
    mutationFn: () => api<any>(`/api/projects/${projectId}/review-batches/${batchId}/cancel`, { method: "POST", body: "{}" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["batch", projectId, batchId] }),
  });
  const retry = useMutation({
    mutationFn: () => api<any>(`/api/projects/${projectId}/review-batches/${batchId}/retry`, { method: "POST", body: "{}" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["batch", projectId, batchId] }),
  });

  if (batch.isLoading) return <Loading />;
  if (batch.isError || !batch.data) return <ErrorState message={label("审校任务不存在", "Review batch not found")} onRetry={() => batch.refetch()} />;
  const data = batch.data;
  const finishedChapters = (data.chapters_completed || 0) + (data.chapters_failed || 0);
  const percent = data.chapters_total ? (finishedChapters / data.chapters_total) * 100 : 0;
  const steps = [
    { label: label("任务创建", "Tasks created"), state: "done" },
    {
      label: label("章节审校", "Chapter review"),
      state:
        data.phase === "RUNNING"
          ? "running"
          : finishedChapters === data.chapters_total && data.chapters_total > 0
            ? "done"
            : "waiting",
    },
    {
      label: label("结果校验", "Validation"),
      state: data.phase === "COMPLETED" || data.phase === "COMPLETED_WITH_ERRORS" ? "done" : "waiting",
    },
    {
      label: label("结果汇总与报告", "Aggregation and report"),
      state: data.phase === "COMPLETED" || data.phase === "COMPLETED_WITH_ERRORS" ? "done" : "waiting",
    },
  ];
  const error = start.error || cancel.error || retry.error;

  return (
    <>
      <PageHeader
        title={label("审校任务", "Review batch")}
        subtitle={`${batchId} · ${data.provider_id || ""}`}
        actions={<Link className="ta-button ta-button-secondary" to={`/projects/${projectId}`}>{label("返回项目", "Back to project")}</Link>}
      />
      <div className="ta-summary-bar">
        <StatusBadge value={data.phase} />
        <Badge tone={data.chapters_failed ? "warning" : "neutral"}>{label("章节", "Chapters")}: {formatNumber(data.chapters_total)}</Badge>
        <Badge tone={data.chapters_cancelled ? "warning" : "neutral"}>{label("已取消", "Cancelled")}: {formatNumber(data.chapters_cancelled || 0)}</Badge>
        <Badge tone={data.chapters_interrupted ? "warning" : "neutral"}>{label("已中断", "Interrupted")}: {formatNumber(data.chapters_interrupted || 0)}</Badge>
        <Badge tone={data.issue_count ? "warning" : "neutral"}>{label("问题", "Issues")}: {formatNumber(data.issue_count)}</Badge>
        <Link className="ta-button ta-button-secondary" to={`/logs?project_id=${projectId}`}>{label("查看日志", "View logs")}</Link>
      </div>
      <Card title={label("阶段进度", "Phase progress")}>
        <div className="ta-batch-steps">
          {steps.map((step) => (
            <div key={step.label} className={`ta-batch-step ${step.state}`}>
              <span>{step.state === "done" ? "✓" : step.state === "running" ? "…" : "○"}</span>
              <strong>{step.label}</strong>
            </div>
          ))}
        </div>
        <ProgressBar value={percent} />
        <div className="ta-kv-list ta-kv-grid">
          <div className="ta-kv"><span>{label("已完成章节", "Completed chapters")}</span><strong>{formatNumber(data.chapters_completed || 0)} / {formatNumber(data.chapters_total || 0)}</strong></div>
          <div className="ta-kv"><span>{label("失败章节", "Failed chapters")}</span><strong>{formatNumber(data.chapters_failed || 0)}</strong></div>
          <div className="ta-kv"><span>{label("取消章节", "Cancelled chapters")}</span><strong>{formatNumber(data.chapters_cancelled || 0)}</strong></div>
          <div className="ta-kv"><span>{label("部分完成", "Completed with errors")}</span><strong>{formatNumber(data.chapters_completed_with_errors || 0)}</strong></div>
          <div className="ta-kv"><span>{label("运行中", "Running")}</span><strong>{formatNumber(data.chapters_running || 0)}</strong></div>
          <div className="ta-kv"><span>{label("等待中", "Pending")}</span><strong>{formatNumber(data.chapters_pending || 0)}</strong></div>
          <div className="ta-kv"><span>{label("任务成功/部分/失败/取消", "Tasks succeeded/partial/failed/cancelled")}</span><strong>{formatNumber(data.task_succeeded || 0)} / {formatNumber(data.task_partially_completed || 0)} / {formatNumber(data.task_failed || 0)} / {formatNumber(data.task_cancelled || 0)}</strong></div>
          <div className="ta-kv"><span>{label("已中断章节", "Interrupted chapters")}</span><strong>{formatNumber(data.chapters_interrupted || 0)}</strong></div>
          <div className="ta-kv"><span>{label("Token 输入/输出", "Tokens input/output")}</span><strong>{formatNumber(data.input_tokens || 0)} / {formatNumber(data.output_tokens || 0)}</strong></div>
          <div className="ta-kv"><span>{label("当前章节", "Current chapter")}</span><strong>{data.current_chapter || "—"}</strong></div>
          <div className="ta-kv"><span>{label("最近更新", "Last updated")}</span><strong>{data.last_updated || "—"}</strong></div>
        </div>
        <div className="ta-form-actions">
          {data.phase === "CREATED" ? <Button disabled={start.isPending} onClick={() => start.mutate()}>{label("启动审校", "Start review")}</Button> : null}
          {data.can_cancel ? <Button variant="danger" disabled={cancel.isPending} onClick={() => cancel.mutate()}>{label("取消", "Cancel")}</Button> : null}
          {data.can_retry ? <Button variant="secondary" disabled={retry.isPending} onClick={() => retry.mutate()}>{label("重试失败章节", "Retry failed chapters")}</Button> : null}
          <Button variant="ghost" onClick={() => batch.refetch()}>{label("刷新", "Refresh")}</Button>
        </div>
        {data.retry_blocked?.length ? (
          <div className="ta-muted">
            {label("部分 Run 需重建任务计划后重试。", "Some runs require a rebuilt task plan before retry.")}
          </div>
        ) : null}
        {error ? <ErrorState message={(error as Error).message} /> : null}
      </Card>
      <Card title={label("章节结果", "Chapter results")}>
        {!data.runs?.length ? <EmptyState title={label("暂无章节", "No chapters")} /> : (
          <div className="ta-table-wrap">
            <table className="ta-table">
              <thead><tr><th>{label("章节", "Chapter")}</th><th>{label("状态", "Status")}</th><th>{label("任务", "Tasks")}</th><th>{label("问题", "Issues")}</th><th>{label("错误", "Error")}</th><th></th></tr></thead>
              <tbody>
                {data.runs.map((run: any) => (
                  <tr key={run.run_id}>
                    <td>{run.chapter_id}</td>
                    <td><StatusBadge value={run.status} /></td>
                    <td>{formatNumber(run.succeeded_tasks || 0)} / {formatNumber(run.partially_completed_tasks || 0)} / {formatNumber(run.task_count || 0)}</td>
                    <td>{formatNumber(run.issue_count || 0)}</td>
                    <td>{run.error_message ? <span className="ta-danger-text">{run.error_message}</span> : "—"}</td>
                    <td>
                      <Link to={`/projects/${projectId}/ai-monitor/${run.run_id}`}>{label("AI 监控", "AI monitor")}</Link>
                      {" · "}
                      <Link to={`/runs/${projectId}/${run.run_id}`}>{label("进度", "Progress")}</Link>
                      {" · "}
                      {(run.issue_count || 0) > 0 || run.status === "COMPLETED" || run.status === "COMPLETED_WITH_ERRORS" ? (
                        <Link to={`/results/${projectId}/${run.run_id}`}>{label("结果", "Results")}</Link>
                      ) : null}
                    </td>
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
