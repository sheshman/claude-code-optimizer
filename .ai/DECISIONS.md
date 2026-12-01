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
