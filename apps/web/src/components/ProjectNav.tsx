import { Link, useLocation } from "react-router-dom";
import { useI18n } from "../i18n";

export function ProjectNav({ projectId }: { projectId: string }) {
  const { t } = useI18n();
  const location = useLocation();
  const path = location.pathname;
  const base = `/projects/${projectId}`;
  const items = [
    {
      key: "tasks",
      to: `${base}/tasks`,
      label: t("projectNav.tasks"),
      active:
        path === `${base}/tasks` ||
        path.startsWith(`${base}/tasks/`) ||
        path.startsWith(`/runs/${projectId}/`) ||
        path.startsWith(`/batches/${projectId}/`),
    },
    {
      key: "monitor",
      to: `${base}/ai-monitor`,
      label: t("projectNav.monitor"),
      active: path === `${base}/ai-monitor` || path.startsWith(`${base}/ai-monitor/`),
    },
    {
      key: "reader",
      to: `${base}/alignment`,
      label: t("projectNav.reader"),
      active: path === `${base}/alignment` || path.startsWith(`${base}/alignment/`),
    },
    {
      key: "results",
      to: `${base}/results`,
      label: t("projectNav.results"),
      active:
        path === `${base}/results` ||
        path.startsWith(`${base}/results/`) ||
        path.startsWith(`/results/${projectId}/`),
    },
    {
      key: "reports",
      to: `${base}/reports`,
      label: t("projectNav.reports"),
      active: path === `${base}/reports` || path.startsWith(`${base}/reports/`),
    },
  ];

  return (
    <nav
      className="ta-topbar-project"
      aria-label={t("projectNav.label")}
      data-testid="project-nav"
    >
      {items.map((item) => (
        <Link
          key={item.key}
          to={item.to}
          data-nav={item.key}
          title={item.label}
          className={`ta-topbar-project-link ${item.active ? "active" : ""}`}
          aria-current={item.active ? "page" : undefined}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
