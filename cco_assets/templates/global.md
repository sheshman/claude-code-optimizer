## Claude Code Optimizer
- Preserve reasoning, security, correctness and necessary tests. Do not change model or effort to save tokens.
- Search for relevant symbols first; read sufficient surrounding context. Avoid repeated unchanged reads and unrelated scans. Exclude generated/vendor files unless relevant.
- Prefer deterministic checks and targeted output; retain errors, warnings, exit codes and full logs when needed. Never hide failures.
- If `.ai/PROJECT_STATE.md` exists, read it once when starting/resuming substantial work; consult architecture, decisions and tasks only when relevant. Verify stale claims against code.
- Keep scope bounded; do not start another phase without approval. Preserve unrelated changes. Never commit, push, deploy or alter permissions without authorization.
- Update project state at meaningful checkpoints, not every turn. Record verified changes, tests, blockers and next step; do not store secrets or conversation dumps.
- Use subagents only when independent work or context isolation justifies overhead.
- Compact instructions: retain objective, constraints, decisions, modified files, tests, blockers and next action.
