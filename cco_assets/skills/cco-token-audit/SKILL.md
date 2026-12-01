---
name: cco-token-audit
description: Review local context and token measurements
disable-model-invocation: true
---

Run `cco audit --project . --json` for the current project. Summarize the
observed counters, coverage and the strongest review candidates. If no
records are available, explain that the user can run `cco collect` locally.
Keep cache reads and writes separate from uncached input and output. Treat
repeat operations as candidates and never infer subscription quota or savings.
