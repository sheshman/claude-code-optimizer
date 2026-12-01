# Changelog

## 0.7.0

- Added deterministic project quality checks, optional gate enforcement and
  scoped config for syntax, tests, scans, diffs, migrations and regressions.
- Extended offline benchmarks with quality evidence and comparison outcomes.
- Connected project review and phase close Skills to the quality CLI.
- Added private Analytics results with categorized counts and timings.

## 0.6.0

- Add deterministic, opt-in task and model recommendations.
- Add Quality First, Adaptive, Economy and Custom profiles with protected
  task gates and explicit manual model handoffs.
- Add routing decision analytics and offline benchmark comparisons.

## 0.5.0

- Add eight opt-in Claude Code specialist profiles with scoped ownership.
- Report main/subagent token categories and cross-session tool and read activity.
- Preserve existing agents, Claude settings and the legacy agent session report.

## 0.4.0

- Add an opt-in per-project SQLite code index, native Python AST and
  multilingual declaration and reference candidates.
- Add current-source validation, scoped symbol navigation and targeted reads.
- Add analytics schema 3 metadata and offline navigation comparisons.
- Use rollback journals on SQLite builds affected by the WAL-reset bug.
- Use an audited build backend that supports Python 3.9.

## 0.3.0

- Add an opt-in native-argv wrapper and strict successful-output recognizers.
- Add rollback-safe passthrough, private raw archives, retention and quota.
- Record metadata in analytics schema 2 and run synthetic Phase 2 comparisons.

## 0.2.0

- Add read-only, incremental transcript collection and versioned SQLite analytics.
- Report token categories, observation coverage, tools, agents and context signals.
- Add anonymized exports, validated snapshots and offline benchmark comparisons.
- Connect the manual token audit Skill to the analytics CLI.

## 0.1.1

- Pin CI runner families that provide Python 3.9 and let all matrix jobs
  complete independently when a job fails.
- Link to the public repository from the README.

## 0.1.0

- Added the installable CCO CLI and persistent project memory templates.
- Added eight manually invoked Claude Code Skills.
- Added managed instruction blocks, ownership and integrity checks, dry runs,
  local backups, restore and interrupted write recovery.
- Added operating system CI coverage and project governance files.
