# Validation

## Purpose

Validation is deterministic and independent of the agent that produced the result.
It does not decide whether a translation is natural or semantically right. It
decides whether the agent's output:

- matches the required structure;
- references real paragraphs;
- quotes text that exists;
- respects alignment groups;
- accounts for every auditable node;
- can be re-located in the original EPUB by path, spine, XPath and hash;
- has completed independent reviews for severity 4-5 issues.

## Validation order

```text
JSON parse / schema
  -> chapter identity and category semantics
  -> evidence quotes and alignment groups
  -> coverage
  -> alignment integrity
  -> original EPUB locator checks (source + target)
  -> high-severity review status
  -> completion decision
```

A schema failure short-circuits the later checks because field access is unsafe.
Other failures are all recorded in `verification.json`.

## JSON Schema checks

Schemas are Draft 2020-12 and live in `schemas/`:

- `book.schema.json`
- `chapter.schema.json`
- `alignment.schema.json`
- `audit_result.schema.json`
- `verification.schema.json`
- `manifest.schema.json`
- `chapter_verification.schema.json`

The audit schema enforces required issue fields, enum categories/subtypes, severity
range, confidence range, ID patterns, evidence shapes and the `ABSENT` structure.
Additional semantic checks enforce:

- exact book/chapter IDs;
- source/target chapter IDs belong to the task group;
- unique issue IDs;
- subtype belongs to the declared category;
- intent level is known;
- `SUSPICIOUS`/`DIRECT_EVIDENCE` intent has a rationale.

## Evidence validation

For each issue:

1. Source evidence must be `PRESENT` and its paragraph must belong to the source
   chapter group.
2. The source quote must occur after explicit evidence normalization
   (NFC, NBSP, whitespace collapse, case-folding). Punctuation/digits are not
   otherwise altered.
3. Target `PRESENT` evidence must belong to the target group and its quote must
   occur in the paragraph.
4. Source and target `PRESENT` evidence must be in the same paragraph alignment
   group. This prevents cross-chapter or cross-paragraph evidence mixing.
5. Optional offsets, if supplied, must match the normalized quote occurrence.
6. Target `ABSENT` evidence must have:
   - `paragraph_id: null` and `quote: null`;
   - at least one checked target paragraph ID;
   - checked IDs that exist;
   - at least one checked candidate from the source evidence's alignment group;
   - a non-empty rationale.
7. An `ABSENT` target is never converted into fabricated text.

The validator also checks that present evidence nodes are declared reviewed, so
the issue list cannot reference an unreviewed paragraph.

## Coverage validation

Required scope is the set of all nodes in `config/coverage/audit_node_types` for the
chapter group. `review_scope` must contain all of them. Any reviewed or exception ID
must belong to the chapter group and the scope.

For each side:

- total auditable nodes;
- body nodes (non-special);
- special nodes (footnotes, captions, images, table nodes, unclassified, etc.);
- matched nodes from alignment;
- unmatched nodes;
- reviewed nodes;
- unreviewed nodes;
- exceptions.

A node is covered if it is either reviewed or explicitly listed as an exception.
Unreviewed nodes make completion `INCOMPLETE`; they are never silently ignored.

Exception behavior:

- `DEFERRED`, `AMBIGUOUS_ALIGNMENT` and `OTHER` force `NEEDS_REVIEW`;
- `NOT_AUDITABLE` can count as accounted for, but remains visible in the report.

Special content is counted separately and never folded into normal body paragraph
rates.

## Locator validation

Every extracted paragraph, not only issue evidence, is checked against the imported
EPUB copy:

- EPUB path exists;
- spine index maps to that path;
- absolute XPath resolves to exactly one element;
- the stored text mode re-extracts the same text;
- SHA-256 matches the stored value.

There is no fallback search and no heuristic relocation. A missing XPath or hash
mismatch fails the chapter. This detects extraction corruption, wrong chapter/paragraph
references and modified stored data.

## Alignment re-check

The validator re-checks paragraph alignment integrity before accepting coverage:

- all paragraph IDs exist exactly once;
- status and one-sided arrays agree;
- no duplicate alignment IDs;
- no order regression;
- group sizes are within config.

## High-severity review handling

Severity 4-5 issues require independent review. `taudit verify` creates one task per
issue. Review results are stored separately.

Completion behavior:

- no high-severity issues: review status `NOT_REQUIRED`;
- at least one missing review: `PENDING`;
- invalid review JSON/schema/reference: `INVALID`;
- verdict `NEEDS_HUMAN_REVIEW`: `NEEDS_HUMAN_REVIEW`;
- all valid and confirmed/rejected/partially confirmed: `COMPLETE`.

A chapter cannot become `VERIFIED` while any of these are true:

- schema, evidence, alignment or locator check failed;
- coverage has unreviewed nodes;
- high-severity reviews are pending, invalid or need humans;
- coverage has deferred/ambiguous exceptions.

## Completion status

| Status | Meaning |
|---|---|
| `VERIFIED` | All checks pass, all nodes accounted for, all high-severity reviews resolved |
| `NEEDS_REVIEW` | Validation passed but high-severity/manual review remains |
| `INCOMPLETE` | Coverage incomplete or result partially validated |
| `FAILED` | Schema, evidence, alignment or location failure |

`overall_status` uses `PASS` when structural/evidentiary validation passed, even if
reviews are still pending. `completion_status` carries the stricter operational
state. Reports show both.

## Command behavior

```bash
taudit validate --chapter CH001
taudit validate --all
```

Writes:

- `chapters/CH001/audit.json`
- `chapters/CH001/verification.json`
- updates `chapters/CH001/status.json`
- updates SQLite state

It never overwrites `agent_result.json`.

## What Python does not prove

- It does not prove a style or tone judgement is correct.
- It does not prove an intent assessment is true.
- It does not accept a missing translation as a fact unless the agent supplied
  structured absent evidence and the high-severity review (when required) survives.
- It does not decide that every accepted issue must be changed in the book.
