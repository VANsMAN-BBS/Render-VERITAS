# Architecture

## Design goals

The system separates three responsibilities:

1. **Python preprocessing** — deterministic extraction, matching and packaging.
2. **External agent review** — semantic reading and issue creation.
3. **Python validation and reporting** — structural, evidentiary and location checks.

Python never decides that a translation is semantically correct or incorrect. It
only decides whether an agent's claim is structurally valid, locatable, complete
within scope, and eligible for reporting.

## Layered structure

```text
CLI (cli.py)
  |
  +-- config.py / Workspace / Project
  |
  +-- epub/
  |     container.py     safe ZIP + XML
  |     opf_parser.py    metadata / manifest / spine
  |     navigation.py    EPUB3 nav + EPUB2 NCX
  |     xhtml_parser.py  block nodes / classification / text modes
  |     extractor.py     chapter segmentation + stable IDs
  |     locator.py       re-resolve path/XPath/hash
  |     reader.py        facade + extracted JSON persistence
  |
  +-- alignment/
  |     similarity.py          structural score and optional provider
  |     chapter_matcher.py     sequence DP with split/merge
  |     paragraph_matcher.py   sequence DP with split/merge
  |     alignment_validator.py deterministic alignment checks
  |     pipeline.py            align + persist
  |
  +-- tasks/
  |     package_builder.py  isolated chapter packages + chunks
  |     task_manager.py     state transitions
  |     state_manager.py    SQLite index + JSON status
  |     recovery.py         rebuild state from durable files
  |     review_manager.py   severity 4-5 review tasks/results
  |     result_ingest.py    import and merge agent outputs
  |
  +-- validation/
  |     schema_validator.py
  |     evidence_validator.py
  |     coverage_validator.py
  |     locator_validator.py
  |     alignment_check.py
  |     result_validator.py
  |
  +-- reports/
        statistics.py
        chapter_report.py
        book_report.py
```

## Data flow

```text
source.epub ─┐
             ├─ safe archive -> OPF/spine/nav -> XHTML nodes -> extracted source JSON
target.epub ─┘                                               -> extracted target JSON
                                                               |
                                                               v
                                                   chapter alignment + paragraph alignment
                                                               |
                                                               v
                                                  chapters/CHxxx task package (JSON/text)
                                                               |
                                                 external agent writes agent_result.json
                                                               |
                                                               v
                                      schema -> identity -> evidence -> coverage -> locator
                                                               |
                                      severity 4-5 review tasks / review results
                                                               |
                                                               v
                                      audit.json + verification.json + report.md
                                                               |
                                                               v
                           consolidated_report.json/md, critical_issues.md, patterns, stats
```

## Storage model

Workspace:

```text
workspace/
├── active_book.json
└── books/
    └── BOOK_<source8>_<target8>/
        ├── project.json
        ├── state.db
        ├── input/
        │   ├── source.epub
        │   └── target.epub
        ├── extracted/
        │   ├── source/{book.json,chapters/*.json}
        │   └── target/{book.json,chapters/*.json}
        ├── alignment/
        │   ├── chapters.json
        │   └── paragraphs/CHxxx.json
        ├── chapters/CHxxx/
        │   ├── input.json, source.txt, target.txt
        │   ├── alignment.json, locations.json, context.json
        │   ├── task_manifest.json, status.json
        │   ├── agent_result.template.json
        │   ├── agent_result.json
        │   ├── audit.json, verification.json, report.md
        │   └── chunks/*.json and chunk results
        ├── verification/CHxxx/{tasks,results,index.json}
        └── reports/*
```

Imported EPUBs are copied into the project so an analysis can be reproduced even
if the original path changes. The copies are only ever opened read-only; the
original files are never written.

## State model

Statuses: `PENDING`, `PROCESSING`, `COMPLETED`, `PARTIAL`, `FAILED`,
`NEEDS_REVIEW`, `VERIFIED`.

Each task stores separate dimensions:

- `package_status`
- `validation_status`
- `verification_status` (high-severity reviews)
- `report_status`
- `input_sha256` / `result_sha256`
- history and last error

JSON `status.json` is written atomically. SQLite holds an index and event log.
Agent handoff never depends on SQLite.

## Failure isolation

- EPUB errors are raised with the archive path/member context. A parse failure in a
  spine XHTML document stops extraction rather than silently skipping text.
- Each chapter package is independent. A failed chapter does not invalidate other
  chapters.
- Validation writes both `audit.json` and `verification.json` only after checks run.
- Reports are generated only from stored JSON and mark incomplete chapters clearly.
- High-severity review results live under `verification/` and never overwrite the
  initial audit.
- Atomic writes use a temporary file in the destination directory then `os.replace`.

## Configuration boundaries

All key operational values are in `config/default.json`, including EPUB limits,
token thresholds, matching thresholds, group spans and audit node types. The
schema/version values are in `config/schema_version.json`.

The parser and validator versions are stamped into extracted data and verification
reports. The task package records a fingerprint of paragraph hashes, alignment,
rules and task settings.

## Non-goals enforced by architecture

- No model SDK import.
- No network call in the codebase.
- No automatic translation.
- No EPUB write-back.
- No final audit prompt.
- No assumption that a low-confidence alignment is a translation omission.
