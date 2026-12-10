# Data Format

All project data is UTF-8 JSON or UTF-8 text. JSON is written with two-space
indentation and Unix newlines. Primary IDs are deterministic and never random.

## Identifiers

| ID | Example | Meaning |
|---|---|---|
| Book | `BOOK_C6314891_12E21A80` | first 8 chars of source + target SHA-256 |
| Source chapter | `S_CH001` | source-side physical chapter ordinal |
| Target chapter | `T_CH001` | target-side physical chapter ordinal |
| Paragraph | `S_CH001_P0002` | side + chapter + node ordinal |
| Task group | `CH001` | neutral matched chapter-group ID |
| Task | `TASK_CH001` | stable task ID |
| Alignment | `AL_CH001_0002` | paragraph group within task group |
| Issue | `ISS_...` | agent supplied, validated by pattern and uniqueness |
| Review | `REV_<issue_id>` | stable review ID |

`CH001` can refer to one source chapter, one target chapter, or a logical group
containing multiple chapters after split/merge matching. `source_chapter_ids` and
`target_chapter_ids` are always arrays in task and alignment data.

## Raw and normalized text

Every paragraph stores:

- `raw_text`: text extracted from the XHTML node, preserving spaces, entities
  resolved by the XML parser, line breaks from `<br>`, punctuation, case and digits.
- `normalized_text`: NFC normalization, NBSP replacement, soft-hyphen removal,
  line-ending normalization, whitespace collapse and strip.

Normalization never changes punctuation, numbers, case, names or negation in any
other way. It never overwrites `raw_text`.

The paragraph location hash is SHA-256 of `raw_text` encoded as UTF-8 with
`CRLF`/`CR` converted to `LF`. Validation re-extracts the exact same text mode and
compares the hash.

## Extracted book

`extracted/source/book.json`:

```json
{
  "schema_version": "1.0.0",
  "book_id": "BOOK_...",
  "side": "source",
  "metadata": {
    "title": "...",
    "creators": ["..."],
    "language": "en",
    "publisher": "...",
    "isbn": "...",
    "identifiers": ["..."],
    "dates": [],
    "subjects": [],
    "description": "",
    "rights": ""
  },
  "epub_version": "3.0",
  "opf_path": "OEBPS/content.opf",
  "nav_path": "OEBPS/nav.xhtml",
  "ncx_path": null,
  "spine": [],
  "navigation": [],
  "source_sha256": "...",
  "parser_version": "1.0.0",
  "chapters": [],
  "parse_report": {}
}
```

Chapter summary entries in `chapters` carry IDs, titles, source files, spine indices,
node-type counts and paragraph counts. Full text is in `chapters/S_CH001.json`.

## Extracted chapter

```json
{
  "chapter_id": "S_CH001",
  "side": "source",
  "book_id": "BOOK_...",
  "ordinal": 1,
  "title": "Chapter One",
  "nav_label": "Chapter One",
  "source_files": ["OEBPS/Text/ch1.xhtml"],
  "spine_indices": [0],
  "is_front_matter": false,
  "paragraph_count": 3,
  "node_type_counts": {"CHAPTER_TITLE": 1, "BODY_PARAGRAPH": 2},
  "paragraphs": [],
  "footnote_links": [],
  "extraction_warnings": []
}
```

Paragraph:

```json
{
  "paragraph_id": "S_CH001_P0002",
  "chapter_id": "S_CH001",
  "node_type": "BODY_PARAGRAPH",
  "ordinal": 2,
  "raw_text": "Original text",
  "normalized_text": "Original text",
  "source_location": {
    "epub_path": "OEBPS/Text/ch1.xhtml",
    "spine_index": 0,
    "dom_xpath": "/html/body/section/p[1]",
    "text_sha256": "64-hex",
    "text_mode": "full",
    "cfi": null,
    "parent_tag": "section",
    "ancestor_tags": ["html", "body", "section"],
    "element_id": null,
    "attributes": {}
  },
  "footnote_refs": []
}
```

`text_mode` is one of:

- `full` — all descendant text of the element;
- `direct` — only text belonging to the block, excluding nested block descendants;
- `attribute:alt` or `attribute:title` — image alternative text.

CFI is optional and currently `null`; path + spine + XPath + hash is the required
locating mechanism. An XPath is absolute from the document root after namespace
normalization and resolves to exactly one element.

## Node types

Core types:

`BODY_PARAGRAPH`, `CHAPTER_TITLE`, `SECTION_HEADING`, `LIST_ITEM`,
`DEFINITION_ITEM`, `BLOCKQUOTE`, `ASIDE_CONTENT`, `FIGURE_CAPTION`, `IMAGE`,
`FOOTNOTE`, `ENDNOTE`, `TABLE_CONTENT`, `TABLE_HEADER`, `TABLE_CAPTION`,
`PREFORMATTED`, `HEADER_FOOTER`, `UNCLASSIFIED_CONTENT`, `DECORATIVE_TEXT`.

`HEADER_FOOTER` and decorative nodes can be extracted and packaged but are excluded
from the default audit coverage set. Special-content types are configured in
`coverage.special_node_types` and counted separately from body nodes.

## Chapter alignment

`alignment/chapters.json`:

