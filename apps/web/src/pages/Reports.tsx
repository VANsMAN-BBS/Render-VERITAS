import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { api, download } from "../api/client";
import type { Project, Run } from "../api/types";
import { useI18n } from "../i18n";
import { useAppStore } from "../store/appStore";
import { Button, Card, EmptyState, ErrorState, Loading, PageHeader, StatusBadge } from "../components/ui";

export function ReportsPage() {
  const { t, formatDate } = useI18n();
  const params = useParams();
  const routeProjectId = params.projectId || "";
  const storedProjectId = useAppStore((state) => state.currentProjectId);
  const [projectId, setProjectId] = useState(routeProjectId || storedProjectId || "");
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/api/projects") });
  useEffect(() => {
    if (routeProjectId) setProjectId(routeProjectId);
  }, [routeProjectId]);
  const runs = useQuery({
    queryKey: ["runs", projectId],
    queryFn: () => api<Run[]>(`/api/projects/${projectId}/runs`),
    enabled: Boolean(projectId),
    retry: false,
  });
  useEffect(() => {
    if (!projectId && projects.data?.length) setProjectId(projects.data[0].project_id);
  }, [projectId, projects.data]);
  if (projects.isLoading) return <Loading />;
  const items = Array.isArray(runs.data) ? runs.data : [];
  return (
    <>
      <PageHeader title={t("reports.title")} subtitle={t("reports.subtitle")} />
      <Card title={t("reports.runs")}>
        <div className="ta-form-inline">
          {routeProjectId ? null : (
            <label className="ta-field">
              <span className="ta-field-label">{t("reports.selectProject")}</span>
              <select
                value={projectId}
                onChange={(event) => setProjectId(event.target.value)}
              >
                {(projects.data || []).map((project) => (
                  <option key={project.project_id} value={project.project_id}>
                    {project.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <Button variant="secondary" onClick={() => runs.refetch()}>{t("common.refresh")}</Button>
        </div>
        {runs.isError ? <ErrorState message={t("error.run_not_found")} onRetry={() => runs.refetch()} /> : null}
        {!runs.isLoading && items.length === 0 ? <EmptyState title={t("reports.noRuns")} /> : null}
        {items.length ? (
          <div className="ta-table-wrap">
            <table className="ta-table ta-report-table">
              <colgroup>
                <col className="ta-col-run" />
                <col className="ta-col-status" />
                <col className="ta-col-issues" />
                <col className="ta-col-created" />
                <col className="ta-col-actions" />
              </colgroup>
              <thead><tr><th>{t("nav.review")}</th><th>{t("common.status")}</th><th>{t("results.issues")}</th><th>{t("projects.createdAt")}</th><th>{t("common.actions")}</th></tr></thead>
              <tbody>
                {items.map((run) => (
                  <tr key={run.run_id}>
                    <td><code className="ta-mono">{run.run_id}</code><br /><small>{run.chapter_id} · {run.model}</small></td>
                    <td><StatusBadge value={run.status} /></td>
                    <td>{run.issue_count}</td>
                    <td>{formatDate(run.created_at)}</td>
                    <td>
                      <div className="ta-row-actions">
                        <Link className="ta-button ta-button-secondary" to={`/projects/${projectId}/results?runId=${run.run_id}`}>{t("reports.openReport")}</Link>
                        <Button variant="ghost" onClick={() => download(`/api/projects/${projectId}/runs/${run.run_id}/report/json`, `${run.run_id}_report.json`)}>{t("results.exportJson")}</Button>
                        <Button variant="ghost" onClick={() => download(`/api/projects/${projectId}/runs/${run.run_id}/report/md`, `${run.run_id}_report.md`)}>{t("results.exportMarkdown")}</Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </Card>
    </>
  );
}
