# Changelog

All notable changes to this project are documented here. Versions follow
[Semantic Versioning](https://semver.org/) and are derived automatically from
Conventional Commits by the release pipeline. Do not edit released sections by
hand.

<!-- version list -->

## Unreleased

- Harden push with destination-aware protected branch patterns and lease-only
  force behavior.
- Add guarded fetch and clean-tree, fast-forward-only merge commands.
- Add shared mutation preflight, consistent JSON and dry-run output, repository
  selection with `-C`, richer status diagnostics, and safer worktree removal.
- Replace mocked command coverage with real Git repository and bare-remote tests.
- Document the supported Python API and check its exported-symbol coverage.
- Generate the command reference from richer terminal-help metadata.
- Return structured stash and worktree collections in JSON output.
- Add public result typing contracts and Python 3.9 and Windows CI coverage.
- Document installation on macOS, WSL, and native Windows without placing registry
  credentials in commands or repository files.
- Verify installed Git dispatch, validate repository Markdown links, and pin the
  release engine used by CI.
- Keep generated usage stable across supported Python versions and fix native
  Windows patch transport and stale-lock recovery.
