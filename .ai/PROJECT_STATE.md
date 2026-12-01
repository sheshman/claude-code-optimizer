# Project state

- Phase 1, Core and Persistent Memory. The public repository is
  [sheshman/claude-code-optimizer](https://github.com/sheshman/claude-code-optimizer).
- v0.1.0 was tagged at 1d391db9e3b6739b93e5c44e2420c8ea708b960c.
  Its CI stopped at setup because Ubuntu 26.04 had no Python 3.9 runner build.
- v0.1.1 pins runner images for Python 3.9 and 3.13. Release publication
  depends on successful Linux, Windows and macOS CI.
- macOS unit tests and clean installs of the sdist and wheel were verified for
  v0.1.0. Claude Code 2.1.327 discovered eight Skills. A live Skill retry
  requires renewing the expired Claude sign-in.
- Token analytics is pending phase 2 approval. No token savings were measured.
