# Translation Audit

A local, self-hosted framework for evidence-backed **English → Chinese translation
auditing** of EPUB and TXT books. It combines deterministic preprocessing and
validation with optional, user-configured AI provider review and a browser UI.

The project has two cooperating layers:

1. **Deterministic core** (`src/translation_audit`): EPUB/TXT import, text
   extraction, chapter and paragraph alignment, task packaging, JSON-Schema and
   evidence validation, interruption recovery and report generation.
2. **Local web application**: a FastAPI service (`src/translation_audit/api`) and a
   React/Vite UI (`apps/web`). Both bind to `127.0.0.1` and are started by the
   launcher. Users import their own books, run chapter audits through a provider
   they configure, review issues, and export reports.

Original EPUB/TXT files are always opened **read-only**. The tool never rewrites
them and never uploads a book anywhere.

## Status

- Stages 10–28 are complete. Stage 28 (political/geopolitical integrity) finished
  as `PASS_WITH_REVIEW`.
- Prompt `translation_audit.chapter_audit` **1.3.0** is registered and is the
  default for new runs. It has **not** yet been validated against a live provider;
  Stage 28 validation was offline and rule-based.
- The Stage 28 full-book scan produces **candidate** findings. Candidates are not
  confirmed translation errors and require human review. The system does not infer
  translator motive, censorship intent, or political affiliation.

## Core capabilities

- Safe EPUB 2 / EPUB 3 reading through ZIP + XML without extracting to disk.
- Container, OPF, manifest, spine, EPUB 3 Navigation and EPUB 2 NCX parsing.
- XHTML block classification (`CHAPTER_TITLE`, `BODY_PARAGRAPH`, `LIST_ITEM`,
  `BLOCKQUOTE`, `FOOTNOTE`, `ENDNOTE`, `FIGURE_CAPTION`, tables, headers/footers,
  and more).
- Stable IDs and XPath locations with raw-text SHA-256 hashes.
- TXT segmentation support.
- Conservative chapter matching (one-to-one, one-to-many, many-to-one, unmatched).
- Conservative paragraph alignment with split (1:N) and merge (N:1) candidates.
- Whole-chapter task packages with source/target text, alignment, locations,
  rules, context slots and token estimates.
- JSON-Schema validation of AI audit results, with two-sided evidence checks and
  full chapter coverage validation.
- Impact-aware severity calibration: original model severity, calibrated severity
  and confidence are stored separately.
- Political and geopolitical integrity checks (Stage 28): political concepts,
  geopolitical entities, political actors, relationships, historical framing and
  viewpoint shifts, each backed by explicit evidence.
- Cross-paragraph pattern records for repeated entity/concept shifts. Patterns are
  advisory and never replace individual issues.
- Truncation recovery, interruption recovery and atomic writes.
- Per-chapter and consolidated Markdown/JSON reports.
- React UI for projects, extraction, alignment, runs, results, recovery review and
  provider settings.

## Requirements

- Windows for the bundled launcher (the Python core also runs on Linux/macOS).
- Python 3.10+.
- Node.js 18+ only for frontend development builds.

## Install

Windows PowerShell:

```powershell
cd Translation_Audit
uv venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

Frontend dependencies:

```powershell
cd apps\web
npm install
```

Linux/macOS:

```bash
cd Translation_Audit
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
```

If the package is installed outside the repository, set `TAUDIT_RESOURCE_ROOT` to
the directory containing `config/` and `schemas/`, or use the data files installed
under `share/translation_audit`.

## Run locally

Development mode (API + Vite dev server):

```powershell
start-translation-audit.bat
```

Production mode (API + built frontend):

```powershell
start-translation-audit-production.bat
```

Default local endpoints:

- API: `http://127.0.0.1:8010`
- Web UI: `http://127.0.0.1:5173` (development) or the production port reported by the launcher

The deterministic CLI remains available:

```bash
taudit --help
```

## Data storage and privacy boundary

**Public repository (source code):** application source, tests, schemas, prompt
templates, sanitized documentation, configuration templates and dependency
manifests.

**Local private data (never committed):**

- User databases, projects, runs, issues and provider request/response history.
- Uploaded or imported EPUB/TXT files.
- API keys and provider configuration.
- Logs and local recovery data.
- Real audit results and full-book scan output.

User data is stored outside the repository under:

```text
%LOCALAPPDATA%\TranslationAudit
```

Provider API keys are entered in the local UI and stored in that local data
directory. They are never written into the repository. `.gitignore` excludes local
data, databases, logs, environment files, generated artifacts and historical stage
working directories.

## Tests

Backend:

```bash
.venv\Scripts\python.exe -m pytest -q
```

Frontend:

```bash
cd apps\web
npm test
npm run build
```

As of Stage 28 the backend suite passed 468 tests and the frontend suite passed 38
tests. Stage 29 adds UI coverage and re-runs both suites; see
`artifacts/stage29/regression/` in the local working copy.

## Documentation

Core documents:

- [Architecture](docs/ARCHITECTURE.md)
- [Data format](docs/DATA_FORMAT.md)
- [EPUB parsing and security](docs/EPUB_PARSING.md)
- [Alignment](docs/ALIGNMENT.md)
- [Agent integration](docs/AGENT_INTEGRATION.md)
- [Validation](docs/VALIDATION.md)
- [Demo](docs/DEMO.md)
- [Engineering acceptance](docs/ENGINEERING_ACCEPTANCE.md)
- [Publication and privacy boundary](docs/PUBLICATION_AND_PRIVACY.md)
- [Documentation structure](docs/DOCUMENTATION_STRUCTURE.md)

Historical stage reports remain in `docs/` locally but are excluded from
publication because they contain machine-specific paths and real run evidence.

## Security

- EPUBs are opened read-only and are never extracted to disk.
- ZIP paths are validated against absolute paths, drive letters and `..` traversal.
- Duplicate paths, encrypted entries, symbolic links, oversized entries and
  suspicious compression ratios are rejected.
- XML parsing disables network access, DTD loading and entity expansion.
- All writes use a temporary file and atomic replace.
- Provider calls are made only when the user starts a run and configures a provider.

## Known limitations

- Only linear spine XHTML is audited; non-linear spine items are recorded and skipped.
- Footnote/endnote documents outside the spine are not followed; links are marked
  unresolved instead of guessed.
- Chapter boundary selection uses navigation hierarchy heuristics.
- Strict XML parsing is the default; malformed HTML recovery is opt-in.
- Rendering, CSS-hidden semantics, page layout and print pagination are out of scope.
- The political/geopolitical lexicon is not a closed world; unlisted entities and
  concepts are not automatically detected.
- Candidate scans and pattern records are advisory and require human review.
- Prompt 1.3.0 still needs a live-provider validation run before production claims.
- There is currently no Git repository in the project directory; GitHub publication
  was not performed.

## License

MIT. See [LICENSE](LICENSE).
