# Architecture

The Python CLI locates packaged instructions, Skills and project templates.
Global commands manage CCO assets under the selected Claude config directory.
Project init writes missing memory files and updates a managed CLAUDE.md block.
Atomic file replacement, a per-scope writer lock and a local journal support
interrupted write recovery. An ownership manifest tracks installed Skills.

Analytics lives in cco_analytics. The transcript adapter projects recognized
JSONL records into SQLite observations and checkpoints. SQL views consolidate
request fragments. CLI reporting, context signals and offline benchmark
comparison use the normalized data. The analytics database lives outside
the repository by default.

The cco_filter package runs explicit native argv commands and recognizes
bounded successful reports. It archives original streams before shortening,
records only measurement metadata in SQLite and uses existing benchmark runs
for synthetic output comparisons.

The cco_index package stores per-project SQLite metadata independently of
analytics. Queries validate content hashes before presenting candidate ranges.
Current code is retrieved from disk. Phase 2 stores measured operation totals.

The cco_routing package computes deterministic recommendations over explicit
task fields, local feature inventory and optional imported session history.
Manual native model handoffs require both profile opt-in and exact approval.


The cco_quality package discovers project checks from Git inventory and
trusted local tool availability. Project-code execution and tool scans need
per-invocation approval. Schema 5 records categorical quality checks and
benchmark outcomes. Scoped JSON reports are available for future consumers.
