import type { RecoveryChangeSet, RecoveryRelation } from "../../api/types";
import { Badge, EmptyState, Mono } from "../ui";
import { useI18n } from "../../i18n";
import { diffRows, relationKind, relationTone } from "../../recovery/model";

function RelationTable({ relations, empty }: { relations: RecoveryRelation[]; empty: string }) {
  if (!relations.length) return <p className="ta-muted">{empty}</p>;
  return (
    <div className="ta-table-wrap">
      <table className="ta-table">
        <thead><tr><th>Relation</th><th>Source</th><th>Target</th><th>Type</th><th>Status</th></tr></thead>
        <tbody>
          {relations.map((relation, index) => {
            const kind = relationKind(relation);
            return (
              <tr key={`${relation.alignment_id || "new"}-${index}`}>
                <td><Mono>{relation.alignment_id || "NEW"}</Mono></td>
                <td><Mono>{relation.source_paragraph_ids.join(", ") || "∅"}</Mono></td>
                <td><Mono>{relation.target_paragraph_ids.join(", ") || "∅"}</Mono></td>
                <td><Badge tone={relationTone(kind)}>{kind}</Badge></td>
                <td>{relation.status || "-"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function ChangeSetDiffViewer({ changeset }: { changeset: RecoveryChangeSet }) {
  const { language } = useI18n();
  const zh = language === "zh-CN";
  const label = (z: string, e: string) => (zh ? z : e);
  const rows = diffRows(changeset);
  if (!rows.length) return <EmptyState title={label("没有变更内容", "No changes")} />;

  return (
    <div className="ta-diff-viewer">
      {rows.map((row, index) => (
        <section className="ta-diff-row" key={index}>
          <header>
            <Badge tone="accent">{row.changeType}</Badge>
            <span>{label("影响段落", "Affected paragraphs")}: <Mono>{changeset.affected_paragraph_ids.join(", ") || "∅"}</Mono></span>
          </header>
          <div className="ta-diff-columns">
            <div>
              <h4>{label("Before", "Before")}</h4>
              <RelationTable relations={row.before} empty={label("无原始关系", "No before relations")} />
            </div>
            <div>
              <h4>{label("After", "After")}</h4>
              <RelationTable relations={row.after} empty={label("无新关系", "No after relations")} />
            </div>
          </div>
          <div className="ta-summary-bar">
            <Badge tone="danger">{label("删除", "Removed")} {row.removed.length}</Badge>
            <Badge tone="success">{label("新增", "Added")} {row.added.length}</Badge>
            <Badge tone="neutral">{label("保留", "Kept")} {row.kept.length}</Badge>
          </div>
          <p className="ta-muted">{changeset.changes[index]?.reason || changeset.reason}</p>
        </section>
      ))}
    </div>
  );
}
