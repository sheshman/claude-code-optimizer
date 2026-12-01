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
- No token savings have been measured. Phase 2 needs approval.
