import { describe, expect, it } from "vitest";
import type { RecoveryCapability, RecoveryChangeSet, RecoverySuggestion } from "../api/types";
import {
  canApplyChangeSet,
  canApproveChangeSet,
  canUndoChangeSet,
  canValidateChangeSet,
  diffRows,
  eventTimeline,
  isReadOnly,
  relationKind,
  relationTone,
  statusTone,
  suggestionToChangesetPayload,
} from "../recovery/model";

const capability: RecoveryCapability = {
  project_id: "PRJ_TEST",
  read_only: false,
  write_enabled: true,
  apply_enabled: true,
  undo_enabled: true,
  protected: false,
  test_project: true,
  reason: "test project",
};

const readOnlyCapability: RecoveryCapability = {
  ...capability,
  read_only: true,
  write_enabled: false,
  apply_enabled: false,
  undo_enabled: false,
  protected: true,
  test_project: false,
  reason: "read only",
};

function changeset(status: string): RecoveryChangeSet {
  return {
    changeset_id: "CHG_1",
    project_id: "PRJ_TEST",
    snapshot_id: "S",
    semantic_snapshot_hash: "H",
    input_digest: "D",
    suggestion_id: "SUG_1",
    chapter_id: "CH001",
    change_type: "SHIFT_ALIGNMENT",
    expected_overlay_version: 5,
    changes: [
      {
        change_type: "SHIFT_ALIGNMENT",
        before_relations: [
          { alignment_id: "A1", source_paragraph_ids: ["S1"], target_paragraph_ids: ["T1"], status: "HIGH" },
          { alignment_id: "A2", source_paragraph_ids: ["S2"], target_paragraph_ids: ["T2"], status: "HIGH" },
        ],
        after_relations: [
          { alignment_id: "A1", source_paragraph_ids: ["S1"], target_paragraph_ids: ["T2"], status: "HIGH" },
          { alignment_id: "A2", source_paragraph_ids: ["S2"], target_paragraph_ids: ["T1"], status: "HIGH" },
        ],
        affected_source_paragraph_ids: ["S1", "S2"],
        affected_target_paragraph_ids: ["T1", "T2"],
        preserved_relations: [],
        reason: "shift",
      },
    ],
    affected_paragraph_ids: ["S1", "S2", "T1", "T2"],
    affected_alignment_ids: ["A1", "A2"],
    status,
    reason: "test",
    created_at: "2026-12-08T00:00:00Z",
    updated_at: "2026-12-08T00:00:00Z",
    validation_result: {},
    apply_record: {},
    undo_record: {},
    events: [],
    conflicts: [],
    is_test_fixture: true,
  };
}

const suggestion: RecoverySuggestion = {
  suggestion_id: "SUG_1",
  task_id: "RST_1",
  window_id: "AWIN_1",
  attempt_id: "ATT_1",
  hypothesis_type: "REPLACE_RELATION",
  schema_valid: true,
  program_valid: true,
  structural_validity: "VALID",
  semantic_confidence: 0.4,
  status: "ACCEPTABLE",
  validation_errors: [],
  warnings: [],
  is_test_fixture: true,
  created_at: "2026-12-08T00:00:00Z",
  suggestion: {
    suggestion_id: "SUG_1",
    hypothesis_type: "REPLACE_RELATION",
    current_relations: [{ alignment_id: "A1", source_paragraph_ids: ["S1"], target_paragraph_ids: ["T1"], status: "HIGH" }],
    proposed_relations: [{ alignment_id: null, source_paragraph_ids: ["S1"], target_paragraph_ids: ["T2"], status: "HIGH" }],
    affected_source_paragraph_ids: ["S1"],
    affected_target_paragraph_ids: ["T1"],
    preserved_relations: [],
    unresolved_relations: [],
    evidence: [{ observation: "evidence" }],
    reasoning: "reason",
    confidence: 0.4,
    alternative_explanations: [],
    limitations: [],
  },
};

