![Git Fence: Guarded Git operations for developers, scripts, and coding agents.](docs/assets/readme-banner.webp)

# Git Fence

Guarded Git operations for developers, scripts, and coding agents. `git-fence`
isolates staging, checks shared repository state before mutations, and leaves native
Git recovery paths intact. It shells out to the installed `git` binary and uses
nothing outside the Python standard library.

Because the binary is named `git-fence`, Git dispatches it as a subcommand:
`git fence commit` and `git-fence commit` are the same thing.

## Why

Git's index and refs are shared state. When developers, scripts, and coding agents
use the same checkout, an ordinary `git add` plus `git commit` sequence can capture
someone else's staged work. An interrupted run can also leave a partially staged
index, a half-written ref, or a stale `index.lock`. `git-fence` puts an explicit
safety boundary around each operation:

- Staging happens in an isolated index, so unrelated staged content survives.
- Refs are published with a compare-and-swap, so a concurrent commit fails loudly
  rather than silently winning.
- An interrupted transaction leaves a durable journal that `recover` can finish or
  roll back.
- `patch` takes an explicit file allowlist and refuses to stage anything outside it.

## Install

From the project package registry with `uv`:

```bash
uv tool install git-fence \
  --index "https://example.invalid"
```

After configuring registry credentials, install into an active Python environment
with `pip`:

```bash
python -m pip install git-fence \
  --index-url "https://example.invalid"
```

For prerequisites, credential-safe private registry access for either installer,
and PATH setup, follow the platform instructions for [macOS, WSL, or native
Windows](docs/getting-started.md#install-by-platform). Do not put a GitLab token in
the command or index URL.

From source:

```bash
uv tool install .          # or: python -m pip install .
```

Requires Python 3.9 or newer and a `git` binary on PATH. `uv` installs a compatible
Python when one is not already available. Releases publish to the GitLab package
registry rather than Artifactory, which has no PyPI repository; see CONTRIBUTING.md.

## Use

<!-- cli-examples:start -->
```bash
git fence commit "fix(auth): reject expired device codes" src/auth.py tests/test_auth.py
git fence commit "fix(auth): reject expired device codes" src/auth.py --dry-run --show-diff
git fence patch  "refactor(auth): extract validator" --diff ~/tmp/hunks.diff src/auth.py
git fence doctor --json
git fence self-test --json
git fence status --json
git fence push origin feature/branch
git fence sync origin main --dry-run --json
git fence fetch origin --prune
git fence merge origin/main --ff-only
git fence merge feature/topic --no-ff --dry-run --json
git fence rebase origin/main --dry-run --json
git fence branch create feature/next
git fence stash save "wip: parser"
```
<!-- cli-examples:end -->

`commit` takes whole files. `patch` takes a diff and an allowlist, so a file holding
two unrelated changes can be split across two commits. Mutating commands provide
`--dry-run` and `--json`; inspection commands provide JSON where structured output
is useful. Commit and patch dry runs return a prepared tree ID without file content.
Add `--show-diff` to explicitly print the bounded native diff, then pass the returned
tree to execution with `--expect-tree` if the commit must match the reviewed state.
Diff output can contain secrets and cannot be combined with `--json`. Hooks and
signing run only during execution, so they can still reject a reviewed preview.
Rebase is a guarded native Git operation, not an isolated-index
transaction. It refuses protected branches and requires confirmation before it
rewrites commits found on local remote-tracking refs.
Merge remains fast-forward-only unless `--no-ff` is explicit. A no-fast-forward
preview pins both parents and returns the exact result tree when Git predicts no
conflicts. If Git stops on conflicts, resolve and stage them before continuing,
or use the confirmed abort path to restore the original state.

`doctor` is read-only and checks Python, Git, command dispatch, and repository
transaction state. `self-test` creates a disposable repository and exercises the
installed commit, lock, fast-forward, and merge-commit paths. It does not run
network commands or touch the repository where it was started. Static Bash, Zsh,
and PowerShell scripts are available through `git fence completion SHELL`; setup
and lifecycle instructions are in [Getting started](docs/getting-started.md).

`sync` closes the gap between a separate fetch and fast-forward. It holds one
shared lock, fetches one named branch without tags, rechecks local state, and
advances the current branch only when the fetched commit is a fast-forward.

## Documentation

Start with the [documentation index](docs/README.md). It routes readers to the
quick start, command reference, safety and recovery model, common workflows,
configuration, architecture, automation contract, Python API, and contributor guide.

## Recovery

```bash
git fence status          # transaction lock and journal state
git fence lock recover --confirm
git fence lock break --confirm   # only a confirmed stale lock
```

Recovery never removes Git's own `index.lock`. If a run reports `recovery_required`,
stop making commits and inspect the journal before continuing.

## Upgrade boundary

Git Fence is a complete pre-launch rename. It does not install compatibility
aliases for earlier package, executable, import, configuration, or transaction
artifact names. Before upgrading, finish or recover every active transaction,
stop older processes, and uninstall the earlier package. Do not run both versions
against the same repository because they do not share a transaction lock.

## Tests

```bash
mise run test
```

The mise test and build tasks install their pinned dependencies automatically.

Without mise, run `pip install --editable ".[dev]"` then `python -m pytest`.

The suite shells out to a real `git` binary and needs `ps` (`procps` on slim
container images). The SIGKILL recovery tests read a hook's process group, and
without `ps` they fail on an unrelated parse error rather than on the behavior
they cover.
