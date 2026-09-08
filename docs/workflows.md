# Workflows

These procedures start with an inspection and end with a verification. Commands
that can discard work carry an explicit warning.

## Commit complete files without disturbing other staging

1. Inspect ordinary and transaction state:

   ```bash
   git status --short
   git atomic status
   ```

2. Preview the intended file set:

   ```bash
   git atomic commit "fix(parser): reject empty input" \
     src/parser.py tests/test_parser.py --dry-run --json
   ```

3. Run the same command without `--dry-run`.
4. Verify both the commit and remaining staging:

   ```bash
   git show --stat --oneline HEAD
   git diff --cached --name-only
   ```

## Split one file into separate commits

1. Produce a patch containing only the first logical change. An interactive Git
   client or `git diff` plus a deliberate edit can prepare it.
2. Inspect the patch paths and summary:

   ```bash
   git apply --stat "$HOME/tmp/change.diff"
   ```

3. Preview against the file allowlist:

   ```bash
   git atomic patch "refactor(parser): extract tokenizer" \
     src/parser.py --diff "$HOME/tmp/change.diff" --dry-run --json
   ```

4. Commit the patch, inspect `git show HEAD`, then prepare the next patch from the
   remaining working-tree change.

`patch` refuses intended paths that already have staged entries. Either commit or
unstage those entries deliberately before continuing.

## Push the current branch

1. Confirm the branch and configured upstream:

   ```bash
   git branch --show-current
   git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}'
   ```

2. Inspect outgoing commits:

   ```bash
   git log --oneline '@{upstream}'..HEAD
   ```

3. Preview, then push through the wrapper:

   ```bash
   git atomic push --dry-run --json
   git atomic push
   ```

For a new branch, configure its upstream through the wrapper:

```bash
git atomic push --set-upstream origin feature/example
```

`--force` is rejected. `--force-with-lease` is available for non-protected
destinations and preserves Git's stale-lease check.

## Fetch and fast-forward the current branch

Fetch remote state under the shared lock, preview the merge, then fast-forward:

```bash
git atomic fetch origin --prune --dry-run --json
git atomic fetch origin --prune
git atomic merge origin/main --ff-only --dry-run --json
git atomic merge origin/main --ff-only
```

Merge requires a clean working tree and rejects divergence. Inspect
`git log --left-right HEAD...origin/main` when it reports that a fast-forward is
not possible.

## Save and restore work

```bash
git atomic stash save "wip: parser"
git atomic stash list
git atomic stash apply 0
```

`apply` keeps the stash. Verify the restored files before deleting it:

```bash
git status --short
git atomic stash drop 0 --confirm
```

## Create a branch without leaving the current branch

```bash
git atomic branch create feature/parser --from main
git branch --list feature/parser
```

The command creates the ref but does not switch to it. Use a worktree when both
branches need to remain available:

```bash
git atomic worktree add feature/parser --base main
git atomic worktree list
```

## Choose a worktree directory

Store linked worktrees below `.worktrees`:

```bash
git atomic worktree dir .worktrees
git atomic worktree add feature/parser
```

The command creates `.worktrees` and records `cortex.worktreeDir` in local Git
configuration. When the base is inside the repository, `worktree add` also adds
the base directory to `.gitignore` if needed.

## Remove or prune worktrees

Inspect before removal:

```bash
git atomic worktree list
git -C .worktrees/feature/parser status --short
git atomic worktree remove feature/parser --dry-run --json
git atomic worktree remove feature/parser
```

> **Warning**: `worktree remove --force --confirm` can discard changes in the
> linked worktree. The main worktree remains protected.

Preview stale administrative records before pruning:

```bash
git atomic worktree prune --dry-run --verbose
git atomic worktree prune --verbose
```
