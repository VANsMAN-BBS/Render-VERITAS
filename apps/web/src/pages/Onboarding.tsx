import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Provider } from "../api/types";
import { useI18n } from "../i18n";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, PageHeader } from "../components/ui";

export function OnboardingPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const complete = useAppStore((state) => state.setOnboardingComplete);
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<Provider[]>("/api/providers") });
  const hasProvider = Boolean(providers.data?.length);

  return (
    <>
      <PageHeader
        title={t("onboarding.title")}
        subtitle={t("onboarding.welcome")}
        actions={
          <Button
            variant="secondary"
            onClick={() => {
              complete(true);
              navigate("/");
            }}
          >
            {t("onboarding.skip")}
          </Button>
        }
      />
      <div className="ta-onboarding-grid">
        <Card title={t("onboarding.stepProvider")}>
          <p>{t("onboarding.providerHelp")}</p>
          <Link className="ta-button ta-button-primary" to="/providers">{t("onboarding.start")}</Link>
        </Card>
        <Card title={t("onboarding.stepKey")}>
          <div className="ta-kv"><span>{t("providers.apiKey")}</span><Badge tone={hasProvider ? "success" : "warning"}>{hasProvider ? t("providers.apiKeySaved") : t("project.missing")}</Badge></div>
          <p className="ta-muted">{t("providers.keyNotReturned")}</p>
        </Card>
        <Card title={t("onboarding.stepModel")}>
          <p className="ta-muted">{t("providers.modelDiscovery")}</p>
          <Link to="/providers">{t("providers.discoverModels")}</Link>
        </Card>
        <Card title={t("onboarding.stepTest")}>
          <p className="ta-muted">{t("providers.testConnection")}</p>
          <Link to="/providers">{t("providers.testConnection")}</Link>
        </Card>
      </div>
      <Card title={t("onboarding.stepFinish")}>
        <div className="ta-form-actions">
          <Button
            disabled={!hasProvider}
            onClick={() => {
              complete(true);
              navigate("/");
            }}
          >
            {hasProvider ? t("onboarding.completed") : t("onboarding.stepProvider")}
          </Button>
          <Button variant="ghost" onClick={() => { complete(true); navigate("/projects"); }}>{t("onboarding.skip")}</Button>
        </div>
      </Card>
    </>
  );
}
