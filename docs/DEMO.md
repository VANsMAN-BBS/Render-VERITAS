# Synthetic End-to-End Demo

The demo is intentionally synthetic. It does not contain a real translation
judgement and the severity-4 issue is a workflow fixture labelled
`SYNTHETIC DEMO ONLY`.

## Run

```bash
cd Translation_Audit
python scripts/run_demo.py --force
```

The script performs:

1. creates two EPUB 3 files under `workspace/demo_run/epubs/`;
2. imports them into `workspace/demo_run/`;
3. extracts and aligns two chapters;
4. packages both chapter groups;
5. writes synthetic agent results for both chapters;
6. validates both;
7. generates a severity-4 review task for `CH001`;
8. writes and ingests a synthetic independent review;
9. revalidates and generates all reports;
10. verifies that the consolidated report is `COMPLETE`.

## Actual run summary

Observed run:

```text
book_id: BOOK_0067BA76_5BB47BF9
chapter groups: 2
CH001: ONE_TO_ONE HIGH
CH002: ONE_TO_ONE MEDIUM
CH001 initial validation: NEEDS_REVIEW (reviews PENDING)
CH002 initial validation: VERIFIED
CH001 after independent review: VERIFIED
book completion: COMPLETE
```

The review workflow record:

```text
issue: ISS_CH001_DEMO
severity: 4
review: verification/CH001/results/REV_ISS_CH001_DEMO.json
verdict: CONFIRMED
```

## Generated files

```text
workspace/demo_run/books/BOOK_0067BA76_5BB47BF9/
├── chapters/CH001/{input.json,source.txt,target.txt,alignment.json,locations.json,...}
├── chapters/CH001/{agent_result.json,audit.json,verification.json,report.md,status.json}
├── verification/CH001/{tasks,results,index.json}
├── reports/{consolidated_report.json,consolidated_report.md,critical_issues.md,...}
└── input/{source.epub,target.epub}
```

Selected consolidated statistics from the run:

| Metric | Value |
|---|---:|
| Chapter groups | 2 |
| Verified chapters | 2 |
| Validated issues | 1 |
| Severity 4-5 issues | 1 |
| High-severity reviews required | 1 |
| High-severity reviews completed | 1 |
| Review completion rate | 1.0 |
| Unreviewed nodes | 0 |

## What this demonstrates

- The full CLI closed loop.
- Chapter task isolation.
- Agent result import.
- Whole-chapter coverage validation.
- Evidence and original-EPUB location checks.
- High-severity review task generation and separate result storage.
- Revalidation after review.
- JSON-derived Markdown, critical issue report and book completion gating.

## Generated demo reports

`scripts/run_demo.py` generates report files under
`workspace/demo_run/books/<book_id>/reports/` and
`workspace/demo_run/books/<book_id>/chapters/<chapter_id>/`.

The generated reports include `consolidated_report.md`, `critical_issues.md`,
`statistics.json`, per-chapter reports and verification JSON. They are synthetic
workflow evidence, not a real translation audit, and are not part of the
publishable source tree.

## What this does not demonstrate

- Real translation quality.
- Real intent or political manipulation findings.
- Model or agent API integration.
- Prompt design.
- Automatic translation or EPUB modification.