describe("recovery relation model", () => {
  it("classifies 1:1, 1:N, N:1 and unmatched relations", () => {
    expect(relationKind({ source_paragraph_ids: ["S1"], target_paragraph_ids: ["T1"], status: "HIGH" })).toBe("ONE_TO_ONE");
    expect(relationKind({ source_paragraph_ids: ["S1"], target_paragraph_ids: ["T1", "T2"], status: "HIGH" })).toBe("ONE_TO_MANY");
    expect(relationKind({ source_paragraph_ids: ["S1", "S2"], target_paragraph_ids: ["T1"], status: "HIGH" })).toBe("MANY_TO_ONE");
    expect(relationKind({ source_paragraph_ids: ["S1"], target_paragraph_ids: [], status: "UNMATCHED_SOURCE" })).toBe("UNMATCHED_SOURCE");
    expect(relationKind({ source_paragraph_ids: [], target_paragraph_ids: ["T1"], status: "UNMATCHED_TARGET" })).toBe("UNMATCHED_TARGET");
    expect(relationKind({ source_paragraph_ids: ["S1", "S2"], target_paragraph_ids: ["T1", "T2"], status: "HIGH" })).toBe("MANY_TO_MANY");
  });

  it("uses warning tone for unresolved and danger for unmatched", () => {
    expect(relationTone("UNRESOLVED")).toBe("warning");
    expect(relationTone("UNMATCHED_SOURCE")).toBe("danger");
    expect(relationTone("ONE_TO_ONE")).toBe("success");
  });

  it("maps structural and lifecycle statuses without claiming success", () => {
    expect(statusTone("VALID")).toBe("success");
    expect(statusTone("INVALID")).toBe("danger");
    expect(statusTone("STALE")).toBe("danger");
    expect(statusTone("INSUFFICIENT_EVIDENCE")).toBe("accent");
  });

  it("maps a replacement suggestion to a changeset payload", () => {
    const payload = suggestionToChangesetPayload(suggestion, {
      scan_id: "SCAN_1",
      window_id: "AWIN_1",
      task_id: "RST_1",
    }) as Record<string, any>;
    expect(payload.change_type).toBe("REPLACE_RELATION");
    expect(payload.suggestion_id).toBe("SUG_1");
    expect(payload.changes[0].before_relations[0].alignment_id).toBe("A1");
    expect(payload.changes[0].after_relations[0].target_paragraph_ids).toEqual(["T2"]);
  });

  it("keeps current relations for KEEP_CURRENT", () => {
    const keep = { ...suggestion, hypothesis_type: "KEEP_CURRENT" };
    const payload = suggestionToChangesetPayload(keep, {}) as Record<string, any>;
    expect(payload.change_type).toBe("KEEP_CURRENT");
    expect(payload.changes[0].before_relations).toEqual(payload.changes[0].after_relations);
  });

  it("turns MARK_UNRESOLVED relations into unresolved proposals", () => {
    const mark = { ...suggestion, hypothesis_type: "MARK_UNRESOLVED" };
    const payload = suggestionToChangesetPayload(mark, {}) as Record<string, any>;
    expect(payload.change_type).toBe("MARK_UNRESOLVED");
    expect(payload.changes[0].after_relations[0].status).toBe("UNRESOLVED");
  });

  it("does not create a changeset from INSUFFICIENT_EVIDENCE", () => {
    const insufficient = { ...suggestion, hypothesis_type: "INSUFFICIENT_EVIDENCE" };
    expect(suggestionToChangesetPayload(insufficient, {})).toBeNull();
  });

  it("shows every SHIFT_ALIGNMENT relation and the removed/added counts", () => {
    const rows = diffRows(changeset("VALIDATED"));
    expect(rows[0].before).toHaveLength(2);
    expect(rows[0].after).toHaveLength(2);
    expect(rows[0].kept).toHaveLength(2);
    expect(rows[0].removed).toHaveLength(0);
    expect(rows[0].added).toHaveLength(0);
    expect(rows[0].changeType).toBe("SHIFT_ALIGNMENT");
  });

  it("orders event history as returned by the backend", () => {
    const value = changeset("APPLIED");
    value.events = [
      { event_id: "E1", changeset_id: "CHG_1", to_status: "DRAFT", actor_type: "LOCAL_USER", actor_id: "LOCAL_USER", reason: "created", created_at: "2026-12-08T00:00:00Z", details: {} },
      { event_id: "E2", changeset_id: "CHG_1", from_status: "DRAFT", to_status: "VALIDATED", actor_type: "LOCAL_USER", actor_id: "LOCAL_USER", reason: "validated", created_at: "2026-12-08T00:01:00Z", details: {} },
    ];
    expect(eventTimeline(value).map((item) => item.to)).toEqual(["DRAFT", "VALIDATED"]);
  });
});

describe("recovery permission gating", () => {
  it("allows validation only for DRAFT or CONFLICTED", () => {
    expect(canValidateChangeSet(changeset("DRAFT"))).toBe(true);
    expect(canValidateChangeSet(changeset("CONFLICTED"))).toBe(true);
    expect(canValidateChangeSet(changeset("VALIDATED"))).toBe(false);
    expect(canValidateChangeSet(changeset("STALE"))).toBe(false);
  });

  it("never auto-approves VALID", () => {
    expect(canApproveChangeSet(changeset("VALIDATED"), capability)).toBe(true);
    expect(canApproveChangeSet(changeset("DRAFT"), capability)).toBe(false);
    expect(canApproveChangeSet(changeset("CONFLICTED"), capability)).toBe(false);
    expect(canApproveChangeSet(changeset("STALE"), capability)).toBe(false);
    expect(canApproveChangeSet(changeset("INVALID"), capability)).toBe(false);
  });

  it("blocks approval and apply for read-only projects", () => {
    expect(canApproveChangeSet(changeset("VALIDATED"), readOnlyCapability)).toBe(false);
    expect(canApplyChangeSet(changeset("APPROVED"), readOnlyCapability)).toBe(false);
    expect(canUndoChangeSet(changeset("APPLIED"), readOnlyCapability)).toBe(false);
    expect(isReadOnly(readOnlyCapability)).toBe(true);
  });

  it("allows apply only for APPROVED and undo only for APPLIED on writable projects", () => {
    expect(canApplyChangeSet(changeset("APPROVED"), capability)).toBe(true);
    expect(canApplyChangeSet(changeset("VALIDATED"), capability)).toBe(false);
    expect(canUndoChangeSet(changeset("APPLIED"), capability)).toBe(true);
    expect(canUndoChangeSet(changeset("APPROVED"), capability)).toBe(false);
  });
});
