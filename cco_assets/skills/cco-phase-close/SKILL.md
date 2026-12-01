---
name: cco-phase-close
description: Verify and close current phase
disable-model-invocation: true
---

Review current scope, inspect targeted diff, run relevant deterministic checks and tests. Report failures and unverified areas; do not mark complete if mandatory checks fail. Update project memory. Do not commit, push, deploy or start next phase without authorization.

Run `cco quality gate --json` and read the reported status and individual
checks, even if the command's exit code is zero. Approve execution of a
discovered test or scanner with `--run` only when the user has authorized
that check. Record failed, skipped and unverified mandatory checks in
project memory. Never apply migrations as part of this Skill.
