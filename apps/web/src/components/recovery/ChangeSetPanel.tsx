import { useEffect, useRef, useState } from "react";
import type { RecoveryCapability, RecoveryChangeSet } from "../../api/types";
import { Badge, Button, Card, EmptyState, KeyValue, Mono, StatusBadge } from "../ui";
import { useI18n } from "../../i18n";
import { changeTypeLabel, statusLabel } from "../../i18n/status";
import {
  canApplyChangeSet,
  canApproveChangeSet,
  canUndoChangeSet,
  canValidateChangeSet,
  isReadOnly,
} from "../../recovery/model";
import { ChangeSetDiffViewer } from "./ChangeSetDiffViewer";
import { RecoveryEventHistory } from "./RecoveryEventHistory";

function ValidationPanel({ changeset }: { changeset: RecoveryChangeSet }) {
  const { language } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const result = changeset.validation_result || {};
  const pre = result.pre_scan || {};
  return (
    <div>
      <div className="ta-kv-grid">
        <KeyValue label={label("验证状态", "Validation")} value={<Badge tone={result.valid ? "success" : "danger"}>{result.valid ? "VALID" : result.stale ? "STALE" : "INVALID"}</Badge>} />
        <KeyValue label={label("验证时间", "Validated at")} value={changeset.validated_at || "-"} />
        <KeyValue label="Expected Overlay" value={`v${changeset.expected_overlay_version}`} />
        <KeyValue label={label("应用前硬错误", "Pre-scan hard errors")} value={String(pre.hard_error_count ?? "-")} />
        <KeyValue label={label("应用前结构可疑", "Pre-scan structural")} value={String(pre.structural_suspicion_count ?? "-")} />
        <KeyValue label={label("应用前低置信度", "Pre-scan low confidence")} value={String(pre.low_confidence_count ?? "-")} />
      </div>
      {result.errors?.length ? (
        <div className="ta-callout ta-callout-warning">
          <div>
            <strong>{label("失败检查项", "Failed checks")}</strong>
            <ul>{result.errors.map((error, index) => <li key={index}><Mono>{error}</Mono></li>)}</ul>
          </div>
        </div>
      ) : null}
      {result.warnings?.length ? (
        <div className="ta-callout ta-callout-info">
          <div>
            <strong>{label("警告", "Warnings")}</strong>
            <ul>{result.warnings.map((warning, index) => <li key={index}><Mono>{warning}</Mono></li>)}</ul>
          </div>
        </div>
      ) : null}
      {result.conflicts?.length ? (
        <div className="ta-callout ta-callout-warning">
          <div>
            <strong>{label("冲突 ChangeSet", "Conflicting ChangeSets")}</strong>
            <ul>{result.conflicts.map((conflict, index) => <li key={index}><Mono>{JSON.stringify(conflict)}</Mono></li>)}</ul>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function ResultPanel({ title, record }: { title: string; record: Record<string, unknown> }) {
  const { language } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  if (!record || !Object.keys(record).length) return null;
  const postScan = (record.post_scan || {}) as Record<string, unknown>;
  const lifecycle = (record.anomaly_lifecycle || {}) as Record<string, unknown>;
  return (
    <div className="ta-callout ta-callout-info">
      <div>
        <strong>{title}</strong>
        <div className="ta-kv-grid">
          <KeyValue label="Overlay" value={`v${record.overlay_version_before ?? "?"} → v${record.overlay_version_after ?? "?"}`} />
          <KeyValue label={label("完整性扫描", "Integrity scan")} value={String(postScan.verdict || "-")} />
          <KeyValue label={label("硬错误", "Hard errors")} value={String(postScan.hard_error_count ?? "-")} />
          <KeyValue label={label("新增异常", "New anomalies")} value={String((lifecycle.new as unknown[] | undefined)?.length ?? 0)} />
          <KeyValue label={label("消失异常", "Resolved anomalies")} value={String((lifecycle.resolved as unknown[] | undefined)?.length ?? 0)} />
          <KeyValue label={label("变化异常", "Changed anomalies")} value={String((lifecycle.changed as unknown[] | undefined)?.length ?? 0)} />
        </div>
      </div>
    </div>
  );
}

export function ChangeSetPanel({
  changesets,
  selectedId,
  onSelect,
  detail,
  capability,
  busy,
  message,
  error,
  onValidate,
  onApprove,
  onApply,
  onUndo,
  onReject,
}: {
  changesets: RecoveryChangeSet[];
  selectedId: string;
  onSelect: (changesetId: string) => void;
  detail: RecoveryChangeSet | undefined;
  capability?: RecoveryCapability | null;
  busy: boolean;
  message?: string;
  error?: string;
  onValidate: (changesetId: string) => void;
  onApprove: (changesetId: string, reason: string) => void;
  onApply: (changesetId: string, reason: string) => void;
  onUndo: (changesetId: string, reason: string) => void;
  onReject: (changesetId: string, reason: string) => void;
}) {
  const { language, formatDate } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const [reason, setReason] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [confirmApply, setConfirmApply] = useState(false);
  const [confirmUndo, setConfirmUndo] = useState(false);
  const selected = detail || changesets.find((item) => item.changeset_id === selectedId);
  const previousSelected = useRef(selectedId);

  useEffect(() => {
    if (previousSelected.current === selectedId) return;
    if (!previousSelected.current) {
      previousSelected.current = selectedId;
      return;
    }
    previousSelected.current = selectedId;
    setReviewed(false);
    setConfirmApply(false);
    setConfirmUndo(false);
    setReason("");
  }, [selectedId]);

  const readOnly = isReadOnly(capability);
  const validateAllowed = selected ? canValidateChangeSet(selected) && !readOnly : false;
  const approveAllowed = selected ? canApproveChangeSet(selected, capability) && reviewed : false;
  const applyAllowed = selected ? canApplyChangeSet(selected, capability) && confirmApply : false;
  const undoAllowed = selected ? canUndoChangeSet(selected, capability) && confirmUndo : false;

  return (
    <>
      <Card title={label("Recovery ChangeSet", "Recovery ChangeSets")}>
        {!changesets.length ? (
          <>
            <EmptyState
              title={label("该窗口尚无 ChangeSet", "No ChangeSets for this window")}
              hint={
                readOnly
                  ? label("当前项目只读，不能创建 ChangeSet。", "This project is read-only; ChangeSets cannot be created.")
                  : label("从结构验证通过的建议创建 ChangeSet。", "Create a ChangeSet from a structurally valid suggestion.")
              }
            />
            <div className="ta-callout ta-callout-info">
              <div>
                <strong>{label("执行权限", "Execution permission")}</strong>
                <p>{capability?.reason || label("未获取后端权限状态", "Backend capability unavailable")}</p>
              </div>
              <div className="ta-form-actions">
                <Button variant="danger" disabled title={capability?.reason}>{label("Apply ChangeSet", "Apply ChangeSet")}</Button>
                <Button variant="secondary" disabled title={capability?.reason}>{label("Undo ChangeSet", "Undo ChangeSet")}</Button>
              </div>
            </div>
          </>
        ) : (
          <div className="ta-table-wrap">
            <table className="ta-table">
              <thead><tr><th>ChangeSet</th><th>{label("类型", "Type")}</th><th>{label("状态", "Status")}</th><th>{label("创建", "Created")}</th><th>Overlay</th></tr></thead>
              <tbody>
                {changesets.map((item) => (
                  <tr key={item.changeset_id} className={item.changeset_id === selected?.changeset_id ? "ta-row-active" : ""}>
                    <td><button className="ta-link-button" onClick={() => onSelect(item.changeset_id)}><Mono>{item.changeset_id}</Mono></button></td>
                    <td>{changeTypeLabel(item.change_type, language)}</td>
                    <td><StatusBadge value={item.status} /></td>
                    <td>{formatDate(item.created_at)}</td>
                    <td>v{item.expected_overlay_version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selected ? (
        <>
          <Card
            title={`${label("ChangeSet 详情", "ChangeSet detail")} · ${statusLabel(selected.status, language)}`}
            actions={<StatusBadge value={selected.status} />}
          >
            <div className="ta-kv-grid">
              <KeyValue label="ChangeSet" value={<Mono>{selected.changeset_id}</Mono>} />
              <KeyValue label={label("来源建议", "Suggestion")} value={<Mono>{selected.suggestion_id}</Mono>} />
              <KeyValue label={label("来源任务", "Recovery task")} value={<Mono>{selected.recovery_search_task_id || "-"}</Mono>} />
              <KeyValue label="Window" value={<Mono>{selected.window_id || "-"}</Mono>} />
              <KeyValue label="Snapshot" value={<Mono>{selected.snapshot_id}</Mono>} />
              <KeyValue label="Scan" value={<Mono>{selected.scan_id || "-"}</Mono>} />
              <KeyValue label={label("语义哈希", "Semantic hash")} value={<Mono>{selected.semantic_snapshot_hash}</Mono>} />
              <KeyValue label={label("输入摘要", "Input digest")} value={<Mono>{selected.input_digest}</Mono>} />
              <KeyValue label="Overlay" value={`v${selected.expected_overlay_version}`} />
              <KeyValue label={label("创建时间", "Created")} value={formatDate(selected.created_at)} />
              <KeyValue label={label("验证时间", "Validated")} value={formatDate(selected.validated_at)} />
              <KeyValue label={label("审批时间", "Approved")} value={formatDate(selected.approved_at)} />
            </div>
            {selected.status === "STALE" ? (
              <div className="ta-callout ta-callout-warning">
                {label("ChangeSet 已过期，审批与 Apply 被禁止。必须重新创建。", "This ChangeSet is stale; approval and apply are blocked. Recreate it.")}
              </div>
            ) : null}
            {selected.status === "CONFLICTED" ? (
              <div className="ta-callout ta-callout-warning">
                {label("ChangeSet 存在冲突或验证失败，审批与 Apply 被禁止。", "This ChangeSet is conflicted or invalid; approval and apply are blocked.")}
              </div>
            ) : null}
            {readOnly ? (
              <div className="ta-callout ta-callout-info">
                {label("当前项目只读：验证可查看，审批、Apply、Undo 均禁用。", "Read-only project: validation is visible; approval, apply and undo are disabled.")}
              </div>
            ) : null}
          </Card>

          <Card title={label("Before / After 差异", "Before / After diff")}>
            <ChangeSetDiffViewer changeset={selected} />
          </Card>

          <Card title={label("验证结果", "Validation result")}>
            <ValidationPanel changeset={selected} />
            <div className="ta-form-actions">
              <Button disabled={!validateAllowed || busy} onClick={() => onValidate(selected.changeset_id)}>
                {label("验证 ChangeSet", "Validate ChangeSet")}
              </Button>
              {!validateAllowed && canValidateChangeSet(selected) && readOnly ? (
                <span className="ta-muted">{label("只读项目不能验证写入型变更。", "Read-only project cannot validate a write changeset.")}</span>
              ) : null}
            </div>
          </Card>

          <Card title={label("审批与执行", "Approval and execution")}>
            <label className="ta-inline-check">
              <input type="checkbox" checked={reviewed} onChange={(event) => setReviewed(event.target.checked)} />
              {label(
                "我已检查该 ChangeSet 的完整变更内容，并批准该变更。",
                "I have reviewed the complete ChangeSet and approve this change.",
              )}
            </label>
            <div className="ta-form-inline">
              <label className="ta-field">
                <span className="ta-field-label">{label("原因", "Reason")}</span>
                <input value={reason} onChange={(event) => setReason(event.target.value)} placeholder={label("必填", "Required")} />
              </label>
              <Button disabled={!approveAllowed || busy || !reason.trim()} onClick={() => onApprove(selected.changeset_id, reason)}>
                {label("批准 ChangeSet", "Approve ChangeSet")}
              </Button>
              <Button
                variant="secondary"
                disabled={busy || selected.status === "APPLIED" || selected.status === "UNDONE" || readOnly || !reason.trim()}
                onClick={() => onReject(selected.changeset_id, reason)}
              >
                {label("拒绝", "Reject")}
              </Button>
            </div>
            <div className="ta-divider" />
            <label className="ta-inline-check">
              <input type="checkbox" checked={confirmApply} onChange={(event) => setConfirmApply(event.target.checked)} />
              {label("二次确认：在隔离测试项目 Apply 该 ChangeSet。", "Second confirmation: apply this ChangeSet in the isolated test project.")}
            </label>
            <Button variant="danger" disabled={!applyAllowed || busy || !reason.trim()} onClick={() => onApply(selected.changeset_id, reason)}>
              {label("Apply ChangeSet", "Apply ChangeSet")}
            </Button>
            <div className="ta-divider" />
            <label className="ta-inline-check">
              <input type="checkbox" checked={confirmUndo} onChange={(event) => setConfirmUndo(event.target.checked)} />
              {label("确认 Undo：恢复 Apply 前的完整 overlay。", "Confirm undo: restore the complete overlay from before apply.")}
            </label>
            <Button variant="secondary" disabled={!undoAllowed || busy || !reason.trim()} onClick={() => onUndo(selected.changeset_id, reason)}>
              {label("Undo ChangeSet", "Undo ChangeSet")}
            </Button>
            {!capability?.apply_enabled ? (
              <p className="ta-muted">{label("当前项目不允许 Apply / Undo（后端权限判定）。", "Apply / undo are not allowed by the backend for this project.")}</p>
            ) : null}
          </Card>

          <Card title={label("Apply / Undo 结果", "Apply / undo results")}>
            <ResultPanel title={label("Apply 记录", "Apply record")} record={selected.apply_record} />
            <ResultPanel title={label("Undo 记录", "Undo record")} record={selected.undo_record} />
            {!Object.keys(selected.apply_record || {}).length && !Object.keys(selected.undo_record || {}).length ? (
              <EmptyState title={label("尚未应用", "Not applied yet")} />
            ) : null}
          </Card>

          <RecoveryEventHistory
            title={label("ChangeSet 事件历史", "ChangeSet event history")}
            events={(selected.events || []).map((event) => ({
              from: event.from_status,
              to: event.to_status,
              reason: event.reason,
              at: event.created_at,
              actor: `${event.actor_type}/${event.actor_id}`,
            }))}
          />
        </>
      ) : null}
      {message ? <div className="ta-callout ta-callout-success">{message}</div> : null}
      {error ? <div className="ta-error"><p>{error}</p></div> : null}
    </>
  );
}
