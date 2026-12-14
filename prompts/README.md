# Prompts

This directory contains the versioned prompt templates and `registry.json` used by
the local Web application and packaged release.

- `translation_audit_chapter_audit_v*.md` — chapter translation-audit prompts; the
  latest registered version is `1.3.0`.
- `translation_audit_alignment_v1.md` — AI-assisted paragraph alignment prompt.
- `translation_audit_local_recovery_v1.md` — local alignment-recovery suggestion
  prompt.

Prompt templates are functional runtime assets. Do not include real book text,
Provider responses, credentials or user project data in this directory. Validation
and evidence rules are implemented in Python, not in prompt files.
