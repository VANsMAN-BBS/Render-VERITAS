import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../api/client";
import type {
  Provider,
  ProviderModel,
  ProviderPreset,
  ProviderPresets,
  ProviderTestResult,
  ProviderUsage,
} from "../api/types";
import { errorMessageKey, useI18n } from "../i18n";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Loading, PageHeader } from "../components/ui";

interface FormState {
  name: string;
  provider_kind: string;
  protocol: string;
  base_url: string;
  model: string;
  api_key: string;
  temperature: number;
  top_p: number | null;
  max_output_tokens: number;
  timeout_seconds: number;
  input_cost_per_million: number | null;
  output_cost_per_million: number | null;
}

function formFromPreset(preset: ProviderPreset): FormState {
  const first = preset.models[0]?.model_id || "";
  return {
    name: preset.name,
    provider_kind: preset.provider_kind,
    protocol: preset.default_protocol,
    base_url: preset.base_url,
    model: first,
    api_key: "",
    temperature: 0.2,
    top_p: null,
    max_output_tokens: 4096,
    timeout_seconds: 180,
    input_cost_per_million: null,
    output_cost_per_million: null,
  };
}

function formFromProvider(provider: Provider): FormState {
  return {
    name: provider.name,
    provider_kind: provider.provider_kind || "CUSTOM_OPENAI",
    protocol: provider.protocol || "OPENAI_CHAT",
    base_url: provider.base_url,
    model: provider.model,
    api_key: "",
    temperature: provider.temperature,
    top_p: provider.top_p ?? null,
    max_output_tokens: provider.max_output_tokens,
    timeout_seconds: provider.timeout_seconds,
    input_cost_per_million: provider.input_cost_per_million ?? null,
    output_cost_per_million: provider.output_cost_per_million ?? null,
  };
}

function messageFor(error: unknown, t: (key: string) => string): string {
  if (error instanceof ApiError) return `${t(errorMessageKey(error.code))} (${error.code})`;
  return error instanceof Error ? error.message : t("error.generic");
}

