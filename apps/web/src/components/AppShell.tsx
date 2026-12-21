import { useQuery } from "@tanstack/react-query";
import { NavLink, Outlet, matchPath, useLocation, useNavigate } from "react-router-dom";
import type { ReactNode } from "react";
import { api } from "../api/client";
import type { Health, Project, Provider, Run } from "../api/types";
import { useI18n } from "../i18n";
import { statusLabel } from "../i18n/status";
import { useAppStore } from "../store/appStore";
import { PRODUCT_VERSION } from "../version";
import { Badge, Loading } from "./ui";
import { ProjectNav } from "./ProjectNav";

const secondaryNav = [
  { to: "/reports", key: "nav.reports", icon: "◈" },
  { to: "/providers", key: "nav.providers", icon: "⌘" },
  { to: "/logs", key: "nav.logs", icon: "☰" },
];

export function AppShell({ children }: { children?: ReactNode }) {
  const { t, language, setLanguage } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const navItems: {
    to: string;
    icon: string;
    end?: boolean;
    key?: string;
    label?: string;
  }[] = [
    { to: "/", key: "nav.workbench", icon: "▦", end: true },
    { to: "/projects", key: "nav.projects", icon: "▣" },
    {
      to: "/tasks",
      label: language === "zh-CN" ? "审校任务" : "Review tasks",
      icon: "◇",
    },
    { to: "/settings", key: "nav.settings", icon: "⚙" },
  ];
  const { currentProjectId, lastRunId, lastRunProjectId } = useAppStore();
  const health = useQuery({ queryKey: ["health"], queryFn: () => api<Health>("/api/health"), retry: 1 });
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/api/projects") });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<Provider[]>("/api/providers") });
  const currentProject = projects.data?.find((item) => item.project_id === currentProjectId);
  const currentRun = useQuery({
    queryKey: ["run", currentProjectId, lastRunId],
    queryFn: () => api<Run>(`/api/projects/${currentProjectId}/runs/${lastRunId}`),
    enabled: Boolean(
      currentProjectId &&
        lastRunId &&
        lastRunProjectId === currentProjectId,
    ),
    retry: false,
  });
  const online = health.data?.status === "ok";
  const runBelongsToProject = Boolean(lastRunId && lastRunProjectId === currentProjectId);
  const projectMatch =
    matchPath({ path: "/projects/:projectId", end: false }, location.pathname) ||
    matchPath("/results/:projectId/:runId", location.pathname) ||
    matchPath("/runs/:projectId/:runId", location.pathname) ||
    matchPath("/batches/:projectId/:batchId", location.pathname);
  const navProjectId = projectMatch?.params.projectId || "";
  const navProject = projects.data?.find((item) => item.project_id === navProjectId);
  const headerProject = navProject || currentProject;
  const providerStatusText = providers.data?.length
    ? t("workbench.providerReady")
    : t("workbench.providerMissing");

  return (
    <div className="ta-app-shell">
      <aside className="ta-sidebar">
        <div className="ta-brand">
          <span className="ta-brand-mark">TA</span>
          <div>
            <strong>{t("common.appName")}</strong>
            <small>{t("common.appSubtitle")}</small>
          </div>
        </div>
        <nav>
          {navItems.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => isActive ? "active" : ""}>
              <span className="ta-nav-icon">{item.icon}</span>
              <span>{item.label ?? t(item.key ?? "")}</span>
            </NavLink>
          ))}
        </nav>
        <nav className="ta-nav-secondary">
          {secondaryNav.map((item) => (
            <NavLink key={item.to} to={item.to} className={({ isActive }) => isActive ? "active" : ""}>
              <span className="ta-nav-icon">{item.icon}</span>
              <span>{t(item.key)}</span>
            </NavLink>
          ))}
        </nav>
        <div className="ta-sidebar-footer">
          <Badge tone={online ? "success" : "danger"}>{online ? t("topbar.online") : t("topbar.offline")}</Badge>
          <small>{PRODUCT_VERSION}</small>
        </div>
      </aside>
      <div className="ta-workspace">
        <header className="ta-topbar" data-language={language}>
          <div className="ta-topbar-context">
            <div>
              <small>{t("topbar.currentProject")}</small>
              <strong title={headerProject?.name || undefined}>
                {headerProject?.name || t("topbar.noProject")}
              </strong>
            </div>
            <div>
              <small>{t("topbar.currentRun")}</small>
              <strong title={currentRun.data?.status || undefined}>
                {currentRun.data?.status
                  ? statusLabel(currentRun.data.status, language)
                  : runBelongsToProject
                    ? lastRunId
                    : t("topbar.noRun")}
              </strong>
            </div>
          </div>
          <div className="ta-topbar-middle" data-testid="topbar-middle">
            {navProjectId ? <ProjectNav projectId={navProjectId} /> : null}
          </div>
          <div className="ta-topbar-actions">
            <Badge
              tone={providers.data?.length ? "success" : "warning"}
              title={providerStatusText}
            >
              <span className="ta-topbar-provider-dot" aria-hidden="true" />
              <span className="ta-topbar-provider-text">{providerStatusText}</span>
            </Badge>
      <button className="ta-language" onClick={() => setLanguage(language === "zh-CN" ? "en-US" : "zh-CN")}>
        {language === "zh-CN" ? t("common.english") : t("common.chinese")}
      </button>
            <button className="ta-icon-button" onClick={() => navigate("/settings")} aria-label={t("nav.settings")}>⚙</button>
          </div>
        </header>
        <main className="ta-content">
          {health.isLoading && !health.data ? <Loading /> : (children ?? <Outlet />)}
        </main>
      </div>
    </div>
  );
}
