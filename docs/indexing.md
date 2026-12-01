# Intelligent code indexing

## Code index architecture

The opt-in index keeps repository-relative file paths, language, size,
timestamps, identity, SHA-256 hashes, declared symbol metadata, Python
syntactic references, imports and base expressions. It does not persist
full code, bodies, comments, literal defaults or AST nodes. PHP route
labels are recognizable literal route metadata. Structural signatures
are abbreviated and omit default values. The targeted reader loads source
from disk and accepts a stored span only after matching the file hash.
A changed, deleted or ambiguous match returns a diagnostic or candidate
list. A candidate declaration with no validated end line requires
`--signature-only`, `--full`, or an explicit current range.

The per-project SQLite cache defaults to `<Claude config>/.cco/code-index/`.
It has an independent application ID, migration history, foreign
keys, project checkpoints, unique file paths and indexes over common
symbol and reference keys. Writers update files, child rows and
checkpoints transactionally. Readers get a consistent database snapshot
and validate source bytes separately. Patched SQLite builds use WAL.
Affected builds use rollback journaling and writer commits wait for
readers. See [SQLite's WAL-reset note](https://sqlite.org/wal.html#the_wal_reset_bug).
`index clean` compacts the cache,
`index remove` removes the selected project's indexed rows, and
`index doctor` runs integrity checks. If corruption prevents opening an
index, use an unused `--index-db` path and rebuild. The analytics database
is separate and stores operation counts, file/symbol counts, duration,
returned bytes/lines and stale observations without paths, terms or code.

## Supported languages and reference resolution

| Language or file format | Support |
| --- | --- |
| Python and stubs | Python AST, nested classes/functions/methods, variables, constants, imports, base expressions, structural spans and syntactic name/attribute/call references. |
| PHP | Declaration and namespace candidates for classes, interfaces, traits, functions and constants. Candidate spans have no inferred end line or verified class binding. |
| JavaScript | Class, function and variable declaration candidates, including recognized export modifiers. |
| TypeScript | JavaScript-level candidates plus interfaces, types and enums. |
| Bash | Simple brace-style function declaration candidates. |
| PowerShell | Function, class and enum declaration candidates. |
| SQL | Simple CREATE table, view, function, procedure and index candidates. |
| HTML, CSS, JSON, YAML and Blade | File inventory, explicit current-range reading and text references. |
| Go, Java, C, C++, C# and Rust | File inventory, explicit current-range reading and text references. |
| Vue, Dockerfile, NGINX-style configuration, systemd, TOML and Markdown | File inventory and text references. Compose and Kubernetes YAML use the YAML policy. |

Candidate patterns can miss multiline, quoted, unusual or nested
declarations, and can match declaration-like text inside comments or
strings. Python uses the host interpreter's grammar. Unsupported syntax
or encodings are visible as file quality states. Reference results are
observations of syntax or matching text. They do not resolve dispatch,
aliases, overloaded methods, dependency injection, reflection, dynamic
imports or runtime relationships. Text references include definitions and
comments.

Laravel supports literal `Route::get/post/put/patch/delete` labels and
declaration candidates in controllers, models, services, middleware, jobs,
events and similar PHP files. Blade uses text. Django, FastAPI and Flask
use Python structure, including decorators in validated ranges. React,
Node.js and Vue use their general language/file policies. Framework
routing, service-container binding, hook semantics and implementation
relationships remain unresolved. Use the relevant LSP or the native
reader to verify them.

## Incremental indexing, security and privacy

Git projects use `git ls-files` for tracked and non-ignored untracked
paths, with fsmonitor disabled. Plain directories use a local tree walk
and do not interpret Git ignore syntax. Index updates enumerate candidate
paths and check metadata. Unchanged files reuse previous parsing. Changed
metadata, a changed commit or `--verify` causes hashing. Equal content
reuses the previous metadata rows. Renames and removals replace or delete
old path rows. Queries validate hashes for returned candidates and detect
a changed Git revision. Update after edits to discover symbols absent
from the old index. An index for an older Git revision cannot produce
source spans until updated.

Dependency, build and cache directories are excluded by default. An
explicit `--include 'vendor/*'` or comparable glob can override a
non-sensitive exclusion. `--exclude` takes precedence. Credentials,
private keys, dumps, binary/control-byte content, links, junctions, and
unsafe paths are screened independently. Screening is heuristic, so use
project exclusions for internal naming conventions and keep the index
private. File reads validate relative components, avoid symlink traversal
on systems with dir-relative no-follow opens, and check identity on open
and read. Automatic indexing and CCO source reads are limited to 2 MiB
per file. Native Claude Read or ordinary file tools remain available for
large files and other formats. CCO runs no code extracted from files and
uses no network or telemetry.

## Claude Code integration and alternatives

Run `cco index build` explicitly for each project that needs an index.
The existing user-level manual review Skill can optionally use it without
an extra Skill or permissions change. `cco index hints` prints a short
instruction for users who want a global or project hint. No watcher,
hook or background agent is enabled. A small task can still use native
Read, Grep or Glob directly. Claude Code LSP plugins already offer more
reliable semantic definition and reference resolution when the relevant
language server is available. See the [Claude Code tools reference](https://code.claude.com/docs/en/how-claude-code-works)
and [plugin documentation](https://code.claude.com/docs/en/discover-plugins).

Python AST and SQLite require no runtime package or native grammar build.
Tree-sitter would improve broad syntactic coverage but adds bindings and
grammar/version/platform validation. Universal Ctags is useful for
portable tags if the right variant is installed, with varying metadata by
language and no general semantic binding. Ripgrep is a strong optional
baseline for text search and honors scopes efficiently. CCO keeps a
stdlib fallback and uses native Claude Grep in the integration guidance.
LSP servers and Serena MCP can improve semantic navigation but bring
per-language lifecycle, configuration and tool/context overhead. Use
those selectively rather than invoking two navigation stacks per read.

- [Python AST](https://docs.python.org/3/library/ast.html)
- [Tree-sitter](https://tree-sitter.github.io/tree-sitter/)
- [Universal Ctags](https://docs.ctags.io/en/latest/man/ctags.1.html)
- [Ripgrep](https://github.com/BurntSushi/ripgrep)
- [Language Server Protocol](https://microsoft.github.io/language-server-protocol/)
- [Serena](https://oraios.github.io/serena/)
- [SQLite WAL](https://sqlite.org/wal.html)

## CLI reference

| Command | Use |
| --- | --- |
| `cco index init` | Initialize the cache and pattern settings. |
| `cco index build/update/rebuild` | Populate, refresh or reparse selected files. |
| `cco index status/stats/doctor` | Review checkpoint, counts, measured operations and integrity. |
| `cco index clean/remove` | Compact the cache or remove indexed data for the chosen project. |
| `cco index benchmark [--record PREFIX]` | Run offline comparisons, optionally record them in the existing analytics benchmark engine. |
| `cco code search TERM` | Partial search, or exact with `--exact`. |
| `cco code symbol TERM`, `cco code definitions TERM` | Show exact qualified or unqualified matches. |
| `cco code read --symbol QUALIFIED` | Read a validated symbol range. Add `--signature-only` or `--related` as needed. |
| `cco code read --file PATH --start N --end M` | Read an explicit range from the current source. `--full` requests the whole supported file. |
| `cco code references TERM` | Show Python syntactic candidates. Add `--text` for literal-name occurrences. |
| `cco code outline/imports/dependencies/tree` | Inspect symbol lists, imports, base expressions or file inventory. |

Each command accepts `--project PATH`, `--index-db PATH` and `--json`.
Use `--path`, `--language`, `--kind` or `--limit` where applicable. Explicit
file reads need no initialized index. CLI errors return nonzero. If a
search result is incomplete or stale, narrow the scope, run
`index update --verify`, or use native search. Try a qualified symbol or a
file restriction for ambiguous results.

## Benchmark methodology and performance

The synthetic task comparison uses a scoped local text search as its
baseline and the same targeted reading policy for both workflows.
It does not assume a baseline would read entire files. It measures
observed candidate accuracy, latency, byte/line counts and simulated tool
calls. The CLI retains decorator ranges, so an indexed endpoint result
can return more source context. It can also be slower for a known small
file. The baseline is a stdlib text search and not a measurement of
Claude Grep or optimized ripgrep. `--record` stores paired synthetic
summary rows for the existing benchmark engine. No live model runs occur.

Reproduce the scale test with `python tests/measure_index.py`. The
macOS 26.5.2 arm64 run used Python 3.9, SQLite 3.51.0 rollback journals
and synthetic Python modules.
Single and multi updates enumerate metadata and reparse only one and ten
changed files. Query checks include hashing returned candidate files.
Timings are local wall-clock values. RSS is peak process memory and
database size excludes the WAL after checkpoint.

| Files | Build s | One change s | Ten changes s | Exact search ms | References ms | DB MiB | Peak RSS MiB | Build CPU s |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 0.038 | 0.010 | 0.013 | 0.58 | 4.69 | 0.11 | 16.0 | 0.036 |
| 1,000 | 0.334 | 0.073 | 0.081 | 0.65 | 5.99 | 0.48 | 17.8 | 0.315 |
| 10,000 | 3.108 | 0.600 | 0.601 | 0.43 | 6.42 | 4.09 | 28.5 | 2.983 |
| 100,000 | 38.650 | 7.558 | 7.603 | 0.72 | 45.42 | 41.73 | 109.3 | 33.867 |

A separate local CPython standard library subset test verified the
`JSONDecoder.decode` definition in `json/decoder.py`. No API token
reduction has been measured.

On the seven task fixtures both workflows found all eight expected files,
with zero extra or missing files. Both used 15 simulated calls and returned
21 selected source lines. The baseline returned 435 source bytes and the
index workflow returned 457 because it included the endpoint decorator.
The wide symbol search took 5.63 ms for the scoped stdlib baseline and
0.30 ms for the index. The known-file function lookup took 0.17 ms and
0.63 ms respectively. The fixture index added approximately 32.5 ms of
build overhead and occupied 96 KiB. These results describe the fixtures
and the specified baseline. They do not establish a general hit rate.
