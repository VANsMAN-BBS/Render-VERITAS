# Documentation Structure

This document describes the **public** documentation layout. Historical development
reports and local audit evidence are intentionally not part of the public tree.

## Public documents

| Path | Purpose |
|---|---|
| `README.md` | Project overview, install, run, data boundary, limitations |
| `LICENSE` | License terms (ownership pending confirmation) |
| `docs/ARCHITECTURE.md` | System architecture and module responsibilities |
| `docs/DATA_FORMAT.md` | Workspace and data file formats |
| `docs/EPUB_PARSING.md` | EPUB parsing and archive security |
| `docs/ALIGNMENT.md` | Chapter and paragraph alignment |
| `docs/AGENT_INTEGRATION.md` | Task packages and external agent integration |
| `docs/VALIDATION.md` | Validation rules and evidence checks |
| `docs/DEMO.md` | Synthetic end-to-end demo |
| `docs/ENGINEERING_ACCEPTANCE.md` | Engineering acceptance criteria |
| `docs/PUBLICATION_AND_PRIVACY.md` | Publication boundary and privacy policy |
| `docs/DOCUMENTATION_STRUCTURE.md` | This file |

## Prompt assets

The `prompts/` directory contains prompt templates referenced by the runtime and by
`prompts/registry.json`. These files are functional application assets, not
historical notes.

## Local-only material

Stage development reports, audit evidence, debug records and stage workspaces are
kept in a local, Git-ignored archive outside the public documentation set. The
archive exists so that history remains auditable on the development machine without
being published.

The public documentation does not link to files in the local archive. If you need a
historical record, consult the local archive directly on the machine where the
project was developed.

## Adding public documentation

When adding a public document:

1. Place it under `docs/` or the repository root.
2. Keep examples portable: use relative paths, `%LOCALAPPDATA%`, or placeholders.
3. Do not include machine-specific absolute paths, credentials or real run data.
4. Add a row to the table above.
5. Run `python -m pytest -q` and the frontend checks to confirm nothing depends on a
   moved file.
