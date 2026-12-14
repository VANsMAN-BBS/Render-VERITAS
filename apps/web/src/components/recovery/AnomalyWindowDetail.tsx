import { useState } from "react";
import type { AlignmentViewResponse, AnomalyWindow, RecoveryLifecycleEvent } from "../../api/types";
import { Badge, Button, Card, EmptyState, Field, KeyValue, Mono, StatusBadge } from "../ui";
import { useI18n } from "../../i18n";
import { anomalyClassificationLabel, anomalyTypeLabel, statusLabel } from "../../i18n/status";
import { AlignmentContextViewer } from "./AlignmentContextViewer";
import { RecoveryEventHistory } from "./RecoveryEventHistory";

export function AnomalyWindowDetail({
  window,
  alignmentView,
  history,
  writeEnabled,
  busy,
  onTransition,
}: {
  window: AnomalyWindow;
  alignmentView: AlignmentViewResponse | undefined;
  history: RecoveryLifecycleEvent[];
  writeEnabled: boolean;
  busy: boolean;
  onTransition: (status: string, reason: string) => void;
}) {
  const { language, formatDate } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const [status, setStatus] = useState("OPEN");
  const [reason, setReason] = useState("");

  return (
    <>
      <Card title={label("异常摘要", "Anomaly summary")}>
        <div className="ta-kv-grid">
          <KeyValue label="Window" value={<Mono>{window.window_id}</Mono>} />
          <KeyValue label="Scan" value={<Mono>{window.scan_id}</Mono>} />
          <KeyValue label={label("章节", "Chapter")} value={window.chapter_id || "-"} />
          <KeyValue label={label("异常类型", "Anomaly type")} value={anomalyTypeLabel(window.primary_anomaly_type, language)} />
          <KeyValue label={label("分类", "Classification")} value={<Badge tone="warning" title={window.classification}>{anomalyClassificationLabel(window.classification, language)}</Badge>} />
          <KeyValue label={label("生命周期", "Lifecycle")} value={<StatusBadge value={window.lifecycle_status} />} />
          <KeyValue label={label("成员异常", "Member anomalies")} value={window.member_anomaly_ids.length} />
          <KeyValue label={label("人工保护关系", "Protected manual relations")} value={window.protected_manual_relations.length} />
          <KeyValue label={label("Source 范围", "Source range")} value={`${window.source_paragraph_range.min_ordinal ?? "-"} – ${window.source_paragraph_range.max_ordinal ?? "-"}`} />
          <KeyValue label={label("Target 范围", "Target range")} value={`${window.target_paragraph_range.min_ordinal ?? "-"} – ${window.target_paragraph_range.max_ordinal ?? "-"}`} />
          <KeyValue label={label("创建时间", "Created")} value={formatDate(window.created_at)} />
          <KeyValue label={label("最后更新", "Updated")} value={formatDate(window.updated_at)} />
        </div>
        <div className="ta-divider" />
        <strong>{label("关联关系", "Related relations")}</strong>
        <div className="ta-inline-badges">
          {window.related_alignment_ids.map((id) => <Mono key={id}>{id}</Mono>)}
        </div>
        <div className="ta-divider" />
        <strong>{label("成员异常证据", "Member anomaly evidence")}</strong>
        <div className="ta-list">
          {window.anomalies.map((anomaly) => (
            <div className="ta-list-row" key={anomaly.anomaly_id}>
              <div>
                <Mono>{anomaly.anomaly_id}</Mono>
                <small>{anomalyTypeLabel(anomaly.anomaly_type, language)} · {anomalyClassificationLabel(anomaly.classification, language)} · {label("置信度", "confidence")} {Math.round((anomaly.confidence || 0) * 100)}%</small>
              </div>
              {anomaly.manual_protected ? <Badge tone="warning">{label("人工保护", "Manual protected")}</Badge> : null}
            </div>
          ))}
        </div>
        {window.validity && !window.validity.valid ? (
          <div className="ta-callout ta-callout-warning">
            {label("窗口已过期：", "Window is stale: ")}{window.validity.differences.join(", ")}
          </div>
        ) : null}
        {!writeEnabled ? (
          <div className="ta-callout ta-callout-info">
            {label("当前项目为只读，生命周期变更已禁用。", "This project is read-only; lifecycle changes are disabled.")}
          </div>
        ) : (
          <div className="ta-form-inline">
            <Field label={label("目标状态", "Target status")}>
              <select value={status} onChange={(event) => setStatus(event.target.value)}>
                {["OPEN", "DEFERRED", "DISMISSED", "CONFIRMED", "RESOLVED"].map((value) => <option key={value} value={value} title={value}>{statusLabel(value, language)}</option>)}
              </select>
            </Field>
            <Field label={label("原因", "Reason")}>
              <input value={reason} onChange={(event) => setReason(event.target.value)} placeholder={label("必填", "Required")} />
            </Field>
            <Button disabled={busy || !reason.trim()} onClick={() => onTransition(status, reason)}>
              {label("更新生命周期", "Update lifecycle")}
            </Button>
          </div>
        )}
      </Card>
      {alignmentView ? (
        <AlignmentContextViewer
          view={alignmentView}
          highlightAlignmentIds={window.related_alignment_ids}
          protectedManualIds={window.protected_manual_relations}
        />
      ) : (
        <Card title={label("Source / Target 上下文", "Source / Target context")}>
          <EmptyState title={label("仍在加载章节上下文", "Loading chapter context")} />
        </Card>
      )}
      <RecoveryEventHistory
        title={label("生命周期历史", "Lifecycle history")}
        events={history.map((event) => ({
          from: event.from_status,
          to: event.to_status,
          reason: event.reason,
          at: event.created_at,
          actor: `${event.actor_type}/${event.actor_id}`,
        }))}
      />
    </>
  );
}
