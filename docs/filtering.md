# Smart output filtering

## Architecture and Claude Code integration

`cco run` executes exactly one native executable with an argv list. It does
not invoke a shell or interpolate arguments. It inherits the current working
directory, environment and stdin. Opt-in capture reads stdout and stderr
concurrently with separate 8 MiB buffers. If a stream exceeds its limit,
CCO streams it unchanged and passes through the other stream as well.
Once the child exits, the recognizer can shorten a known successful report.
CCO writes both original streams to an opted-in archive before emitting any
replacement. The normal CLI passes both streams through without capture.

Current [Claude Code Hooks documentation](https://code.claude.com/docs/en/hooks)
distinguishes the following mechanisms:

| Mechanism | Supported behavior |
| --- | --- |
| PreToolUse | Can inspect or replace the tool input. Updated input is subject to Claude Code permissions. |
| PostToolUse `updatedToolOutput` | Can replace built-in Bash output before it is sent to Claude. The replacement must match the documented output object, including stdout, stderr, interruption and image fields. |
| PostToolUse `additionalContext` | Adds context. It can increase the data supplied to Claude. |
| PostToolUse `updatedMCPToolOutput` | Compatibility field for MCP outputs. |
| Explicit wrapper | A Bash command can invoke `cco run --text -- pytest` directly and use the native child exit code. |

A Bash hook response may have further fields or be a failure string. The
published Bash replacement example does not provide the process exit code.
CCO uses the explicit wrapper for its exit-code quality gate and never
installs a hook, rewrites a command, changes Claude settings, or adjusts
permissions. On a local CLI or [VS Code](https://code.claude.com/docs/en/vs-code)
session that can invoke Bash, request the wrapper as the actual command.
Claude gets the wrapper's resulting streams through Bash. The installed
Claude Code version was 2.1.327. Its account was signed out, so live hook
replacement, on-wire Claude context and VS Code panel behavior are unverified.

## Start filtering

```sh
cco filter status
cco filter enable --mode conservative --archive on
cco run --text -- pytest -q
cco filter logs
cco filter stats
cco filter disable
```

`--text` declares a noninteractive, human-readable consumer. Without it the
wrapper inherits the streams. Use `--raw` for pipelines, structured output,
redirects and diagnostics. Shell syntax belongs in an explicitly invoked
shell and uses inherited output. TTYs and regular-file output redirections
bypass filtering even with `--text`. Anonymous pipes are indistinguishable
from tool capture at the descriptor level, so avoid `--text` when piping
into a parser or using shell constructs. A direct invocation of a Windows
batch file is rejected to avoid implicit shell interpretation. Run the
batch command directly where appropriate, or invoke its native interpreter
with an actual script path.

## Filter modes and supported commands

| Mode | Rule |
| --- | --- |
| OFF | Default. Inherits streams byte-for-byte. |
| CONSERVATIVE | Drops excess blank lines, normalizes recognized formatting and collapses repeated known progress. Retains distinct test case lines. |
| BALANCED | Also compacts recognized per-test success/progress lines after a complete success summary. |
| AGGRESSIVE | Also removes remaining blank lines in recognized reports. Requires `--allow-aggressive` when enabled or previewed. |

Every candidate line must match an anchored recognized format. Unknown
lines cause that command's original report to be emitted. All nonzero
exits bypass transformation. A nonempty stderr makes both streams pass
through, except for the narrowly recognized standard successful unittest
report when stdout is empty. JSON, XML, CSV, SQL, binary and invalid UTF-8
remain unchanged. Known structured or interactive flags prevent capture.
SGR styling is removed only inside recognized reports. Other control
sequences preserve the stream. The wrapper preserves separate streams,
with buffering that can change interleaving and when lines become visible.

| Family | Policy |
| --- | --- |
| pytest | Known dot or verbose success progress and final passed summary. |
| unittest | Recognized verbose or dot-only success report plus elapsed and OK lines. |
| pip | Known install progress and final successful install line. Capture requires `--no-input`. |
| ruff / mypy | Known success summary and redundant whitespace or styling. |
| npm / yarn / pnpm | Narrow test and Vite build shapes. Only direct build/test invocations without extra arguments. |
| Jest / Vitest | Recognized success lines and count summaries. `npx` uses inherited streams. |
| ESLint / tsc | Inherit the report. Empty successes and compiler diagnostics need no transformation. |
| PHP CLI / syntax | A recognized `php -l FILE` success result can be normalized. Other PHP CLI output passes through. |
| Composer | Inherited to preserve installer prompts, diagnostics and network output. |
| PHPUnit / Laravel Artisan | Known PHPUnit dot progress and complete success. Artisan recognizes its `test` subcommand only. |
| Git status / diff stat / log | Inherited so status entries, paths, summaries, and author/commit details stay intact. |
| Git fetch / pull / push | Inherited, including authentication prompts and remote diagnostics. |
| Git patches | Always inherited, including mixed stat and patch options. |
| systemctl / journalctl | Inherited, including pagers and journal encodings. The explicit `log` preview profile can fold consecutive identical INFO lines in compatible text files. |
| Docker / Compose / Kubernetes / SSH / unknown | Inherited, including machine formats, interactivity and remote output. |

The wrapper uses no AI model or paid API. A configured timeout returns
124 and cancellation returns 130. Normal execution returns the child's
status. POSIX child signals are re-emitted across the wrapper and captured
children share a dedicated process group. Windows termination is best
effort for the direct process. Descendants on either platform can escape
termination if independently detached. Diagnostic output recovered before
a timeout is passed through.

## Output preservation, privacy and retention

Archive storage is off by default and required for runtime shortening.
CCO does not create a raw archive unless an eligible result can be reduced.
An unavailable archive, inadequate quota or parse failure returns original
output. Short-lived in-memory buffers are used for candidates, with no
temporary raw output file. Each archived run is one local ZIP with verbatim
stdout and stderr. Review access before enabling this on sensitive projects.

The default directory is `~/.cco-output`. New files use private POSIX
permissions. Windows access is governed by the user's directory ACL.
CCO rejects archive paths in Git worktrees. Default retention is three days
and quota 64 MiB. Eligible archive writes and list/retrieval operations
remove expired logs. `filter clean` prunes expired files and `--all` deletes
all CCO logs in the effective archive. Active unexpired logs are retained
when the quota is full. Raw output may contain private data. Commands with
known secret arguments, credential-bearing URLs and remote/interactive
operations are excluded from capture. When handling sensitive workloads,
use `--raw` and keep archiving disabled.

SQLite schema 2 adds `filter_runs` for category, profile, reason, byte and
line counts, duration, exit code and CCO version. It omits commands, args,
paths, environment values and raw streams. Direct passthrough can leave
size fields unavailable. Analytics failures do not alter process execution.
Filter settings live beneath the selected Claude config directory. Project
overrides are keyed to the current Git worktree path or current directory
outside Git and stored under that same local configuration. Repository
files cannot turn filtering on. The filter does not change Phase 1
settings or archives. Existing analytics databases and v1 backups migrate.

## CLI reference

| Command | Use |
| --- | --- |
| `cco filter status [--project]` | Show global or effective project settings. |
| `cco filter enable [--project] [--mode MODE]` | Enable a profile. CONSERVATIVE is the default. |
| `cco filter disable [--project]` | Turn the profile off. |
| `cco filter config [--project]` | View settings, or set `--archive on/off`, `--archive-dir PATH`, `--retention-days N`, `--quota-mib N`. |
| `cco filter rules`, `cco filter stats` | List recognized policies and aggregate local metrics. |
| `cco filter test` | Run the offline fixture preservation gate. |
| `cco filter preview FILE --profile PROFILE [--mode MODE]` | Preview a local file without executing a command. Use `--exit-code N` for known original failures. |
| `cco filter logs [ID] [--stream stdout/stderr]` | List available logs or emit one verbatim stream. |
| `cco filter clean [--all]` | Prune expired logs or explicitly remove all CCO logs in the effective directory. |
| `cco filter benchmark [--record PREFIX]` | Compare synthetic OFF, CONSERVATIVE and BALANCED outputs. Optional recording uses the Phase 2 benchmark database and comparison engine. |
| `cco run [--text/--raw] [--timeout SECONDS] -- EXECUTABLE ARGS` | Run one command with preserved native argument boundaries. |

Management commands support `--json` for metadata. Raw log retrieval
and previews produce bytes. The management CLI returns 0 on success,
1 for operational failures and 2 for invalid CLI syntax. The wrapper
returns 126 or 127 when its executable cannot be launched or found.

## Benchmark results and troubleshooting

The synthetic macOS arm64 run compared the three modes across 12 scenarios.
The numbers below are engine-only output size and memory measurements. The
archive write and command latency are excluded. Run
`python tests/measure_filter.py` to reproduce the measurements.

| Fixture | Mode | Bytes before → after | Lines before → after | Time | Peak RSS |
| --- | --- | ---: | ---: | ---: | ---: |
| Pytest 1,000 cases | BALANCED | 54,033 → 79 | 1,001 → 2 | 5.36 ms | 21.0 MiB |
| Pytest 10,000 cases | BALANCED | 540,034 → 81 | 10,001 → 2 | 44.12 ms | 21.0 MiB |
| Repeated INFO 100,000 lines | CONSERVATIVE | 3,600,000 → 79 | 100,000 → 2 | 88.60 ms | 33.2 MiB |
| Repeated npm build progress | CONSERVATIVE | 128,048 → 106 | 8,003 → 5 | 22.84 ms | 21.2 MiB |
| Repeated PHPUnit and Laravel progress | CONSERVATIVE | 6,080 → 141 | 302 → 4 | 0.63 ms or less | 20.9 MiB or less |

OFF kept the original; CONSERVATIVE kept both sets of distinct pytest case
lines. Failure traces, mixed diagnostic streams, multilingual errors,
security warnings, malformed data and Git source changes were preserved
in both active modes. These are synthetic byte and line results. They
do not establish actual Claude API token savings.

If a report is unchanged, inspect `filter stats --json` for the reason.
Check `--text`, archive opt-in and quota, the profile, terminal attachments
and diagnostics. Use `filter preview` on a copy of representative output
before changing a project's profile.
