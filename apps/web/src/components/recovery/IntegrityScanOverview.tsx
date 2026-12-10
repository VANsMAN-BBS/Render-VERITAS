import type { RecoveryAnomaly, ScanRecord, WindowListResponse } from "../../api/types";
import { Badge, Card, EmptyState, KeyValue, Mono, StatusBadge } from "../ui";
import { useI18n } from "../../i18n";

export function IntegrityScanOverview({
  scans,
  selectedScanId,
  onSelect,
  anomalies,
  windows,
  onExport,
  exportDisabled,
}: {
  scans: ScanRecord[];
  selectedScanId: string;
  onSelect: (scanId: string) => void;
  anomalies: RecoveryAnomaly[];
  windows: WindowListResponse | undefined;
  onExport: () => void;
  exportDisabled: boolean;
}) {
  const { language, formatDate, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const selected = scans.find((scan) => scan.scan_id === selectedScanId) || scans[0];

  if (!scans.length) {
    return (
      <Card title={label("完整性扫描", "Integrity scans")}>
        <EmptyState
          title={label("尚无扫描记录", "No integrity scans yet")}
          hint={label("Phase B 扫描导入后，这里会显示扫描与异常窗口。", "Import a Phase B scan to browse scans and anomaly windows.")}
        />
      </Card>
    );
  }

  const counts = anomalies.reduce<Record<string, number>>((acc, anomaly) => {
    acc[anomaly.classification] = (acc[anomaly.classification] || 0) + 1;
    return acc;
  }, {});
  const hard = counts.HARD_INTEGRITY_ERROR || 0;
  const structural = counts.STRUCTURAL_SUSPICION || 0;
  const low = counts.LOW_CONFIDENCE || 0;
  const expected = counts.EXPECTED_UNRESOLVED || 0;

  return (
    <Card
      title={label("完整性扫描", "Integrity scans")}
      actions={
        <>
          <select value={selected?.scan_id || ""} onChange={(event) => onSelect(event.target.value)} aria-label={label("选择扫描", "Select scan")}>
            {scans.map((scan) => (
              <option key={scan.scan_id} value={scan.scan_id}>{scan.scan_id} · {scan.scan_status}</option>
            ))}
          </select>
          <button className="ta-button ta-button-secondary" disabled={exportDisabled} onClick={onExport}>
            {label("导出扫描结果", "Export scan")}
          </button>
        </>
      }
    >
      {selected ? (
        <>
          <div className="ta-summary-bar">
            <Badge tone={hard ? "danger" : "neutral"}>{label("硬错误", "Hard errors")} {formatNumber(hard)}</Badge>
            <Badge tone={structural ? "warning" : "neutral"}>{label("结构可疑", "Structural")} {formatNumber(structural)}</Badge>
            <Badge tone={low ? "accent" : "neutral"}>{label("低置信度", "Low confidence")} {formatNumber(low)}</Badge>
            <Badge tone="neutral">{label("预期未解决", "Expected unresolved")} {formatNumber(expected)}</Badge>
            <Badge tone="accent">{label("异常窗口", "Windows")} {formatNumber(windows?.total || selected.window_count || 0)}</Badge>
          </div>
          <div className="ta-kv-grid">
            <KeyValue label="Scan ID" value={<Mono>{selected.scan_id}</Mono>} />
            <KeyValue label="Snapshot" value={<Mono>{selected.snapshot_id}</Mono>} />
            <KeyValue label={label("状态", "Status")} value={<StatusBadge value={selected.scan_status} />} />
            <KeyValue label={label("扫描时间", "Scanned")} value={formatDate(selected.created_at)} />
            <KeyValue label={label("语义哈希", "Semantic hash")} value={<Mono>{selected.semantic_snapshot_hash}</Mono>} />
            <KeyValue label={label("输入摘要", "Input digest")} value={<Mono>{selected.input_digest}</Mono>} />
            <KeyValue label="Overlay" value={`v${selected.overlay_version}`} />
            <KeyValue label={label("提取集", "Extraction set")} value={<Mono>{selected.extraction_set_id}</Mono>} />
            <KeyValue label="Source EXV" value={<Mono>{selected.source_extraction_version_id}</Mono>} />
            <KeyValue label="Target EXV" value={<Mono>{selected.target_extraction_version_id}</Mono>} />
          </div>
          {selected.validity && !selected.validity.valid ? (
            <div className="ta-callout ta-callout-warning">
              {label("扫描输入已过期：", "Scan input is stale: ")}
              {selected.validity.differences.join(", ")}
            </div>
          ) : null}
          <p className="ta-muted">
            {label(
              "EXPECTED_UNRESOLVED 是预期未解决记录，不计为实际错误。",
              "EXPECTED_UNRESOLVED records are expected and are never counted as actual errors.",
            )}
          </p>
        </>
      ) : null}
    </Card>
  );
}
