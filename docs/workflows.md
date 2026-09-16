# Workflows

These procedures start with an inspection and end with a verification. Commands
that can discard work carry an explicit warning.

## Commit complete files without disturbing other staging

1. Inspect ordinary and transaction state:

   ```bash
   git status --short
   git atomic status
   ```

2. Preview bounded metadata for the intended file set:

   ```bash
   git atomic commit "fix(parser): reject empty input" \
     src/parser.py tests/test_parser.py --dry-run --json
   ```

   JSON includes `prepared_tree`, change counts, the diff byte count, and a diff
   digest, but never includes file content. To inspect the native diff explicitly:

   ```bash
   git atomic commit "fix(parser): reject empty input" \
     src/parser.py tests/test_parser.py --dry-run --show-diff
   ```

   Diff output may contain secrets. It is capped at 1 MiB and is never truncated.

3. Run the command without `--dry-run`. To bind execution to the reviewed tree,
   pass the `prepared_tree` value returned by JSON:

   ```bash
   git atomic commit "fix(parser): reject empty input" \
     src/parser.py tests/test_parser.py --expect-tree <prepared-tree-id>
   ```

   A mismatch fails without publishing a commit. Hooks and signing are not run
   during preview and can still reject execution.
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

   Use `--show-diff` instead of `--json` to inspect content, and use
   `--expect-tree <prepared-tree-id>` during execution to require the reviewed tree.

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

## Sync the current branch

Use `sync` to fetch one remote branch and fast-forward the current branch while
holding one shared lock:

```bash
git atomic sync origin main --dry-run --json
git atomic sync origin main
```

Omit both names when the current branch has one configured upstream:

```bash
git atomic sync
```

Dry-run contacts the remote and checks whether the fetch would succeed, but it
does not download new objects or update refs. The final fast-forward is therefore
validated only during execution. JSON reports that boundary through
`remote_contacted`, `fetch_completed`, `remote_ref_updated`, and
`fast_forward_validated`.

Sync requires a clean, attached branch. It fetches no tags, rejects ambiguous
tracking configuration, and refuses divergence. A rejected divergent sync may
have updated the named remote-tracking ref, but it leaves HEAD unchanged.

## Fetch and merge separately

Fetch remote state under the shared lock, preview the merge, then fast-forward:

```bash
git atomic fetch origin --prune --dry-run --json
git atomic fetch origin --prune
git atomic merge origin/main --ff-only --dry-run --json
git atomic merge origin/main --ff-only
```

The default fast-forward merge requires a clean working tree and rejects
divergence. Inspect
`git log --left-right HEAD...origin/main` when it reports that a fast-forward is
not possible.

## Create an explicit merge commit

Use `--no-ff` only when the merge commit itself is part of the intended history:

```bash
git atomic merge feature/topic --no-ff --dry-run --json
git atomic merge feature/topic --no-ff --expect-tree <merge-tree-id>
```

The JSON preview resolves the current HEAD, target commit, and merge base. When
Git predicts a conflict-free merge, `merge_tree` contains the exact result tree
and can be passed back with `--expect-tree`. A conflict preview lists affected
paths but leaves `merge_tree` empty because the final resolution is not known.

The command requires a clean working tree. It disables autostash, automatic
rerere staging, signing, and editor prompts. The target ref and HEAD are resolved
again under the shared lock; any movement rejects the merge instead of changing
the reviewed parents.

If Git stops on conflicts, resolve each path and stage the result before
continuing:

```bash
git add path/to/resolved-file
git atomic merge --continue
```

To restore the pre-merge state instead:

```bash
git atomic merge --abort --dry-run
git atomic merge --abort --confirm
```

The wrapper does not choose a resolution. Git's native merge state remains the
recovery record until continue or abort completes.

## Rebase a topic branch

Preview the exact refs and candidate commits before rewriting history:

```bash
git atomic rebase origin/main --dry-run --json
git atomic rebase origin/main
```

The command requires a clean working tree and an attached, non-protected branch.
It refuses merge commits and disables autostash and automatic updates to other
branch refs. It also prevents automatic staging of reused conflict resolutions and
does not sign rewritten commits. If any candidate commit is reachable from a local
remote-tracking ref, inspect the preview before confirming the rewrite. Fetch first
when the decision needs current remote state:

```bash
git atomic rebase origin/main --dry-run --json
git atomic rebase origin/main --confirm-rewrite-published
```

A preview describes the planned graph change but cannot prove that replay will be
conflict-free. If Git stops, resolve each conflict, stage the resolution, and
continue:

```bash
git add path/to/resolved-file
git atomic rebase --continue
```

To restore the original branch and HEAD instead:

```bash
git atomic rebase --abort --dry-run
git atomic rebase --abort --confirm
```

Skip, quit, interactive editing, autosquash, exec hooks, `--onto`, and
`--rebase-merges` are intentionally outside this command's contract.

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
