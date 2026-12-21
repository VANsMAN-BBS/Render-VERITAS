# Publication and Privacy Boundary

This document defines what may be published from this repository and what must stay
in the local working copy.

## 1. Publishable set

- Application source: `src/`, `apps/web/src/`.
- Automated tests: `tests/`, `apps/web/src/test/`.
- Schemas: `schemas/`.
- Prompt templates: `prompts/` (no real prompt inputs/outputs).
- Non-sensitive configuration templates: `config/`.
- Launch and maintenance scripts: `launcher/`, `scripts/`, `services/`, `*.bat`.
- Dependency manifests: `pyproject.toml`, `requirements.txt`, `apps/web/package.json`.
- Sanitized documentation: `README.md`, `LICENSE`, this file, and the core
  architecture documents listed in the README.

## 2. Local-only data (never publish)

- User project databases, run/task/attempt/issue records and provider request logs.
- Imported EPUB/TXT files and extracted or aligned book text.
- Provider API keys, tokens, cookies and local provider configuration.
- Real audit reports, full-book scans and pattern records.
- Logs, SQLite databases, WAL/SHM files, `*.jsonl` event streams and backups.
- Historical working directories, temporary debug folders and stage workspaces.
- Generated artifacts under `artifacts/`.

User data lives outside the repository, under `%LOCALAPPDATA%\TranslationAudit`.
The repository must never contain a copy of that directory.

## 3. `.gitignore` policy

The `.gitignore` file excludes, at minimum:

- Python and Node environments and caches (`venv/`, `node_modules/`, `__pycache__/`,
  `.pytest_cache/`).
- Local data and runtime state (`workspace/`, `.userdata/`).
- Local documentation archive (`local_archive/`).
- Generated artifacts and development working directories (`artifacts/`,
  temporary quarantine/debug folders, local release builds).
- Databases, logs, event streams and backups (`*.db`, `*.sqlite`, `*.jsonl`,
  `*.log`, `*.bak`).
- Secrets and local environment files (`.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`,
  `*.pfx`, `auth.json`).
- Historical development reports, audit evidence and diagnosis notes, which are
  kept in `local_archive/` and are never published.

`.gitignore` prevents new commits from including these files. It does **not** remove
anything that may already exist in Git history. A separate history audit is required
before any public release.

## 4. Absolute paths

Runtime paths must be resolved through application path services, not hard-coded
machine paths:

- User data: `%LOCALAPPDATA%\TranslationAudit` via `services/runtime.py`.
- Project resources: resolved relative to the repository or `TAUDIT_RESOURCE_ROOT`.
- Tests: use temporary directories and fixtures.

Documentation examples use `<workspace>`, `%LOCALAPPDATA%` or relative paths.
Historical reports that contain original absolute paths remain local-only.

## 5. Credentials

- Provider API keys are entered in the local UI and stored in the local data
  directory only.
- No real API key, bearer token, cookie or private key is present in the publishable
  source set.
- Values such as `sk-test-secret`, `sk-plaintext-must-not-appear` and
  `sk-secret-123456` in tests are deliberately fake fixtures used to verify
  sanitation. They are not credentials and must not be rotated.
- If a real credential is ever found in a working file, rotate it first, then remove
  it. If it reached Git history, rotate it and plan a history rewrite separately;
  deleting the working file alone does not remove it from history.

## 6. Git status

- Repository: `https://github.com/VANsMAN-BBS/Render-VERITAS` (Public).
- Default branch: `main`.
- Initial commit: `e345564a92d67d484b5e48bc966d8dbb8bc36bdf`.
- Tags/Releases: `v0.1.0-beta.1`, `v0.1.0-beta.2` and `v0.1.0-beta.3` are published
  pre-releases; `v0.1.0-beta.4` is the current product version.
- The published history contains audited source commits; no real credentials,
  user databases, books or historical run data were found in it.
- No force push, tag overwrite or history rewrite is performed. If a real
  credential is ever found in history, rotate it and handle history separately.
- Public visibility is not, by itself, a license grant. The project is licensed
  under the GNU Affero General Public License version 3.0 (`AGPL-3.0-only`); see
  the repository `LICENSE` file for the complete terms.

## 7. Pre-publication checklist

1. Run a secret scan over the publishable set and confirm zero real credentials.
2. Run an absolute-path scan and confirm publishable files use placeholders.
3. Confirm `.gitignore` covers data, logs, databases, artifacts and stage dirs.
4. Confirm `README.md` describes only verified capabilities.
5. Confirm Prompt 1.3.0 status is described as not live-validated.
6. Confirm full-book scan output is described as candidate findings.
7. Confirm the license statement matches the repository `LICENSE` file
   (`AGPL-3.0-only`) and do not add an unconfirmed license claim.
8. Include only the exact audited files; never add `artifacts/`, `local_archive/`,
   databases, books, logs or the portable ZIP.
9. Push without force; verify local and remote HEAD match.
10. Create a new tag/release only with approval; upload only the verified portable
    ZIP and verify the downloaded SHA-256.
