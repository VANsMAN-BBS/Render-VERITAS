import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { Project, Provider } from "../api/types";
import { useI18n } from "../i18n";
import { CONCURRENCY_OPTIONS, DEFAULT_CONCURRENCY, MAX_CONCURRENCY } from "../concurrency";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Loading, PageHeader } from "../components/ui";

type AlignmentGroup = {
  chapter_id: string;
  source_chapter_ids: string[];
  target_chapter_ids: string[];
  relation?: string;
  status?: string;
};

export function ReviewPage() {
  const { language, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const storedProjectId = useAppStore((state) => state.currentProjectId);
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/api/projects") });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<Provider[]>("/api/providers") });
  const prompts = useQuery({ queryKey: ["prompts"], queryFn: () => api<any[]>("/api/prompts") });
  const [projectId, setProjectId] = useState(searchParams.get("project") || storedProjectId || "");
  const [providerId, setProviderId] = useState("");
  const [allChapters, setAllChapters] = useState(true);
  const [selectedChapters, setSelectedChapters] = useState<string[]>([]);
  const [promptId, setPromptId] = useState("translation_audit.chapter_audit");
  const [promptVersion, setPromptVersion] = useState("1.1.0");
  const [concurrency, setConcurrency] = useState(DEFAULT_CONCURRENCY);

  useEffect(() => {
    if (!projectId && projects.data?.length) setProjectId(projects.data[0].project_id);
  }, [projectId, projects.data]);
  useEffect(() => {
    if (!providerId && providers.data?.length) setProviderId(providers.data[0].provider_id);
  }, [providerId, providers.data]);
  useEffect(() => {
    if (prompts.data?.length) {
      const auditVersions = prompts.data
        .filter((item) => item.prompt_id === "translation_audit.chapter_audit")
        .sort((a, b) => String(a.version).localeCompare(String(b.version), undefined, { numeric: true }));
      const audit = auditVersions[auditVersions.length - 1] || prompts.data[0];
      setPromptId(audit.prompt_id);
      setPromptVersion(audit.version);
    }
  }, [prompts.data]);
  useEffect(() => {
    if (projectId) setCurrentProjectId(projectId);
    setSelectedChapters([]);
    setAllChapters(true);
  }, [projectId, setCurrentProjectId]);

  const alignment = useQuery({
    queryKey: ["alignment-chapters", projectId],
    queryFn: () => api<{ groups: AlignmentGroup[] }>(`/api/projects/${projectId}/alignment/chapters`),
    enabled: Boolean(projectId),
    retry: false,
    staleTime: 0,
    refetchOnMount: "always",
  });
  const eligible = useMemo(
    () => (alignment.data?.groups || []).filter((group) => group.source_chapter_ids?.length === 1 && group.target_chapter_ids?.length === 1),
    [alignment.data?.groups],
  );
  const selectedProvider = providers.data?.find((item) => item.provider_id === providerId);
  const chapterIds = allChapters ? null : selectedChapters;
  const estimateChapterIds = useMemo(
    () =>
      (allChapters ? eligible : eligible.filter((group) => selectedChapters.includes(group.chapter_id)))
        .map((group) => group.chapter_id),
    [allChapters, eligible, selectedChapters],
  );
  const estimates = useQuery({
    queryKey: [
      "review-estimates",
      projectId,
      promptId,
      promptVersion,
      estimateChapterIds.join(","),
    ],
    queryFn: () =>
      api<any>(`/api/projects/${projectId}/review-batches/estimate`, {
        method: "POST",
        body: JSON.stringify({
          chapter_ids: estimateChapterIds,
          prompt_id: promptId,
          prompt_version: promptVersion,
          max_task_tokens: 12000,
        }),
      }),
    enabled: Boolean(projectId && estimateChapterIds.length),
    staleTime: 5000,
    retry: false,
  });
  const create = useMutation({
    mutationFn: () =>
      api<any>(`/api/projects/${projectId}/review-batches`, {
        method: "POST",
        body: JSON.stringify({
          provider_id: providerId,
          chapter_ids: chapterIds,
          prompt_id: promptId,
          prompt_version: promptVersion,
          max_task_tokens: 12000,
          concurrency,
        }),
      }),
    onSuccess: (batch) => navigate(`/batches/${projectId}/${batch.batch_id}`),
  });

  if (projects.isLoading || providers.isLoading) return <Loading />;
  const noProject = !projects.data?.length;
  const noProvider = !providers.data?.length;
  const noAlignment = alignment.isError || (!alignment.isLoading && eligible.length === 0);
  const canCreate = Boolean(projectId && providerId && !noProvider && !noAlignment && !create.isPending);

  return (
    <>
      <PageHeader
        title={label("开始审校", "Start review")}
        subtitle={label("确认项目、服务商和章节范围，然后创建一个审校任务。", "Confirm the project, provider and chapter scope, then create one review task.")}
      />
      {noProject ? (
        <EmptyState
          title={label("还没有项目", "No project yet")}
          hint={label("先创建项目并导入原文和译文。", "Create a project and import source/target files first.")}
          action={<Link className="ta-button ta-button-primary" to="/projects">{label("创建项目", "Create project")}</Link>}
        />
      ) : (
        <div className="ta-review-layout">
          <Card title={label("审校范围", "Review scope")}>
            <div className="ta-form">
              <Field label={label("项目", "Project")}>
                <select value={projectId} onChange={(event) => setProjectId(event.target.value)}>
                  {(projects.data || []).map((project) => <option key={project.project_id} value={project.project_id}>{project.name}</option>)}
                </select>
              </Field>
              <Field label={label("服务商", "Provider")} hint={noProvider ? label("请先在 AI 服务商页面配置", "Configure a provider first") : undefined}>
                <select value={providerId} onChange={(event) => setProviderId(event.target.value)} disabled={noProvider}>
                  {(providers.data || []).map((provider) => <option key={provider.provider_id} value={provider.provider_id}>{provider.name} · {provider.model}</option>)}
                </select>
              </Field>
              <Field
                label={label("审校并发", "Audit concurrency")}
                hint={label("默认 4，可选 1–8。实际并发还受 Provider 限制。", "Default 4; selectable from 1–8. Actual concurrency is also provider-limited.")}
              >
                <select value={concurrency} onChange={(event) => setConcurrency(Number(event.target.value))}>
                  {CONCURRENCY_OPTIONS.map((value) => (
                    <option key={value} value={value}>
                      {value}{value === DEFAULT_CONCURRENCY ? label("（默认）", " (default)") : ""}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            {noProvider ? (
              <div className="ta-callout ta-callout-warning">
                <span>{label("尚未配置 AI 服务商。", "No AI provider is configured.")}</span>
                <Link to="/providers">{label("配置服务商", "Configure provider")}</Link>
              </div>
            ) : null}
            {selectedProvider && !selectedProvider.has_api_key ? (
              <div className="ta-callout ta-callout-warning">
                <span>{label("当前服务商尚未保存 API Key。", "The selected provider has no API key.")}</span>
                <Link to="/providers">{label("配置服务商", "Configure provider")}</Link>
              </div>
            ) : null}
            {noAlignment ? (
              <div className="ta-callout ta-callout-warning">
                <span>{label("该项目尚未完成章节对齐。", "Chapter alignment has not been completed for this project.")}</span>
                <Link to={`/projects/${projectId}/alignment`}>{label("前往对齐校准", "Open alignment calibration")}</Link>
              </div>
            ) : null}
            <div className="ta-form-actions">
              <label className="ta-check-row"><input type="checkbox" checked={allChapters} onChange={(event) => { setAllChapters(event.target.checked); if (event.target.checked) setSelectedChapters([]); }} /> {label("全书", "Whole book")}</label>
              <Badge tone="neutral">{label("可审校章节", "Eligible chapters")}: {formatNumber(eligible.length)}</Badge>
            </div>
            {!allChapters ? (
              <div className="ta-select-list">
                {eligible.map((group) => (
                  <label key={group.chapter_id} className="ta-select-row">
                    <input
                      type="checkbox"
                      checked={selectedChapters.includes(group.chapter_id)}
                      onChange={() => setSelectedChapters((current) => current.includes(group.chapter_id) ? current.filter((item) => item !== group.chapter_id) : [...current, group.chapter_id])}
                    />
                    <strong>{group.chapter_id}</strong>
                    <span>{group.source_chapter_ids.join(",")} → {group.target_chapter_ids.join(",")}</span>
                    <Badge tone="neutral">{group.relation || "—"}</Badge>
                  </label>
                ))}
              </div>
            ) : null}
            <div className="ta-callout ta-callout-info">
              {label("将审校 ", "Will review ")}
              <strong>{formatNumber(allChapters ? eligible.length : selectedChapters.length)}</strong>
              {label(" 个章节，系统会自动拆分任务。", " chapter(s); tasks are split automatically.")}
            </div>
            <details>
              <summary>{label("高级设置", "Advanced settings")}</summary>
              <Field label={label("审校 Prompt", "Audit prompt")}>
                <select
                  value={`${promptId}@${promptVersion}`}
                  onChange={(event) => {
                    const [id, version] = event.target.value.split("@");
                    setPromptId(id);
                    setPromptVersion(version);
                  }}
                >
                  {(prompts.data || []).map((prompt) => <option key={`${prompt.prompt_id}@${prompt.version}`} value={`${prompt.prompt_id}@${prompt.version}`}>{prompt.name} v{prompt.version}</option>)}
                </select>
              </Field>
            </details>
            {create.error ? <ErrorState message={(create.error as Error).message} /> : null}
            <div className="ta-form-actions">
              <Button disabled={!canCreate || (!allChapters && selectedChapters.length === 0)} onClick={() => create.mutate()}>
                {create.isPending ? label("创建中…", "Creating…") : label("创建审校任务", "Create review task")}
              </Button>
            </div>
          </Card>
          <Card title={label("流程", "Workflow")}>
            <ol className="ta-workflow-steps">
              <li className={projectId ? "done" : ""}>{label("确认项目与文件", "Confirm project and files")}</li>
              <li className={eligible.length ? "done" : ""}>{label("确认章节对齐", "Confirm chapter alignment")}</li>
              <li className={providerId ? "done" : ""}>{label("确认服务商", "Confirm provider")}</li>
              <li>{label("创建审校任务", "Create review task")}</li>
              <li>{label("查看进度与结果", "View progress and results")}</li>
            </ol>
            <div className="ta-plan-summary">
              <div className="ta-kv"><span>{label("Task 总数", "Tasks")}</span><strong>{estimates.isLoading ? "…" : formatNumber(estimates.data?.task_count || 0)}</strong></div>
              <div className="ta-kv"><span>{label("章节数", "Chapters")}</span><strong>{formatNumber(estimates.data?.chapter_count || 0)}</strong></div>
              <div className="ta-kv"><span>{label("预计输入 Token", "Estimated input tokens")}</span><strong>{formatNumber(estimates.data?.estimated_input_tokens || 0)}</strong></div>
              <div className="ta-kv"><span>{label("最大输出 Token", "Max output tokens")}</span><strong>{formatNumber(selectedProvider?.max_output_tokens || 0)}</strong></div>
              <div className="ta-kv"><span>{label("审校并发", "Audit concurrency")}</span><strong>{concurrency} / {MAX_CONCURRENCY}</strong></div>
            </div>
            <small className="ta-muted">
              {label("实际请求数等于 Task 数；并发数超过 Provider 限制时，Provider 仍可能限流或返回 429。", "Actual requests equal the task count; a provider may still rate-limit or return 429 above its own limit.")}
            </small>
          </Card>
        </div>
      )}
    </>
  );
}
