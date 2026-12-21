import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type {
  MonitorEvent,
  MonitorResponse,
  MonitorTask,
  MonitorTaskDetail,
  Run,
} from "../api/types";
import { useI18n } from "../i18n";
import { eventDescription, eventTypeLabel, statusLabel } from "../i18n/status";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, EmptyState, ErrorState, Loading, PageHeader, ProgressBar, StatusBadge } from "../components/ui";

const TERMINAL = new Set(["COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "CANCELLED"]);
const ACTIVE_TASK = new Set(["RUNNING", "CANCEL_REQUESTED"]);
const QUEUED_TASK = new Set(["PENDING", "QUEUED", "RETRYING"]);

function taskMatchesFilter(task: MonitorTask, filter: string): boolean {
  if (filter === "ALL") return true;
  if (filter === "ACTIVE") return ACTIVE_TASK.has(task.status);
  if (filter === "QUEUED") return QUEUED_TASK.has(task.status);
  if (filter === "SUCCEEDED") return task.status === "SUCCEEDED";
  if (filter === "PARTIAL") return task.status === "PARTIALLY_COMPLETED";
  if (filter === "INVALIDATED") return task.status === "INVALIDATED";
  if (filter === "FAILED") return task.status === "FAILED";
  if (filter === "CANCELLED") return task.status === "CANCELLED";
  return true;
}

function shortRunId(value: string): string {
  if (!value) return "—";
  return value.length > 14 ? `${value.slice(0, 14)}…` : value;
}

function eventTone(eventType: string): "neutral" | "success" | "warning" | "danger" | "accent" {
  if (eventType.includes("FAILED") || eventType.includes("FAIL")) return "danger";
  if (eventType.includes("CANCEL") || eventType.includes("RETRY") || eventType.includes("DELTA")) return "warning";
  if (eventType.includes("COMPLETED") || eventType.includes("SUCCEEDED")) return "success";
  if (eventType.includes("REQUEST") || eventType.includes("PARSE") || eventType.includes("VALIDATION")) return "accent";
  return "neutral";
}

export function AiMonitorPage() {
  const { projectId = "", runId: routeRunId = "" } = useParams();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queryRunId = searchParams.get("runId") || "";
  const { t, language, formatDate, formatNumber } = useI18n();
  const label = (z: string, e: string) => (language === "zh-CN" ? z : e);
  const queryClient = useQueryClient();
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);
  const setLastRunId = useAppStore((state) => state.setLastRunId);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [selectedAttempt, setSelectedAttempt] = useState<number | null>(null);
  const [filter, setFilter] = useState("ALL");
  const [autoScroll, setAutoScroll] = useState(true);
  const [copied, setCopied] = useState(false);
  const [runSearch, setRunSearch] = useState("");
  const eventsRef = useRef<MonitorEvent[]>([]);
  const cursorRef = useRef(0);
  const previewRef = useRef<HTMLPreElement | null>(null);

  const projectRuns = useQuery({
    queryKey: ["runs", projectId],
    queryFn: () => api<Run[]>(`/api/projects/${projectId}/runs`),
    enabled: Boolean(projectId),
    retry: false,
  });
  const projectRunChoices = Array.isArray(projectRuns.data) ? projectRuns.data : [];
  const selectedRunId =
    routeRunId || queryRunId || projectRunChoices[0]?.run_id || "";

  useEffect(() => {
    if (projectId) setCurrentProjectId(projectId);
    if (selectedRunId) setLastRunId(selectedRunId, projectId);
  }, [projectId, selectedRunId, setCurrentProjectId, setLastRunId]);

  useEffect(() => {
    eventsRef.current = [];
    cursorRef.current = 0;
    setSelectedTaskId(null);
    setSelectedAttempt(null);
    setFilter("ALL");
    setAutoScroll(true);
    setRunSearch("");
  }, [projectId, selectedRunId]);

  const monitor = useQuery({
    queryKey: ["ai-monitor", projectId, selectedRunId],
    queryFn: async () => {
      const after = cursorRef.current;
      const payload = await api<MonitorResponse>(
        `/api/projects/${projectId}/runs/${selectedRunId}/monitor?after=${after}&limit=500`,
      );
      if (after === 0) {
        eventsRef.current = payload.events;
      } else if (payload.events.length) {
        const existing = new Set(eventsRef.current.map((item) => item.sequence));
        eventsRef.current = [
          ...eventsRef.current,
          ...payload.events.filter((item) => !existing.has(item.sequence)),
        ];
      }
      cursorRef.current = payload.next_cursor;
      return { ...payload, events: eventsRef.current };
    },
    enabled: Boolean(projectId && selectedRunId),
    refetchInterval: 1000,
    retry: false,
  });

  const tasks = monitor.data?.tasks || [];
  const run = monitor.data?.run;
  const summary = monitor.data?.summary;
  const active = run ? !TERMINAL.has(run.status) : false;
  const runChoices: Run[] = useMemo(() => {
    if (projectRunChoices.length) return projectRunChoices;
    if (monitor.data?.run) return [monitor.data.run as unknown as Run];
    return [];
  }, [projectRunChoices, monitor.data?.run]);

  useEffect(() => {
    if (!tasks.length) {
      setSelectedTaskId(null);
      return;
    }
    if (!selectedTaskId || !tasks.some((item) => item.task_id === selectedTaskId)) {
      const preferred =
        tasks.find((item) => ACTIVE_TASK.has(item.status)) ||
        tasks.find((item) => QUEUED_TASK.has(item.status)) ||
        tasks[0];
      setSelectedTaskId(preferred.task_id);
    }
  }, [tasks, selectedTaskId]);

  const selectedTask = tasks.find((item) => item.task_id === selectedTaskId) || null;
  const detail = useQuery({
    queryKey: ["ai-monitor-task", projectId, selectedRunId, selectedTaskId],
    queryFn: () =>
      api<MonitorTaskDetail>(
        `/api/projects/${projectId}/runs/${selectedRunId}/monitor/tasks/${selectedTaskId}`,
      ),
    enabled: Boolean(projectId && selectedRunId && selectedTaskId),
    refetchInterval:
      active || (selectedTask ? !["SUCCEEDED", "FAILED", "INVALIDATED", "CANCELLED"].includes(selectedTask.status) : false)
        ? 1000
        : false,
    retry: false,
  });

  const detailData =
    detail.data &&
    String((detail.data.task as Record<string, unknown> | undefined)?.task_id || "") === selectedTaskId
      ? detail.data
      : null;
  const attempts = detailData?.attempts || [];
  const latestAttempt = attempts.length ? attempts[attempts.length - 1] : null;
  const currentAttempt =
    attempts.find((item) => item.attempt === selectedAttempt) || latestAttempt;

  useEffect(() => {
    if (latestAttempt) setSelectedAttempt(latestAttempt.attempt);
  }, [selectedTaskId, latestAttempt?.attempt]);

  const previewContent =
    currentAttempt?.preview?.content ||
    (typeof currentAttempt?.raw_response?.content === "string"
      ? currentAttempt.raw_response.content
      : "");
  const previewComplete = Boolean(
    currentAttempt?.preview?.complete || currentAttempt?.raw_response,
  );

  useEffect(() => {
    if (autoScroll && previewRef.current) {
      previewRef.current.scrollTop = previewRef.current.scrollHeight;
    }
  }, [previewContent, autoScroll]);

  const taskEvents = useMemo(
    () =>
      (monitor.data?.events || []).filter(
        (event) => !selectedTaskId || event.task_id === selectedTaskId,
      ),
    [monitor.data?.events, selectedTaskId],
  );

  const counts = useMemo(() => {
    const values = { ALL: tasks.length, QUEUED: 0, ACTIVE: 0, SUCCEEDED: 0, PARTIAL: 0, INVALIDATED: 0, FAILED: 0, CANCELLED: 0 };
    for (const task of tasks) {
      if (QUEUED_TASK.has(task.status)) values.QUEUED += 1;
      else if (ACTIVE_TASK.has(task.status)) values.ACTIVE += 1;
      else if (task.status === "SUCCEEDED") values.SUCCEEDED += 1;
      else if (task.status === "PARTIALLY_COMPLETED") values.PARTIAL += 1;
      else if (task.status === "INVALIDATED") values.INVALIDATED += 1;
      else if (task.status === "FAILED") values.FAILED += 1;
      else if (task.status === "CANCELLED") values.CANCELLED += 1;
    }
    return values;
  }, [tasks]);

  const cancel = useMutation({
    mutationFn: () =>
      api(`/api/projects/${projectId}/runs/${selectedRunId}/cancel`, { method: "POST", body: "{}" }),
    onSuccess: () => {
      monitor.refetch();
      detail.refetch();
    },
  });
  const resume = useMutation({
    mutationFn: () =>
      api(`/api/projects/${projectId}/runs/${selectedRunId}/resume`, { method: "POST", body: "{}" }),
    onSuccess: () => {
      monitor.refetch();
      detail.refetch();
    },
  });

  const copyPreview = async () => {
    if (!previewContent) return;
    try {
      await navigator.clipboard.writeText(previewContent);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  const searchedRunChoices = runSearch.trim()
    ? runChoices.filter((item) =>
        [item.run_id, item.chapter_id, item.model, item.status, item.prompt_id]
          .filter(Boolean)
          .join(" ")
          .toLowerCase()
          .includes(runSearch.trim().toLowerCase()),
      )
    : runChoices;
  const visibleRunChoices =
    selectedRunId && !searchedRunChoices.some((item) => item.run_id === selectedRunId)
      ? [...searchedRunChoices, ...runChoices.filter((item) => item.run_id === selectedRunId)]
      : searchedRunChoices;
  const selectRun = (nextRunId: string) => {
    if (!nextRunId || nextRunId === selectedRunId) return;
    navigate(`/projects/${projectId}/ai-monitor/${nextRunId}`);
  };
  const header = (
    <PageHeader
      title={label("执行监控", "AI execution monitor")}
      subtitle={
        run
          ? `${run.chapter_id} · ${run.model} · ${run.run_id}`
          : selectedRunId || label("选择审校任务", "Select an audit run")
      }
      actions={
        selectedRunId ? (
          <>
            <Link className="ta-button ta-button-ghost" to={`/runs/${projectId}/${selectedRunId}`}>
              {label("返回任务", "Back to run")}
            </Link>
            <Link className="ta-button ta-button-secondary" to={`/projects/${projectId}/results?runId=${selectedRunId}`}>
              {label("查看结果", "Results")}
            </Link>
          </>
        ) : null
      }
    />
  );
  const runBar = (
    <div className="ta-monitor-run-bar" data-testid="monitor-run-bar">
      <label className="ta-monitor-run-select">
        <span>{label("当前审校任务", "Current audit run")}</span>
        <select
          aria-label={label("当前审校任务", "Current audit run")}
          value={selectedRunId}
          disabled={!runChoices.length && !selectedRunId}
          onChange={(event) => selectRun(event.target.value)}
        >
          {!runChoices.length && !selectedRunId ? (
            <option value="">
              {projectRuns.isLoading
                ? label("加载中…", "Loading…")
                : label("暂无审校任务", "No audit runs")}
            </option>
          ) : null}
          {selectedRunId && !visibleRunChoices.some((item) => item.run_id === selectedRunId) ? (
            <option value={selectedRunId}>{shortRunId(selectedRunId)}</option>
          ) : null}
          {visibleRunChoices.map((item) => (
            <option key={item.run_id} value={item.run_id}>
              {shortRunId(item.run_id)} · {formatDate(item.created_at)} ·{" "}
              {statusLabel(item.status, language)} · {item.chapter_id} · {item.model}
            </option>
          ))}
        </select>
      </label>
      {runChoices.length > 8 ? (
        <input
          className="ta-monitor-run-search"
          aria-label={label("搜索审校任务", "Search audit runs")}
          value={runSearch}
          onChange={(event) => setRunSearch(event.target.value)}
          placeholder={label("搜索审校任务…", "Search audit runs…")}
        />
      ) : null}
      {selectedRunId ? (
        <small className="ta-monitor-run-id" title={selectedRunId}>
          {selectedRunId}
        </small>
      ) : null}
    </div>
  );

  if (!selectedRunId) {
    return (
      <>
        {header}
        {runBar}
        {projectRuns.isLoading ? (
          <Loading />
        ) : projectRuns.isError ? (
          <ErrorState
            message={label("无法加载审校任务。", "Could not load audit runs.")}
            onRetry={() => projectRuns.refetch()}
          />
        ) : (
          <EmptyState
            title={label("还没有审校任务", "No audit runs yet")}
            hint={label(
              "在审校工作台创建审校任务后，可在此查看执行监控。",
              "Create an audit run from the review workbench to monitor it here.",
            )}
          />
        )}
      </>
    );
  }
  if (monitor.isLoading) {
    return (
      <>
        {header}
        {runBar}
        <Loading />
      </>
    );
  }
  if (monitor.isError || !monitor.data) {
    return (
      <>
        {header}
        {runBar}
        <ErrorState message={t("run.noRun")} onRetry={() => monitor.refetch()} />
      </>
    );
  }

  const finished = (summary?.succeeded_tasks || 0) + (summary?.partially_completed_tasks || 0) + (summary?.failed_tasks || 0) + (summary?.cancelled_tasks || 0);
  const progress = summary?.total_tasks ? (finished / summary.total_tasks) * 100 : 0;
  const canCancel = run && ["CREATED", "RUNNING", "INTERRUPTED"].includes(run.status);
  const canResume = run && ["INTERRUPTED", "FAILED", "COMPLETED_WITH_ERRORS", "CANCELLED"].includes(run.status);
  const error = cancel.error || resume.error;
  const rawJson = currentAttempt?.raw_response
    ? JSON.stringify(currentAttempt.raw_response, null, 2)
    : "";
  const usage = (currentAttempt?.raw_response?.usage || {}) as Record<string, unknown>;

  return (
    <>
      {header}
      {runBar}
      {error ? <ErrorState message={(error as Error).message} /> : null}
      <Card title={label("任务总览", "Run overview")}>
        <div className="ta-monitor-summary">
          <div className="ta-monitor-summary-main">
            <StatusBadge value={run?.status} />
            <Badge tone="neutral">{label("任务", "Tasks")}: {formatNumber(summary?.total_tasks || 0)}</Badge>
            {summary?.invalidated_tasks ? (
              <Badge tone="warning">{label("已失效", "Invalidated")}: {formatNumber(summary.invalidated_tasks)}</Badge>
            ) : null}
            <Badge tone={summary?.active_tasks ? "accent" : "neutral"}>{label("活跃", "Active")}: {formatNumber(summary?.active_tasks || 0)}</Badge>
            <Badge tone="neutral">{label("排队", "Queued")}: {formatNumber(summary?.queued_tasks || 0)}</Badge>
            <Badge tone={summary?.partially_completed_tasks ? "warning" : "neutral"}>{label("部分完成", "Partial")}: {formatNumber(summary?.partially_completed_tasks || 0)}</Badge>
            <Badge tone={summary?.failed_tasks ? "danger" : "neutral"}>{label("失败", "Failed")}: {formatNumber(summary?.failed_tasks || 0)}</Badge>
            <Badge tone="neutral">{label("并发", "Concurrency")}: {summary?.actual_concurrency || 0} / {summary?.configured_concurrency || run?.concurrency || 1} · {label("峰值", "peak")} {summary?.peak_concurrency || 0}</Badge>
            <Badge tone="neutral">{label("Token", "Tokens")}: {formatNumber(summary?.input_tokens || 0)} / {formatNumber(summary?.output_tokens || 0)}</Badge>
            <Badge tone="neutral">{label("耗时", "Elapsed")}: {summary?.elapsed_ms == null ? "—" : `${Math.round(summary.elapsed_ms / 1000)}s`}</Badge>
          </div>
          <div className="ta-monitor-summary-actions">
            {canCancel ? (
              <Button variant="danger" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
                {cancel.isPending ? label("取消中…", "Cancelling…") : label("取消任务", "Cancel run")}
              </Button>
            ) : null}
            {canResume ? (
              <Button variant="secondary" disabled={resume.isPending} onClick={() => resume.mutate()}>
                {resume.isPending ? label("恢复中…", "Resuming…") : label("恢复任务", "Resume run")}
              </Button>
            ) : null}
            <Button variant="ghost" onClick={() => { monitor.refetch(); detail.refetch(); }}>
              {label("刷新", "Refresh")}
            </Button>
          </div>
        </div>
        <ProgressBar value={progress} />
      </Card>

      <div className="ta-monitor-layout">
        <Card title={`${label("任务列表", "Tasks")} · ${formatNumber(tasks.length)}`}>
          <div className="ta-monitor-filters">
            {([
              ["ALL", label("全部", "All")],
              ["QUEUED", label("排队", "Queued")],
              ["ACTIVE", label("执行中", "Active")],
              ["SUCCEEDED", label("完成", "Done")],
              ["PARTIAL", label("部分", "Partial")],
              ["INVALIDATED", label("已失效", "Invalidated")],
              ["FAILED", label("失败", "Failed")],
              ["CANCELLED", label("取消", "Cancelled")],
            ] as const).map(([key, text]) => (
              <button
                key={key}
                type="button"
                className={`ta-monitor-filter ${filter === key ? "active" : ""}`}
                onClick={() => setFilter(key)}
              >
                {text} <span>{counts[key]}</span>
              </button>
            ))}
          </div>
          <div className="ta-monitor-task-list">
            {tasks.filter((task) => taskMatchesFilter(task, filter)).length === 0 ? (
              <EmptyState title={label("没有匹配的任务", "No matching task")} />
            ) : (
              tasks
                .filter((task) => taskMatchesFilter(task, filter))
                .map((task) => (
                  <button
                    key={task.task_id}
                    type="button"
                    className={`ta-monitor-task ${selectedTaskId === task.task_id ? "active" : ""}`}
                    onClick={() => {
                      setSelectedTaskId(task.task_id);
                      setSelectedAttempt(null);
                    }}
                  >
                    <span className="ta-monitor-task-head">
                      <strong>{task.window_id}</strong>
                      <StatusBadge value={task.status} />
                    </span>
                    <span className="ta-monitor-task-meta">
                      <span>{task.chapter_id}</span>
                      <span>{label("尝试", "Attempt")} {task.attempt}/{task.max_attempts}</span>
                      {task.worker ? <span>{task.worker}</span> : null}
                      {task.parent_task_id ? (
                        <span>{label("拆分自", "Split from")} {shortRunId(task.parent_task_id)}</span>
                      ) : null}
                      {Array.isArray(task.recovery?.children) && task.recovery.children.length ? (
                        <span>
                          {label("子任务", "Children")} {task.recovery.children.length}
                        </span>
                      ) : null}
                      {task.structural_window ? (
                        <span>
                          {label("段落组", "Groups")} {task.structural_window.group_count}
                          {task.structural_window.alignment_group_start
                            ? ` · ${task.structural_window.alignment_group_start}`
                            : ""}
                          {task.structural_window.alignment_group_end
                            ? ` → ${task.structural_window.alignment_group_end}`
                            : ""}
                        </span>
                      ) : null}
                    </span>
                    <span className="ta-monitor-task-foot">
                      <span>{formatNumber(task.input_tokens)} / {formatNumber(task.output_tokens)} tok</span>
                      <span>
                        {label("已保存", "Saved")} {formatNumber(task.accepted_issue_count || 0)}
                        {" · "}
                        {label("拒绝", "Rejected")} {formatNumber(task.rejected_issue_count || 0)}
                      </span>
                      {task.error_message ? <span className="ta-danger-text">{task.error_message}</span> : null}
                    </span>
                  </button>
                ))
            )}
          </div>
        </Card>

        <Card
          title={selectedTask ? `${selectedTask.window_id} · ${selectedTask.task_id}` : label("实时响应", "Live response")}
          actions={
            selectedTask ? (
              <div className="ta-monitor-response-actions">
                <Button variant="ghost" onClick={copyPreview} disabled={!previewContent}>
                  {copied ? label("已复制", "Copied") : label("复制响应", "Copy response")}
                </Button>
                <Button variant="ghost" onClick={() => setAutoScroll((value) => !value)}>
                  {autoScroll ? label("暂停自动滚动", "Pause auto-scroll") : label("恢复自动滚动", "Resume auto-scroll")}
                </Button>
              </div>
            ) : null
          }
        >
          {!selectedTask ? (
            <EmptyState title={label("选择一个任务", "Select a task")} />
          ) : (
            <div className="ta-monitor-response">
              <div className="ta-monitor-preview-head">
                <Badge tone={previewComplete ? "success" : "warning"}>
                  {previewComplete ? label("完整响应", "Complete response") : label("实时预览（未验证）", "Live preview (unverified)")}
                </Badge>
                <span className="ta-muted">
                  {label("尝试", "Attempt")} {currentAttempt?.attempt || selectedTask.attempt}
                  {" · "}
                  {formatNumber(previewContent.length)} {label("字符", "chars")}
                </span>
                {selectedTask.streaming?.used ? <Badge tone="accent">{label("流式", "Streaming")}</Badge> : null}
                {selectedTask.streaming?.used && selectedTask.streaming?.first_token_ms != null ? (
                  <Badge tone="neutral">{label("首 Token", "First token")}: {Math.round(selectedTask.streaming.first_token_ms)}ms</Badge>
                ) : null}
              </div>
              <pre
                className="ta-monitor-preview"
                ref={previewRef}
                onScroll={(event) => {
                  const element = event.currentTarget;
                  const nearBottom =
                    element.scrollHeight - element.scrollTop - element.clientHeight < 40;
                  if (!nearBottom && autoScroll) setAutoScroll(false);
                }}
              >
                {previewContent || label("等待模型响应…", "Waiting for model response…")}
              </pre>
              {!previewComplete && previewContent ? (
                <small className="ta-muted">
                  {label("流式内容仅供观察，不会写入正式 Issue；只有完整响应验证通过后才会生成结果。", "Streaming content is for observation only and is never written as an Issue; results require a complete validated response.")}
                </small>
              ) : null}
              <div className="ta-monitor-timeline">
                {taskEvents.length === 0 ? (
                  <p className="ta-muted">{label("还没有执行事件。", "No execution events yet.")}</p>
                ) : (
                  taskEvents.map((event) => (
                    <div key={event.sequence} className="ta-monitor-event">
                      <Badge tone={eventTone(event.event_type)} title={event.event_type}>
                        {eventTypeLabel(event.event_type, language)}
                      </Badge>
                      <span className="ta-monitor-event-message" title={event.message}>
                        {eventDescription(event.event_type, language) || event.message}
                      </span>
                      <time>{formatDate(event.created_at)}</time>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </Card>

        <Card title={label("任务详情", "Task detail")}>
          {!selectedTask ? (
            <EmptyState title={label("选择一个任务", "Select a task")} />
          ) : (
            <div className="ta-monitor-detail">
              <div className="ta-kv-list">
                <div className="ta-kv"><span>{label("状态", "Status")}</span><strong><StatusBadge value={selectedTask.status} /></strong></div>
                <div className="ta-kv"><span>{label("Provider", "Provider")}</span><strong>{run?.provider_name || run?.provider_id || "—"}</strong></div>
                <div className="ta-kv"><span>{label("模型", "Model")}</span><strong>{selectedTask.provider_model || run?.model || "—"}</strong></div>
                <div className="ta-kv"><span>{label("Prompt", "Prompt")}</span><strong>{run ? `${run.prompt_id} v${run.prompt_version}` : "—"}</strong></div>
                <div className="ta-kv"><span>{label("工作线程", "Worker")}</span><strong>{selectedTask.worker || "—"}</strong></div>
                <div className="ta-kv"><span>{label("开始", "Started")}</span><strong>{formatDate(selectedTask.started_at)}</strong></div>
                <div className="ta-kv"><span>{label("完成", "Finished")}</span><strong>{formatDate(selectedTask.finished_at)}</strong></div>
                <div className="ta-kv"><span>{label("用量", "Usage")}</span><strong>{formatNumber(selectedTask.input_tokens)} / {formatNumber(selectedTask.output_tokens)}</strong></div>
                <div className="ta-kv"><span>{label("Finish", "Finish")}</span><strong>{String((currentAttempt?.raw_response?.finish_reason as string) || "—")}</strong></div>
                <div className="ta-kv"><span>HTTP</span><strong>{String((currentAttempt?.raw_response?.http_status as number) || "—")}</strong></div>
                <div className="ta-kv"><span>{label("尝试", "Attempts")}</span><strong>{selectedTask.attempt} / {selectedTask.max_attempts}</strong></div>
              </div>
              {selectedTask.error_message ? (
                <div className="ta-callout ta-callout-warning">
                  <span>{selectedTask.error_message}</span>
                </div>
              ) : null}
              <div className="ta-monitor-attempts">
                <strong>{label("Attempt 切换", "Switch attempt")}</strong>
                <div className="ta-monitor-attempt-list">
                  {attempts.map((attempt) => (
                    <button
                      key={attempt.attempt}
                      type="button"
                      className={`ta-monitor-attempt ${currentAttempt?.attempt === attempt.attempt ? "active" : ""}`}
                      onClick={() => setSelectedAttempt(attempt.attempt)}
                    >
                      #{attempt.attempt}
                      <small>{attempt.preview?.complete || attempt.raw_response ? label("完整", "complete") : label("部分", "partial")}</small>
                    </button>
                  ))}
                </div>
              </div>
              {currentAttempt?.error ? (
                <details className="ta-monitor-json">
                  <summary>{label("错误详情", "Error detail")}</summary>
                  <pre>{JSON.stringify(currentAttempt.error, null, 2)}</pre>
                </details>
              ) : null}
              {currentAttempt?.validation_failure ? (
                <details className="ta-monitor-json">
                  <summary>{label("验证失败详情", "Validation failure")}</summary>
                  <pre>{JSON.stringify(currentAttempt.validation_failure, null, 2)}</pre>
                </details>
              ) : null}
              {rawJson ? (
                <details className="ta-monitor-json">
                  <summary>{label("完整响应 JSON", "Full response JSON")}</summary>
                  <pre>{rawJson}</pre>
                </details>
              ) : null}
              {detailData?.validated_result ? (
                <details className="ta-monitor-json">
                  <summary>{label("正式验证结果", "Validated result")}</summary>
                  <pre>{JSON.stringify(detailData.validated_result, null, 2)}</pre>
                </details>
              ) : null}
              <div className="ta-monitor-usage">
                <small>{label("Reasoning 内容不展示；仅保留统计长度。", "Reasoning content is not displayed; only aggregate lengths are retained.")}</small>
                <small>{label("费用未知时不估算。", "Cost is shown only when reliable pricing exists.")}</small>
                <small>{label("Input/Output", "Input/Output")}: {formatNumber(Number(usage.input_tokens || 0))} / {formatNumber(Number(usage.output_tokens || 0))}</small>
              </div>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
