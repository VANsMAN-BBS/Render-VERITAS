import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import { useI18n } from "../i18n";
import { statusLabel } from "../i18n/status";
import { useAppStore } from "../store/appStore";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  ProgressBar,
  StatusBadge,
} from "../components/ui";

const ACTIVE = new Set([
  "PENDING",
  "QUEUED",
  "RUNNING",
  "STREAMING",
  "VALIDATING",
  "NEEDS_REPLAN",
]);

function tone(status: string | null | undefined) {
  if (status === "SUCCEEDED") return "success" as const;
  if (status === "PARTIALLY_COMPLETED") return "warning" as const;
  if (status === "FAILED" || status === "STALE") return "danger" as const;
  if (status === "NEEDS_REPLAN") return "warning" as const;
  return "neutral" as const;
}

export function AlignmentMonitorPage() {
  const { projectId = "", taskId } = useParams();
  const { language, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);
  useEffect(() => {
    if (projectId) setCurrentProjectId(projectId);
  }, [projectId, setCurrentProjectId]);

  const monitor = useQuery({
    queryKey: ["alignment-monitor", projectId, taskId || ""],
    queryFn: () =>
      api<any>(
        `/api/projects/${projectId}/alignment/ai/monitor${
          taskId ? `?task_id=${encodeURIComponent(taskId)}` : ""
        }`,
      ),
    enabled: Boolean(projectId),
    refetchInterval: (query) => {
      const data = query.state.data as any;
      const taskStatus = String(data?.selected_task?.task?.status || "");
      return ACTIVE.has(String(data?.status)) || ACTIVE.has(taskStatus) ? 2000 : 5000;
    },
    retry: false,
  });
  const retry = useMutation({
    mutationFn: (task: any) =>
      api<any>(
        `/api/projects/${projectId}/alignment/ai/tasks/${task.task_id}/retry`,
        {
          method: "POST",
          body: JSON.stringify({
            provider_id: task.provider_id,
            concurrency: 4,
            max_attempts: 2,
          }),
        },
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ["alignment-monitor", projectId],
      }),
  });
  const cancel = useMutation({
    mutationFn: () =>
      api<any>(`/api/projects/${projectId}/alignment/ai/cancel`, {
        method: "POST",
        body: "{}",
      }),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ["alignment-monitor", projectId],
      }),
  });

  if (monitor.isLoading) return <Loading />;
  if (monitor.isError || !monitor.data) {
    return (
      <ErrorState
        message={label("无法加载 AI 对齐监控", "Could not load AI alignment monitor")}
        onRetry={() => monitor.refetch()}
      />
    );
  }
  const data = monitor.data;
  const counts = data.counts || {};
  const tasks = data.tasks || [];
  const selected = data.selected_task;
  const selectedTask = selected?.task;
  const total = Math.max(1, Number(data.candidate_group_count || 0));
  const finished =
    Number(counts.SUCCEEDED || 0) +
    Number(counts.PARTIALLY_COMPLETED || 0) +
    Number(counts.FAILED || 0) +
    Number(counts.CANCELLED || 0) +
    Number(counts.NEEDS_REPLAN || 0);
  const progress = Math.min(100, (finished / Math.max(1, tasks.length)) * 100);
  const error = retry.error || cancel.error;

  return (
    <>
      <PageHeader
        title={label("AI 对齐执行监控", "AI alignment monitor")}
        subtitle={`${projectId} · ${statusLabel(data.status, language)}`}
        actions={
          <>
            <Link className="ta-button ta-button-secondary" to={`/projects/${projectId}`}>
              {label("返回项目", "Back to project")}
            </Link>
            <Button
              variant="danger"
              disabled={cancel.isPending || String(data.status) !== "RUNNING"}
              onClick={() => cancel.mutate()}
            >
              {label("取消运行", "Cancel run")}
            </Button>
          </>
        }
      />

      {error ? <ErrorState message={(error as Error).message} /> : null}

      <Card title={label("总览", "Overview")}>
        <div className="ta-summary-bar">
          <StatusBadge value={data.status} />
          <Badge tone="neutral">
            {label("并发", "Concurrency")}: {formatNumber(data.effective_concurrency || 1)}
          </Badge>
          <Badge tone="neutral">
            {label("候选分组", "Candidate groups")}:{" "}
            {formatNumber(data.candidate_group_count || 0)}
          </Badge>
          <Badge tone="neutral">
            {label("任务", "Tasks")}: {formatNumber(tasks.length)}
          </Badge>
          <Badge tone={counts.SUCCEEDED ? "success" : "neutral"}>
            {label("完成", "Done")}: {formatNumber(counts.SUCCEEDED || 0)}
          </Badge>
          <Badge tone={counts.PARTIALLY_COMPLETED ? "warning" : "neutral"}>
            {label("部分完成", "Partial")}:{" "}
            {formatNumber(counts.PARTIALLY_COMPLETED || 0)}
          </Badge>
          <Badge tone={counts.FAILED ? "danger" : "neutral"}>
            {label("失败", "Failed")}: {formatNumber(counts.FAILED || 0)}
          </Badge>
          <Badge tone={counts.NEEDS_REPLAN ? "warning" : "neutral"}>
            {label("需重规划", "Needs replan")}:{" "}
            {formatNumber(counts.NEEDS_REPLAN || 0)}
          </Badge>
          <Badge tone="neutral">
            {label("已保存建议", "Saved suggestions")}:{" "}
            {formatNumber(data.saved_suggestion_count || 0)}
          </Badge>
          <Badge tone="neutral">
            {label("Token", "Tokens")}: {formatNumber(data.usage?.input_tokens || 0)} /{" "}
            {formatNumber(data.usage?.output_tokens || 0)}
          </Badge>
        </div>
        <ProgressBar value={progress} />
      </Card>

      <div className="ta-two-column">
        <Card title={label("任务列表", "Tasks")}>
          {tasks.length === 0 ? (
            <EmptyState title={label("暂无 AI 对齐任务", "No AI alignment tasks")} />
          ) : (
            <div className="ta-list">
              {tasks.map((task: any) => (
                <button
                  key={task.task_id}
                  type="button"
                  className={`ta-list-row ta-list-button ${
                    selectedTask?.task_id === task.task_id ? "active" : ""
                  }`}
                  onClick={() =>
                    navigate(`/projects/${projectId}/alignment-monitor/${task.task_id}`)
                  }
                >
                  <div>
                    <strong>{task.task_id}</strong>
                    <small>
                      {task.chapter_id} · {formatNumber(task.candidate_group_count || 0)}{" "}
                      {label("组", "groups")} · {label("尝试", "attempt")} {formatNumber(task.attempt || 0)}
                      {task.parent_task_id ? ` · ${label("父任务", "parent")} ${task.parent_task_id}` : ""}
                    </small>
                    {task.error ? (
                      <small className="ta-danger-text">{task.error}</small>
                    ) : null}
                  </div>
                  <Badge tone={tone(task.status)} title={task.status}>{statusLabel(task.status, language)}</Badge>
                </button>
              ))}
            </div>
          )}
        </Card>

        <Card
          title={
            selectedTask
              ? `${selectedTask.task_id} · ${statusLabel(selectedTask.status, language)}`
              : label("任务详情", "Task detail")
          }
          actions={
            selectedTask && ["FAILED", "NEEDS_REPLAN", "INTERRUPTED"].includes(selectedTask.status) ? (
              <Button
                variant="secondary"
                disabled={retry.isPending}
                onClick={() => retry.mutate(selectedTask)}
              >
                {label("重试该任务", "Retry task")}
              </Button>
            ) : null
          }
        >
          {!selectedTask ? (
            <EmptyState title={label("选择一个任务", "Select a task")} />
          ) : (
            <>
              <div className="ta-kv-list">
                <div className="ta-kv">
                  <span>{label("状态", "Status")}</span>
                  <StatusBadge value={selectedTask.status} />
                </div>
                <div className="ta-kv">
                  <span>{label("尝试次数", "Attempts")}</span>
                  <strong>{formatNumber(selectedTask.attempt || 0)}</strong>
                </div>
                <div className="ta-kv">
                  <span>{label("Finish reason", "Finish reason")}</span>
                  <strong>{selectedTask.finish_reason || "—"}</strong>
                </div>
                <div className="ta-kv">
                  <span>{label("错误分类", "Error code")}</span>
                  <strong>{selectedTask.error_code || "—"}</strong>
                </div>
                <div className="ta-kv">
                  <span>{label("Usage", "Usage")}</span>
                  <strong>
                    {selectedTask.usage
                      ? `${formatNumber(selectedTask.usage.input_tokens || 0)} / ${formatNumber(
                          selectedTask.usage.output_tokens || 0,
                        )}`
                      : "—"}
                  </strong>
                </div>
                <div className="ta-kv">
                  <span>{label("已保存建议", "Saved suggestions")}</span>
                  <strong>{formatNumber(selected.suggestion_count || 0)}</strong>
                </div>
              </div>

              <h4>{label("可见响应", "Visible response")}</h4>
              {selected.attempts?.length ? (
                <pre className="ta-evidence-block" style={{ maxHeight: 360, overflow: "auto" }}>
                  {selected.attempts[selected.attempts.length - 1]?.preview?.content || "—"}
                </pre>
              ) : (
                <div className="ta-muted">{label("暂无响应预览", "No preview yet")}</div>
              )}

              <h4>{label("尝试时间线", "Attempt timeline")}</h4>
              <div className="ta-list">
                {(selected.attempts || []).map((attempt: any) => (
                  <div key={attempt.attempt_id} className="ta-list-row">
                    <div>
                      <strong>
                        #{attempt.attempt} · {statusLabel(attempt.attempt_type || "ORIGINAL", language)}
                      </strong>
                      <small>
                        {statusLabel(attempt.status, language)} · {label("结束原因", "finish")}:{" "}
                        {attempt.finish_reason || "—"} · {label("内容", "content")}:{" "}
                        {formatNumber(attempt.content_length || 0)} {label("字符", "chars")}
                        {attempt.streaming ? ` · ${label("流式", "streaming")}` : ""}
                        {attempt.error_code ? ` · ${attempt.error_code}` : ""}
                      </small>
                    </div>
                    <Badge tone={tone(attempt.status)} title={attempt.status}>{statusLabel(attempt.status, language)}</Badge>
                  </div>
                ))}
              </div>

              <h4>{label("候选分组", "Candidate groups")}</h4>
              <div className="ta-table-wrap">
                <table className="ta-table">
                  <thead>
                    <tr>
                      <th>Alignment</th>
                      <th>{label("当前状态", "Current")}</th>
                      <th>{label("AI 结果", "AI result")}</th>
                      <th>{label("建议状态", "Suggestion")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(selected.candidate_groups || []).map((group: any) => (
                      <tr key={group.alignment_id}>
                        <td>
                          <strong>{group.alignment_id}</strong>
                          <div className="ta-muted">
                            {group.source_paragraph_ids?.join(", ")} →{" "}
                            {group.target_paragraph_ids?.join(", ")}
                          </div>
                        </td>
                        <td>{group.status ? statusLabel(group.status, language) : "—"}</td>
                        <td>
                          {group.unresolved
                            ? label("待确认", "Unresolved")
                            : group.ai_relation?.status
                              ? statusLabel(group.ai_relation.status, language)
                              : "—"}
                        </td>
                        <td>
                          <Badge
                            tone={
                              group.suggestion_status === "SUGGESTION_AVAILABLE"
                                ? "success"
                                : group.suggestion_status === "REJECTED"
                                  ? "danger"
                                  : "neutral"
                            }
                          >
                            {group.suggestion_status ? statusLabel(group.suggestion_status, language) : "—"}
                          </Badge>
                          {group.rejection?.errors?.length ? (
                            <div className="ta-muted">{group.rejection.errors[0]}</div>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </Card>
      </div>
    </>
  );
}
