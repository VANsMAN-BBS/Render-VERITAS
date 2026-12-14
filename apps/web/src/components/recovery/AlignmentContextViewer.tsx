import type { AlignmentRelation, AlignmentViewResponse } from "../../api/types";
import { Badge, Card, EmptyState, Mono } from "../ui";
import { useI18n } from "../../i18n";
import { nodeTypeLabel, statusLabel } from "../../i18n/status";
import { relationKind, relationTone } from "../../recovery/model";

function copyText(value: string) {
  try {
    void navigator.clipboard?.writeText(value);
  } catch {
    // Clipboard is optional; paragraph IDs remain selectable.
  }
}

function ParagraphCell({
  paragraphs,
  side,
}: {
  paragraphs: AlignmentRelation["source_paragraphs"];
  side: "source" | "target";
}) {
  const { language } = useI18n();
  const zh = language === "zh-CN";
  if (!paragraphs.length) {
    return <div className="ta-context-empty">{zh ? "无段落" : "No paragraphs"}</div>;
  }
  return (
    <div className="ta-context-paragraphs">
      {paragraphs.map((paragraph) => (
        <div className="ta-context-paragraph" key={paragraph.paragraph_id}>
          <div className="ta-context-meta">
            <button className="ta-id-copy" onClick={() => copyText(paragraph.paragraph_id)} title={zh ? "复制段落 ID" : "Copy paragraph ID"}>
              <Mono>{paragraph.paragraph_id}</Mono>
            </button>
            <span>#{paragraph.ordinal ?? "-"}</span>
            <span>{side === "source" ? "EN" : "ZH"}</span>
            <span>{paragraph.node_type ? nodeTypeLabel(paragraph.node_type, language) : ""}</span>
          </div>
          <p>{paragraph.text || (zh ? "（空段落）" : "(empty paragraph)")}</p>
        </div>
      ))}
    </div>
  );
}

export function AlignmentContextViewer({
  view,
  highlightAlignmentIds,
  protectedManualIds,
}: {
  view: AlignmentViewResponse;
  highlightAlignmentIds: string[];
  protectedManualIds: string[];
}) {
  const { language } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const highlighted = new Set(highlightAlignmentIds);
  const protectedIds = new Set(protectedManualIds);
  const relations = view.relations;

  if (!relations.length) {
    return (
      <Card title={label("Source / Target 上下文", "Source / Target context")}>
        <EmptyState title={label("当前章节没有可显示的关系", "No relations available for this chapter")} />
      </Card>
    );
  }

  return (
    <Card
      title={label("Source / Target 双栏上下文", "Source / Target context")}
      actions={<span className="ta-muted">{label("按后端关系顺序展示，不自动重排", "Backend relation order, never auto-reordered")}</span>}
    >
      <div className="ta-context-grid-head">
        <strong>{label("原文（Source）", "Source")}</strong>
        <span>{label("关系", "Relation")}</span>
        <strong>{label("译文（Target）", "Target")}</strong>
      </div>
      <div className="ta-context-relations">
        {relations.map((relation) => {
          const kind = relationKind({
            source_paragraph_ids: relation.source_paragraphs.map((item) => item.paragraph_id),
            target_paragraph_ids: relation.target_paragraphs.map((item) => item.paragraph_id),
            status: relation.status,
          });
          const isHighlighted = highlighted.has(relation.alignment_id);
          const isManual = protectedIds.has(relation.alignment_id) || relation.origin === "MANUAL" || relation.locked;
          return (
            <div className={`ta-relation-row ${isHighlighted ? "highlighted" : ""}`} key={relation.alignment_id}>
              <div className="ta-context-column">
                <ParagraphCell paragraphs={relation.source_paragraphs} side="source" />
              </div>
              <div className="ta-relation-column">
                <button className="ta-id-copy" onClick={() => copyText(relation.alignment_id)}>
                  <Mono>{relation.alignment_id}</Mono>
                </button>
                <Badge tone={relationTone(kind)}>{kind}</Badge>
                <Badge tone="neutral" title={relation.status}>{statusLabel(relation.status, language)}</Badge>
                <small>{label("置信度", "Confidence")} {Math.round((relation.confidence || 0) * 100)}%</small>
                {isManual ? <Badge tone="warning">{label("人工保护", "Manual protected")}</Badge> : null}
                {relation.rationale ? <small className="ta-muted">{relation.rationale}</small> : null}
              </div>
              <div className="ta-context-column">
                <ParagraphCell paragraphs={relation.target_paragraphs} side="target" />
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}
