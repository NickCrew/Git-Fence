# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Git Fence is a Python CLI (`git-fence`, also dispatched by Git as `git fence`)
that gives developers, scripts, and coding agents a narrow, inspectable way to
mutate a Git repository. It replaces unbounded `git add` / `commit` / `merge` /
`push` calls with operations that declare intent up front, check repository
state, and fail closed when that state moves.

This checkout's directory name may not match the project. The package,
executable, and GitLab project are all `git-fence`
(`example.invalid/example/agentic-engineering/development-environment/git-fence`), and
`test_repository_contains_only_git_fence_identity` fails if a pre-rename
spelling appears in any tracked file, including this one.

## Commands

```bash
mise trust && mise run install   # pinned python/uv + locked dev deps
mise run test                    # full suite
mise run check                   # pre-merge gate: test + package-smoke + docs-check + git diff --check
mise run ci                      # what CI enforces
mise run docs-check              # generated-doc drift + markdown links
mise run build                   # clean build of wheel and sdist
mise run clean                   # remove generated output
```

Single test or single file:

```bash
uv run --locked python -m pytest tests/test_git_commit.py -q
uv run --locked python -m pytest tests/test_git_commit.py::test_name -q
uv run --locked python -m pytest -m unit          # markers: unit, integration, slow, fast
```

Without mise: `pip install --editable ".[dev]" && python -m pytest`.

Generated artifacts, never hand-edited (`docs-check` fails on drift):

```bash
uv run python scripts/generate_cli_reference.py       # docs/command-reference.md
uv run python scripts/generate_shell_completions.py   # src/git_fence/completions/*
```

## Architecture

Two distinct safety models live in one CLI. Know which one a change touches.

1. **Isolated-index transactions with durable recovery**: `commit` and `patch`.
2. **Guarded native Git**: `push`, `fetch`, `sync`, `merge`, `rebase`, `resolve`, `stash`,
   `branch`, `worktree`. These run real Git behind a shared preflight and the
   same transaction lock, write no journal, and leave native conflict state
   (`MERGE_HEAD`, rebase dirs) as the recovery path.

The commit transaction, in `transaction.py`: canonicalize an explicit file
allowlist, reject unfinished Git operations and active locks and pending
recovery, take `.git-fence.lock` next to the *active index*, build a temp index
from HEAD, stage only intended paths, run Git's commit preparation and hooks,
write the journal, publish with `git update-ref <ref> <new> <expected>`
(compare-and-swap against the ref observed at step 1), reconcile the ordinary
index while preserving unrelated staged entries, verify, then drop the journal.

Failures before publication roll back. Failures after publication deliberately
keep the journal and prepared indexes, because they are the evidence recovery
needs. Recovery returns exit code `2` when it cannot prove one safe action.

Module map (`src/git_fence/`):

| Module | Responsibility |
| --- | --- |
| `standalone_cli.py` | argparse surface, `_COMMAND_HELP` metadata, human and JSON output adapters |
| `run.py` | the single Git subprocess contract (`run_git`, `resolve_repo_root`), process-group kill on interrupt |
| `transaction.py` | locks, isolated indexes, publication, cleanup, recovery |
| `safety.py` | shared mutation preflight and lock wrapper for guarded native commands |
| `diagnostics.py` | status, dry-run inspection, stale locks, recovery adapters |
| `results.py` | public tuple aliases and structured-result typing |
| `commit.py`, `patch.py` | input validation and transaction dispatch |
| `resolve.py` | content-bound conflict staging through atomic index replacement |
| `push/fetch/sync/merge/rebase/stash/branch/worktree.py` | guarded native operations |
| `doctor.py`, `self_test.py` | environment probes and a disposable-repo behavioral test |

Public API is what `git_fence/__init__.py` exports. Submodule-only names are
internal.

## Invariants

- **Do not rename the on-disk protocol.** `.git-fence.lock`,
  `.git-fence-transaction.json`, and the `{index}.git-fence-*` temp-index prefix
  are how separate Git Fence processes see each other. A rename lets two
  releases mutate the same index blind.
- **Standard library only at runtime.** The tool runs while a repository is
  already broken. `pytest` is the sole dev extra. Python 3.9 is the floor and CI
  tests it.
- **Never weaken a transaction boundary to make a test pass.** A test that needs
  the lock relaxed is reporting a design problem.
- The lock is scoped to the active index, not the repository directory, so
  linked worktrees stay independent.
- Do not delete a Git `index.lock` whose ownership cannot be proven.
- JSON contracts carry `schema_version` (`doctor` and `self-test` are at 2, the
  rest at 1). Bump it when a consumer-visible shape changes.

## Adding a command

State first what unsafe native Git behavior the command prevents, what it reads
and writes, and what recovery means after each mutation point. `git-fence`
should not become a second spelling for every Git command. Then: module under
`src/git_fence/`, reuse `run_git` and `resolve_repo_root`, add the parser plus
output adapter plus `_COMMAND_HELP` entry in `standalone_cli.py`, export from
`__init__.py` if public, regenerate the CLI reference and completions.

Tests must use real temporary repositories and a real `git` binary (a local bare
repo for push and fetch), and assert resulting refs, HEAD, index, and working
files. Cover success, rejection before mutation, native Git failure with state
preserved, interruption at each durable mutation boundary, and concurrent or
stale state where the command claims atomicity. Asserting that a mocked
`run_git` received the expected argument list proves nothing about Git.

`docs/extending-the-cli.md` has the full checklist; `docs/architecture.md` has
the detailed transaction contract.

## Change workflow

Trunk-based on `master`. Short-lived branch, merge request, green pipeline,
squash merge with a Conventional Commit title. That squash title is canonical:
`python-semantic-release` derives the version from it, bumps
`pyproject.toml`, regenerates `CHANGELOG.md`, and tags. The release job comes
from the shared `python-semantic-release` component in
`example/dev-tools/ci-components`; its `publish` steps in `.gitlab-ci.yml`
then upload to JFrog `pypi-local` and create the GitLab Release. Never
hand-edit the version or the changelog. Pre-1.0
rules are in effect (`major_on_zero = false`), so a breaking change bumps the
minor.

CI runs on `k8s` runners: merge request title check, tests on Python 3.13 and 3.9 and
Ubuntu 24.04 and a Windows runner, package smoke test, and a version preview
that squashes the merge request onto `master` and reports the version it would
release.
`[skip ci]` in the commit *title* (not body) disables the pipeline.

Documentation lives in `docs/` and is indexed by `docs/NAVIGATOR.md`. Update
`tests/README.md` when test structure changes.
