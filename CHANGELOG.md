# Changelog

Release history follows [Semantic Versioning](https://semver.org/).

<!-- version list -->

## v0.12.1 (2026-11-19)

### Bug Fixes

- **push**: Refuse refspec-less pushes to differently named upstreams

### Documentation

- **readme**: Add project status badges

## v0.12.0 (2026-10-20)

### Features

- **merge**: Preview and pin merge continuation

## v0.11.0 (2026-10-15)

### Features

- **merge**: Preserve unrelated changes during guarded fast-forwards

## v0.10.0 (2026-10-13)

### Features

- **resolve**: Stage explicit conflict resolutions with a pinned preview

## v0.9.1 (2026-10-09)

### Bug Fixes

- **build**: Verify shipped artifacts and shell completions

## v0.9.0 (2026-10-09)

### Features

- **skill**: Bundle and install agent guidance

## v0.8.0 (2026-09-28)

### Chores

- Track default branch rename to master

### Documentation

- Clarify Git Fence positioning

- Correct a stale main reference in CONTRIBUTING

- Diagram guarded mutation flow

- Drop the pre-rename migration boundary

- Fix registry install commands and cover every install path

### Features

- Pin pushes and select hunks safely

### Testing

- Make release paths portable

- **self-test**: Use installed package version

## v0.7.0 (2026-09-17)

### Bug Fixes

- **self-test**: Remove read-only Windows objects

### Documentation

- **brand**: Rename artwork to Git Fence

- **readme**: Explain agent workflow

- **roadmap**: Record v0.6.0 release qualification

### Features

- Rename app to Git Fence

- **cli**: Add installed behavioral self-test

- **merge**: Add guarded merge commits

### Refactoring

- Remove retired package paths

## v0.6.0 (2026-09-16)

### Continuous Integration

- Expose installed entry points in platform jobs

### Documentation

- **roadmap**: Record candidate platform evidence

- **roadmap**: Record exact macOS candidate evidence

- **roadmap**: Record WSL candidate validation

### Features

- **cli**: Add diagnostics and shell completions

- **preview**: Show exact isolated commit diff

### Testing

- **cli**: Make generated checks portable on Windows

- **preview**: Stabilize line endings on Windows

## v0.5.0 (2026-09-13)

### Bug Fixes

- **transaction**: Bound working-tree fingerprint

### Documentation

- **macos**: Record launch qualification

- **roadmap**: Prioritize guarded sync

- **windows**: Record native qualification

- **wsl**: Record WSL1 qualification

### Features

- **sync**: Add guarded fast-forward

## v0.4.1 (2026-09-13)

### Bug Fixes

- **release**: Skip non-release commits

### Documentation

- **brand**: Position guarded git

### Testing

- **release**: Pin positioning sentence

## v0.4.0 (2026-09-13)

### Bug Fixes

- **rebase**: Avoid update-refs cli flag

- **release**: Publish usable install steps

### Continuous Integration

- **release**: Gate target platforms

### Features

- **rebase**: Add guarded lifecycle

### Testing

- **rebase**: Cover guarded lifecycle

- **release**: Guard launch contracts

## v0.3.0 (2026-09-11)

### Documentation

- **changelog**: Add version-list insertion marker for semantic-release

- **install**: Add standard pip method

### Features

- **release**: Attach built wheel and sdist as downloadable release assets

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
