import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, upload } from "../api/client";
import type { ChapterSummary, ExtractionResponse, FileRecord, Project, Provider, ReviewBatchSummary } from "../api/types";
import { useI18n } from "../i18n";
import { CONCURRENCY_OPTIONS, DEFAULT_CONCURRENCY, MAX_CONCURRENCY } from "../concurrency";
import { statusLabel, structureTypeLabel } from "../i18n/status";
import { useAppStore } from "../store/appStore";
import { Badge, Button, Card, EmptyState, ErrorState, Field, KeyValue, Loading, Mono, PageHeader, ProgressBar, StatusBadge } from "../components/ui";

const ENCODINGS = ["", "utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "cp1252", "gb18030"];

function FileCard({ file }: { file: FileRecord }) {
  const { t, formatNumber } = useI18n();
  return (
    <Card title={file.side === "source" ? t("project.sourceFile") : t("project.targetFile")}>
      <div className="ta-kv-list">
        <KeyValue label={t("projects.name")} value={file.original_filename} />
        <KeyValue label={t("project.format")} value={file.format} />
        <KeyValue label={t("project.size")} value={`${formatNumber(file.size_bytes)} ${t("common.bytes")}`} />
        <KeyValue label={t("project.hashes")} value={<Mono>{file.sha256}</Mono>} />
        {file.encoding ? <KeyValue label={t("project.encoding")} value={file.encoding} /> : null}
      </div>
    </Card>
  );
}

function UploadPanel({
  projectId,
  side,
  onUploaded,
}: {
  projectId: string;
  side: "source" | "target";
  onUploaded: () => void;
}) {
  const { t } = useI18n();
  const [file, setFile] = useState<File | null>(null);
  const [encoding, setEncoding] = useState("");
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const mutation = useMutation({
    mutationFn: async () => {
      if (!file) throw new Error(t("project.chooseFile"));
      const form = new FormData();
      form.append("file", file);
      if (encoding) form.append("encoding", encoding);
      return upload<FileRecord>(`/api/projects/${projectId}/imports/${side}`, form);
    },
    onSuccess: () => {
      setFile(null);
      setEncoding("");
      if (inputRef.current) inputRef.current.value = "";
      onUploaded();
    },
  });

  const handleFiles = (files: FileList | null) => {
    if (files?.length) setFile(files[0]);
  };

  return (
    <Card title={side === "source" ? t("project.importSource") : t("project.importTarget")}>
      <div
        className={`ta-dropzone ${dragging ? "dragging" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          handleFiles(event.dataTransfer.files);
        }}
        onClick={() => inputRef.current?.click()}
      >
        <input
          ref={inputRef}
          type="file"
          accept=".epub,.txt"
          hidden
          onChange={(event) => handleFiles(event.target.files)}
        />
        <strong>{file ? file.name : t("project.dropHint")}</strong>
        <small>{t("project.readOnly")}</small>
        <Button variant="secondary" onClick={() => inputRef.current?.click()}>{t("project.chooseFile")}</Button>
      </div>
      <Field label={t("project.encoding")} hint={t("project.encodingHint")}>
        <select value={encoding} onChange={(event) => setEncoding(event.target.value)}>
          {ENCODINGS.map((value) => (
            <option key={value || "auto"} value={value}>{value || t("common.unknown")}</option>
          ))}
        </select>
      </Field>
      <div className="ta-form-actions">
        <Button disabled={!file || mutation.isPending} onClick={() => mutation.mutate()}>
          {mutation.isPending ? t("project.uploading") : t("project.upload")}
        </Button>
      </div>
      {mutation.error ? <ErrorState message={(mutation.error as Error).message} /> : null}
    </Card>
  );
}

function AlignmentPanel({ projectId, extractionReady }: { projectId: string; extractionReady: boolean }) {
  const { t, formatNumber } = useI18n();
  const queryClient = useQueryClient();
  const [providerId, setProviderId] = useState("");
  const [aiConcurrency, setAiConcurrency] = useState(DEFAULT_CONCURRENCY);
  const [groupsPerWindow, setGroupsPerWindow] = useState(2);
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<Provider[]>("/api/providers") });
  useEffect(() => {
    if (!providerId && providers.data?.length) setProviderId(providers.data[0].provider_id);
  }, [providerId, providers.data]);
  const stats = useQuery({
    queryKey: ["alignment-stats", projectId],
    queryFn: () => api<any>(`/api/projects/${projectId}/alignment/stats`),
    enabled: Boolean(projectId),
    retry: false,
    refetchInterval: (query) => ((query.state.data as any)?.job?.status === "RUNNING" ? 2000 : false),
  });
  const runRule = useMutation({
    mutationFn: () => api<any>(`/api/projects/${projectId}/alignment/run`, { method: "POST", body: "{}" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["alignment-stats", projectId] }),
  });
  const aiStatus = useQuery({
    queryKey: ["alignment-ai", projectId],
    queryFn: () => api<any>(`/api/projects/${projectId}/alignment/ai/status`),
    enabled: Boolean(projectId),
    retry: false,
    refetchInterval: (query) => ((query.state.data as any)?.status === "RUNNING" ? 2000 : false),
  });
  const plan = useMutation({
    mutationFn: () =>
      api<any>(`/api/projects/${projectId}/alignment/ai/plan`, {
        method: "POST",
        body: JSON.stringify({
          provider_id: providerId,
          groups_per_window: groupsPerWindow,
        }),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["alignment-ai", projectId] }),
  });
  const runAi = useMutation({
    mutationFn: () =>
      api<any>(`/api/projects/${projectId}/alignment/ai/run`, {
        method: "POST",
        body: JSON.stringify({
          provider_id: providerId,
          concurrency: aiConcurrency,
        }),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["alignment-ai", projectId] }),
  });
  const cancelAi = useMutation({
    mutationFn: () => api<any>(`/api/projects/${projectId}/alignment/ai/cancel`, { method: "POST", body: "{}" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["alignment-ai", projectId] }),
  });
  const data = stats.data;
  const job = data?.job;
  const running = job?.status === "RUNNING" || runRule.isPending;
  const aligned = data?.status === "ALIGNED";
  const ai = aiStatus.data;
  const selectedProvider = providers.data?.find((item) => item.provider_id === providerId);
  const aiBusy = ai?.status === "RUNNING";

  return (
    <Card
      title={t("alignment.title")}
      actions={
        <Button disabled={!extractionReady || running} onClick={() => runRule.mutate()}>
          {running ? t("alignment.running") : t("alignment.run")}
        </Button>
      }
    >
      <p className="ta-muted">{t("alignment.subtitle")}</p>
      {runRule.error ? <ErrorState message={(runRule.error as Error).message} /> : null}
      {!aligned ? (
        <EmptyState title={t("alignment.notRun")} hint={t("alignment.run")} />
      ) : (
        <div className="ta-kv-list ta-kv-grid">
          <KeyValue label={t("alignment.chapterGroups")} value={formatNumber(data.chapter_group_count || 0)} />
          <KeyValue label={t("alignment.matchedChapterGroups")} value={formatNumber(data.matched_chapter_groups || 0)} />
          <KeyValue label={t("alignment.unmatchedSource")} value={formatNumber(data.unmatched_source_chapters || 0)} />
          <KeyValue label={t("alignment.unmatchedTarget")} value={formatNumber(data.unmatched_target_chapters || 0)} />
          <KeyValue label={t("alignment.paragraphGroups")} value={formatNumber(data.paragraph_group_count || 0)} />
          <KeyValue label={t("alignment.matchedParagraphGroups")} value={formatNumber(data.matched_paragraph_groups || 0)} />
          <KeyValue label={t("alignment.ruleCoverage")} value={`${Math.round((data.rule_coverage || 0) * 1000) / 10}%`} />
          <KeyValue label={t("alignment.aiCandidates")} value={formatNumber(data.ai_candidate_paragraph_groups || 0)} />
        </div>
      )}
      {running ? <ProgressBar value={job?.chapters_total ? (job.chapters_done / job.chapters_total) * 100 : 5} /> : null}
      <div className="ta-divider" />
      <h3>{t("alignment.aiTitle")}</h3>
      {!providers.data?.length ? (
        <div className="ta-callout ta-callout-warning">
          <span>{t("alignment.noProvider")}</span>
          <Link to="/providers">{t("workbench.setupProvider")}</Link>
        </div>
      ) : (
        <>
          <div className="ta-ai-provider">
            <Field label={t("alignment.provider")}>
              <select value={providerId} onChange={(event) => setProviderId(event.target.value)}>
                {providers.data.map((item) => (
                  <option key={item.provider_id} value={item.provider_id}>{item.name} · {item.model}</option>
                ))}
              </select>
            </Field>
          </div>
          {selectedProvider && !selectedProvider.has_api_key ? (
            <div className="ta-callout ta-callout-warning">
              <span>{t("alignment.noKey")}</span>
              <Link to="/providers">{t("workbench.setupProvider")}</Link>
            </div>
          ) : null}
          <div className="ta-ai-controls">
            <div className="ta-ai-group">
              <span className="ta-ai-group-label">{t("alignment.executionConfig")}</span>
              <div className="ta-ai-group-fields">
                <Field label={t("alignment.groupsPerTask")}>
                  <select value={groupsPerWindow} onChange={(event) => setGroupsPerWindow(Number(event.target.value))}>
                    <option value={1}>1</option>
                    <option value={2}>2</option>
                    <option value={3}>3</option>
                  </select>
                </Field>
                <Field label={t("alignment.concurrency")}>
                  <select value={aiConcurrency} onChange={(event) => setAiConcurrency(Number(event.target.value))}>
                    {CONCURRENCY_OPTIONS.map((value) => (
                      <option key={value} value={value}>
                        {value}{value === DEFAULT_CONCURRENCY ? `（${t("alignment.default")}）` : ""}
                      </option>
                    ))}
                  </select>
                </Field>
              </div>
            </div>
            <div className="ta-ai-group ta-ai-actions">
              <span className="ta-ai-group-label">{t("alignment.executionActions")}</span>
              <div className="ta-form-actions">
                <Button variant="secondary" disabled={!aligned || !providerId || plan.isPending} onClick={() => plan.mutate()}>
                  {t("alignment.plan")}
                </Button>
                <Button disabled={!ai?.task_count || !providerId || aiBusy || runAi.isPending} onClick={() => runAi.mutate()}>
                  {t("alignment.runAi")}
                </Button>
                {aiBusy ? (
                  <Button variant="secondary" disabled={cancelAi.isPending} onClick={() => cancelAi.mutate()}>
                    {t("alignment.cancel")}
                  </Button>
                ) : null}
                <Link className="ta-button ta-button-ghost" to={`/projects/${projectId}/alignment-monitor`}>
                  {t("alignment.monitor")}
                </Link>
                <span className="ta-ai-limit">{t("alignment.concurrencyRange", { max: MAX_CONCURRENCY })}</span>
              </div>
            </div>
          </div>
        </>
      )}
      {plan.error ? <ErrorState message={(plan.error as Error).message} /> : null}
      {runAi.error ? <ErrorState message={(runAi.error as Error).message} /> : null}
      {ai && ai.task_count ? (
        <div className="ta-kv-list">
          <KeyValue
            label={t("alignment.aiStatus")}
            value={<StatusBadge value={ai.status} />}
          />
          <KeyValue label={t("alignment.taskCount")} value={formatNumber(ai.task_count)} />
          <KeyValue label={t("alignment.estimatedTokens")} value={formatNumber(ai.estimated_input_tokens || 0)} />
          <KeyValue
            label={t("alignment.usage")}
            value={
              ai.usage?.usage_available
                ? `${formatNumber(ai.usage.input_tokens)} / ${formatNumber(ai.usage.output_tokens)} Token`
                : t("common.unknown")
            }
          />
        </div>
      ) : null}
      {ai?.tasks?.length ? (
        <div className="ta-table-wrap">
          <table className="ta-table">
            <thead>
              <tr>
                <th>{t("alignment.tasks")}</th>
                <th>{t("project.chapterTitle")}</th>
                <th>{t("common.status")}</th>
                <th>{t("alignment.estimatedTokens")}</th>
              </tr>
            </thead>
            <tbody>
              {ai.tasks.map((task: any) => (
                <tr key={task.task_id}>
                  <td><Mono>{task.task_id}</Mono></td>
                  <td>{task.chapter_id}</td>
                  <td>
                    <StatusBadge value={task.status} />
                    {task.error ? <div className="ta-muted">{task.error}</div> : null}
                  </td>
                  <td>{formatNumber(task.estimated_input_tokens || 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </Card>
  );
}

export function ProjectDetailPage() {
  const { t, language, formatNumber } = useI18n();
  const { projectId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const setCurrentProjectId = useAppStore((state) => state.setCurrentProjectId);
  const project = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api<Project>(`/api/projects/${projectId}`),
    enabled: Boolean(projectId),
  });
  const extraction = useQuery({
    queryKey: ["extraction", projectId],
    queryFn: () => api<ExtractionResponse>(`/api/projects/${projectId}/extraction`),
    enabled: Boolean(projectId) && Boolean(project.data?.extraction?.source),
    retry: false,
  });
  const extractionVersions = useQuery({
    queryKey: ["extraction-versions", projectId],
    queryFn: () => api<any>(`/api/projects/${projectId}/extraction/versions`),
    enabled: Boolean(projectId),
    retry: false,
  });
  const chapterAlignment = useQuery({
    queryKey: ["alignment-groups", projectId],
    queryFn: () => api<any>(`/api/projects/${projectId}/alignment/chapters`),
    enabled: Boolean(projectId),
    retry: false,
  });
  const batches = useQuery({
    queryKey: ["project-batches", projectId],
    queryFn: () =>
      api<ReviewBatchSummary[]>(`/api/projects/${projectId}/review-batches`),
    enabled: Boolean(projectId),
    refetchInterval: 8000,
  });
  const extract = useMutation({
    mutationFn: () => api(`/api/projects/${projectId}/extraction`, { method: "POST", body: "{}" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project", projectId] });
      queryClient.invalidateQueries({ queryKey: ["extraction", projectId] });
    },
  });
  useEffect(() => {
    if (project.data?.project_id) setCurrentProjectId(project.data.project_id);
  }, [project.data?.project_id, setCurrentProjectId]);

  if (!projectId) return <ErrorState message={t("error.project_not_found")} />;
  if (project.isLoading) return <Loading />;
  if (project.isError || !project.data) return <ErrorState message={t("error.project_not_found")} onRetry={() => project.refetch()} />;
  const data = project.data;
  const files = data.files || [];
  const sourceFile = files.find((file) => file.side === "source");
  const targetFile = files.find((file) => file.side === "target");
  const sourceChapters: ChapterSummary[] = extraction.data?.sides?.source?.chapters || [];
  const targetChapters: ChapterSummary[] = extraction.data?.sides?.target?.chapters || [];
  const sourceStructure = (extraction.data?.sides?.source as any)?.structure;
  const excludedStructureNodes = (sourceStructure?.excluded_nodes || []) as any[];
  const alignmentGroups = (chapterAlignment.data?.groups || []) as any[];
  const targetBySource = new Map<string, string[]>();
  for (const group of alignmentGroups) {
    for (const sourceId of group.source_chapter_ids || []) {
      targetBySource.set(sourceId, group.target_chapter_ids || []);
    }
  }
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["project", projectId] });
    queryClient.invalidateQueries({ queryKey: ["extraction", projectId] });
  };

  return (
    <>
      <PageHeader
        title={data.name}
        actions={<Link className="ta-button ta-button-secondary" to="/projects">{t("project.backToProjects")}</Link>}
      />
      <div className="ta-summary-bar">
        <StatusBadge value={data.status} />
        <Badge tone={sourceFile ? "success" : "warning"}>{t("project.sourceFile")}: {sourceFile ? t("project.imported") : t("project.missing")}</Badge>
        <Badge tone={targetFile ? "success" : "warning"}>{t("project.targetFile")}: {targetFile ? t("project.imported") : t("project.missing")}</Badge>
        <Link className="ta-button ta-button-secondary" to={`/projects/${data.project_id}/alignment`}>{t("project.alignmentEditor")}</Link>
        <Link className="ta-button ta-button-secondary" to={`/projects/${data.project_id}/recovery`}>{t("project.recoveryReview")}</Link>
        <Link className="ta-button ta-button-secondary" to={`/review?project=${data.project_id}`}>{t("project.openReview")}</Link>
      </div>

      <div className="ta-project-tabs">
        <button type="button" onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })}>
          {t("project.overview")}
        </button>
        <button
          type="button"
          onClick={() => document.getElementById("project-files")?.scrollIntoView({ behavior: "smooth" })}
        >
          {t("project.filesAndExtraction")}
        </button>
        <button
          type="button"
          onClick={() => document.getElementById("project-alignment")?.scrollIntoView({ behavior: "smooth" })}
        >
          {t("project.alignment")}
        </button>
        <button type="button" onClick={() => navigate(`/tasks?project=${data.project_id}`)}>
          {t("nav.review")}
        </button>
        <button type="button" onClick={() => navigate("/reports")}>
          {t("reports.title")}
        </button>
      </div>

      <div id="project-tasks">
      <Card
        title={t("nav.review")}
      >
        {!batches.data?.length ? (
          <EmptyState title={t("review.subtitle")} hint={t("project.openReview")} />
        ) : (
          <div className="ta-list">
            {batches.data.map((batch) => {
              const runId = batch.run_ids?.[0];
              return (
                <div key={batch.batch_id} className="ta-list-row">
                  <div>
                    <strong>{batch.batch_id}</strong>
                    <small>
                      {statusLabel(batch.phase || batch.status, language)} · {formatNumber(batch.task_succeeded || 0)}/
                      {formatNumber(batch.task_total || batch.run_count || 0)}
                      {batch.error_summary ? ` · ${batch.error_summary}` : ""}
                    </small>
                  </div>
                  <div className="ta-form-actions">
                    <Link to={`/batches/${data.project_id}/${batch.batch_id}`}>
                      {t("nav.review")}
                    </Link>
                    {runId && (batch.issue_count || 0) > 0 ? (
                      <Link to={`/results/${data.project_id}/${runId}`}>质检结果</Link>
                    ) : null}
                    {runId ? (
                      <Link to={`/projects/${data.project_id}/ai-monitor/${runId}`}>
                        执行监控
                      </Link>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>
      </div>

      <div id="project-files">
      <div className="ta-two-column">
        {sourceFile ? <FileCard file={sourceFile} /> : <UploadPanel projectId={projectId} side="source" onUploaded={refresh} />}
        {targetFile ? <FileCard file={targetFile} /> : <UploadPanel projectId={projectId} side="target" onUploaded={refresh} />}
      </div>

      <Card
        title={t("project.extraction")}
        actions={
          <Button disabled={!sourceFile || extract.isPending} onClick={() => extract.mutate()}>
            {extract.isPending ? t("project.extracting") : t("project.extract")}
          </Button>
        }
      >
        {extract.error ? <ErrorState message={(extract.error as Error).message} /> : null}
        {sourceChapters.length === 0 ? (
          <EmptyState title={t("project.noExtraction")} hint={t("project.extract")} />
        ) : (
          <div className="ta-table-wrap">
            <table className="ta-table">
              <thead>
                <tr>
                  <th>{t("project.sourceFile")}</th>
                  <th>{t("project.chapterTitle")}</th>
                  <th>{t("project.paragraphs")}</th>
                  <th>{t("project.structure")}</th>
                  <th>{t("project.method")}</th>
                </tr>
              </thead>
              <tbody>
                {sourceChapters.map((chapter) => {
                  const target = targetChapters[chapter.ordinal - 1];
                  const isFormal = (chapter as any).is_formal_chapter !== false;
                  return (
                    <tr key={chapter.chapter_id}>
                      <td><Mono>{chapter.chapter_id}</Mono></td>
                      <td>
                        {chapter.title}
                        {(chapter as any).part_label ? <small className="ta-muted"> · {(chapter as any).part_label}</small> : null}
                      </td>
                      <td>{formatNumber(chapter.paragraph_count)}</td>
                      <td>
                        <Badge tone={isFormal ? "success" : "neutral"}>
                          {structureTypeLabel((chapter as any).structure_type || (isFormal ? "CHAPTER" : "NON_FORMAL"), language)}
                        </Badge>
                      </td>
                      <td>
                        {chapter.detection_method || "—"}{" "}
                        {isFormal ? (
                          <span className="ta-muted">
                            / {targetBySource.get(chapter.chapter_id)?.join(", ") || (target ? target.chapter_id : "—")}
                          </span>
                        ) : (
                          <span className="ta-muted">/ {t("project.notAligned")}</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {(extractionVersions.data?.versions || []).length ? (
        <Card title={t("project.extractionVersions")}>
          <div className="ta-table-wrap">
            <table className="ta-table">
              <thead>
                <tr>
                  <th>{t("project.side")}</th>
                  <th>{t("project.versionNumber")}</th>
                  <th>{t("common.status")}</th>
                  <th>{t("project.parserVersion")}</th>
                  <th>{t("project.paragraphs")}</th>
                  <th>{t("project.createdAt")}</th>
                </tr>
              </thead>
              <tbody>
                {(extractionVersions.data.versions as any[]).map((version) => (
                  <tr key={version.version_id}>
                    <td>{version.side === "source" ? t("results.source") : version.side === "target" ? t("results.target") : version.side}</td>
                    <td>{version.version_number}</td>
                    <td><StatusBadge value={version.status} /></td>
                    <td>{version.parser_version}</td>
                    <td>{formatNumber(version.statistics?.paragraph_count || 0)}</td>
                    <td>{version.created_at || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ) : null}

      {excludedStructureNodes.length ? (
        <Card title={t("project.structureAudit")}>
          <div className="ta-table-wrap">
            <table className="ta-table">
              <thead>
                <tr>
                  <th>{t("project.chapterTitle")}</th>
                  <th>{t("project.classification")}</th>
                  <th>{t("project.sourceFile")}</th>
                </tr>
              </thead>
              <tbody>
                {excludedStructureNodes.map((item) => (
                  <tr key={`${item.toc_node_id}-${item.path}`}>
                    <td>{item.label}</td>
                    <td><Badge tone="neutral" title={item.classification}>{structureTypeLabel(item.classification, language)}</Badge></td>
                    <td><Mono>{item.path}</Mono></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ) : null}
      </div>

      <div id="project-alignment">
        <AlignmentPanel projectId={projectId} extractionReady={sourceChapters.length > 0} />
      </div>
    </>
  );
}
