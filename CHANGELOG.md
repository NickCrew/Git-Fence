# Changelog

All notable changes to this project are documented here. Versions follow
[Semantic Versioning](https://semver.org/) and are derived automatically from
Conventional Commits by the release pipeline. Do not edit released sections by
hand.

## Unreleased

- Harden push with destination-aware protected branch patterns and lease-only
  force behavior.
- Add guarded fetch and clean-tree, fast-forward-only merge commands.
- Add shared mutation preflight, consistent JSON and dry-run output, repository
  selection with `-C`, richer status diagnostics, and safer worktree removal.
- Replace mocked command coverage with real Git repository and bare-remote tests.
- Document the supported Python API and check its exported-symbol coverage.
