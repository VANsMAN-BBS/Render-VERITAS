import type {
  RecoveryCapability,
  RecoveryChangeSet,
  RecoveryRelation,
  RecoverySuggestion,
} from "../api/types";

export function relationKind(relation: Pick<RecoveryRelation, "source_paragraph_ids" | "target_paragraph_ids" | "status">): string {
  if ((relation.status || "").toUpperCase() === "UNRESOLVED") return "UNRESOLVED";
  const sources = relation.source_paragraph_ids?.length || 0;
  const targets = relation.target_paragraph_ids?.length || 0;
  if (!sources && targets) return "UNMATCHED_TARGET";
  if (sources && !targets) return "UNMATCHED_SOURCE";
  if (sources === 1 && targets === 1) return "ONE_TO_ONE";
  if (sources === 1) return "ONE_TO_MANY";
  if (targets === 1) return "MANY_TO_ONE";
  if (!sources && !targets) return "EMPTY";
  return "MANY_TO_MANY";
}

export function relationTone(kind: string): "neutral" | "success" | "warning" | "danger" | "accent" {
  if (kind === "UNMATCHED_SOURCE" || kind === "UNMATCHED_TARGET" || kind === "EMPTY") return "danger";
  if (kind === "UNRESOLVED") return "warning";
  if (kind === "MANY_TO_MANY") return "danger";
  if (kind === "ONE_TO_MANY" || kind === "MANY_TO_ONE") return "accent";
  return "success";
}

export function statusTone(status?: string | null): "neutral" | "success" | "warning" | "danger" | "accent" {
  const value = (status || "").toUpperCase();
  if (["APPLIED", "RESOLVED", "VALIDATED", "VALID", "ACCEPTABLE"].includes(value)) return "success";
  if (["APPROVED", "OPEN", "CONFIRMED", "WARNING", "INSUFFICIENT_EVIDENCE"].includes(value)) return "accent";
  if (["STALE", "CONFLICTED", "INVALID", "FAILED", "REJECTED", "DISMISSED", "ERROR"].includes(value)) return "danger";
  if (["DEFERRED", "PENDING", "RUNNING", "NEW"].includes(value)) return "warning";
  return "neutral";
}

export function suggestionChangeType(suggestion: RecoverySuggestion): string | null {
  const hypothesis = suggestion.hypothesis_type;
  if (hypothesis === "INSUFFICIENT_EVIDENCE") return null;
  return hypothesis;
}

function relationPayload(relation: RecoveryRelation): Record<string, unknown> {
  return {
    alignment_id: relation.alignment_id ?? null,
    source_paragraph_ids: relation.source_paragraph_ids || [],
    target_paragraph_ids: relation.target_paragraph_ids || [],
    status: relation.status ?? null,
    confidence: relation.confidence ?? null,
    origin: relation.origin ?? null,
    locked: relation.locked ?? null,
    rationale: relation.rationale ?? null,
  };
}

export function suggestionToChangesetPayload(
  suggestion: RecoverySuggestion,
  context: { scan_id?: string | null; window_id?: string | null; task_id?: string | null },
): Record<string, unknown> | null {
  const changeType = suggestionChangeType(suggestion);
  if (!changeType) return null;
  const body = suggestion.suggestion;
  let before = body.current_relations || [];
  let after = body.proposed_relations || [];
  if (changeType === "KEEP_CURRENT") {
    before = body.current_relations || [];
    after = body.current_relations || [];
  } else if (changeType === "MARK_UNRESOLVED") {
    before = body.unresolved_relations?.length ? body.unresolved_relations : body.current_relations || [];
    after = (before.length ? before : body.current_relations || []).map((relation) => ({
      ...relation,
      status: "UNRESOLVED",
    }));
  }
  if (!before.length) return null;
  if (after.length === 0 && changeType !== "MARK_UNRESOLVED") return null;
  const affectedSource = new Set(body.affected_source_paragraph_ids || []);
  const affectedTarget = new Set(body.affected_target_paragraph_ids || []);
  for (const relation of [...before, ...after]) {
    for (const id of relation.source_paragraph_ids || []) affectedSource.add(id);
    for (const id of relation.target_paragraph_ids || []) affectedTarget.add(id);
  }
  return {
    change_type: changeType,
    reason: `${suggestion.suggestion_id}: ${body.reasoning || suggestion.hypothesis_type}`,
    suggestion_id: suggestion.suggestion_id,
    scan_id: context.scan_id ?? null,
    window_id: context.window_id ?? null,
    recovery_search_task_id: context.task_id ?? suggestion.task_id ?? null,
    is_test_fixture: true,
    changes: [
      {
        change_type: changeType,
        before_relations: before.map(relationPayload),
        after_relations: after.map(relationPayload),
        affected_source_paragraph_ids: [...affectedSource],
        affected_target_paragraph_ids: [...affectedTarget],
        preserved_relations: (body.preserved_relations || []).map(relationPayload),
        reason: body.reasoning || suggestion.hypothesis_type,
        originating_suggestion_id: suggestion.suggestion_id,
      },
    ],
  };
}

export function canValidateChangeSet(changeset: RecoveryChangeSet): boolean {
  return ["DRAFT", "CONFLICTED"].includes(changeset.status);
}

export function canApproveChangeSet(changeset: RecoveryChangeSet, capability?: RecoveryCapability | null): boolean {
  return Boolean(capability?.write_enabled) && changeset.status === "VALIDATED";
}

export function canApplyChangeSet(changeset: RecoveryChangeSet, capability?: RecoveryCapability | null): boolean {
  return Boolean(capability?.apply_enabled) && changeset.status === "APPROVED";
}

export function canUndoChangeSet(changeset: RecoveryChangeSet, capability?: RecoveryCapability | null): boolean {
  return Boolean(capability?.undo_enabled) && changeset.status === "APPLIED";
}

export function isReadOnly(capability?: RecoveryCapability | null): boolean {
  return !capability || capability.read_only || !capability.write_enabled;
}

export function diffRows(changeset: RecoveryChangeSet): {
  changeType: string;
  before: RecoveryRelation[];
  after: RecoveryRelation[];
  removed: RecoveryRelation[];
  added: RecoveryRelation[];
  kept: RecoveryRelation[];
}[] {
  return (changeset.changes || []).map((change) => {
    const before = change.before_relations || [];
    const after = change.after_relations || [];
    const beforeIds = new Set(before.map((relation) => relation.alignment_id).filter(Boolean));
    const afterIds = new Set(after.map((relation) => relation.alignment_id).filter(Boolean));
    const kept = after.filter((relation) => relation.alignment_id && beforeIds.has(relation.alignment_id));
    const removed = before.filter((relation) => !relation.alignment_id || !afterIds.has(relation.alignment_id));
    const added = after.filter((relation) => !relation.alignment_id || !beforeIds.has(relation.alignment_id));
    return {
      changeType: change.change_type || changeset.change_type,
      before,
      after,
      removed,
      added,
      kept,
    };
  });
}

export function eventTimeline(changeset: RecoveryChangeSet): { from?: string | null; to: string; reason: string; at: string; actor: string }[] {
  return (changeset.events || []).map((event) => ({
    from: event.from_status,
    to: event.to_status,
    reason: event.reason,
    at: event.created_at,
    actor: `${event.actor_type}/${event.actor_id}`,
  }));
}
