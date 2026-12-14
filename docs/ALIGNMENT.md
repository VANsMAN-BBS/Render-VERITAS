# Alignment

## Principles

Alignment is a candidate-generation problem, not a translation-quality judgement.

- The system never derives an omission issue from an unmatched node.
- It never raises confidence solely because lengths are similar.
- It never uses English/Chinese string equality as proof of alignment.
- Low-confidence and split/merge groups are explicitly marked for agent review.

## Chapter matching

Inputs: source chapters in ordinal order and target chapters in ordinal order.

A monotonic DP maximizes positive match gain. It may choose:

- 1:1;
- 1:N up to `matching.chapter.max_group_span` (default 3);
- N:1 up to the same span;
- skip/gap, which becomes `UNMATCHED_SOURCE` or `UNMATCHED_TARGET`.

A 2:2 transition is intentionally not generated for chapters. It is better to leave
unclear boundaries unmatched than to invent a compound pairing.

### Score components

- **Position** — normalized relative position in the book's chapter sequence.
- **Length** — target/source non-whitespace character ratio against the book-level
  expected ratio, using log-distance.
- **Numbers** — Jaccard overlap of Arabic numeral tokens. This is a strong
  cross-language anchor (years, chapter numbers, quantities).
- **Latin tokens** — overlap of Latin word tokens, useful for retained proper names.
- **Title** — character n-gram overlap only when titles share a script; not used
  across English/Chinese.
- **Type** — chapter paragraph-type compatibility, a weak structural signal.

If no cross-language anchor (numbers, Latin tokens, comparable title or optional
semantic score) exists, confidence is capped at 0.74. A structurally plausible but
unanchored match can be `MEDIUM` but not `HIGH`.

### Dynamic program

For each state `(i, j)`, candidate operations are:

- one skip on either side;
- a match span `(a, b)`.

A match is only allowed when its score is at or above the configured threshold.
Its gain is `score - threshold - group_size_penalty * (a + b - 2)`. Skipping has no
positive score. The program is monotonic, so source and target order are preserved.

Backtracking then rebuilds every chapter exactly once, including unmatched groups.

### Confidence

Default bands:

- `HIGH`: score >= 0.78
- `MEDIUM`: score >= 0.62
- `LOW`: score >= 0.38
- below 0.38: no match

A chapter group with more than one chapter on either side is capped at `MEDIUM` or
`LOW` and always sets `needs_agent_alignment=true`.

## Paragraph matching

The same monotonic DP runs over paragraphs inside one matched chapter group.
Groups may be 1:1, 1:N or N:1 up to `matching.paragraph.max_group_size` (default 3),
with gap operations for unmatched paragraphs.

### Score components

- length against the chapter/group target/source character ratio;
- normalized relative position;
- numeric overlap;
- Latin token overlap;
- sentence-boundary count similarity;
- node-type compatibility (title/heading vs body/list/quote etc.);
- optional semantic provider score.

The absence of an anchor caps confidence, and a body paragraph is penalized if
matched against a heading. Split/merge groups set `needs_agent_alignment=true`.

### Why omissions are not automatic

An extra source paragraph produces an `UNMATCHED_SOURCE` alignment group. That only
means "no target candidate exceeded the conservative threshold". The external agent
must inspect context and decide whether it is an omission, a merge, a formatting
difference, or an alignment error. If the agent claims an omission, it must supply
`ABSENT` target evidence with candidate checks and rationale, and Python validates
that evidence structure.

## Optional semantic provider

`alignment/similarity.py` defines:

```python
class SimilarityProvider(Protocol):
    name: str

    def score(self, source_text: str, target_text: str, *,
              context: dict[str, object] | None = None) -> float | None: ...
```

The CLI similarity hook is an optional protocol; callers may pass one into
`align_paragraphs`. Provider errors are recorded as unavailable for that candidate;
the structural score remains usable. The hook never overrides schema, evidence or
location checks.

## AI-assisted alignment in the local Web app

The local Web app provides a separate AI-assisted alignment workflow for ambiguous
candidate groups. After rule alignment, users can plan AI alignment tasks and run
them with their configured Provider. Only the candidate groups in each task are
sent; the whole book is not sent at once.

- Suggestions are validated and stored for review; they are not silently treated
  as manual overrides.
- Scoped realignment and retry use the same validation and snapshot checks.
- Alignment concurrency is configurable independently from audit concurrency:
  default `4`, supported range `1–8`, enforced by both API validation and the
  alignment service's bounded worker pool.
- Actual throughput still depends on Provider capability and rate limits.

## Validation of alignment files

`alignment/alignment_validator.py` checks:

- every source/target chapter appears exactly once in chapter groups;
- relation cardinality matches the arrays;
- group IDs and alignment IDs are unique and well-formed;
- confidence is 0-1 and status is recognized;
- groups do not exceed configured spans;
- every paragraph appears exactly once in paragraph groups;
- unmatched status and one-sided IDs agree;
- source and target paragraph order never regresses;
- unmatched summary arrays match unmatched groups.

Invalid alignment files stop the pipeline before packaging.

## Configuration

Relevant `config/default.json` keys:

```json
{
  "matching": {
    "chapter": {
      "min_pair_score": 0.38,
      "min_group_score": 0.32,
      "max_group_span": 3,
      "group_size_penalty": 0.015,
      "position_weight": 0.25,
      "length_weight": 0.25,
      "number_weight": 0.30,
      "title_weight": 0.20
    },
    "paragraph": {
      "min_pair_score": 0.38,
      "min_group_score": 0.34,
      "group_size_penalty": 0.01,
      "max_group_size": 3,
      "length_sigma": 1.15,
      "number_weight": 0.35,
      "length_weight": 0.45,
      "context_weight": 0.20
    }
  }
}
```

Changing matching configuration should be followed by `taudit align --force` and
repackaging. Existing agent results are preserved but will require revalidation and
may be marked `NEEDS_REVIEW`.

## Current limitations

- No cross-lingual dictionary or model is bundled, so short paragraphs without
  numbers/names rely mostly on sequence and length. They are intentionally not
  reported as high-confidence matches.
- Unusual chapter structures (multiple parts, interludes, duplicate nav labels) may
  require `epub.chapter_nav_depth` adjustment.
- The DP does not enumerate all possible ambiguity alternatives. Ambiguous areas
  are surfaced through low confidence, split/merge flags and unmatched groups rather
  than hidden.
- The alignment data model reserves `OUT_OF_ORDER`, but the automatic matcher is
  monotonic. Deliberately reordered chapter sequences should be reviewed or aligned
  manually rather than silently forced into physical order.
