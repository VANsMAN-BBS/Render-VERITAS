import { useState } from "react";
import type { RecoverySuggestion } from "../../api/types";
import { Badge, Button, EmptyState, Mono } from "../ui";
import { useI18n } from "../../i18n";
import { changeTypeLabel, statusLabel } from "../../i18n/status";
import { relationKind, relationTone, statusTone } from "../../recovery/model";

function RelationLine({ relation }: { relation: RecoverySuggestion["suggestion"]["current_relations"][number] }) {
  const kind = relationKind(relation);
  return (
    <div className="ta-relation-chip">
      <Badge tone={relationTone(kind)}>{kind}</Badge>
      <Mono>{relation.alignment_id || "NEW"}</Mono>
      <span>{relation.source_paragraph_ids.join(", ") || "∅"} → {relation.target_paragraph_ids.join(", ") || "∅"}</span>
      <Badge tone="neutral">{relation.status || "-"}</Badge>
    </div>
  );
}

export function SuggestionReviewCard({
  suggestion,
  writeEnabled,
  reviewEnabled,
  createDisabledReason,
  onCreateChangeset,
  onReview,
}: {
  suggestion: RecoverySuggestion;
  writeEnabled: boolean;
  reviewEnabled: boolean;
  createDisabledReason?: string;
  onCreateChangeset: (suggestion: RecoverySuggestion) => void;
  onReview: (
    suggestion: RecoverySuggestion,
    action: "ACCEPT" | "REJECT" | "DEFER",
    reason: string,
    revised?: Record<string, unknown>,
  ) => void;
}) {
  const { language } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const body = suggestion.suggestion;
  const [reason, setReason] = useState("");
  const [revisionText, setRevisionText] = useState(
    JSON.stringify(body.proposed_relations || [], null, 2),
  );
  const [revisionError, setRevisionError] = useState("");
  const real = !suggestion.is_test_fixture;
  const reviewable = reviewEnabled && real;

  const saveRevision = () => {
    try {
      const parsed = JSON.parse(revisionText);
      if (!Array.isArray(parsed)) throw new Error("relations must be an array");
      setRevisionError("");
      onReview(suggestion, "ACCEPT", reason || "manual revision", {
        ...body,
        proposed_relations: parsed,
        limitations: [...(body.limitations || []), "Manual revision by LOCAL_USER"],
      });
    } catch (error) {
      setRevisionError((error as Error).message);
    }
  };

  return (
    <article className="ta-suggestion-card">
      <header>
        <div>
          <Mono>{suggestion.suggestion_id}</Mono>
          <h4>{changeTypeLabel(suggestion.hypothesis_type, language)}</h4>
        </div>
        <div className="ta-inline-badges">
          <Badge tone={statusTone(suggestion.status)} title={suggestion.status}>{statusLabel(suggestion.status, language)}</Badge>
          <Badge tone={real ? "success" : "warning"}>{real ? label("真实请求", "Real request") : "TEST_FIXTURE"}</Badge>
          <Badge tone="neutral">{label("置信度", "Confidence")} {Math.round((suggestion.semantic_confidence || 0) * 100)}%</Badge>
          <Badge tone={suggestion.program_valid ? "success" : "danger"}>
            {suggestion.program_valid ? label("结构通过", "Structurally valid") : label("结构拒绝", "Structurally invalid")}
          </Badge>
        </div>
      </header>
      <p>{body.reasoning}</p>
      <div className="ta-inline-badges">
        <Badge tone="neutral">Attempt {suggestion.attempt_id}</Badge>
        <Badge tone="neutral">{label("任务", "Task")} {suggestion.task_id}</Badge>
      </div>
      <div className="ta-divider" />
      <strong>{label("当前关系", "Current relations")}</strong>
      <div className="ta-relation-list">
        {body.current_relations.length ? body.current_relations.map((relation, index) => (
          <RelationLine key={`c${index}`} relation={relation} />
        )) : <span className="ta-muted">{label("无", "None")}</span>}
      </div>
      <strong>{label("建议关系", "Proposed relations")}</strong>
      <div className="ta-relation-list">
        {body.proposed_relations.length ? body.proposed_relations.map((relation, index) => (
          <RelationLine key={`p${index}`} relation={relation} />
        )) : <span className="ta-muted">{label("无（证据不足或标记未解决）", "None (insufficient evidence or unresolved)")}</span>}
      </div>
      <div className="ta-two-column">
        <div>
          <strong>{label("证据", "Evidence")}</strong>
          <ul>
            {body.evidence?.map((item, index) => <li key={index}>{item.observation}</li>)}
          </ul>
        </div>
        <div>
          <strong>{label("限制", "Limitations")}</strong>
          <ul>
            {body.limitations?.map((item, index) => <li key={index}>{item}</li>)}
          </ul>
        </div>
      </div>
      {suggestion.validation_errors.length ? (
        <div className="ta-callout ta-callout-warning">
          <div>
            <strong>{label("验证问题", "Validation issues")}</strong>
            <ul>{suggestion.validation_errors.map((item, index) => <li key={index}>{item}</li>)}</ul>
          </div>
        </div>
      ) : null}
      <div className="ta-form-actions">
        <Button
          disabled={!writeEnabled || suggestion.status === "REJECTED"}
          onClick={() => onCreateChangeset(suggestion)}
          title={!writeEnabled ? createDisabledReason : undefined}
        >
          {label("创建 ChangeSet", "Create ChangeSet")}
        </Button>
        {!real ? <span className="ta-muted">{label("TEST_FIXTURE 建议不进入真实人工审阅流程。", "TEST_FIXTURE suggestions do not enter the real review flow.")}</span> : null}
      </div>
      {reviewable ? (
        <div className="ta-review-actions">
          <input
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder={label("审阅备注（可选）", "Review note (optional)")}
          />
          <div className="ta-form-actions">
            <Button onClick={() => onReview(suggestion, "ACCEPT", reason)}>{label("接受建议", "Accept suggestion")}</Button>
            <Button variant="secondary" onClick={() => onReview(suggestion, "DEFER", reason)}>{label("暂缓", "Defer")}</Button>
            <Button variant="danger" onClick={() => onReview(suggestion, "REJECT", reason)}>{label("拒绝", "Reject")}</Button>
          </div>
          <details className="ta-advanced">
            <summary>{label("人工修订拟议关系", "Manually revise proposed relations")}</summary>
            <p className="ta-muted">
              {label("编辑 JSON 数组后保存；原始模型建议保持不可变。", "Edit the JSON array and save; the original model suggestion stays immutable.")}
            </p>
            <textarea value={revisionText} onChange={(event) => setRevisionText(event.target.value)} rows={8} />
            {revisionError ? <div className="ta-error"><p>{revisionError}</p></div> : null}
            <Button variant="secondary" onClick={saveRevision}>{label("保存人工修订", "Save manual revision")}</Button>
          </details>
        </div>
      ) : null}
      {!real && !body.proposed_relations.length ? (
        <EmptyState title={label("该建议不包含可执行的关系变更", "This suggestion has no applicable relation change")} />
      ) : null}
    </article>
  );
}
