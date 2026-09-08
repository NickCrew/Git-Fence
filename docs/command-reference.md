# Command reference

Arguments shown in angle brackets are required. Arguments in square brackets are
optional. The executable name may be written as either `git atomic` or
`git-atomic`.

## Global options

<!-- cli:global -->

```text
git atomic [-C <path> | --repo <path>] <command>
git atomic --version
```

`-C` and `--repo` run the command as if the process started in `path`. Global
options precede the command name. `--version` prints the installed package
version.

## `git atomic status`

<!-- cli:status -->

```text
git atomic status [--json]
```

Reports HEAD and whether transaction cleanup is complete. `--json` returns the
full repository, active-index, lock, recovery, and staged-change record.

## `git atomic commit`

<!-- cli:commit -->

```text
git atomic commit <message> <files>... [--dry-run] [--json]
```

Commits the complete contents of the named files through an isolated index.
Directories and `.` are rejected. Deleted tracked files are accepted.

| Argument or option | Meaning |
| --- | --- |
| `message` | Commit subject passed to Git. Empty messages are rejected. |
| `files` | Explicit repository paths included in the commit. |
| `--dry-run` | Validate paths, locks, repository state, and index overlap without committing. |
| `--json` | Return the versioned preview or mutation record. |

## `git atomic patch`

<!-- cli:patch -->

```text
git atomic patch <message> <files>... --diff <path-or-dash> \
  [--diff <path-or-dash>...] [--dry-run] [--json]
```

Applies the supplied patch to an isolated index and refuses paths outside the
explicit `files` allowlist. Use `--diff -` to read one patch from standard input.
The command rejects empty patches and intended paths that already contain staged
changes.

## `git atomic push`

<!-- cli:push -->

```text
git atomic push [remote] [branch-or-refspec] [-u | --set-upstream]
  [--force-with-lease] [--dry-run] [--json]
```

Pushes a branch or refspec to a remote under the shared mutation lock. When both
positionals are omitted, the destination comes from `branch.<name>.remote` and
`branch.<name>.merge`. Detached HEAD, missing tracking configuration, remote-ref
deletion, wildcard refspecs, unconditional `--force`, and leading `+` force
refspecs are rejected. Use `--set-upstream` for a new branch. `--dry-run` passes
Git's native preview flag, so it may contact the remote.

> **Warning**: This command calls native `git push`. It is not covered by the
> isolated-index transaction journal. `--force-with-lease` parses the destination
> ref and rejects protected patterns, but server-side protection remains
> authoritative.

The deprecated `--force` option remains in the parser only to return a direct
error telling the caller to use `--force-with-lease`.

## `git atomic fetch`

<!-- cli:fetch -->

```text
git atomic fetch [remote] [refspec] [--prune] [--dry-run] [--json]
```

Fetches remote refs while holding the shared mutation lock. An omitted remote
comes from the current branch's tracking configuration. `--prune` removes
remote-tracking refs that no longer exist upstream. `--dry-run` uses Git's native
fetch preview and may contact the remote.

## `git atomic merge`

<!-- cli:merge -->

```text
git atomic merge <ref> [--ff-only] [--dry-run] [--json]
```

Fast-forwards a clean working tree to `ref` under the shared mutation lock. The
command resolves the ref and proves that HEAD is its ancestor before mutation.
`--ff-only` is always in effect; conflict-producing and merge-commit modes are not
supported.

## `git atomic stash`

<!-- cli:stash -->

### `git atomic stash save`

<!-- cli:stash save -->

```text
git atomic stash save [message] [--dry-run] [--json]
```

Runs `git stash push`, optionally with `-m <message>`.

### `git atomic stash apply`

<!-- cli:stash apply -->

```text
git atomic stash apply [index] [--dry-run] [--json]
```

Applies `stash@{index}` and keeps the stash entry. The default index is `0`.

### `git atomic stash list`

<!-- cli:stash list -->

```text
git atomic stash list [--json]
```

Lists stash entries or reports that none exist.

### `git atomic stash drop`

<!-- cli:stash drop -->

```text
git atomic stash drop [index] [--confirm] [--dry-run] [--json]
```

Drops `stash@{index}`. The default index is `0`; execution requires `--confirm`,
while a dry run does not.

## `git atomic branch`

<!-- cli:branch -->

### `git atomic branch create`

<!-- cli:branch create -->

```text
git atomic branch create <name> [--from <ref>] [--dry-run] [--json]
```

Creates a local branch without switching the current worktree. The new branch
starts at HEAD unless `--from` supplies another ref.

### `git atomic branch switch`

<!-- cli:branch switch -->

```text
git atomic branch switch <name> [--dry-run] [--json]
```

Switches to an existing branch only when `git status --porcelain` is empty.

## `git atomic worktree`

<!-- cli:worktree -->

### `git atomic worktree list`

<!-- cli:worktree list -->

```text
git atomic worktree list [--json]
```

Lists worktrees, branch and HEAD information, lock state, and the selected base
directory.

### `git atomic worktree add`

<!-- cli:worktree add -->

```text
git atomic worktree add <branch> [--path <path>] [--base <ref>] [--force]
  [--dry-run] [--json]
```

Checks out an existing branch or creates a new branch and worktree. Without
`--path`, the target is the configured worktree directory plus the branch name.
`--base` applies only when a new branch is created. `--force` is passed to Git.

### `git atomic worktree remove`

<!-- cli:worktree remove -->

```text
git atomic worktree remove <target> [--force] [--confirm]
  [--dry-run] [--json]
```

Removes a linked worktree selected by path or branch. The main worktree cannot be
removed. `--force` permits Git to remove a worktree with local changes and requires
`--confirm` during execution.

### `git atomic worktree prune`

<!-- cli:worktree prune -->

```text
git atomic worktree prune [--dry-run] [--verbose] [--json]
```

Prunes stale worktree administrative records. `--dry-run` asks Git to report
what it would prune; `--verbose` includes detail.

### `git atomic worktree dir`

<!-- cli:worktree dir -->

```text
git atomic worktree dir [path]
git atomic worktree dir --clear
git atomic worktree dir [path | --clear] [--dry-run] [--json]
```

With no argument, prints the selected worktree base directory and its source.
Passing `path` creates the directory when needed and stores it in local Git
configuration. `--clear` removes that setting.

## `git atomic lock`

<!-- cli:lock -->

### `git atomic lock status`

<!-- cli:lock status -->

```text
git atomic lock status [--json]
```

Reports the transaction lock, Git index lock, and recovery journal. JSON includes
lock ownership and liveness when that information is available.

### `git atomic lock break`

<!-- cli:lock break -->

```text
git atomic lock break [--confirm] [--dry-run] [--json]
```

Removes only a confirmed stale transaction lock. Execution requires `--confirm`;
dry-run reports what would happen. It refuses a live or indeterminate owner and
redirects journals to `lock recover`.

### `git atomic lock recover`

<!-- cli:lock recover -->

```text
git atomic lock recover [--confirm] [--dry-run] [--json]
```

Reconciles a durable transaction journal after verifying repository, index, HEAD,
and prepared-index state. Execution requires `--confirm`; dry-run inspects the
recovery plan. It does not blindly delete Git's `index.lock`.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | The command completed, or a preview found no blockers. |
| `1` | Validation, usage-independent preconditions, or the requested Git operation failed. |
| `2` | Recovery is required, recovery could not prove a safe result, or argument parsing rejected the invocation. |
| `127` | The low-level runner could not find Git. Most command adapters return this as a command failure message rather than preserving `127`. |

Argparse writes usage errors to standard error and exits with `2`. Successful
human output goes to standard output. Command failures use standard error.
