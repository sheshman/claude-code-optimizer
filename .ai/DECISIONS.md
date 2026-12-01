# Decisions

- Use the Python standard library at runtime.
- Use manual Skills and selective project memory reads.
- Keep model configuration and hooks outside v0.1.0.
- Keep backups local and report inventory without estimating token savings.
- Token accounting separates uncached input, output, cache creation and reads.
- Keep raw transcripts and result text out of SQLite. Use local keyed
  fingerprints for finding repeats and comparing benchmark conditions.
- Do not infer subscription quota, tool-level tokens or unmeasured savings.
- Use an explicit native wrapper for exit-code-aware output filtering.
- Preserve raw output on nonzero exits, unknown formats and archive failure.
- Require explicit text capture and keep persistent output archives opt-in.
- Use stdlib AST for Python and clearly labeled declaration or text candidates
  elsewhere. Prefer existing Claude LSP for semantic resolution.
- Keep indexes opt-in, private and disposable, with source hashes checked
  before using locations. Use the existing manual review Skill for discovery.
- Use WAL only on SQLite versions with the reset-race fix. Retain rollback
  journals on affected runtimes and switch older analytics caches on open.
- Use the audited PDM build backend to retain Python 3.9 source installs
  without relying on the affected setuptools build version.
- Install only explicitly selected native specialist profiles. Preserve Claude
  settings and use a review-only input tool list without nested delegation.
- Keep routing off by default. Return read-only explanations and approved
  native CLI arguments without launching Claude or changing its settings.

Phase 7 gates are advisory by default. Required-check enforcement is
per invocation, with no automatic Git or deployment hooks. Consent to
run a discovered check belongs to the current invocation.
