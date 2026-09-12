# Configuration

`git-atomic` reads Git configuration rather than maintaining a separate global
configuration file.

## Tracking remotes

`git atomic push` resolves an omitted remote from:

```text
branch.<current-branch>.remote
```

Inspect it with:

```bash
git config --get "branch.$(git branch --show-current).remote"
```

The command reads `branch.<name>.merge` and constructs an explicit destination
when the local and upstream branch names differ.

## Protected branches

The local force-push and rebase guards default to `main` and `master`. Configure
one or more case-sensitive shell patterns in local Git configuration:

```bash
git config --add git-atomic.protectedBranches main
git config --add git-atomic.protectedBranches 'release/*'
```

Configured values replace the defaults, so include every pattern the local guard
must enforce. Rebase refuses a current branch that matches one of these patterns.
Server-side protected branch rules remain authoritative.

## Worktree base directory

The local repository key is:

```text
cortex.worktreeDir
```

Set, inspect, or clear it through the CLI:

```bash
git atomic worktree dir .worktrees
git atomic worktree dir
git atomic worktree dir --clear
```

Relative values resolve from the repository root. Without a setting, the CLI uses
`.worktrees` when present, then `worktrees` when present, and otherwise selects
`.worktrees` as the default.

## Active Git index

Git determines the active index. A caller that sets `GIT_INDEX_FILE` gets a lock
and journal adjacent to that index rather than the repository's ordinary index.
Use `git atomic status --json` before automation assumes an index path.

## Hooks and identity

Commit and patch use the repository's Git configuration and hooks. Configure the
author identity through Git:

```bash
git config user.name "Your Name"
git config user.email "you@example.com"
```

Hook failures reject the transaction. Hooks must not assume that `GIT_INDEX_FILE`
always names the repository's ordinary index.

## Runtime requirements

- Python 3.9 or newer
- Git on `PATH`
- `ps` for process-group recovery tests (`procps` on slim Linux images)
- No third-party Python runtime dependencies
