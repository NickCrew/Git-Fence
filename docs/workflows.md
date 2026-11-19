# Workflows

These procedures start with an inspection and end with a verification. Commands
that can discard work carry an explicit warning.

## Commit complete files without disturbing other staging

1. Inspect ordinary and transaction state:

   ```bash
   git status --short
   git fence status
   ```

2. Preview bounded metadata for the intended file set:

   ```bash
   git fence commit "fix(parser): reject empty input" \
     src/parser.py tests/test_parser.py --dry-run --json
   ```

   JSON includes `prepared_tree`, change counts, the diff byte count, and a diff
   digest, but never includes file content. To inspect the native diff explicitly:

   ```bash
   git fence commit "fix(parser): reject empty input" \
     src/parser.py tests/test_parser.py --dry-run --show-diff
   ```

   Diff output may contain secrets. It is capped at 1 MiB and is never truncated.

3. Run the command without `--dry-run`. To bind execution to the reviewed tree,
   pass the `prepared_tree` value returned by JSON:

   ```bash
   git fence commit "fix(parser): reject empty input" \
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

1. Discover content-bound IDs for the current unstaged text hunks:

   ```bash
   git fence hunks src/parser.py --json
   ```

2. Inspect the content of the intended hunk only when the output channel is safe:

   ```bash
   git fence hunks src/parser.py --hunk <hunk-id> --show-diff
   ```

3. Preview the selected hunk against the file allowlist:

   ```bash
   git fence patch "refactor(parser): extract tokenizer" \
     src/parser.py --hunk <hunk-id> --dry-run --json
   ```

   Use `--show-diff` instead of `--json` to inspect content, and use
   `--expect-tree <prepared-tree-id>` during execution to require the reviewed tree.

4. Commit with the same hunk ID and `--expect-tree`, inspect `git show HEAD`, then
   discover the remaining working-tree hunks again. Content changes invalidate
   old IDs.

`patch` refuses intended paths that already have staged entries. Either commit or
unstage those entries deliberately before continuing. `--diff <file>` remains
available for externally prepared patches and binary changes.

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

3. Preview and save the exact source and remote destination state:

   ```bash
   git fence push --dry-run --json > "$HOME/tmp/git-fence-push.json"
   ```

4. Execute with `source_oid` and `remote_oid` from the preview. If
   `remote_exists` is false, pass `missing` as the expected remote value:

   ```bash
   git fence push \
     --expect-source <source-oid> \
     --expect-remote <remote-oid-or-missing>
   ```

   Execution rejects local or remote drift. The source object is named directly
   in the push refspec, and an exact destination lease closes the remote race.

For a new branch, configure its upstream through the wrapper:

```bash
git fence push --set-upstream origin feature/example
```

A branch created from a remote base, such as
`git fence worktree add feature/example --base origin/develop`, starts out
tracking that base. A push without a refspec never publishes to a differently
named branch: it is rejected unless `push.default` is `current`, which pushes
to `feature/example`. Push once with `--set-upstream` as shown above to make the
upstream match the branch name.

`--force` is rejected. `--force-with-lease` is available for non-protected
destinations only when both preview expectations are supplied. Git Fence uses
the explicit expected remote object rather than a mutable remote-tracking ref.

## Sync the current branch

Use `sync` to fetch one remote branch and fast-forward the current branch while
holding one shared lock:

```bash
git fence sync origin main --dry-run --json
git fence sync origin main
```

Omit both names when the current branch has one configured upstream:

```bash
git fence sync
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
git fence fetch origin --prune --dry-run --json
git fence fetch origin --prune
git fence merge origin/main --ff-only --dry-run --json
git fence merge origin/main --ff-only
```

The default fast-forward merge requires a clean working tree and rejects
divergence. Inspect
`git log --left-right HEAD...origin/main` when it reports that a fast-forward is
not possible.

## Fast-forward while preserving unrelated changes

Use this when the checkout contains local work whose paths are disjoint from the
incoming commits:

```bash
git-fence merge feature/topic --preserve-unrelated --dry-run --json
git-fence merge feature/topic --preserve-unrelated --expect-state <expected_state> --json
```

Review `starting_head`, `target_head`, `incoming_paths`, and `preserved_paths`,
then pass the preview's `expected_state` to execution. The token binds HEAD and
its reference, the target commit, the active index, and local file contents.
Changes after preview require a new preview. Ordinary `merge` still requires a
clean checkout.

This mode rejects overlapping staged, unstaged, untracked, or ignored paths,
including rename endpoints and file/directory collisions. It rejects submodules,
sparse checkouts, assume-unchanged and skip-worktree entries, and paths containing
newlines. It disables autostash and submodule recursion. Native Git advances HEAD and updates
incoming files; unrelated file contents and index entries are verified afterward.

Exit code 2 with `outcome: attention_required` means native Git started but the
result could not be verified, including interruption. Inspect `git status` and
`git reflog` before continuing. No stash, automatic rollback, or recovery journal
is created. Native hooks and other processes can still change files: the shared
lock coordinates Git Fence commands, not editors or raw Git processes.

A fast-forward changes the checkout's HEAD even when another session's files
survive unchanged. Give concurrent sessions separate worktrees from the outset
when they need independent bases.

## Create an explicit merge commit

Use `--no-ff` only when the merge commit itself is part of the intended history:

```bash
git fence merge feature/topic --no-ff --dry-run --json
git fence merge feature/topic --no-ff --expect-tree <merge-tree-id>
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
git-fence resolve --files path/to/resolved-file --dry-run --show-diff --json
git-fence resolve --files path/to/resolved-file --expect-state <expected-state-token>
git-fence merge --continue --dry-run --show-diff --json
git-fence merge --continue --expect-tree <prepared-tree-id> --expect-state <continuation-state-token> --json
```

Edit the files first, then inspect the preview's diff and use its `expected_state`
token for execution. The token binds the selected contents, complete index, HEAD,
and native operation metadata. If any bound state changes, preview again.
`resolve` accepts only explicit currently unmerged files, symlinks, or deletions.
Directories and submodule conflicts are rejected. It stages the chosen contents
without checking whether they are a correct resolution or contain conflict markers.
Unselected conflicts and unrelated staging remain intact, and the command does
not commit or continue. JSON contains content only when `--show-diff` is explicit.

After all conflicts are staged, the continuation preview describes the entire
index, including any unrelated staged entries. Review its `diff` and
`expected_parents`, then use that preview's `prepared_tree` and `expected_state`
for continuation (the resolution token is a different token). It binds HEAD and
its branch, active index bytes, and native merge metadata. Any drift requires a
fresh preview. Unstaged contents are not committed. The preview does not run
hooks. Execution rechecks under the shared lock and verifies the resulting
tree, parents, HEAD ref, index tree, and cleared merge state. A hook can still
alter native Git's commit before verification; exit 2 requires inspection of
status and reflog, without an automatic retry or rollback. Unpinned continuation
remains supported for existing callers, but agents should use both expectations.

To restore the pre-merge state instead:

```bash
git fence merge --abort --dry-run
git fence merge --abort --confirm
```

The wrapper does not choose a resolution. Git's native merge state remains the
recovery record until continue or abort completes.

## Rebase a topic branch

Preview the exact refs and candidate commits before rewriting history:

```bash
git fence rebase origin/main --dry-run --json
git fence rebase origin/main
```

The command requires a clean working tree and an attached, non-protected branch.
It refuses merge commits and disables autostash and automatic updates to other
branch refs. It also prevents automatic staging of reused conflict resolutions and
does not sign rewritten commits. If any candidate commit is reachable from a local
remote-tracking ref, inspect the preview before confirming the rewrite. Fetch first
when the decision needs current remote state:

```bash
git fence rebase origin/main --dry-run --json
git fence rebase origin/main --confirm-rewrite-published
```

A preview describes the planned graph change but cannot prove that replay will be
conflict-free. If Git stops, resolve each conflict, stage the resolution, and
continue:

```bash
git-fence resolve --files path/to/resolved-file --dry-run --show-diff --json
git-fence resolve --files path/to/resolved-file --expect-state <expected-state-token>
git fence rebase --continue
```

To restore the original branch and HEAD instead:

```bash
git fence rebase --abort --dry-run
git fence rebase --abort --confirm
```

Skip, quit, interactive editing, autosquash, exec hooks, `--onto`, and
`--rebase-merges` are intentionally outside this command's contract.

## Save and restore work

```bash
git fence stash save "wip: parser"
git fence stash list
git fence stash apply 0
```

`apply` keeps the stash. Verify the restored files before deleting it:

```bash
git status --short
git fence stash drop 0 --confirm
```

## Create a branch without leaving the current branch

```bash
git fence branch create feature/parser --from main
git branch --list feature/parser
```

The command creates the ref but does not switch to it. Use a worktree when both
branches need to remain available:

```bash
git fence worktree add feature/parser --base main
git fence worktree list
```

## Choose a worktree directory

Store linked worktrees below `.worktrees`:

```bash
git fence worktree dir .worktrees
git fence worktree add feature/parser
```

The command creates `.worktrees` and records `fence.worktreeDir` in local Git
configuration. When the base is inside the repository, `worktree add` also adds
the base directory to `.gitignore` if needed.

## Remove or prune worktrees

Inspect before removal:

```bash
git fence worktree list
git -C .worktrees/feature/parser status --short
git fence worktree remove feature/parser --dry-run --json
git fence worktree remove feature/parser
```

> **Warning**: `worktree remove --force --confirm` can discard changes in the
> linked worktree. The main worktree remains protected.

Preview stale administrative records before pruning:

```bash
git fence worktree prune --dry-run --verbose
git fence worktree prune --verbose
```

## Correct selected staging

Use `unstage` to reset explicit index entries to HEAD while keeping working
files, HEAD, and unrelated staging intact:

```bash
git-fence unstage --files path/to/file --dry-run --show-diff --json
git-fence unstage --files path/to/file --expect-state <expected-state-token> --json
```

The optional diff describes the index correction. A staged addition becomes
untracked; a staged deletion is restored to the index without recreating the
working file. In an unborn repository, selected entries are removed from the
index. A rename has two endpoints; list both to unstage both. An already correct
selection returns `noop`. Paths are literal, including brackets in filenames.
Directories, submodules, unmerged paths, active native operations, and sparse or
hidden index entries are rejected. Linked worktrees and alternate indexes use
their own active index.


## Delete an integrated local branch

Choose an integration target explicitly and inspect the local proof:

```bash
git-fence branch delete topic --merged-into main --dry-run --json
git-fence branch delete topic --merged-into main --expect-state <expected-state-token> --confirm --json
```

Deletion requires the exact branch tip to be an ancestor of the target commit.
Protected branches, symbolic branch refs, the current branch, and branches checked
out in any registered worktree are rejected. Locked and missing worktree
registrations are included in the inspection. No force, remote deletion, bulk
selection, implicit fetch, or configuration cleanup is performed. A remote-tracking
target proves only the locally observed ref, with no claim about the server.

Branch-specific configuration remains. Git removes the ref and its reflog using
its native ref transaction. The report records the old tip and a guarded branch
creation command for deliberate recreation while the object remains available.
This record does not retain unreachable objects against future garbage collection.
A recreated name must never be overwritten during recovery.


## Replay one commit

Start from an attached branch with a born HEAD and clean index and working tree.
Select one explicit non-root, non-merge commit and inspect the prediction:

```bash
git-fence cherry-pick <commit> --dry-run --show-diff --json
git-fence cherry-pick <commit> --expect-state <expected-state-token> --expect-tree <prepared-tree> --json
```

The state token binds source selection, resolved source and parent, current
HEAD/ref, index, working contents, native metadata, configuration, and predicted
result. Conflict-free execution requires the complete predicted tree as well.
A conflict-predicted start has no complete tree, so omit `--expect-tree`; execution
can stop with native conflicts and exit 2. Empty changes also stop for inspection,
with no automatic skip or successful no-op. A successful replay creates one commit
whose sole parent is the prior HEAD. It never requests native fast-forward mode.

Use the matching lifecycle for a real conflict:

```bash
git-fence resolve --files path/to/conflict --dry-run --json
git-fence resolve --files path/to/conflict --expect-state <resolution-state-token> --json
git-fence cherry-pick --continue --dry-run --show-diff --json
git-fence cherry-pick --continue --expect-state <expected-state-token> --expect-tree <prepared-tree> --json
```

Continuation includes the entire staged tree, including manually staged additions.
To discard resolutions, inspect the destination and affected paths, then confirm:

```bash
git-fence cherry-pick --abort --dry-run --json
git-fence cherry-pick --abort --expect-state <expected-state-token> --confirm --json
```

The single-commit classifier rejects mixed, malformed, unknown, and multi-entry
sequencer state. `resolve` stages explicit paths and never advances the operation.
Linked worktrees use their own native state and index. Non-default active indexes
and sparse or hidden entries are rejected before execution. The first version qualifies the files reference backend. Preview requires Git
support for `merge-tree --write-tree --merge-base`; unsupported capability is a
rejection. Configured external merge drivers, content filters, and unsupported
content attributes are rejected. Preview runs no user hooks or filters.

## Undo one ancestor commit

`revert` adds one inverse commit while preserving history and later unrelated
committed changes. It uses the same prediction and native recovery lifecycle:

```bash
git-fence revert <commit> --dry-run --show-diff --json
git-fence revert <commit> --expect-state <expected-state-token> --expect-tree <prepared-tree> --json
git-fence revert --continue --dry-run --show-diff --json
git-fence revert --continue --expect-state <expected-state-token> --expect-tree <prepared-tree> --json
git-fence revert --abort --dry-run --json
git-fence revert --abort --expect-state <expected-state-token> --confirm --json
```

The target must be an ancestor of HEAD. A merge requires `--mainline <n>` on both
start preview and execution. Inspect the numbered parent identities and subjects
before choosing one. The inverse is relative to that parent, and the result is an
ordinary single-parent commit. Reverting a merge affects what later merges consider
already merged. Root commits, implicit mainline selection, and mainline on an
ordinary commit are rejected. Repeated or empty reverts stop for inspection.

## Restore one working file

Preview exactly one literal tracked regular file from its stage-zero index entry:

```bash
git-fence restore --worktree --files src/parser.py --dry-run --show-diff --json
git-fence restore --worktree --files src/parser.py --expect-state "$expected_state" --confirm --json
```

Inspect the source, discarded bytes, deletion status and optional diff, then pass
the preview's `expected_state` to execution. Add `--source <commit>` to both calls
to select that commit's entry, including a previewed deletion when absent there.
HEAD, the complete active index and unrelated working files remain unchanged.
Built-in EOL conversion applies; custom filters and encodings reject. Symlinks,
directories, submodules, sparse/hidden paths and untracked collisions reject.
Use [unstage](#correct-selected-staging) to correct staging instead.

If exit 2 leaves a journal, inspect the destination and backup before choosing:

```bash
git-fence lock recover --action rollback --dry-run --json
git-fence lock recover --action rollback --expect-state "$expected_state" --confirm --json
```

`finish` installs the prepared state. `rollback` restores the captured original.
Each action requires its own fresh preview. An edited destination blocks either
action and retains the backup. Follow [restore recovery](safety-and-recovery.md#working-file-restore-recovery)
for artifact locations, concurrency limits and platform evidence.
