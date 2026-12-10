import { useEffect, useMemo } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, download } from "../api/client";
import type {
  AlignmentViewResponse,
  AnomalyListResponse,
  AnomalyWindow,
  Project,
  Provider,
  RecoveryAttempt,
  RecoveryCandidate,
  RecoveryCapability,
  RecoveryChangeSet,
  RecoveryChangeSetListResponse,
  RecoveryLifecycleEvent,
  RecoverySuggestion,
  RecoveryTask,
  RecoveryTaskListResponse,
  ScanListResponse,
  ScanRecord,
  WindowListResponse,
} from "../api/types";
import { useI18n } from "../i18n";
import { Badge, Button, Card, EmptyState, ErrorState, Loading, PageHeader } from "../components/ui";
import { IntegrityScanOverview } from "../components/recovery/IntegrityScanOverview";
import { AnomalyWindowList } from "../components/recovery/AnomalyWindowList";
import { AnomalyWindowDetail } from "../components/recovery/AnomalyWindowDetail";
import { RecoveryTaskPanel } from "../components/recovery/RecoveryTaskPanel";
import { RealRecoveryPanel } from "../components/recovery/RealRecoveryPanel";
import { ChangeSetPanel } from "../components/recovery/ChangeSetPanel";
import { suggestionToChangesetPayload } from "../recovery/model";

type SuggestionListResponse = { task_id: string; suggestions: RecoverySuggestion[]; count: number };
type CandidateListResponse = { task_id: string; candidates: RecoveryCandidate[]; count: number };
type AttemptListResponse = { task_id: string; attempts: RecoveryAttempt[]; count: number };

