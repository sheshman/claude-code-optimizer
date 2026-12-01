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
