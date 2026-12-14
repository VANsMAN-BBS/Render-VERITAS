import type { RecoveryAttempt, RecoveryCandidate, RecoverySuggestion, RecoveryTask } from "../../api/types";
import { Badge, Card, EmptyState, KeyValue, Mono, StatusBadge } from "../ui";
import { useI18n } from "../../i18n";
import { SuggestionReviewCard } from "./SuggestionReviewCard";

export function RecoveryTaskPanel({
  tasks,
  selectedTaskId,
  onSelectTask,
  suggestions,
  candidates,
  attempts,
  writeEnabled,
  reviewEnabled,
  onCreateChangeset,
  onReview,
  createDisabledReason,
}: {
  tasks: RecoveryTask[];
  selectedTaskId: string;
  onSelectTask: (taskId: string) => void;
  suggestions: RecoverySuggestion[];
  candidates: RecoveryCandidate[];
  attempts: RecoveryAttempt[];
  writeEnabled: boolean;
  reviewEnabled: boolean;
  onCreateChangeset: (suggestion: RecoverySuggestion) => void;
  onReview: (
    suggestion: RecoverySuggestion,
    action: "ACCEPT" | "REJECT" | "DEFER",
    reason: string,
    revised?: Record<string, unknown>,
  ) => void;
  createDisabledReason?: string;
}) {
  const { language, formatDate, formatNumber } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const selected = tasks.find((task) => task.task_id === selectedTaskId) || tasks[0];

  if (!tasks.length) {
    return (
      <Card title={label("Recovery 搜索任务", "Recovery search tasks")}>
        <EmptyState
          title={label("该窗口尚无恢复任务", "No recovery tasks for this window")}
          hint={label("Phase D 的离线任务会显示在这里。", "Phase D offline tasks appear here.")}
        />
      </Card>
    );
  }

  return (
    <>
      <Card title={label("Recovery 搜索任务", "Recovery search tasks")}>
        <div className="ta-table-wrap">
          <table className="ta-table">
            <thead>
              <tr>
                <th>{label("任务", "Task")}</th>
                <th>{label("层级", "Level")}</th>
                <th>{label("状态", "Status")}</th>
                <th>{label("尝试次数", "Attempts")}</th>
                <th>{label("建议", "Suggestions")}</th>
                <th>{label("候选", "Candidates")}</th>
                <th>{label("创建时间", "Created")}</th>
              </tr>
            </thead>
            <tbody>
              {tasks.map((task) => (
                <tr key={task.task_id} className={task.task_id === selected?.task_id ? "ta-row-active" : ""}>
                  <td>
                    <button className="ta-link-button" onClick={() => onSelectTask(task.task_id)}>
                      <Mono>{task.task_id}</Mono>
                    </button>
                  </td>
                  <td><Badge tone="accent">{task.search_level}</Badge></td>
                  <td><StatusBadge value={task.task_status} /></td>
                  <td>{formatNumber(task.attempt_count)}</td>
                  <td>{formatNumber(task.suggestion_count)} / {formatNumber(task.acceptable_suggestion_count)}</td>
                  <td>{formatNumber(task.candidate_summary?.count || 0)}</td>
                  <td>{formatDate(task.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      {selected ? (
        <Card title={label("任务详情与建议", "Task detail and suggestions")}>
          <div className="ta-kv-grid">
            <KeyValue label={label("任务 ID", "Task ID")} value={<Mono>{selected.task_id}</Mono>} />
            <KeyValue label={label("搜索层级", "Search level")} value={selected.search_level} />
            <KeyValue label={label("输入 Hash", "Input hash")} value={<Mono>{selected.input_hash}</Mono>} />
            <KeyValue label="Provider / Model" value={`${selected.provider_id} / ${selected.model_id}`} />
            <KeyValue label={label("测试夹具", "Test fixture")} value={selected.is_test_fixture ? label("是", "Yes") : label("否", "No")} />
            <KeyValue label={label("候选方向", "Candidate directions")} value={JSON.stringify(selected.candidate_summary?.by_direction || {})} />
          </div>
          <div className="ta-divider" />
          <h3>{label("建议", "Suggestions")}</h3>
          {!suggestions.length ? <EmptyState title={label("暂无建议", "No suggestions")} /> : (
            <div className="ta-suggestion-list">
              {suggestions.map((suggestion) => (
                <SuggestionReviewCard
                  key={suggestion.suggestion_id}
                  suggestion={suggestion}
                  writeEnabled={writeEnabled}
                  reviewEnabled={reviewEnabled}
                  createDisabledReason={createDisabledReason}
                  onCreateChangeset={onCreateChangeset}
                  onReview={onReview}
                />
              ))}
            </div>
          )}
          <div className="ta-divider" />
          <h3>{label("候选关系", "Candidates")}</h3>
          {!candidates.length ? <EmptyState title={label("暂无候选", "No candidates")} /> : (
            <div className="ta-table-wrap">
              <table className="ta-table">
                <thead><tr><th>#</th><th>{label("方向", "Direction")}</th><th>Source</th><th>Target</th><th>{label("分数", "Score")}</th></tr></thead>
                <tbody>
                  {candidates.map((candidate) => (
                    <tr key={candidate.candidate_id}>
                      <td>{candidate.rank}</td>
                      <td>{candidate.direction}</td>
                      <td><Mono>{candidate.source_ids.join(", ")}</Mono></td>
                      <td><Mono>{candidate.target_ids.join(", ")}</Mono></td>
                      <td>{candidate.score.toFixed(3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="ta-divider" />
          <h3>{label("Attempt 归档", "Attempt archive")}</h3>
          <div className="ta-table-wrap">
            <table className="ta-table">
              <thead><tr><th>#</th><th>{label("状态", "Status")}</th><th>Provider</th><th>Usage</th><th>{label("时间", "Time")}</th></tr></thead>
              <tbody>
                {attempts.map((attempt) => (
                  <tr key={attempt.attempt_id}>
                    <td>{attempt.attempt_number}</td>
                    <td><StatusBadge value={attempt.validation_status} /></td>
                    <td>{attempt.provider_id}</td>
                    <td>{attempt.usage_available ? label("真实 Usage", "Real usage") : label("未提供（夹具）", "Unavailable (fixture)")}</td>
                    <td>{formatDate(attempt.request_timestamp)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="ta-attempt-details">
            {attempts.map((attempt) => (
              <details key={`${attempt.attempt_id}-detail`}>
                <summary>{label("查看 Attempt 原始证据", "View attempt evidence")} · {attempt.attempt_id}</summary>
                <div className="ta-kv-grid">
                  <KeyValue label="Provider" value={attempt.provider_id} />
                  <KeyValue label="Model" value={attempt.model_id} />
                  <KeyValue label="Attempt" value={String(attempt.attempt_number)} />
                  <KeyValue label={label("校验状态", "Validation")} value={<StatusBadge value={attempt.validation_status} />} />
                  <KeyValue label="Usage available" value={attempt.usage_available ? label("是", "Yes") : label("否", "No")} />
                  <KeyValue label="Response path" value={<Mono>{attempt.response_path || "-"}</Mono>} />
                </div>
                <pre>{JSON.stringify(attempt.raw_response ?? { note: "no raw response archived" }, null, 2)}</pre>
              </details>
            ))}
          </div>
        </Card>
      ) : null}
    </>
  );
}
