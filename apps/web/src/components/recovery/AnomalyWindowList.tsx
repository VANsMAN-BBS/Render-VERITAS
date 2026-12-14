import { useMemo, useState } from "react";
import type { AnomalyWindow } from "../../api/types";
import { Badge, Card, EmptyState, Mono, StatusBadge } from "../ui";
import { useI18n } from "../../i18n";
import { anomalyClassificationLabel, anomalyTypeLabel, statusLabel } from "../../i18n/status";

export function AnomalyWindowList({
  windows,
  selectedWindowId,
  onSelect,
}: {
  windows: AnomalyWindow[];
  selectedWindowId: string;
  onSelect: (windowId: string) => void;
}) {
  const { language, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const [chapter, setChapter] = useState("");
  const [classification, setClassification] = useState("");
  const [lifecycle, setLifecycle] = useState("");
  const [staleOnly, setStaleOnly] = useState(false);

  const chapters = useMemo(
    () => [...new Set(windows.map((item) => item.chapter_id || "").filter(Boolean))].sort(),
    [windows],
  );
  const classifications = useMemo(
    () => [...new Set(windows.map((item) => item.classification))].sort(),
    [windows],
  );
  const statuses = useMemo(
    () => [...new Set(windows.map((item) => item.lifecycle_status))].sort(),
    [windows],
  );
  const filtered = windows.filter((item) => {
    if (chapter && item.chapter_id !== chapter) return false;
    if (classification && item.classification !== classification) return false;
    if (lifecycle && item.lifecycle_status !== lifecycle) return false;
    if (staleOnly && item.validity?.valid !== false) return false;
    return true;
  });

  return (
    <Card title={label("异常窗口", "Anomaly windows")}>
      <div className="ta-form-inline">
        <label className="ta-field">
          <span className="ta-field-label">{label("章节", "Chapter")}</span>
          <select value={chapter} onChange={(event) => setChapter(event.target.value)}>
            <option value="">{label("全部", "All")}</option>
            {chapters.map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        <label className="ta-field">
          <span className="ta-field-label">{label("异常类型", "Classification")}</span>
          <select value={classification} onChange={(event) => setClassification(event.target.value)}>
            <option value="">{label("全部", "All")}</option>
            {classifications.map((value) => <option key={value} value={value} title={value}>{anomalyClassificationLabel(value, language)}</option>)}
          </select>
        </label>
        <label className="ta-field">
          <span className="ta-field-label">{label("生命周期", "Lifecycle")}</span>
          <select value={lifecycle} onChange={(event) => setLifecycle(event.target.value)}>
            <option value="">{label("全部", "All")}</option>
            {statuses.map((value) => <option key={value} value={value} title={value}>{statusLabel(value, language)}</option>)}
          </select>
        </label>
        <label className="ta-inline-check">
          <input type="checkbox" checked={staleOnly} onChange={(event) => setStaleOnly(event.target.checked)} />
          {label("仅显示过期", "Stale only")}
        </label>
      </div>
      {!filtered.length ? (
        <EmptyState title={label("没有匹配的异常窗口", "No matching anomaly windows")} />
      ) : (
        <div className="ta-table-wrap">
          <table className="ta-table">
            <thead>
              <tr>
                <th>{label("窗口", "Window")}</th>
                <th>{label("章节", "Chapter")}</th>
                <th>{label("类型", "Type")}</th>
                <th>{label("成员", "Members")}</th>
                <th>{label("生命周期", "Lifecycle")}</th>
                <th>{label("人工保护", "Manual")}</th>
                <th>{label("状态", "Status")}</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((item) => (
                <tr key={item.window_id} className={item.window_id === selectedWindowId ? "ta-row-active" : ""}>
                  <td>
                    <button className="ta-link-button" onClick={() => onSelect(item.window_id)}>
                      <Mono>{item.window_id}</Mono>
                    </button>
                  </td>
                  <td>{item.chapter_id || label("未知", "Unknown")}</td>
                  <td>{anomalyTypeLabel(item.primary_anomaly_type, language)}</td>
                  <td>{formatNumber(item.member_anomaly_ids.length)}</td>
                  <td><StatusBadge value={item.lifecycle_status} /></td>
                  <td>{item.protected_manual_relations.length ? <Badge tone="warning">{item.protected_manual_relations.length}</Badge> : label("无", "None")}</td>
                  <td>
                    {item.validity?.valid === false ? <Badge tone="danger">{label("已过期", "Stale")}</Badge> : <Badge tone="success">{label("有效", "Valid")}</Badge>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
