# Architecture

## Design goals

The product combines deterministic text processing, a local Web workflow and
optional AI-assisted review:

1. **Python preprocessing** — deterministic EPUB/TXT extraction, rule alignment,
   task packaging, evidence validation and reporting.
2. **AI-assisted review** — the local Web app can send only the selected task
   context to a Provider configured by the user. External agents can also consume
   task packages through the CLI workflow.
3. **Validation and reporting** — structural, evidentiary and location checks stay
   in Python. The application does not automatically rewrite source or target
   books.

Python validation decides whether an agent or model response is structurally
valid, locatable, complete within scope and eligible for reporting. It does not
treat a claim as a confirmed translation error solely because a model produced it.

## Layered structure

```text
Core CLI / library (cli.py, config.py)
  |
  +-- epub/             safe ZIP/XML parsing, navigation, extraction, locations
  +-- alignment/        rule alignment, optional semantic-candidate support
  +-- tasks/            task packages, state, recovery, external agent results
  +-- validation/       schema, evidence, coverage, locator and alignment checks
  +-- reports/          chapter/book statistics and Markdown/JSON reports
  +-- prompts/          versioned prompt registry and templates

Local Web application
  |
  +-- FastAPI API (api/)
  |     +-- projects, imports, extraction, approval-safe local security
  |     +-- rule alignment, manual calibration, AI alignment planning/execution
  |     +-- audit runs, review batches, recovery, logs, reports
  |     +-- Provider configuration (credentials stored locally)
  |
  +-- Services (services/, audit/)
  |     +-- project/extraction/alignment storage and validation
  |     +-- AiAlignmentService: bounded worker pool for alignment tasks
  |     +-- RunService + LocalWorker: bounded per-run audit task pool
  |     +-- Recovery/integrity/change-set services
  |
  +-- React/Vite frontend (apps/web/)
        +-- workbench, projects, alignment editor/reader, monitor
        +-- results/review, progress, recovery, logs, settings
```

## Data flow

```text
source/target books
  -> local import (original files stay read-only)
  -> extraction/versioning
  -> rule alignment + optional manual calibration/AI-assisted alignment
  -> audit task planning
  -> user-configured Provider request (only after the user starts a run)
  -> schema/evidence/coverage validation
  -> results, review dataset and optional reports
```

The CLI can also package chapter tasks for an external agent and import/validate
its JSON result. Both paths share the same validation and data conventions.

## Runtime and storage

- User data defaults to `%LOCALAPPDATA%\TranslationAudit` on Windows.
- Each project has its own directory and SQLite database for indexes/state.
- Durable task inputs, raw responses, validated results, events and reports are
  stored as UTF-8 JSON under the project data directory; `%LOCALAPPDATA%` is never
  packaged into source control or releases.
- The local API binds to loopback only and serves the prebuilt frontend in the
  portable package.
- A single local audit worker processes runs sequentially. Each audit run uses a
  bounded `ThreadPoolExecutor` controlled by its configured concurrency.
- AI alignment uses a bounded worker pool. Its configured concurrency is checked
  against the supported range `1–8` (default `4`).

## Concurrency boundaries

- Audit and AI alignment expose independent concurrency settings.
- API schemas reject non-integer values and values outside `1–8`; service methods
  enforce the same bounds for non-HTTP callers.
- New runs default to `4`. Existing valid stored values are preserved. Legacy
  values outside the current range are safely clamped when loaded; no schema
  migration is required.
- The audit worker executes one run at a time, so separate audit runs do not add
  their worker pools together.
- AI alignment uses one shared process-level pool; active alignment tasks across
  projects are limited by the current effective pool concurrency. Provider rate
  limits and network capacity can reduce real throughput further.

## Failure isolation

- EPUB errors include archive/member context; a parse failure in a spine document
  does not silently skip text.
- Each audit task owns its SQLite connection; no database transaction is held
  while a Provider request is in flight.
- Failed/cancelled tasks release their execution slots and remain traceable.
- Task packages and validation files are written atomically.
- High-severity reviews and recovery records are stored separately from original
  audit results.
- Reports are generated from stored JSON and mark incomplete chapters clearly.

## Configuration and non-goals

Operational thresholds and limits live in `config/` and schema/version metadata in
`config/schema_version.json`. Provider credentials are stored only in the local
user-data credential store, never in `config/` or the repository.

Non-goals:

- automatic translation or rewriting imported books;
- implicit network calls without a user-started action;
- bundling Provider credentials or book content in releases;
- assuming higher concurrency is compatible with every Provider's rate limits.