export function RecoveryReviewPage() {
  const { projectId = "" } = useParams();
  const { language, formatDate } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  const project = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api<Project>(`/api/projects/${projectId}`),
    enabled: Boolean(projectId),
  });
  const capability = useQuery({
    queryKey: ["recovery-capability", projectId],
    queryFn: () => api<RecoveryCapability>(`/api/projects/${projectId}/recovery-capability`),
    enabled: Boolean(projectId),
    retry: false,
  });
  const providers = useQuery({
    queryKey: ["providers"],
    queryFn: () => api<Provider[]>("/api/providers"),
    retry: false,
  });
  const scans = useQuery({
    queryKey: ["integrity-scans", projectId],
    queryFn: () => api<ScanListResponse>(`/api/projects/${projectId}/integrity-scans?limit=50`),
    enabled: Boolean(projectId),
    retry: false,
  });

  const scanId = params.get("scan") || scans.data?.scans?.[0]?.scan_id || "";
  const selectedScan = scans.data?.scans.find((scan) => scan.scan_id === scanId) as ScanRecord | undefined;

  const anomalies = useQuery({
    queryKey: ["integrity-anomalies", projectId, scanId],
    queryFn: () => api<AnomalyListResponse>(`/api/projects/${projectId}/integrity-scans/${scanId}/anomalies?limit=500`),
    enabled: Boolean(projectId && scanId),
    retry: false,
  });
  const windows = useQuery({
    queryKey: ["anomaly-windows", projectId, scanId],
    queryFn: () => api<WindowListResponse>(`/api/projects/${projectId}/anomaly-windows?scan_id=${encodeURIComponent(scanId)}&limit=500`),
    enabled: Boolean(projectId && scanId),
    retry: false,
  });

  const windowId = params.get("window") || windows.data?.windows?.[0]?.window_id || "";
  const selectedWindowFromList = windows.data?.windows.find((item) => item.window_id === windowId);

  const windowDetail = useQuery({
    queryKey: ["anomaly-window", projectId, windowId],
    queryFn: () => api<AnomalyWindow>(`/api/projects/${projectId}/anomaly-windows/${windowId}`),
    enabled: Boolean(projectId && windowId),
    retry: false,
  });
  const selectedWindow = windowDetail.data || selectedWindowFromList;

  const alignmentView = useQuery({
    queryKey: ["recovery-alignment-view", projectId, selectedWindow?.chapter_id],
    queryFn: () => api<AlignmentViewResponse>(`/api/projects/${projectId}/alignment/view?chapter_id=${encodeURIComponent(selectedWindow?.chapter_id || "")}&limit=500`),
    enabled: Boolean(projectId && selectedWindow?.chapter_id),
    retry: false,
  });

  const tasks = useQuery({
    queryKey: ["recovery-tasks", projectId, windowId],
    queryFn: () => api<RecoveryTaskListResponse>(`/api/projects/${projectId}/recovery-tasks?window_id=${encodeURIComponent(windowId)}&limit=100`),
    enabled: Boolean(projectId && windowId),
    retry: false,
  });
  const taskId = params.get("task") || tasks.data?.tasks?.[0]?.task_id || "";
  const selectedTask = tasks.data?.tasks.find((task) => task.task_id === taskId) as RecoveryTask | undefined;

  const suggestions = useQuery({
    queryKey: ["recovery-suggestions", projectId, taskId],
    queryFn: () => api<SuggestionListResponse>(`/api/projects/${projectId}/recovery-tasks/${taskId}/suggestions`),
    enabled: Boolean(projectId && taskId),
    retry: false,
  });
  const candidates = useQuery({
    queryKey: ["recovery-candidates", projectId, taskId],
    queryFn: () => api<CandidateListResponse>(`/api/projects/${projectId}/recovery-tasks/${taskId}/candidates`),
    enabled: Boolean(projectId && taskId),
    retry: false,
  });
  const attempts = useQuery({
    queryKey: ["recovery-attempts", projectId, taskId],
    queryFn: () => api<AttemptListResponse>(`/api/projects/${projectId}/recovery-tasks/${taskId}/attempts`),
    enabled: Boolean(projectId && taskId),
    retry: false,
  });

  const changesets = useQuery({
    queryKey: ["recovery-changesets", projectId, windowId],
    queryFn: () => api<RecoveryChangeSetListResponse>(`/api/projects/${projectId}/recovery-changesets?window_id=${encodeURIComponent(windowId)}&limit=200`),
    enabled: Boolean(projectId && windowId),
    retry: false,
  });
  const changesetId = params.get("changeset") || changesets.data?.changesets?.[0]?.changeset_id || "";
  const changesetDetail = useQuery({
    queryKey: ["recovery-changeset", projectId, changesetId],
    queryFn: () => api<RecoveryChangeSet>(`/api/projects/${projectId}/recovery-changesets/${changesetId}?include_context=true`),
    enabled: Boolean(projectId && changesetId),
    retry: false,
  });

  useEffect(() => {
    if (!params.get("scan") && scans.data?.scans?.length) setParam("scan", scans.data.scans[0].scan_id);
  }, [params, scans.data]);
  useEffect(() => {
    if (!params.get("window") && windows.data?.windows?.length) setParam("window", windows.data.windows[0].window_id);
  }, [params, windows.data]);
  useEffect(() => {
    if (!params.get("task") && tasks.data?.tasks?.length) setParam("task", tasks.data.tasks[0].task_id);
  }, [params, tasks.data]);
  useEffect(() => {
    if (!params.get("changeset") && changesets.data?.changesets?.length) setParam("changeset", changesets.data.changesets[0].changeset_id);
  }, [params, changesets.data]);

  const invalidateWindow = () => {
    queryClient.invalidateQueries({ queryKey: ["anomaly-window", projectId, windowId] });
    queryClient.invalidateQueries({ queryKey: ["anomaly-windows", projectId, scanId] });
    queryClient.invalidateQueries({ queryKey: ["integrity-anomalies", projectId, scanId] });
    queryClient.invalidateQueries({ queryKey: ["recovery-changesets", projectId, windowId] });
  };
  const invalidateChangeset = (id: string) => {
    queryClient.invalidateQueries({ queryKey: ["recovery-changeset", projectId, id] });
    queryClient.invalidateQueries({ queryKey: ["recovery-changesets", projectId, windowId] });
    queryClient.invalidateQueries({ queryKey: ["recovery-capability", projectId] });
    queryClient.invalidateQueries({ queryKey: ["integrity-anomalies", projectId, scanId] });
    queryClient.invalidateQueries({ queryKey: ["anomaly-windows", projectId, scanId] });
  };

  const lifecycle = useMutation({
    mutationFn: ({ status, reason }: { status: string; reason: string }) =>
      api<AnomalyWindow>(`/api/projects/${projectId}/anomaly-windows/${windowId}/status`, {
        method: "PATCH",
        body: JSON.stringify({ status, reason }),
      }),
    onSuccess: invalidateWindow,
  });
  const validate = useMutation({
    mutationFn: (id: string) => api<RecoveryChangeSet>(`/api/projects/${projectId}/recovery-changesets/${id}/validate`, { method: "POST", body: "{}" }),
    onSuccess: (data) => invalidateChangeset(data.changeset_id),
  });
  const approve = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      api<RecoveryChangeSet>(`/api/projects/${projectId}/recovery-changesets/${id}/approve`, {
        method: "POST",
        body: JSON.stringify({ reason, actor_id: "LOCAL_USER" }),
      }),
    onSuccess: (data) => invalidateChangeset(data.changeset_id),
  });
  const apply = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      api<RecoveryChangeSet>(`/api/projects/${projectId}/recovery-changesets/${id}/apply`, {
        method: "POST",
        body: JSON.stringify({ reason, actor_id: "LOCAL_USER", authorized: capability.data?.apply_enabled === true }),
      }),
    onSuccess: (data) => invalidateChangeset(data.changeset_id),
  });
  const undo = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      api<RecoveryChangeSet>(`/api/projects/${projectId}/recovery-changesets/${id}/undo`, {
        method: "POST",
        body: JSON.stringify({ reason, actor_id: "LOCAL_USER", authorized: capability.data?.undo_enabled === true }),
      }),
    onSuccess: (data) => invalidateChangeset(data.changeset_id),
  });
  const reject = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      api<RecoveryChangeSet>(`/api/projects/${projectId}/recovery-changesets/${id}/reject`, {
        method: "POST",
        body: JSON.stringify({ reason, actor_id: "LOCAL_USER" }),
      }),
    onSuccess: (data) => invalidateChangeset(data.changeset_id),
  });
  const createChangeset = useMutation({
    mutationFn: (suggestion: RecoverySuggestion) => {
      if (!selectedTask) throw new Error("No recovery task selected");
      const payload = suggestionToChangesetPayload(suggestion, {
        scan_id: selectedTask.scan_id,
        window_id: selectedTask.window_id,
        task_id: selectedTask.task_id,
      });
      if (!payload) throw new Error(label("该建议没有可执行关系", "Suggestion has no applicable relations"));
      return api<RecoveryChangeSet>(`/api/projects/${projectId}/recovery-changesets`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
    },
    onSuccess: (data) => {
      invalidateChangeset(data.changeset_id);
      setParam("changeset", data.changeset_id);
    },
  });
  const invalidateTaskData = (taskId: string) => {
    queryClient.invalidateQueries({ queryKey: ["recovery-tasks", projectId, windowId] });
    queryClient.invalidateQueries({ queryKey: ["recovery-suggestions", projectId, taskId] });
    queryClient.invalidateQueries({ queryKey: ["recovery-attempts", projectId, taskId] });
    queryClient.invalidateQueries({ queryKey: ["recovery-candidates", projectId, taskId] });
  };
  const startRealRecovery = useMutation({
    mutationFn: async (payload: {
      providerId: string;
      searchLevel: string;
      maxAttempts: number;
      maxOutputTokens: number;
      reason: string;
    }) => {
      const task = await api<RecoveryTask>(`/api/projects/${projectId}/recovery-tasks`, {
        method: "POST",
        body: JSON.stringify({
          window_id: windowId,
          search_level: payload.searchLevel,
          provider_id: payload.providerId,
          is_test_fixture: false,
          max_attempts: payload.maxAttempts,
          max_output_tokens: payload.maxOutputTokens,
        }),
      });
      setParam("task", task.task_id);
      return api<RecoveryTask>(`/api/projects/${projectId}/recovery-tasks/${task.task_id}/run-real`, {
        method: "POST",
        body: JSON.stringify({
          authorized: true,
          reason: payload.reason,
          actor_id: "LOCAL_USER",
        }),
      });
    },
    onSuccess: (data) => {
      invalidateTaskData(data.task_id);
      setParam("task", data.task_id);
    },
  });
  const runExistingReal = useMutation({
    mutationFn: ({ taskId, reason }: { taskId: string; reason: string }) =>
      api<RecoveryTask>(`/api/projects/${projectId}/recovery-tasks/${taskId}/run-real`, {
        method: "POST",
        body: JSON.stringify({ authorized: true, reason, actor_id: "LOCAL_USER" }),
      }),
    onSuccess: (data) => invalidateTaskData(data.task_id),
  });
  const cancelReal = useMutation({
    mutationFn: (taskId: string) =>
      api<RecoveryTask>(`/api/projects/${projectId}/recovery-tasks/${taskId}/cancel`, {
        method: "POST",
        body: "{}",
      }),
    onSuccess: (data) => invalidateTaskData(data.task_id),
  });
  const reviewSuggestion = useMutation({
    mutationFn: ({
      suggestion,
      action,
      reason,
      revised,
    }: {
      suggestion: RecoverySuggestion;
      action: "ACCEPT" | "REJECT" | "DEFER";
      reason: string;
      revised?: Record<string, unknown>;
    }) =>
      api<RecoverySuggestion>(
        `/api/projects/${projectId}/recovery-tasks/${suggestion.task_id}/suggestions/${suggestion.suggestion_id}/review`,
        {
          method: "POST",
          body: JSON.stringify({
            action,
            reason,
            actor_id: "LOCAL_USER",
            revised_suggestion: revised ?? null,
          }),
        },
      ),
    onSuccess: (data) => invalidateTaskData(data.task_id),
  });

  const history = (windowDetail.data?.history || []) as RecoveryLifecycleEvent[];
  const focusedAlignmentView = useMemo(() => {
    if (!alignmentView.data || !selectedWindow) return alignmentView.data;
    const focusParagraphs = new Set<string>([
      ...selectedWindow.source_paragraph_range.ids,
      ...selectedWindow.target_paragraph_range.ids,
      ...(selectedWindow.context_window?.left_source_paragraph_ids || []),
      ...(selectedWindow.context_window?.right_source_paragraph_ids || []),
      ...(selectedWindow.context_window?.left_target_paragraph_ids || []),
      ...(selectedWindow.context_window?.right_target_paragraph_ids || []),
    ]);
    const focusRelations = new Set(selectedWindow.related_alignment_ids);
    const positions: number[] = [];
    alignmentView.data.relations.forEach((relation, index) => {
      const intersects =
        focusRelations.has(relation.alignment_id)
        || relation.source_paragraphs.some((paragraph) => focusParagraphs.has(paragraph.paragraph_id))
        || relation.target_paragraphs.some((paragraph) => focusParagraphs.has(paragraph.paragraph_id));
      if (intersects) positions.push(index);
    });
    if (!positions.length) return alignmentView.data;
    const low = Math.max(0, Math.min(...positions) - 3);
    const high = Math.min(alignmentView.data.relations.length - 1, Math.max(...positions) + 3);
    return {
      ...alignmentView.data,
      relations: alignmentView.data.relations.slice(low, high + 1),
      total: high - low + 1,
    };
  }, [alignmentView.data, selectedWindow]);

  const mutations = [
    lifecycle, validate, approve, apply, undo, reject, createChangeset,
    startRealRecovery, runExistingReal, cancelReal, reviewSuggestion,
  ];
  const busy = mutations.some((mutation) => mutation.isPending);
  const mutationError = mutations.find((mutation) => mutation.error)?.error as Error | undefined;
  const message = createChangeset.data
    ? label("ChangeSet 已创建，需重新验证。", "ChangeSet created; validation is required.")
    : startRealRecovery.data
      ? label("真实 Recovery 请求已完成，请审阅建议。", "Real recovery request completed; review the suggestions.")
      : runExistingReal.data
        ? label("真实 Recovery 请求已完成。", "Real recovery request completed.")
        : cancelReal.data
          ? label("任务已取消。", "Task cancelled.")
          : reviewSuggestion.data
            ? label("建议审阅已保存。", "Suggestion review saved.")
            : apply.data
              ? label("Apply 已完成。", "Apply completed.")
              : undo.data
                ? label("Undo 已完成。", "Undo completed.")
                : approve.data
                  ? label("ChangeSet 已批准。", "ChangeSet approved.")
                  : "";

  const scanEmpty = !scans.isLoading && !scans.data?.scans?.length;
  const fatal = project.isError || capability.isError;
  const counts = useMemo(() => anomalies.data?.anomalies || [], [anomalies.data]);

  if (project.isLoading || scans.isLoading) return <Loading />;
  if (fatal) return <ErrorState message={(project.error || capability.error as Error)?.message} />;

  return (
    <>
      <PageHeader
        title={label("恢复审阅", "Recovery review")}
        subtitle={`${project.data?.name || projectId} · ${label("完整性扫描、异常窗口、AI 建议与 ChangeSet 审批", "Integrity scans, anomaly windows, AI suggestions and ChangeSet approval")}`}
        actions={
          <>
            <Link className="ta-button ta-button-secondary" to={`/projects/${projectId}`}>{label("返回项目", "Back to project")}</Link>
            <Button variant="secondary" onClick={() => {
              queryClient.invalidateQueries({ queryKey: ["integrity-scans", projectId] });
              queryClient.invalidateQueries({ queryKey: ["recovery-capability", projectId] });
              invalidateWindow();
            }}>
              {label("刷新", "Refresh")}
            </Button>
          </>
        }
      />

      <div className="ta-callout ta-callout-info">
        <div>
          <strong>{label("当前项目权限", "Project capability")}</strong>
          <p>{capability.data?.reason || label("未获取权限状态", "Capability unavailable")}</p>
        </div>
        <Badge tone={capability.data?.write_enabled ? "success" : "warning"}>
          {capability.data?.read_only ? label("只读", "Read-only") : label("测试项目可写", "Test project writable")}
        </Badge>
      </div>
      {capability.data?.read_only ? (
        <div className="ta-callout ta-callout-warning">
          {label(
            "当前授权工作项目只读：ChangeSet 审批、Apply、Undo 与生命周期写入均被后端拒绝。可安全查看扫描、窗口、建议与验证结果。",
            "The authorized project is read-only: approval, apply, undo and lifecycle writes are rejected by the backend. Scans, windows, suggestions and validation results remain viewable.",
          )}
        </div>
      ) : null}

      <IntegrityScanOverview
        scans={scans.data?.scans || []}
        selectedScanId={scanId}
        onSelect={(value) => {
          const next = new URLSearchParams();
          next.set("scan", value);
          setParams(next, { replace: true });
        }}
        anomalies={counts}
        windows={windows.data}
        exportDisabled={!scanId}
        onExport={() => void download(`/api/projects/${projectId}/integrity-scans/${scanId}/export`, `${scanId}.json`)}
      />

      {scanEmpty ? (
        <Card title={label("异常窗口", "Anomaly windows")}>
          <EmptyState title={label("没有扫描记录", "No scans")} hint={label("Phase B 扫描导入后可用。", "Import a Phase B scan first.")} />
        </Card>
      ) : (
        <AnomalyWindowList
          windows={windows.data?.windows || []}
          selectedWindowId={windowId}
          onSelect={(value) => {
            const next = new URLSearchParams();
            next.set("scan", scanId);
            next.set("window", value);
            setParams(next, { replace: true });
          }}
        />
      )}

      {selectedWindow ? (
        <>
          <AnomalyWindowDetail
            window={selectedWindow}
            alignmentView={focusedAlignmentView}
            history={history}
            writeEnabled={Boolean(capability.data?.write_enabled)}
            busy={busy}
            onTransition={(status, reason) => lifecycle.mutate({ status, reason })}
          />
          <RealRecoveryPanel
            providers={Array.isArray(providers.data) ? providers.data : []}
            capability={capability.data}
            windowId={windowId}
            selectedTask={selectedTask}
            busy={busy}
            message={startRealRecovery.data ? label("真实请求已完成。", "Real request completed.") : undefined}
            error={(startRealRecovery.error as Error | undefined)?.message}
            estimatedInputTokens={
              Number(selectedTask?.budget?.input_tokens_estimate || 0) || undefined
            }
            onStart={(payload) => startRealRecovery.mutate(payload)}
            onRunExisting={(taskId, reason) => runExistingReal.mutate({ taskId, reason })}
            onCancel={(taskId) => cancelReal.mutate(taskId)}
          />
          <RecoveryTaskPanel
            tasks={tasks.data?.tasks || []}
            selectedTaskId={taskId}
            onSelectTask={(value) => {
              const next = new URLSearchParams(params);
              next.set("task", value);
              next.delete("changeset");
              setParams(next, { replace: true });
            }}
            suggestions={suggestions.data?.suggestions || []}
            candidates={candidates.data?.candidates || []}
            attempts={attempts.data?.attempts || []}
            writeEnabled={Boolean(capability.data?.changeset_enabled)}
            reviewEnabled={Boolean(capability.data?.recovery_enabled)}
            createDisabledReason={capability.data?.reason}
            onCreateChangeset={(suggestion) => createChangeset.mutate(suggestion)}
            onReview={(suggestion, action, reviewReason, revised) =>
              reviewSuggestion.mutate({ suggestion, action, reason: reviewReason, revised })
            }
          />
          <ChangeSetPanel
            changesets={changesets.data?.changesets || []}
            selectedId={changesetId}
            onSelect={(value) => setParam("changeset", value)}
            detail={changesetDetail.data}
            capability={capability.data}
            busy={busy}
            message={message}
            error={mutationError?.message}
            onValidate={(id) => validate.mutate(id)}
            onApprove={(id, reason) => approve.mutate({ id, reason })}
            onApply={(id, reason) => apply.mutate({ id, reason })}
            onUndo={(id, reason) => undo.mutate({ id, reason })}
            onReject={(id, reason) => reject.mutate({ id, reason })}
          />
        </>
      ) : null}

      <p className="ta-muted">
        {label("页面数据均来自本地 API；VALID 仅表示结构验证通过，不代表修复正确或已获批准。", "All data comes from the local API; VALID means structural validation only and never implies correctness or approval.")}
      </p>
    </>
  );
}
