import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Health, Project, Provider, ReviewBatchSummary } from "../api/types";
import { useI18n } from "../i18n";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, EmptyState, ErrorState, Loading, PageHeader, StatusBadge } from "../components/ui";

export function WorkbenchPage() {
  const { t, formatDate, formatNumber } = useI18n();
  const navigate = useNavigate();
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);
  const health = useQuery({ queryKey: ["health"], queryFn: () => api<Health>("/api/health") });
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/api/projects") });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<Provider[]>("/api/providers") });
  const batches = useQuery({
    queryKey: ["review-batches-all", "workbench"],
    queryFn: () => api<ReviewBatchSummary[]>("/api/review-batches"),
    refetchInterval: 8000,
  });

  if (health.isLoading && !health.data) return <Loading />;
  if (health.isError) {
    return <ErrorState message={t("error.network")} onRetry={() => health.refetch()} />;
  }

  const projectItems = projects.data || [];
  const providerItems = providers.data || [];
  const recent = [...projectItems].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 4);
  const batchItems = batches.data || [];
  const activeBatches = batchItems
    .filter((item) => ["CREATED", "RUNNING"].includes(String(item.phase)))
    .slice(0, 5);
  const failedBatches = batchItems
    .filter((item) =>
      ["FAILED", "INTERRUPTED", "COMPLETED_WITH_ERRORS", "PARTIALLY_COMPLETED"].includes(
        String(item.phase),
      ),
    )
    .slice(0, 5);
  const renderBatchRow = (batch: ReviewBatchSummary) => {
    const runId = batch.run_ids?.[0];
    return (
      <div key={`${batch.project_id}:${batch.batch_id}`} className="ta-list-row">
        <div>
          <strong>{batch.project_name || batch.project_id}</strong>
          <small>
            {batch.batch_id} · {batch.phase || batch.status}
            {batch.task_total
              ? ` · ${formatNumber(batch.task_succeeded || 0)}/${formatNumber(
                  batch.task_total,
                )}`
              : ""}
            {batch.error_summary ? ` · ${batch.error_summary}` : ""}
          </small>
        </div>
        <div className="ta-form-actions">
          <Link to={`/batches/${batch.project_id}/${batch.batch_id}`}>
            {t("nav.review")}
          </Link>
          {runId ? (
            <Link to={`/projects/${batch.project_id}/ai-monitor/${runId}`}>
              AI Monitor
            </Link>
          ) : null}
          {runId && (batch.issue_count || 0) > 0 ? (
            <Link to={`/results/${batch.project_id}/${runId}`}>Results</Link>
          ) : null}
        </div>
      </div>
    );
  };

  return (
    <>
      <PageHeader
        title={t("workbench.title")}
        subtitle={t("workbench.subtitle")}
        actions={
          <Button onClick={() => navigate("/projects")}>{t("workbench.newProject")}</Button>
        }
      />

      {providerItems.length === 0 ? (
        <div className="ta-callout ta-callout-warning">
          <div>
            <strong>{t("workbench.providerMissing")}</strong>
          </div>
          <Button variant="secondary" onClick={() => navigate("/providers")}>
            {t("workbench.setupProvider")}
          </Button>
        </div>
      ) : null}

      <div className="ta-quick-grid">
        <Link className="ta-quick-action" to="/projects">
          <span className="ta-quick-icon">▣</span>
          <strong>{t("workbench.newProject")}</strong>
          <small>{t("projects.subtitle")}</small>
        </Link>
        <Link className="ta-quick-action" to="/review">
          <span className="ta-quick-icon">◇</span>
          <strong>{t("nav.review")}</strong>
          <small>{t("review.subtitle")}</small>
        </Link>
        <Link className="ta-quick-action" to="/providers">
          <span className="ta-quick-icon">⌘</span>
          <strong>{t("workbench.configureAI")}</strong>
          <small>{t("providers.subtitle")}</small>
        </Link>
        <Link className="ta-quick-action" to="/reports">
          <span className="ta-quick-icon">◈</span>
          <strong>{t("workbench.viewReports")}</strong>
          <small>{t("reports.subtitle")}</small>
        </Link>
      </div>

      <div className="ta-two-column">
        <Card
          title={t("nav.review")}
          actions={<Link to="/tasks">{t("nav.review")}</Link>}
        >
          {activeBatches.length === 0 && failedBatches.length === 0 ? (
            <EmptyState
              title={t("workbench.noProjects")}
              hint={t("review.subtitle")}
              action={<Button onClick={() => navigate("/review")}>{t("nav.review")}</Button>}
            />
          ) : (
            <div className="ta-list">
              {activeBatches.map(renderBatchRow)}
              {failedBatches.map(renderBatchRow)}
            </div>
          )}
        </Card>

        <Card title={t("workbench.recentProjects")} actions={<Link to="/projects">{t("nav.projects")}</Link>}>
          {projects.isLoading ? <Loading /> : null}
          {!projects.isLoading && recent.length === 0 ? (
            <EmptyState
              title={t("workbench.noProjects")}
              hint={t("workbench.noProjectsHint")}
              action={<Button onClick={() => navigate("/projects")}>{t("workbench.newProject")}</Button>}
            />
          ) : null}
          <div className="ta-list">
            {recent.map((project) => (
              <button
                key={project.project_id}
                className="ta-list-row ta-list-button"
                onClick={() => {
                  setCurrentProjectId(project.project_id);
                  navigate(`/projects/${project.project_id}`);
                }}
              >
                <div>
                  <strong>{project.name}</strong>
                  <small>{project.project_id} · {formatDate(project.updated_at)}</small>
                </div>
                <StatusBadge value={project.status} />
              </button>
            ))}
          </div>
        </Card>

        <Card title={t("workbench.systemHealth")}>
          <div className="ta-kv-list">
            <div className="ta-kv"><span>{t("topbar.service")}</span><Badge tone={health.data?.status === "ok" ? "success" : "danger"}>{health.data?.status || "—"}</Badge></div>
            <div className="ta-kv"><span>{t("workbench.database")}</span><strong>{health.data?.app_db_ready ? t("common.yes") : t("common.no")}</strong></div>
            <div className="ta-kv"><span>{t("workbench.dataset")}</span><strong>{health.data?.report_dataset_configured ? t("common.yes") : t("common.no")}</strong></div>
            <div className="ta-kv"><span>{t("workbench.projectCount")}</span><strong>{formatNumber(health.data?.project_count ?? 0)}</strong></div>
          </div>
          <div className="ta-divider" />
          <div className="ta-kv-list">
            <div className="ta-kv"><span>{t("nav.providers")}</span><Badge tone={providerItems.length ? "success" : "warning"}>{providerItems.length ? t("workbench.providerReady") : t("workbench.providerMissing")}</Badge></div>
          </div>
        </Card>
      </div>
    </>
  );
}
