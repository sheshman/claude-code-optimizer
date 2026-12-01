# Analytics

## Analytics architecture

`cco collect` parses complete JSONL lines within the file size observed at
open time. It holds at most a line (16 MiB limit) and a batch of normalized
observations in Python. Per-file checkpoints include identity, size, mtime,
processed offset and a digest of the prefix and last processed bytes.
Appends resume at the checkpoint. Truncation, file replacement, and metadata
changes without growth rebuild that source. Use `--full` to reread available
sources after in-place edits that also grow the file, since the checkpoint
samples the prefix and boundary. The importer skips malformed lines and
retries an unterminated final line on the next append. Removed sources are
reported as missing and their existing observations remain available.

SQLite schema version 1 records migrations in `schema_migrations`. The
`import_sources` table contains checkpoints and source health, `events`
contains normalized observations, and `benchmark_runs` stores immutable
summary snapshots. Views expose deduplicated observations, requests, projects
and sessions. A project is identified by its observed working path and has a
per-database pseudonymous ID in project reports. Request and observation
indexes support deduplication and scoped reports. Foreign keys and immediate
write transactions keep checkpoints and observations in sync. SQLite WAL
allows existing readers to use a consistent committed snapshot during import.

## Data sources

The adapter reads the documented `projects/` directory beneath the selected
Claude config directory. Override it with `cco collect --source PATH`.
Recognized files are project-level JSONL and subagent files beneath
`<project>/<session>/subagents/`. CCO skips symbolic links, junctions,
archived orphaned transcripts, and other directories. It never reads Claude
credential files or API request payload blobs. See the
[Claude Code directory reference](https://code.claude.com/docs/en/claude-directory)
and [session storage overview](https://code.claude.com/docs/en/how-claude-code-works).

The local JSON record fields are a best-effort adapter, not a public schema
contract. The assistant and user record shape was checked against Claude Code
2.1.327 local transcripts. The adapter recognizes the observed `requestId`,
`message.id`, `message.usage`, `timestamp`, `sessionId`, `cwd`, tool-use and
tool-result fields. Subagent layout is documented. Its accounting path is
tested with synthetic fixtures because this machine's transcripts had no
subagent files. Other records are ignored. Missing identities, unsupported
records, malformed lines and pending final lines are reported where relevant.
Some historical data may have expired, been omitted, or been written by a
different adapter. Reports cover only imported observations.

## Token accounting

- Usage fields map directly to recorded uncached input, output, cache creation
  input and cache read input tokens. The API defines total input as the sum
  of uncached input plus cache creation and cache reads.
  [Anthropic prompt caching reference](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- API request ID is preferred. Message ID supplies a fallback and can join
  fragments to a uniquely observed request ID. Multiple observations of a
  request produce one measurement with the largest recorded cumulative value
  for each counter. Request IDs and message IDs are assumed to identify unique
  provider requests and messages within one database. Copied requests in a
  fork are attributed to the earliest observed timestamp, with session ID
  breaking ties. Requests without either identity cannot be counted. Requests
  with conflicting model names have an unavailable model.
- Zero is measured zero. A missing or invalid counter is unavailable. Sums
  and averages use available values, and each field has its own sample count.
  The request count reflects identified assistant requests. It does not
  include invisible requests or errors that never produced a response record.
- Dates are UTC. Weeks start on Monday. Session duration runs from the first
  to last recognized, timestamped observation. It describes elapsed time,
  including idle gaps. Main session filters include directly associated
  subagent sessions. Individual session-group results remain separate.
- The recorded token sum is raw activity. Input, output, cache creation and
  cache reads can have different API prices. CCO does not estimate prices,
  account-wide usage, or remaining Claude subscription quota.

## Context Health Report

`cco audit` combines observed usage and tool activity, per-category coverage,
first/last request inputs, and up to 14 observed UTC day buckets. Request
inputs are a context-growth proxy. The transcript does not expose exact
context-window occupancy or per-tool token usage. No efficiency score is
computed.

Signals include repeated exact tool inputs, repeated Read calls with matching
returned text, tool output sizes, default search scope, Bash, Git diff and
agent activity. Thresholds are 64 KiB for large text outputs, 32 KiB for large
Read or Git diff results, 100 calls per session and an elapsed hour for a long
session. Explicit project audits also check available instruction and state
files against a 16 KiB threshold. Bytes and line counts measure observed text
segments and exclude unsupported or binary output. Repeated content suggests
a candidate for review. It cannot establish that the on-disk file was
unchanged or that a verification step or agent was unnecessary.

## Privacy model

CCO has no analytics networking or telemetry. It uses the input transiently
to extract allowed metadata, counts, sizes and local keyed fingerprints.
Prompts, replies, shell commands, search expressions, tool arguments and
result text are omitted from the database. Import source locations, read
paths, and comparable command/result metadata are keyed hashes. The database
retains observed working directories, transcript IDs, timestamps and model
names, which can be sensitive. Keep database and snapshot files private and
out of version control. CCO uses private permissions for newly created
database files on POSIX; use your account's ACLs on Windows.

`--anonymize` remaps project paths, project IDs, session and request identifiers
with per-export keys. This is pseudonymization. Models, timing, volume and
rare usage patterns can still identify a person or project. Audit output and
benchmark reports should also be reviewed before sharing. When invoked from
Claude Code, the manual audit Skill provides its report to the active Claude
session as part of normal tool interaction. Running the same CLI command
directly keeps the report local.

## Benchmark methodology

Benchmarks compare previously imported sessions and never launch Claude.
Record a baseline and an optimized run with matching task, initial context,
model, Claude Code version, project commit, thinking settings, cache status
and environment. Record the CCO version, configuration and quality outcomes
for each run. Different model sets, differing controlled conditions, reused
sessions, identical CCO settings/version or a synthetic/real mismatch make the
comparison ineligible. CCO does not verify the truth of declared conditions or
quality results. It checks the declared model against observed model names.
Free-form conditions and configurations are compared by keyed fingerprint.

Use a separate metadata JSON file for each run. Include the fields below,
adjust the commit, model and versions to your observed values, and specify
the optimized configuration in the optimized run.

```json
{
  "task": "Run the existing unit suite and summarize failures",
  "model": "claude-test",
  "claude_version": "2.1.327",
  "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "initial_context": "new session at the same checkout",
  "thinking": "same default effort",
  "cache": "cold",
  "environment": {"platform": "macOS", "python": "3.9"},
  "cco_version": "0.2.0",
  "cco_configuration": {"enabled": false},
  "synthetic": true,
  "completed": true,
  "tests_passed": 12,
  "tests_total": 12,
  "regression": false,
  "security_findings": 0,
  "duration_seconds": 22
}
```

The quality fields and task duration are optional and supplied by the user.
Session duration is measured separately. Compare reports show absolute results
and optimized-minus-baseline deltas for numeric measurements. Token deltas
require complete coverage of that field in both runs. Synthetic data verifies
accounting and comparison mechanics. It does not measure CCO savings.

## CLI reference

Global `--config-dir PATH` and `--database PATH` precede the command. The
default database is `<Claude config>/.cco/analytics.sqlite3`, alongside but
separate from Phase 1 installation metadata. Analytics reports accept
`--json`. Export selects its machine-readable format directly.

| Command | Use |
| --- | --- |
| `cco collect [--incremental\|--full] [--source PATH]` | Import JSONL metadata without writing to the transcripts. |
| `cco stats [--today\|--week\|--month]` | Get aggregate recorded tokens by category and measurement coverage. |
| `cco stats --group-by day\|week\|month\|project\|session\|model\|request` | Group and rank by raw recorded activity. Use `--limit` to change the row cap. |
| `cco stats --project [PATH]`, `--session [ID]`, `--model [NAME]` | With a value, filter the report. Without a value, group by that field. |
| `cco audit [PATH]`, `cco audit --project [PATH]`, `cco audit --session ID` | Generate the context health report. The default project is the current directory. |
| `cco sessions`, `cco projects`, `cco models`, `cco tools`, `cco agents` | Report available metadata and counts. Use `--project PATH` or `--session ID` to scope output. |
| `cco benchmark baseline NAME SESSION METADATA.json`, `cco benchmark optimized NAME SESSION METADATA.json` | Save a local run snapshot. |
| `cco benchmark report NAME`, `cco benchmark compare NAME` | Inspect stored runs or compare a pair. Select run IDs with `--baseline ID --optimized ID` if needed. |
| `cco export --format json\|csv [--group-by GROUP] [--anonymize]` | Stream the selected usage summary to stdout. |
| `cco analytics-backup PATH`, `cco analytics-restore PATH` | Save or restore a validated SQLite snapshot. |
| `cco doctor` | Check Phase 1 installation and, if present, analytics database integrity. |

Commands exit 0 on success, 1 for operational errors and 2 for invalid CLI
syntax or a benchmark pair with different controlled conditions.

## Troubleshooting

- An empty report may mean no local transcripts or no matching filters.
  Check `cco collect --json`, the config directory and the UTC date range.
- If a log changed shape, inspect coverage and report field names and counts
  without attaching the transcript. Use `cco collect --full` to re-evaluate
  available files.
- If the database is damaged, retain it and recover to a separate path using
  `cco --database recovered.sqlite3 analytics-restore SNAPSHOT`. If no snapshot
  is available, rebuild from the sources still on disk. Restore accepts
  trusted CCO snapshots only. A backup is an ordinary private SQLite file.
- A missing or locked SQLite database is independent of Claude sign-in. No
  Claude account is needed for collection, reporting or benchmarks.
- To reproduce throughput measurements, run
  `python tests/measure_analytics.py` on the tagged checkout. It creates and
  removes synthetic data without accessing the user's transcript directory.

## Measured synthetic throughput

A macOS arm64 run with Python 3.9 measured the following wall times. Each
request had two duplicate assistant observations. The incremental pass
appended 100 replay rows, one malformed line and one incomplete line.
Database size excludes temporary WAL files. Peak RSS includes the Python
process and SQLite.

| Rows | First import | Incremental | Aggregate report | Database | Import peak RSS | Unique requests |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 0.045 s | 0.011 s | 0.007 s | 0.35 MiB | 16.4 MiB | 500 |
| 10,000 | 0.416 s | 0.016 s | 0.054 s | 3.06 MiB | 19.4 MiB | 5,000 |
| 100,000 | 4.279 s | 0.016 s | 0.427 s | 31.2 MiB | 50.0 MiB | 50,000 |
| 1,000,000 | 42.087 s | 0.023 s | 4.753 s | 319.3 MiB | 98.6 MiB | 500,000 |

All four counters matched the synthetic reference at each scale. The replay
rows did not add requests, the malformed line was counted and the incomplete
line remained pending. These are implementation throughput measurements.
