---
name: cco-project-review
description: Review scoped code changes
disable-model-invocation: true
---

Inspect relevant diff and sufficient surrounding code for correctness, security, regressions and test gaps. Prioritize findings with evidence. Do not edit unless requested.

If the project already has a current CCO index, use `cco code search` for a
targeted lookup when useful. Verify ambiguous or stale results with the
native file tools. Use LSP for semantic references when available.

Run `cco quality check --json` from the project directory when available.
Use its findings alongside the review, and retain skipped or unverified
checks as open items. Add `--run` only for a specific discovered check the
user has approved. Never apply migrations during review.
