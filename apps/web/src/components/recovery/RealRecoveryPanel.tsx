import { useState } from "react";
import type { Provider, RecoveryCapability, RecoveryTask } from "../../api/types";
import { Badge, Button, Card, Field, KeyValue } from "../ui";
import { useI18n } from "../../i18n";
import { statusLabel } from "../../i18n/status";

export function RealRecoveryPanel({
  providers,
  capability,
  windowId,
  selectedTask,
  busy,
  message,
  error,
  estimatedInputTokens,
  onStart,
  onRunExisting,
  onCancel,
}: {
  providers: Provider[];
  capability?: RecoveryCapability | null;
  windowId: string;
  selectedTask?: RecoveryTask;
  busy: boolean;
  message?: string;
  error?: string;
  estimatedInputTokens?: number;
  onStart: (payload: {
    providerId: string;
    searchLevel: string;
    maxAttempts: number;
    maxOutputTokens: number;
    reason: string;
  }) => void;
  onRunExisting: (taskId: string, reason: string) => void;
  onCancel: (taskId: string) => void;
}) {
  const { language } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const [providerId, setProviderId] = useState(providers[0]?.provider_id || "");
  const [searchLevel, setSearchLevel] = useState("L1");
  const [maxAttempts, setMaxAttempts] = useState(1);
  const [maxOutputTokens, setMaxOutputTokens] = useState(4096);
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const selectedProvider = providers.find((item) => item.provider_id === providerId);
  const enabled = Boolean(capability?.recovery_enabled);
  const realTask = selectedTask && !selectedTask.is_test_fixture ? selectedTask : undefined;
  const canStart = enabled && providerId && confirmed && reason.trim() && !busy;

  return (
    <Card
      title={label("真实 Recovery 试运行", "Real recovery test run")}
      actions={<Badge tone={enabled ? "success" : "warning"}>{enabled ? label("允许启动", "Enabled") : label("不可用", "Unavailable")}</Badge>}
    >
      <p className="ta-muted">
        {label(
          "真实请求只在隔离测试项目中、由你显式确认后发出。默认 L1、单次 Attempt、关闭自动升级/重试/审批/Apply。",
          "Real requests run only in the isolated test project after explicit confirmation. L1, one attempt, auto-escalation/retry/approval/apply disabled.",
        )}
      </p>
      {!enabled ? (
        <div className="ta-callout ta-callout-warning">
          {label("当前项目不允许真实 Recovery。请选择 Phase G 隔离测试项目。", "This project does not allow real recovery. Select the Phase G isolated test project.")}
        </div>
      ) : null}
      {!providers.length ? (
        <div className="ta-callout ta-callout-warning">
          {label("尚未配置 Provider。请先到 AI 服务商页面配置并测试连接。", "No provider configured. Configure and test a provider first.")}
        </div>
      ) : (
        <div className="ta-form-grid">
          <Field label={label("Provider", "Provider")}>
            <select value={providerId} onChange={(event) => setProviderId(event.target.value)}>
              {providers.map((provider) => (
                <option key={provider.provider_id} value={provider.provider_id}>
                  {provider.name} · {provider.model}
                </option>
              ))}
            </select>
          </Field>
          <Field label={label("模型 / 协议", "Model / protocol")}>
            <div className="ta-success-line">
              <Badge tone="accent">{selectedProvider?.model || "-"}</Badge>
              <Badge tone="neutral">{selectedProvider?.protocol || "-"}</Badge>
            </div>
          </Field>
          <Field label={label("搜索层级", "Search level")}>
            <select value={searchLevel} onChange={(event) => setSearchLevel(event.target.value)}>
              <option value="L1">L1</option>
              <option value="L2">L2</option>
              <option value="L3">L3</option>
            </select>
          </Field>
          <Field label={label("最大 Attempt", "Max attempts")}>
            <input type="number" min={1} max={5} value={maxAttempts} onChange={(event) => setMaxAttempts(Number(event.target.value))} />
          </Field>
          <Field label={label("最大输出 Token", "Max output tokens")}>
            <input type="number" min={128} max={32768} value={maxOutputTokens} onChange={(event) => setMaxOutputTokens(Number(event.target.value))} />
          </Field>
          <Field label={label("预计输入 Token", "Estimated input tokens")}>
            <div>{estimatedInputTokens ?? "-"}</div>
          </Field>
          <Field label={label("启动原因", "Run reason")}>
            <input aria-label={label("真实试运行原因", "Real run reason")} value={reason} onChange={(event) => setReason(event.target.value)} placeholder={label("必填", "Required")} />
          </Field>
        </div>
      )}
      <div className="ta-kv-grid">
        <KeyValue label="Window" value={windowId} />
        <KeyValue label={label("费用", "Cost")} value={label("未知；仅设 Token 上限，不虚构价格", "Unknown; token cap only, no fabricated price")} />
        <KeyValue label={label("自动升级", "Auto escalation")} value={label("关闭", "Off")} />
        <KeyValue label={label("自动重试", "Auto retry")} value={label("关闭", "Off")} />
        <KeyValue label={label("自动审批", "Auto approval")} value={label("关闭", "Off")} />
        <KeyValue label={label("自动 Apply", "Auto apply")} value={label("关闭", "Off")} />
      </div>
      <label className="ta-inline-check">
        <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
        {label(
          "我确认本次只发起一次真实 Provider Recovery 请求。",
          "I confirm this starts exactly one real provider recovery request.",
        )}
      </label>
      <div className="ta-form-actions">
        <Button
          disabled={!canStart}
          onClick={() =>
            onStart({
              providerId,
              searchLevel,
              maxAttempts,
              maxOutputTokens,
              reason,
            })
          }
        >
          {label("Start Real Recovery Test", "Start Real Recovery Test")}
        </Button>
        {realTask && realTask.task_status === "CREATED" ? (
          <Button variant="secondary" disabled={busy || !reason.trim()} onClick={() => onRunExisting(realTask.task_id, reason)}>
            {label("运行已创建的任务", "Run existing task")}
          </Button>
        ) : null}
        {realTask && realTask.task_status === "CREATED" ? (
          <Button variant="ghost" disabled={busy} onClick={() => onCancel(realTask.task_id)}>
            {label("取消", "Cancel")}
          </Button>
        ) : null}
      </div>
      {realTask ? (
        <div className="ta-kv-list">
          <KeyValue label="Task" value={realTask.task_id} />
          <KeyValue label={label("状态", "Status")} value={statusLabel(realTask.task_status, language)} />
          <KeyValue label="Attempts" value={String(realTask.attempt_count)} />
          <KeyValue label="Suggestions" value={String(realTask.suggestion_count)} />
        </div>
      ) : null}
      {message ? <div className="ta-callout ta-callout-success">{message}</div> : null}
      {error ? <div className="ta-error"><p>{error}</p></div> : null}
    </Card>
  );
}
