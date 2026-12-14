import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Health } from "../api/types";
import { useI18n } from "../i18n";
import { statusLabel } from "../i18n/status";
import { useAppStore } from "../store/appStore";
import { PRODUCT_VERSION } from "../version";
import { Badge, Button, Card, Loading, PageHeader } from "../components/ui";

export function SettingsPage() {
  const { t, language, setLanguage } = useI18n();
  const resetOnboarding = useAppStore((state) => state.setOnboardingComplete);
  const health = useQuery({ queryKey: ["health"], queryFn: () => api<Health>("/api/health") });
  if (health.isLoading) return <Loading />;
  return (
    <>
      <PageHeader title={t("settings.title")} subtitle={t("settings.subtitle")} />
      <div className="ta-two-column">
        <Card title={t("common.language")}>
          <p className="ta-muted">{t("settings.languageHelp")}</p>
          <div className="ta-segmented">
            <button className={language === "zh-CN" ? "active" : ""} onClick={() => setLanguage("zh-CN")}>{t("common.chinese")}</button>
            <button className={language === "en-US" ? "active" : ""} onClick={() => setLanguage("en-US")}>{t("common.english")}</button>
          </div>
        </Card>
        <Card title={t("settings.storage")}>
          <div className="ta-kv-list">
            <div className="ta-kv"><span>{t("settings.dataDir")}</span><Badge tone={health.data?.data_dir_writable ? "success" : "danger"}>{health.data?.data_dir_writable ? t("common.yes") : t("common.no")}</Badge></div>
            <div className="ta-kv"><span>{t("settings.reportDataset")}</span><Badge tone={health.data?.report_dataset_configured ? "success" : "warning"}>{health.data?.report_dataset_configured ? t("common.yes") : t("common.no")}</Badge></div>
            <div className="ta-kv"><span>{t("workbench.database")}</span><Badge tone={health.data?.app_db_ready ? "success" : "danger"}>{health.data?.app_db_ready ? t("common.yes") : t("common.no")}</Badge></div>
          </div>
        </Card>
      </div>
      <div className="ta-two-column">
        <Card title={t("settings.security")}>
          <p>{t("settings.securityText")}</p>
        </Card>
        <Card title={t("settings.onboarding")}>
          <p className="ta-muted">{t("onboarding.providerHelp")}</p>
          <Button variant="secondary" onClick={() => { resetOnboarding(false); }}>{t("settings.resetOnboarding")}</Button>
        </Card>
      </div>
      <Card title={t("settings.about")}>
        <div className="ta-kv-list">
          <div className="ta-kv"><span>{t("settings.version")}</span><strong>{PRODUCT_VERSION}</strong></div>
          <div className="ta-kv"><span>{t("topbar.service")}</span><strong>{statusLabel(health.data?.status, language)}</strong></div>
        </div>
      </Card>
    </>
  );
}