```json
{
  "schema_version": "1.0.0",
  "alignment_version": "1.0.0",
  "book_id": "BOOK_...",
  "chapter_count": 2,
  "groups": [
    {
      "chapter_id": "CH001",
      "source_chapter_ids": ["S_CH001"],
      "target_chapter_ids": ["T_CH001", "T_CH002"],
      "relation": "ONE_TO_MANY",
      "status": "MEDIUM",
      "confidence": 0.78,
      "method": "SPAN_1_TO_2",
      "evidence": [],
      "needs_agent_alignment": true,
      "warnings": []
    }
  ],
  "unmatched_source": [],
  "unmatched_target": [],
  "warnings": []
}
```

Relations: `ONE_TO_ONE`, `ONE_TO_MANY`, `MANY_TO_ONE`, `UNMATCHED_SOURCE`,
`UNMATCHED_TARGET`, `UNCERTAIN`. A group always contains all chapters exactly once.

## Paragraph alignment

`alignment/paragraphs/CH001.json` contains `source_paragraph_ids`,
`target_paragraph_ids` and ordered groups:

```json
{
  "alignment_id": "AL_CH001_0002",
  "source_paragraph_ids": ["S_CH001_P0002"],
  "target_paragraph_ids": ["T_CH001_P0002", "T_CH001_P0003"],
  "status": "MEDIUM",
  "method": "STRUCTURE_SEQUENCE_DP_1_TO_2",
  "confidence": 0.66,
  "evidence": ["..."],
  "needs_agent_alignment": true
}
```

Unmatched groups have one side empty and status `UNMATCHED_SOURCE` or
`UNMATCHED_TARGET`. They are alignment anomalies, not translation findings.

## Task package

`task_manifest.json` records:

- task/book/chapter IDs;
- package fingerprint;
- source/target characters and paragraph counts;
- estimated tokens and byte size;
- `requires_chunking`;
- chunk definitions;
- files and required output path;
- schema path;
- rule/config versions.

The output path is relative to the book directory (`chapters/CH001/agent_result.json`)
and is repeated as an absolute path for local convenience.

`input.json` contains only the logical chapter group in scope. It includes full
source and target paragraph records, chapter metadata, alignment summary, context
slots and rule versions. Other chapters' full text is never attached. Book-level
metadata can be included in context.

`locations.json` maps every paragraph ID to its EPUB path, spine index, XPath, hash
and text mode.

`source.txt` / `target.txt` are readable renderings using `[paragraph_id]` markers.
They do not replace the JSON contract.

## Agent audit result

The root schema is `schemas/audit_result.schema.json`. Required root fields:

- `schema_version`, `book_id`, `chapter_id`
- `source_chapter_id`, `target_chapter_id`
- `agent`
- `review_scope`
- `reviewed_source_paragraph_ids`
- `reviewed_target_paragraph_ids`
- `coverage_exceptions`
- `issues`
- `chapter_summary`
- `notes`

Each issue has:

- `issue_id`, `chapter_id`
- `category`, `subtype`
- `severity` (integer 1-5), `confidence` (0-1)
- `source_evidence`
- `target_evidence`
- `description`, `semantic_difference`, `suggested_translation`
- `intent_assessment`
- `verification` (agent self-check)
- `tags`

Present evidence:

```json
{"paragraph_id": "S_CH001_P0002", "quote": "...", "status": "PRESENT"}
```

Target evidence may be absent:

```json
{
  "paragraph_id": null,
  "quote": null,
  "status": "ABSENT",
  "absence": {
    "checked_paragraph_ids": ["T_CH001_P0002"],
    "alignment_id": "AL_CH001_0002",
    "rationale": "The aligned candidate does not contain the source sentence."
  }
}
```

The source evidence must always be present. An absent target quote is never
fabricated. Candidate IDs must exist and intersect the source evidence's alignment
group.

`coverage_exceptions` entries:

```json
{
  "paragraph_id": "S_CH001_P0009",
  "side": "source",
  "exception_type": "NOT_AUDITABLE",
  "reason": "..."
}
```

## Verification report

`verification.json` is generated by Python. It contains:

- `overall_status`: `PASS`, `FAIL`, `PARTIAL`
- `completion_status`: `VERIFIED`, `NEEDS_REVIEW`, `INCOMPLETE`, `FAILED`
- checks: schema, semantic, evidence, coverage, alignment, locator source/target,
  high-severity reviews
- coverage counters
- issue summary
- high-severity review summary
- result SHA-256 and validator version

`audit.json` preserves the imported agent result, the accepted issue list, coverage
summary and validation status. It is not a replacement for `agent_result.json`.

## High-severity review result

Schema: `schemas/verification.schema.json`.

Verdicts:

`CONFIRMED`, `CONFIRMED_DOWNGRADED`, `CONFIRMED_UPGRADED`,
`PARTIALLY_CONFIRMED`, `REJECTED`, `NEEDS_HUMAN_REVIEW`.

Review files are separate under `verification/CHxxx/results/`. They never modify
`audit.json` or the agent's original issue text.

## Coverage definitions

- **total nodes** — all nodes whose type is in `coverage.audit_node_types`.
- **body nodes** — audit nodes excluding `coverage.special_node_types`.
- **special nodes** — footnotes, endnotes, captions, images, table nodes,
  preformatted, unclassified and decorative text.
- **matched** — paragraph is in a group other than `UNMATCHED_SOURCE` /
  `UNMATCHED_TARGET`.
- **reviewed** — listed by the agent in reviewed ID arrays.
- **exception** — explicitly listed by the agent and valid for this chapter group.
- **unreviewed** — audit node not in reviewed or exception sets.

A chapter is coverage-complete only when every audit node is accounted for.
Exception entries of type `DEFERRED`, `AMBIGUOUS_ALIGNMENT` or `OTHER` force
`NEEDS_REVIEW`.
