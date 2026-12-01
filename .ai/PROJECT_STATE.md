# Project state

- Phase 1, Core and Persistent Memory, is complete.
  [Public repository](https://github.com/sheshman/claude-code-optimizer).
- [v0.1.1 release](https://github.com/sheshman/claude-code-optimizer/releases/tag/v0.1.1)
  was published from aef64bda20c90e72060900282d81317ddc48c4c9.
- The release [CI run](https://github.com/sheshman/claude-code-optimizer/actions/runs/46601720883)
  passed all six Linux, Windows and macOS jobs on Python 3.9 and 3.13.
  The 12 macOS unit tests, clean installations and package checksum checks
  passed. Gitleaks found no secrets in Git history or the extracted packages.
- v0.1.0 remains tagged at 1d391db9e3b6739b93e5c44e2420c8ea708b960c.
  Its Ubuntu 26.04 runner could not provision Python 3.9, so the first public
  Release uses v0.1.1 with pinned runner images.
- Claude Code 2.1.327 discovered all eight Skills. The live invocation retry
  reached an expired Claude sign-in. The VS Code chat panel remains unverified.
- v0.1.1 did not measure token savings.

## Phase 2, v0.2.0

Published [v0.2.0](https://github.com/sheshman/claude-code-optimizer/releases/tag/v0.2.0)
from commit 6519178022716cc07ab6743151f90e79b097b2da. The
[release commit CI](https://github.com/sheshman/claude-code-optimizer/actions/runs/46606198851)
passed all six jobs. Both package types installed in clean environments,
and the release includes a SHA-256 manifest.

Implemented local JSONL collection, per-request SQLite token accounting,
context signals, anonymized export, analytics snapshots and offline benchmark
comparison. Independent accounting matched all four token categories from
real transcript requests. The original transcript hashes
were unchanged. Subagent accounting was verified with synthetic records.

Phase 1 live Skill invocation and VS Code panel verification are still
pending an authenticated Claude session.

Phase 2 recheck confirmed its tag matrix passed all six jobs. The v0.2.0
published wheel SHA-256 is 0b7183c690e995104f6238e658b3b2aec543383f758fc33e1f3fdb5b3ee15144,
and the source package SHA-256 is d2496dc8c9c4a3dc66c5cf2ae6b681802ce73e758f612b589d0e756fec5894c9.
The tagged throughput table records 42.087 s initial import, 0.023 s
incremental and 4.753 s reporting for one million synthetic rows.
The checksum manifest SHA-256 is
77fc5d252397be8763c2f29b324278f8cfa67b74a6ce7e9e611338ce9e3c368b.
A fresh run of the tagged benchmark passed all four sizes. At one
million rows it measured 38.429 s for the initial import, 0.019 s
for incremental import and 4.475 s to aggregate.
See the [Phase 2 tag CI](https://github.com/sheshman/claude-code-optimizer/actions/runs/46606442280).

## Phase 3, v0.3.0

Published [v0.3.0](https://github.com/sheshman/claude-code-optimizer/releases/tag/v0.3.0)
from fc20cca74deb2fe436a092b825eddb6b89a1be2f. The
[release commit matrix](https://github.com/sheshman/claude-code-optimizer/actions/runs/46612829956)
passed all six jobs after fixing Windows console detection. All 38 local
tests and 24 synthetic preservation comparisons passed.

Implemented a local, opt-in native wrapper, strict success recognizers,
bounded private archives, metadata in SQLite schema 2 and offline
comparisons through the existing benchmark engine. Filtering defaults to
off. A real local unittest run preserved exit 0 and archived the complete
raw diagnostic stream. No live Claude token
savings have been measured. The v0.3.0 tag and assets were reverified, its tag CI passed 6/6, and the
38 regression tests plus 24 synthetic output preservation checks passed
again. See the [Phase 3 tag CI](https://github.com/sheshman/claude-code-optimizer/actions/runs/46613175682).

## Phase 4, v0.4.0

Published [v0.4.0](https://github.com/sheshman/claude-code-optimizer/releases/tag/v0.4.0)
from 073614fb0c3d2f0534354ddfd153949db21703e2 after its
[CI matrix](https://github.com/sheshman/claude-code-optimizer/actions/runs/46618914018)
passed 6/6. The clean wheel/sdist install checks and 48 local tests passed.
Gitleaks had no findings. Build dependency audit passed with PDM Backend.

Implemented the opt-in code index, structural Python queries, labeled
multilingual candidates, guarded incremental refresh, targeted reads and
offline comparisons. Validated through 100,000 synthetic files and a
CPython standard library subset. On an Apple M4 with 16 GiB RAM, the
100,000-file fixture took 38.650 s to build, 7.558 s for a one-file update
and 0.72 ms for an exact search. The index occupied 41.73 MiB.
Seven offline task fixtures matched all expected files in both workflows.
Live Skill and VS Code tests, as well as
actual API token measurements, are still pending. See the Phase 5 live validation below.

## Phase 5, v0.5.0

Published [v0.5.0](https://github.com/sheshman/claude-code-optimizer/releases/tag/v0.5.0)
from 7af07ae67709a4bebe8f4bdddde8c358ae0931d2 after
[CI passed 6/6](https://github.com/sheshman/claude-code-optimizer/actions/runs/46622947807).
All 55 local tests passed. Wheel and source installs, Gitleaks, and the
build dependency audit passed. The release includes a SHA-256 manifest.

Added eight opt-in review profiles, scoped ownership and recorded agent
usage. Profiles inherit the session model and have a read-only tool list
without nested delegation. CCO installs no automatic routing.

Live Claude CLI authentication returned. Manual init, save, resume in a
new session, status and an indexed symbol lookup worked on disposable
fixtures. The initial combined save and nested status invocations were
retried as directly invoked Skills. VS Code panel inspection timed out.

Direct wrapper execution kept the Bash output unchanged. A controlled
comparison with captured streams reduced the Bash result from 2,540 to
74 characters and recorded input plus output from 13,607 to 12,246 tokens.
Both answered the same test count. A simple review measured 12,125 tokens
and 3.736 s in the main session versus 16,527 tokens and 8.566 s with one
reviewer. Both found the same answer. The isolated live runs did not yield
an attributable subagent transcript for Phase 2 ingestion. Synthetic tests
verified scoped token attribution and duplicate read reporting. No general
savings or quality claim is made.

Rechecked the v0.3.0 and v0.4.0 releases, their full tag CI and Phase 3's
preservation checks. See the Phase 6 routing work below.

## Phase 6, v0.6.0

Implemented deterministic, opt-in task recommendations, four profiles,
scope overrides, protected-task gates and explicit native model handoffs.
Analytics records only categorical decisions. Benchmark pairs run locally
without invoking Claude. Phase 5 fixture observations inform agent
selection without projecting token savings.

All 55 prior tests and 10 routing tests passed locally. One native CLI
smoke request validated the Quality First flow on Claude Opus 5.5 with
no model override. It recorded 3,184 tokens across input and output
categories. This was a smoke check, not a savings benchmark. VS Code
panel verification and separate live subagent transcript attribution
remain open. Phase 7 requires approval.

Published [v0.6.0](https://github.com/sheshman/claude-code-optimizer/releases/tag/v0.6.0)
at commit `e72c841767c949077a21f8c77d91df6b9a26013f`. The
[release CI run](https://github.com/sheshman/claude-code-optimizer/actions/runs/46629999462)
passed all six jobs on Windows, macOS and Linux with Python 3.9 and 3.13.
Gitleaks and the build dependency audit reported no findings. The downloaded
wheel and source archive matched the published SHA-256 manifest.

## Phase 7, v0.7.0

Quality check, gate, policy and JSON report commands discover native checks
and require explicit execution approval for project tests and scanners.
Migration checks inspect source only. SQLite schema 5 stores check
categories, counts, severity, duration and offline comparison outcomes.
Project review and phase close use the existing Skills. The Phase 5
live fixture results lack the controlled quality metrics required by
Phase 7 comparison. No new live benchmark was needed. VS Code panel
and live subagent attribution remain open.
