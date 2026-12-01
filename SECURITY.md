# Security

Use the repository's private vulnerability reporting form if available.
Otherwise, contact a repository maintainer privately before public disclosure.
Include the affected version, impact and the minimum information needed to
diagnose the issue. Redact credentials, project memory and local backups.

Install from trusted sources and restore only snapshots you trust. CCO
backs up Claude settings locally, and those settings can contain secrets.

Analytics snapshots can also contain sensitive path and session metadata.
Store them privately. Review reports before sharing and prefer anonymized
exports. See the [analytics privacy model](docs/analytics.md#privacy-model).

Output archives are opt-in and can contain sensitive stdout and stderr.
Use private storage outside repositories and bypass capture for sensitive
commands. See the [filtering privacy notes](docs/filtering.md#output-preservation-privacy-and-retention).

Code index metadata stays local. Keep indexes private and outside worktrees.
See the [index privacy notes](docs/indexing.md#incremental-indexing-security-and-privacy).
