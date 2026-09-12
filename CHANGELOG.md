# Changelog

All notable changes to this project are documented here. Versions follow
[Semantic Versioning](https://semver.org/) and are derived automatically from
Conventional Commits by the release pipeline. Do not edit released sections by
hand.

<!-- version list -->

## v0.3.0 (2026-09-11)

### Documentation

- **changelog**: Add version-list insertion marker for semantic-release
  ([`19f5b0e`](https://github.com/NickCrew/git-atomic/-/commit/19f5b0e99cba4d52dbb112f24530a6c25dfe27e5))

- **install**: Add standard pip method
  ([`2920305`](https://github.com/NickCrew/git-atomic/-/commit/29203053f4c827cf618b8537ef4d76a443a5d82d))

### Features

- **release**: Attach built wheel and sdist as downloadable release assets
  ([`a76c46a`](https://github.com/NickCrew/git-atomic/-/commit/a76c46ac51be9853f935dfc06703e9e3f23ffc50))


## Unreleased

- Add guarded, non-interactive rebase preview, start, continue, and confirmed abort
  operations with protected-branch and published-history checks.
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
