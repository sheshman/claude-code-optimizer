# Claude Code Optimizer

**Quality First, Token Efficiency Second.**

CCO is a local, dependency-free Python tool that adds concise Claude Code
instructions, manually invoked Skills and persistent project memory.

[GitHub repository](https://github.com/sheshman/claude-code-optimizer)

## Install

Requires Python 3.9 or newer. From a source checkout:

```sh
python -m pip install .
cco install
cco doctor
cco init
```

Use `py -m pip install .` on Windows if your Python command is `py`.
The standalone source entry point is `python optimizer.py`.

CCO uses `~/.claude` by default. Set `CLAUDE_CONFIG_DIR` or put
`--config-dir PATH` before the subcommand to select another directory.
The installer records file ownership and checks Skill integrity. Existing
custom Skills with the same names cause a collision. Matching pre-existing
Skills are kept as external files. User instructions outside the CCO block
are preserved. The CLI and VS Code extension use the documented Claude Code
configuration locations.

## Project workflow

Run `cco init [project]` once. The project gets a managed `CLAUDE.md` block
and files for current state, architecture, decisions and tasks under `.ai/`.
`cco resume [project]` prints the current state. Commit memory files only
after reviewing them for private information. Keep them short and record
only verified results.

Type these Skills in Claude Code:

- `/cco-project-init`, `/cco-project-resume`, `/cco-project-save`
- `/cco-project-plan`, `/cco-project-review`, `/cco-phase-close`
- `/cco-project-status`, `/cco-token-audit`

The Skills use Claude's current permissions and model. `/cco-project-init`
needs the `cco` executable on the Claude Code terminal's PATH.

## Manage an installation

| Command | Behavior |
| --- | --- |
| `cco version`, `cco status`, `cco doctor` | Show version and inspect configuration, managed content and file hashes. Doctor checks whether Claude CLI is on PATH. |
| `cco update` | Apply the assets bundled with the current package. Upgrade the package separately before running update. |
| `cco backup` | Create a local snapshot under the configuration directory's `.cco/backups/`. |
| `cco restore BACKUP` | Restore CCO assets from a trusted snapshot. Saved settings are merged only where keys are absent. Existing values and arrays take precedence. |
| `cco uninstall` | Remove managed instructions and unchanged, CCO-owned Skills. Project memory and local backups are retained. |
| `cco collect`, `cco stats`, `cco audit [project]` | Import local usage, inspect token categories and review context signals. |

Install, update, uninstall, init, backup and restore accept `--dry-run`.
Mutating operations serialize CCO writers and record rollback data before
writing. The next mutating command recovers an interrupted transaction unless
a file was independently edited. Backups can include settings and sensitive
material. Keep them private and use snapshots from trusted sources.

## Local analytics

```sh
cco collect
cco stats --week --model
cco audit --project .
cco export --format csv --group-by session --anonymize
```

Run `cco update` after upgrading an existing installation to refresh its
manual `/cco-token-audit` Skill. Analytics reads Claude Code's local JSONL
transcripts and stores metadata in a private SQLite database. CLI commands
make no network calls. The four token categories are reported separately,
with sample counts that expose missing data. The optional benchmark engine
compares existing or synthetic runs without invoking Claude.

See the [analytics guide](docs/analytics.md) for data sources, accounting,
privacy, benchmark methodology, CLI reference and troubleshooting. CCO does
not estimate remaining subscription quota. Tool sizes and repeated-operation
signals support review and do not establish measured savings.

## Smart output filtering

```sh
cco filter enable --archive on
cco run --text -- pytest -q
cco filter stats
cco filter logs
```

Filtering starts off. The explicit wrapper preserves diagnostic streams
and child exit status, passing through unknown or failed output. It can
shorten recognized successful text only when the original is saved in a
private local archive. Use `--raw` for machine-readable or piped output.
See the [filtering guide](docs/filtering.md) for supported profiles, reasons,
privacy, benchmarks and Claude Code usage.

## Intelligent code indexing

```sh
cco index build
cco code search UserService --kind class
cco code references UserService --text --path app
cco code read --file app/Services/UserService.php --start 1 --end 25
```

The opt-in index records structural Python metadata and labeled declaration
or text candidates for other languages. The reader validates indexed
content before using a stored range. See the [indexing guide](docs/indexing.md)
for supported languages, privacy, limitations and performance.

## Optional specialist agents

```sh
cco agents list
cco agents enable --project --role code-review
cco agents status --project
cco agents audit --project .
cco agents disable --project --role code-review
```

Eight review profiles cover architecture, code, security, databases, tests,
debugging, documentation, and repository research. Activation is explicit.
Omit `--project` to manage global profiles. Project activation writes only
`.claude/agents/` definitions and CCO ownership metadata. Scope-specific
disable preserves global and user-owned profiles. Start a fresh Claude
session if the profile list is cached.

Use the main session for simple tasks. Delegate once when a focused,
independent review or context isolation matters. Supply a narrow scope
and existing evidence, and reuse the same specialist for closely related
work when useful. The parent can provide a verified index range or filtered
test output. Profiles inherit the current model, use only Read, Grep and
Glob, and have no nested delegation tool. Claude's native permission and
model settings still apply. CCO does not start agents automatically.

Run `cco collect`, then `cco agents stats` or `cco agents audit` to see
recorded main and subagent token categories, tool use and cross-session
read overlap. `cco agents doctor` checks ownership and recovery state.
Plain `cco agents` retains the previous subagent-session report. Reports
measure available transcripts. Output counters in live-streamed records can
be placeholders. Claude reports whole-tree usage in `modelUsage`. Reports cannot establish quality gains,
subscription limits or universal token savings.

## Optional task routing

```sh
cco routing enable
cco routing config --profile adaptive --model-approval on
cco routing explain --kind documentation --risk low --complexity simple --scope file --read-only
cco routing recommend --kind documentation --risk low --complexity simple --scope file --read-only --approve-model sonnet
```

Routing starts off. When enabled, Quality First remains the default and
keeps the current model and effort. Adaptive and Economy suggest models
only for explicitly scoped, low-risk read-only tasks. Custom accepts a
local JSON mapping from task kind to a `method` and/or `model`, for example
`{"planning":{"method":"targeted-read","model":"opusplan"}}`. Native
OpusPlan uses Opus during Plan Mode and Sonnet during execution. Model
approval must be enabled and match the proposed alias. CCO prints a
manual `claude --model` handoff and makes no API calls or settings changes.
Architecture, security, debugging, database work, code review and
underspecified tasks retain the current model.

Settings apply per project. Use `--scope global` for global defaults on
`enable`, `disable` and `config`. Project overrides stay in CCO's private
settings. Use `--project PATH` to select a project. A recommendation can
include current memory, scoped source reads, an available code index,
reversible output filtering or one explicitly requested specialist.
`--session ID` reads already-imported history. Runtime tool selection
and verification remain in the user's control.

`recommend` records categorical metadata in the local analytics database.
`explain` recomputes the same decision without writing it. `stats` reports
local decisions across projects. `benchmark [--record PREFIX]` runs
offline policy comparisons in the existing benchmark engine. Phase 5
fixtures inform the reasoning, with no projected savings. [Native Claude
model settings](https://code.claude.com/docs/en/model-config)

[Skills](https://code.claude.com/docs/en/skills) ·
[Memory](https://code.claude.com/docs/en/memory) ·
[Settings](https://code.claude.com/docs/en/settings) ·
[Hooks](https://code.claude.com/docs/en/hooks) ·
[Subagents](https://code.claude.com/docs/en/sub-agents) ·
[Model selection](https://code.claude.com/docs/en/model-config) ·
[VS Code](https://code.claude.com/docs/en/vs-code)

See [ROADMAP.md](ROADMAP.md), [CONTRIBUTING.md](CONTRIBUTING.md) and [LICENSE](LICENSE).

## Quality checks and gates

```sh
cco quality doctor --json
cco quality check --json
cco quality gate --run unit --run security --json
cco quality report --json
cco quality compare --json
```

Run these from a Git project or use `--project PATH` for a scoped package.
Discovery reads Git inventory and project descriptors. Native checks cover
available source parsers, configuration syntax and staged/unstaged Git diff.
Python is parsed without importing it. PHP, Node, Bash and PowerShell syntax
checks use installed tools. TypeScript type checks use the discovered compiler
or project lint script when approved. TOML and YAML coverage depends on an
available parser. Migration files receive source checks where supported.
Database behavior remains unverified and CCO never applies migrations.

`--run CHECK` grants permission for one invocation of a discovered test,
linter or scanner. Review project commands before approving their execution.
Tests and lint can execute project code. Dependency audits may use network
access. Unsupported or missing evidence is reported as `NOT VERIFIED`.
`--baseline REPORT_ID` compares previously passing checks in the same local
project. When a specific optimization is suspected, pass
`--affected-feature FEATURE` for a temporary bypass recommendation.

To configure a gate, use `cco quality config --scope project --policy policy.json`
or select `--scope global`. The project policy overrides the global policy.
For example, `{"mandatory":true,"required":["syntax","unit"],"timeout":120}`
makes the manually invoked gate return nonzero on any confirmed failure or
unverified required checks. Advisory mode is the default. CCO installs no
Git or deployment hooks. Read per-check statuses in JSON in both modes.

The private Analytics database stores check categories, statuses, counters,
severity and elapsed time. Raw tool output and source are excluded.
`cco quality report --json` exposes up to 50 scoped reports, or use `--id`
for one report. Use `--no-record` to keep a check out of Analytics.
`cco quality compare NAME --json` compares recorded Phase 2 pairs.
Add `test_conditions` and `source_tree` to both benchmark metadata records to
declare matching test conditions and source snapshots. Supply
`tests_passed`, `tests_total`, `completed`, `regression_count`,
`security_findings`, and `changes_correct` as measured quality evidence.
Missing conditions make the pair non-comparable. A reduction in measured
tokens earns a passing optimization result only with passing quality evidence.
