import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { Run } from "../api/types";
import { useI18n } from "../i18n";
import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  ProgressBar,
  StatusBadge,
} from "../components/ui";

export function ProjectTasksPage() {
  const { projectId = "" } = useParams();
  const { language, formatDate, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const runs = useQuery({
    queryKey: ["runs", projectId],
    queryFn: () => api<Run[]>(`/api/projects/${projectId}/runs`),
    enabled: Boolean(projectId),
    retry: false,
  });

  const items = Array.isArray(runs.data) ? runs.data : [];
  const active = items.filter((run) =>
    ["CREATED", "RUNNING", "INTERRUPTED"].includes(run.status),
  ).length;
  const attention = items.filter((run) =>
    ["FAILED", "COMPLETED_WITH_ERRORS", "CANCELLED"].includes(run.status),
  ).length;

  return (
    <>
      <PageHeader
        title={label("审校任务进度", "Audit task progress")}
        subtitle={label(
          "查看项目内审校任务进度，并进入执行监控或质检结果。",
          "Track audit runs in this project and open execution monitor or results.",
        )}
        actions={
          <Link className="ta-button ta-button-secondary" to="/review">
            {label("新建审校", "New audit")}
          </Link>
        }
      />
      <div className="ta-summary-bar">
        <Badge tone={items.length ? "accent" : "neutral"}>
          {label("任务", "Runs")}: {formatNumber(items.length)}
        </Badge>
        <Badge tone={active ? "warning" : "neutral"}>
          {label("进行中", "Active")}: {formatNumber(active)}
        </Badge>
        <Badge tone={attention ? "danger" : "neutral"}>
          {label("需关注", "Needs attention")}: {formatNumber(attention)}
        </Badge>
      </div>
      <Card title={label("任务列表", "Runs")}>
        {runs.isLoading ? (
          <Loading />
        ) : runs.isError ? (
          <ErrorState
            message={label("无法加载审校任务。", "Could not load audit runs.")}
            onRetry={() => runs.refetch()}
          />
        ) : items.length === 0 ? (
          <EmptyState
            title={label("还没有审校任务", "No audit runs yet")}
            hint={label(
              "完成提取与对齐后，可在审校工作台创建审校任务。",
              "After extraction and alignment, create an audit run from the review workbench.",
            )}
            action={
              <Link className="ta-button ta-button-secondary" to="/review">
                {label("前往审校工作台", "Open review workbench")}
              </Link>
            }
          />
        ) : (
          <div className="ta-table-wrap">
            <table className="ta-table ta-project-tasks-table">
              <thead>
                <tr>
                  <th>{label("审校任务", "Audit run")}</th>
                  <th>{label("状态", "Status")}</th>
                  <th>{label("进度", "Progress")}</th>
                  <th>{label("问题", "Issues")}</th>
                  <th>{label("创建时间", "Created")}</th>
                  <th>{label("操作", "Actions")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((run) => {
                  const finished =
                    (run.succeeded_tasks || 0) +
                    (run.partially_completed_tasks || 0) +
                    (run.failed_tasks || 0);
                  const progress = run.task_count
                    ? Math.min(100, (finished / run.task_count) * 100)
                    : 0;
                  return (
                    <tr key={run.run_id}>
                      <td>
                        <Link to={`/runs/${projectId}/${run.run_id}`}>
                          <strong>{run.run_id}</strong>
                        </Link>
                        <br />
                        <small>
                          {run.chapter_id} · {run.model} · {run.prompt_id} v
                          {run.prompt_version}
                        </small>
                      </td>
                      <td>
                        <StatusBadge value={run.status} />
                      </td>
                      <td className="ta-project-task-progress">
                        <ProgressBar value={progress} />
                        <small>
                          {formatNumber(finished)} / {formatNumber(run.task_count || 0)}
                          {run.invalidated_tasks
                            ? ` · ${label("已失效", "invalidated")} ${formatNumber(run.invalidated_tasks)}`
                            : ""}
                        </small>
                      </td>
                      <td>{formatNumber(run.issue_count || 0)}</td>
                      <td>{formatDate(run.created_at)}</td>
                      <td>
                        <div className="ta-row-actions">
                          <Link
                            className="ta-button ta-button-secondary ta-button-compact"
                            to={`/projects/${projectId}/ai-monitor/${run.run_id}`}
                          >
                            {label("执行监控", "Monitor")}
                          </Link>
                          <Link
                            className="ta-button ta-button-ghost ta-button-compact"
                            to={`/projects/${projectId}/results?runId=${run.run_id}`}
                          >
                            {label("质检结果", "Results")}
                          </Link>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
