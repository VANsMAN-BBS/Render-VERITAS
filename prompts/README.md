# Prompts

No final translation-audit prompt is included in this MVP.

The framework only defines the deterministic contract an external agent must follow:
task package inputs, `schemas/audit_result.schema.json`, review tasks and
`schemas/verification.schema.json`.

Prompt engineering, model selection and agent orchestration are intentionally out of
scope. Keep future prompt files in this directory if they are added by a later
project phase; do not embed a prompt in Python validation code.
