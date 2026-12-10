import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { Project, ReviewBatchSummary } from "../api/types";
import { useI18n } from "../i18n";
import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  StatusBadge,
} from "../components/ui";

const PHASES = [
  "CREATED",
  "RUNNING",
  "INTERRUPTED",
  "COMPLETED",
  "COMPLETED_WITH_ERRORS",
  "PARTIALLY_COMPLETED",
  "FAILED",
  "CANCELLED",
];

export function ReviewTasksPage() {
  const { language, formatNumber, formatDate } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const [searchParams] = useSearchParams();
  const [projectId, setProjectId] = useState(searchParams.get("project") || "");
  const [phase, setPhase] = useState(searchParams.get("phase") || "");

  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<Project[]>("/api/projects"),
  });
  const batches = useQuery({
    queryKey: ["review-batches-all", projectId, phase],
    queryFn: () =>
      api<ReviewBatchSummary[]>(
        `/api/review-batches?${new URLSearchParams({
          ...(projectId ? { project_id: projectId } : {}),
          ...(phase ? { phase } : {}),
        }).toString()}`,
      ),
    refetchInterval: 8000,
  });

  const grouped = useMemo(() => {
    const items = batches.data || [];
    const active = items.filter((item) =>
      ["CREATED", "RUNNING"].includes(String(item.phase)),
    );
    const attention = items.filter((item) =>
      ["FAILED", "INTERRUPTED", "COMPLETED_WITH_ERRORS", "PARTIALLY_COMPLETED"].includes(
        String(item.phase),
      ),
    );
    const done = items.filter((item) =>
      ["COMPLETED", "CANCELLED"].includes(String(item.phase)),
    );
    return { active, attention, done };
  }, [batches.data]);

  if (batches.isLoading && !batches.data) return <Loading />;
  if (batches.isError) {
    return (
      <ErrorState
        message={label("无法加载审校任务", "Could not load review tasks")}
        onRetry={() => batches.refetch()}
      />
    );
  }

  const renderRows = (items: ReviewBatchSummary[]) => (
    <div className="ta-table-wrap">
      <table className="ta-table">
        <thead>
          <tr>
            <th>{label("项目", "Project")}</th>
            <th>{label("Batch", "Batch")}</th>
            <th>{label("状态", "Status")}</th>
            <th>{label("章节", "Chapters")}</th>
            <th>{label("任务 成功/部分/失败/总数", "Tasks ok/partial/failed/total")}</th>
            <th>{label("问题", "Issues")}</th>
            <th>{label("创建时间", "Created")}</th>
            <th>{label("错误摘要", "Error summary")}</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={`${item.project_id}:${item.batch_id}`}>
              <td>{item.project_name || item.project_id}</td>
              <td>
                <Link to={`/batches/${item.project_id}/${item.batch_id}`}>
                  {item.batch_id}
                </Link>
              </td>
              <td>
                <StatusBadge value={item.phase || item.status} />
              </td>
              <td>{formatNumber(item.run_count || 0)}</td>
              <td>
                {formatNumber(item.task_succeeded || 0)} /{" "}
                {formatNumber(item.task_partially_completed || 0)} /{" "}
                {formatNumber(item.task_failed || 0)} /{" "}
                {formatNumber(item.task_total || 0)}
              </td>
              <td>{formatNumber(item.issue_count || 0)}</td>
              <td>{item.created_at ? formatDate(item.created_at) : "—"}</td>
              <td>
                {item.error_summary ? (
                  <span className="ta-danger-text">{item.error_summary}</span>
                ) : (
                  "—"
                )}
              </td>
              <td>
                <Link to={`/batches/${item.project_id}/${item.batch_id}`}>
                  {label("详情", "Detail")}
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );

  return (
    <>
      <PageHeader
        title={label("审校任务", "Review tasks")}
        subtitle={label(
          "跨项目查看排队、运行、完成、部分完成、失败和中断的 Batch。",
          "All batches across projects: queued, running, done, partial, failed and interrupted.",
        )}
        actions={
          <Link className="ta-button" to="/review">
            {label("新建审校", "New review")}
          </Link>
        }
      />

      <div className="ta-summary-bar">
        <label className="ta-muted">
          {label("项目", "Project")}{" "}
          <select value={projectId} onChange={(event) => setProjectId(event.target.value)}>
            <option value="">{label("全部项目", "All projects")}</option>
            {(projects.data || []).map((project) => (
              <option key={project.project_id} value={project.project_id}>
                {project.name}
              </option>
            ))}
          </select>
        </label>
        <label className="ta-muted">
          {label("状态", "Status")}{" "}
          <select value={phase} onChange={(event) => setPhase(event.target.value)}>
            <option value="">{label("全部状态", "All statuses")}</option>
            {PHASES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
        <Badge tone={grouped.active.length ? "success" : "neutral"}>
          {label("进行中", "Active")}: {formatNumber(grouped.active.length)}
        </Badge>
        <Badge tone={grouped.attention.length ? "warning" : "neutral"}>
          {label("需关注", "Needs attention")}: {formatNumber(grouped.attention.length)}
        </Badge>
      </div>

      <Card title={label("进行中", "Active")}>
        {grouped.active.length === 0 ? (
          <EmptyState title={label("当前没有运行中的任务", "No active review tasks")} />
        ) : (
          renderRows(grouped.active)
        )}
      </Card>

      <Card title={label("需要关注", "Needs attention")}>
        {grouped.attention.length === 0 ? (
          <EmptyState title={label("没有失败或部分完成的任务", "No failed or partial tasks")} />
        ) : (
          renderRows(grouped.attention)
        )}
      </Card>

      <Card title={label("最近完成与取消", "Recently completed and cancelled")}>
        {grouped.done.length === 0 ? (
          <EmptyState title={label("暂无历史任务", "No finished tasks")} />
        ) : (
          renderRows(grouped.done)
        )}
      </Card>
    </>
  );
}