export function ProvidersPage() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const presetsQuery = useQuery({ queryKey: ["provider-presets"], queryFn: () => api<ProviderPresets>("/api/providers/presets") });
  const providersQuery = useQuery({ queryKey: ["providers"], queryFn: () => api<Provider[]>("/api/providers") });
  const [selectedPresetId, setSelectedPresetId] = useState("OPENCODE_GO");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [advanced, setAdvanced] = useState(false);
  const [models, setModels] = useState<ProviderModel[]>([]);
  const [modelSource, setModelSource] = useState("");
  const [modelWarning, setModelWarning] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<ProviderTestResult | null>(null);
  const [usage, setUsage] = useState<ProviderUsage | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const presets = presetsQuery.data?.presets || [];
  const selectedPreset = useMemo(
    () => presets.find((item) => item.preset_id === selectedPresetId) || presets[0],
    [presets, selectedPresetId],
  );

  useEffect(() => {
    if (!form && selectedPreset) setForm(formFromPreset(selectedPreset));
  }, [form, selectedPreset]);
  useEffect(() => {
    if (selectedPreset && !editingId) {
      setModels(selectedPreset.models || []);
      setModelSource(selectedPreset.models?.length ? "CATALOG" : "");
    }
  }, [selectedPreset, editingId]);

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (!form) throw new Error(t("error.provider_config"));
      const payload = {
        ...form,
        api_key: form.api_key || undefined,
        top_p: form.top_p,
        input_cost_per_million: form.input_cost_per_million,
        output_cost_per_million: form.output_cost_per_million,
      };
      if (editingId) {
        return api<Provider>(`/api/providers/${editingId}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
      }
      return api<Provider>("/api/providers", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    },
    onSuccess: async (provider) => {
      setEditingId(provider.provider_id);
      setForm((current) => (current ? { ...current, api_key: "" } : current));
      setTestResult(null);
      setActionError(null);
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
    },
    onError: (error) => setActionError(messageFor(error, t)),
  });

  const deleteMutation = useMutation({
    mutationFn: (providerId: string) => api(`/api/providers/${providerId}`, { method: "DELETE" }),
    onSuccess: async () => {
      setEditingId(null);
      setForm(selectedPreset ? formFromPreset(selectedPreset) : null);
      setModels([]);
      setUsage(null);
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
    },
    onError: (error) => setActionError(messageFor(error, t)),
  });

  const testMutation = useMutation({
    mutationFn: () => api<ProviderTestResult>(`/api/providers/${editingId}/test`, { method: "POST", body: "{}" }),
    onSuccess: (result) => {
      setTestResult(result);
      setActionError(null);
      queryClient.invalidateQueries({ queryKey: ["providers"] });
    },
    onError: (error) => {
      setTestResult(null);
      setActionError(messageFor(error, t));
    },
  });

  const discoverMutation = useMutation({
    mutationFn: () => api<{ models: ProviderModel[]; source: string; warning?: string | null }>(`/api/providers/${editingId}/models`),
    onSuccess: (data) => {
      setModels(data.models || []);
      setModelSource(data.source);
      setModelWarning(data.warning || null);
      setActionError(null);
    },
    onError: (error) => setActionError(messageFor(error, t)),
  });

  const usageMutation = useMutation({
    mutationFn: () => api<ProviderUsage>(`/api/providers/${editingId}/usage`),
    onSuccess: (data) => {
      setUsage(data);
      setActionError(null);
    },
    onError: (error) => setActionError(messageFor(error, t)),
  });

  const selectPreset = (preset: ProviderPreset) => {
    setSelectedPresetId(preset.preset_id);
    setEditingId(null);
    setForm(formFromPreset(preset));
    setModels(preset.models || []);
    setModelSource(preset.models?.length ? "CATALOG" : "");
    setModelWarning(null);
    setTestResult(null);
    setUsage(null);
    setActionError(null);
  };

  const editProvider = (provider: Provider) => {
    setEditingId(provider.provider_id);
    setForm(formFromProvider(provider));
    setSelectedPresetId(
      presets.find((item) => item.provider_kind === provider.provider_kind)?.preset_id ||
        selectedPresetId,
    );
    setModels([]);
    setModelSource("");
    setTestResult(null);
    setUsage(null);
    setActionError(null);
  };

  if (presetsQuery.isLoading || providersQuery.isLoading) return <Loading />;
  if (presetsQuery.isError) return <ErrorState message={messageFor(presetsQuery.error, t)} onRetry={() => presetsQuery.refetch()} />;

  return (
    <>
      <PageHeader title={t("providers.title")} subtitle={t("providers.subtitle")} />
      <div className="ta-provider-layout">
        <aside className="ta-provider-sidebar">
          <Card title={t("providers.presets")}>
            <div className="ta-provider-list">
              {presets.map((preset) => (
                <button
                  key={preset.preset_id}
                  className={`ta-provider-item ${selectedPresetId === preset.preset_id && !editingId ? "active" : ""}`}
                  onClick={() => selectPreset(preset)}
                >
                  <strong>{preset.name}</strong>
                  <small>{preset.default_protocol}</small>
                </button>
              ))}
            </div>
          </Card>
          <Card title={t("providers.savedProviders")}>
            {providersQuery.data?.length ? (
              <div className="ta-provider-list">
                {providersQuery.data.map((provider) => (
                  <button
                    key={provider.provider_id}
                    className={`ta-provider-item ${editingId === provider.provider_id ? "active" : ""}`}
                    onClick={() => editProvider(provider)}
                  >
                    <strong>{provider.name}</strong>
                    <small>{provider.model}</small>
                    <Badge tone={provider.has_api_key ? "success" : "warning"}>
                      {provider.has_api_key ? t("providers.apiKeySaved") : t("providers.apiKey")}
                    </Badge>
                  </button>
                ))}
              </div>
            ) : (
              <EmptyState title={t("providers.noProviders")} hint={t("providers.noProvidersHint")} />
            )}
          </Card>
        </aside>

        <section className="ta-provider-main">
          {selectedPreset ? (
            <Card title={editingId ? t("providers.selectProvider") : selectedPreset.name}>
              <div className="ta-callout ta-callout-info">
                <div>
                  <strong>{selectedPreset.name}</strong>
                  <p>{selectedPreset.description}</p>
                  {selectedPreset.preset_id === "OPENCODE_GO" ? <p>{t("providers.openCodeGoNote")}</p> : null}
                </div>
                {selectedPreset.docs_url ? <a href={selectedPreset.docs_url} target="_blank" rel="noreferrer">{t("providers.docs")}</a> : null}
              </div>
              <form
                className="ta-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  saveMutation.mutate();
                }}
              >
                <div className="ta-form-grid">
                  <Field label={t("providers.name")} required>
                    <input value={form?.name || ""} onChange={(event) => setForm((current) => current ? { ...current, name: event.target.value } : current)} required />
                  </Field>
                  <Field label={t("providers.protocol")} hint={t("providers.protocolHelp")}>
                    <select
                      value={form?.protocol || ""}
                      onChange={(event) => setForm((current) => current ? { ...current, protocol: event.target.value } : current)}
                    >
                      {selectedPreset.protocols.map((protocol) => <option key={protocol} value={protocol}>{protocol}</option>)}
                    </select>
                  </Field>
                  <Field label={t("providers.baseUrl")} required>
                    <input value={form?.base_url || ""} onChange={(event) => setForm((current) => current ? { ...current, base_url: event.target.value } : current)} required />
                  </Field>
                  <Field label={t("providers.model")} required>
                    <input value={form?.model || ""} onChange={(event) => setForm((current) => current ? { ...current, model: event.target.value } : current)} required />
                  </Field>
                  <Field label={t("providers.apiKey")} hint={t("providers.apiKeyHint")}>
                    <input
                      type="password"
                      autoComplete="new-password"
                      placeholder={editingId && providersQuery.data?.find((p) => p.provider_id === editingId)?.has_api_key ? t("providers.apiKeyReplace") : t("providers.apiKeyPlaceholder")}
                      value={form?.api_key || ""}
                      onChange={(event) => setForm((current) => current ? { ...current, api_key: event.target.value } : current)}
                    />
                  </Field>
                </div>
                {editingId && providersQuery.data?.find((provider) => provider.provider_id === editingId)?.has_api_key ? (
                  <div className="ta-success-line"><Badge tone="success">{t("providers.apiKeySaved")}</Badge> <span>{t("providers.keyNotReturned")}</span></div>
                ) : null}
                <div className="ta-form-actions">
                  <Button type="submit" disabled={saveMutation.isPending || !form?.name || !form?.base_url || !form?.model || (!editingId && !form?.api_key)}>
                    {saveMutation.isPending ? t("providers.saving") : t("providers.saveProvider")}
                  </Button>
                  <Button
                    variant="secondary"
                    disabled={!editingId || testMutation.isPending}
                    onClick={() => testMutation.mutate()}
                  >
                    {testMutation.isPending ? t("providers.testing") : t("providers.testConnection")}
                  </Button>
                  <Button
                    variant="secondary"
                    disabled={!editingId || discoverMutation.isPending}
                    onClick={() => discoverMutation.mutate()}
                  >
                    {discoverMutation.isPending ? t("providers.discovering") : t("providers.discoverModels")}
                  </Button>
                  {form?.provider_kind === "OPENCODE_GO" && editingId ? (
                    <Button variant="ghost" disabled={usageMutation.isPending} onClick={() => usageMutation.mutate()}>
                      {t("providers.usage")}
                    </Button>
                  ) : null}
                  {editingId ? (
                    <Button
                      variant="danger"
                      onClick={() => {
                        if (window.confirm(t("providers.deleteConfirm"))) deleteMutation.mutate(editingId);
                      }}
                    >
                      {t("providers.deleteProvider")}
                    </Button>
                  ) : null}
                </div>
              </form>

              {testResult ? (
                <div className="ta-callout ta-callout-success">
                  <div>
                    <strong>{t("providers.connectionSuccess")}</strong>
                    <p>{testResult.message} · {testResult.model || "—"} · {testResult.latency_ms ? `${Math.round(testResult.latency_ms)} ms` : ""}</p>
                  </div>
                </div>
              ) : null}
              {actionError ? <ErrorState message={actionError} /> : null}

              <div className="ta-section-heading">
                <h3>{t("providers.modelDiscovery")}</h3>
                {modelSource ? <Badge tone="neutral">{t("providers.modelSource")}: {modelSource}</Badge> : null}
              </div>
              {modelWarning ? <div className="ta-callout ta-callout-warning"><span>{modelWarning}</span></div> : null}
              {models.length ? (
                <div className="ta-model-grid">
                  {models.map((model) => (
                    <button
                      key={model.model_id}
                      type="button"
                      className={`ta-model-card ${form?.model === model.model_id ? "active" : ""}`}
                      onClick={() => setForm((current) => current ? { ...current, model: model.model_id } : current)}
                    >
                      <strong>{model.display_name || model.model_id}</strong>
                      <small>{model.model_id}</small>
                      {model.context_window ? <small>context {model.context_window}</small> : null}
                      {model.limitations?.length ? <small>{model.limitations[0]}</small> : null}
                    </button>
                  ))}
                </div>
              ) : null}
              {usage ? (
                <div className="ta-kv-list">
                  {Object.entries(usage.usage).map(([name, meter]) => (
                    <div className="ta-kv" key={name}><span>{name}</span><strong>{meter.percent}% · {meter.status}</strong></div>
                  ))}
                </div>
              ) : null}

              <details className="ta-advanced" open={advanced} onToggle={(event) => setAdvanced((event.target as HTMLDetailsElement).open)}>
                <summary>{t("providers.advanced")}</summary>
                <div className="ta-form-grid">
                  <Field label={t("providers.temperature")}>
                    <input type="number" step="0.1" min="0" max="2" value={form?.temperature ?? 0.2} onChange={(event) => setForm((current) => current ? { ...current, temperature: Number(event.target.value) } : current)} />
                  </Field>
                  <Field label={t("providers.topP")}>
                    <input type="number" step="0.05" min="0" max="1" value={form?.top_p ?? ""} onChange={(event) => setForm((current) => current ? { ...current, top_p: event.target.value === "" ? null : Number(event.target.value) } : current)} />
                  </Field>
                  <Field label={t("providers.maxTokens")}>
                    <input type="number" min="1" value={form?.max_output_tokens ?? 4096} onChange={(event) => setForm((current) => current ? { ...current, max_output_tokens: Number(event.target.value) } : current)} />
                  </Field>
                  <Field label={t("providers.timeout")}>
                    <input type="number" min="1" value={form?.timeout_seconds ?? 180} onChange={(event) => setForm((current) => current ? { ...current, timeout_seconds: Number(event.target.value) } : current)} />
                  </Field>
                  <Field label={t("providers.inputCost")}>
                    <input type="number" min="0" step="0.0001" value={form?.input_cost_per_million ?? ""} onChange={(event) => setForm((current) => current ? { ...current, input_cost_per_million: event.target.value === "" ? null : Number(event.target.value) } : current)} />
                  </Field>
                  <Field label={t("providers.outputCost")}>
                    <input type="number" min="0" step="0.0001" value={form?.output_cost_per_million ?? ""} onChange={(event) => setForm((current) => current ? { ...current, output_cost_per_million: event.target.value === "" ? null : Number(event.target.value) } : current)} />
                  </Field>
                </div>
              </details>

              {selectedPreset.limitations.length ? (
                <div className="ta-muted-list">
                  {selectedPreset.limitations.map((item) => <small key={item}>{item}</small>)}
                </div>
              ) : null}
              <small className="ta-muted">{t("providers.catalogVersion")}: {selectedPreset.catalog_version}</small>
            </Card>
          ) : <EmptyState title={t("providers.noProviders")} hint={t("providers.noProvidersHint")} />}
        </section>
      </div>
    </>
  );
}
