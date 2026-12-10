import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Project } from "../api/types";
import { useI18n } from "../i18n";
import { useAppStore } from "../store/appStore";
import { Button, Card, EmptyState, ErrorState, Field, Loading, PageHeader, StatusBadge } from "../components/ui";

export function ProjectsPage() {
  const { t, formatDate } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);
  const [showCreate, setShowCreate] = useState(false);
  const [name, setName] = useState("");
  const [sourceLanguage, setSourceLanguage] = useState("en");
  const [targetLanguage, setTargetLanguage] = useState("zh-CN");
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/api/projects") });
  const createProject = useMutation({
    mutationFn: () =>
      api<Project>("/api/projects", {
        method: "POST",
        body: JSON.stringify({ name, source_language: sourceLanguage, target_language: targetLanguage }),
      }),
    onSuccess: async (project) => {
      setCurrentProjectId(project.project_id);
      setName("");
      setShowCreate(false);
      await queryClient.invalidateQueries({ queryKey: ["projects"] });
      navigate(`/projects/${project.project_id}`);
    },
  });
  const deleteProject = useMutation({
    mutationFn: (projectId: string) => api(`/api/projects/${projectId}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
  });

  if (projects.isLoading) return <Loading />;
  if (projects.isError) {
    return <ErrorState message={t("error.network")} onRetry={() => projects.refetch()} />;
  }
  const items = projects.data || [];

  return (
    <>
      <PageHeader
        title={t("projects.title")}
        subtitle={t("projects.subtitle")}
        actions={<Button onClick={() => setShowCreate((value) => !value)}>{t("projects.create")}</Button>}
      />
      {showCreate ? (
        <Card title={t("projects.create")}>
          <form
            className="ta-form ta-form-inline"
            onSubmit={(event) => {
              event.preventDefault();
              if (name.trim()) createProject.mutate();
            }}
          >
            <Field label={t("projects.name")} required>
              <input value={name} onChange={(event) => setName(event.target.value)} required />
            </Field>
            <Field label={t("projects.sourceLanguage")}>
              <input value={sourceLanguage} onChange={(event) => setSourceLanguage(event.target.value)} />
            </Field>
            <Field label={t("projects.targetLanguage")}>
              <input value={targetLanguage} onChange={(event) => setTargetLanguage(event.target.value)} />
            </Field>
            <div className="ta-form-actions">
              <Button type="submit" disabled={createProject.isPending || !name.trim()}>
                {createProject.isPending ? t("projects.creating") : t("projects.createAction")}
              </Button>
              <Button variant="ghost" onClick={() => setShowCreate(false)}>{t("common.cancel")}</Button>
            </div>
          </form>
          {createProject.error ? <ErrorState message={(createProject.error as Error).message} /> : null}
        </Card>
      ) : null}

      {items.length === 0 ? (
        <EmptyState
          title={t("projects.empty")}
          hint={t("projects.emptyHint")}
          action={<Button onClick={() => setShowCreate(true)}>{t("projects.create")}</Button>}
        />
      ) : (
        <div className="ta-card-grid">
          {items.map((project) => {
            const files = new Set(project.files.map((file) => file.side));
            return (
              <article key={project.project_id} className="ta-project-card">
                <div className="ta-project-card-head">
                  <div>
                    <strong>{project.name}</strong>
                    <small>{project.project_id}</small>
                  </div>
                  <StatusBadge value={project.status} />
                </div>
                <div className="ta-project-meta">
                  <span>{files.has("source") ? t("project.imported") : t("project.missing")} · {t("project.sourceFile")}</span>
                  <span>{files.has("target") ? t("project.imported") : t("project.missing")} · {t("project.targetFile")}</span>
                  <span>{t("projects.createdAt")}: {formatDate(project.created_at)}</span>
                </div>
                <div className="ta-project-card-actions">
                  <Link
                    className="ta-button ta-button-primary"
                    to={`/projects/${project.project_id}`}
                    onClick={() => setCurrentProjectId(project.project_id)}
                  >
                    {t("projects.open")}
                  </Link>
                  <Button
                    variant="danger"
                    onClick={() => {
                      if (window.confirm(t("projects.deleteConfirm"))) deleteProject.mutate(project.project_id);
                    }}
                  >
                    {t("projects.delete")}
                  </Button>
                </div>
              </article>
            );
          })}
        </div>
      )}
      {deleteProject.error ? <ErrorState message={(deleteProject.error as Error).message} /> : null}
    </>
  );
}
