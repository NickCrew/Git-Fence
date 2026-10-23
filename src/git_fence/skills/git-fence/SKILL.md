---
name: git-fence
description: Use Git Fence to preview and execute scoped Git mutations, preserve unrelated staged work, and inspect transaction blockers or recovery state.
---

# Git Fence

Use the installed `git-fence` executable directly. Follow the consuming
repository's instructions and the user's authorization for each operation.
Installing or invoking this skill grants no additional permission to publish,
rewrite history, delete work, or modify agent configuration.

## Scoped commits

Inspect the current branch, working diff, and staged diff before choosing paths.
Use `git-fence status --json` to inspect transaction state. Establish which
changes belong to the task; Git Fence cannot infer ownership.

For complete task-owned files, use `git-fence commit`. For selected unstaged
hunks, use `git-fence hunks` followed by `git-fence patch --hunk`; check the
installed command's help for selector syntax. Patch rejects intended paths that
already have staged changes. Preserve those entries and resolve ownership
before proceeding.

Preview the exact operation, including its message and explicit file allowlist:

```bash
git-fence commit "fix(parser): reject empty input" src/parser.py tests/test_parser.py --dry-run --json
```

JSON contains metadata, including `prepared_tree` and `diff_sha256`, but no file
content. Run the same preview with `--show-diff` instead of `--json` to inspect
the exact diff in a channel permitted to carry source content:

```bash
git-fence commit "fix(parser): reject empty input" src/parser.py tests/test_parser.py --dry-run --show-diff
```

Verify that the diff includes every intended change and no unrelated changes.
Compare the SHA-256 digest of the raw diff bytes to the JSON `diff_sha256`; if
it differs, preview again before execution. Capture `prepared_tree` from the
matching JSON preview, then execute the same operation with
`--expect-tree` set to that full object ID:

```bash
git-fence commit "fix(parser): reject empty input" src/parser.py tests/test_parser.py --expect-tree "$prepared_tree" --json
```

Use the same preview, inspect, and pin sequence for `patch`. A mismatch requires
a fresh preview and review. Do not retry without the expectation or fall back to
raw Git mutation to bypass rejection.

Check the exit code, outcome, and `cleanup_complete`. Verify the resulting commit
and remaining staged and working changes using read-only Git inspection. A
published commit with incomplete cleanup still needs recovery.

## Other mutations and recovery

After editing merge, rebase, or validated single-commit cherry-pick/revert conflicts, preview explicit unmerged files with
`git-fence resolve --files path/to/file --dry-run --show-diff --json`. Inspect the
diff, then execute with the same files and `--expect-state <expected_state>` from
that preview. A stale token requires a fresh preview. Resolve stages chosen
contents or deletions; it does not validate the resolution, commit, or continue.
Verify `outcome`, `cleanup_complete`, and remaining conflicts before using
the appropriate operation continuation.

Use `commit` and `patch` for ordinary commits. To finish an existing merge,
preview the complete staged index and its expected parents:

```bash
git-fence merge --continue --dry-run --show-diff --json
git-fence merge --continue --expect-tree "$prepared_tree" --expect-state "$expected_state" --json
```

Inspect the preview's exact `diff` and `expected_parents`, then pass its
`prepared_tree` and `expected_state` to execution. Every staged entry is included,
including unrelated staging; resolve ownership before continuing. A changed
tree, HEAD/ref, active index, or merge metadata requires a fresh preview. Hooks
run only during execution. Exit 2 means native execution began and verification
could not prove the result: inspect status and reflog before retrying, with no
automatic rollback. Rebase continuation remains `git-fence rebase --continue`.

For single-commit `cherry-pick` or `revert`, preview the exact source and pass
`expected_state`, plus `prepared_tree` when available, to execution. A revert
of a merge requires an explicit mainline. Conflicts retain native state for
`resolve`, pinned continuation, or confirmed abort. Never skip an empty stop
or widen a single operation into a sequence.

`unstage --files` changes only selected index entries. Preview and pass its state
token. `restore --worktree --files` replaces exactly one working file and requires
a preview token plus confirmation. Inspect discarded bytes first. Restore keeps
a durable raw backup beside the active index; an interrupted operation requires
explicit `lock recover --action finish|rollback` preview and confirmed pinned
execution. Preserve journal and backup when intervening edits block recovery.

`branch delete <name> --merged-into <ref>` requires a preview token and confirmation.
It deletes only a locally proven integrated tip that is unattached in all known
worktrees. Record the old tip for deliberate recreation; do not claim remote
retention or protection against raw Git attachment races.

Use `git-fence <command> --help` for installed options and JSON contracts. Commit
and patch use isolated indexes with durable recovery; merge and rebase leave
native Git conflict state. Do not assume other commands have commit's atomicity
or support `--expect-tree`.

Push only within existing publication authority. Preview it with `--dry-run --json`, inspect the destination, then pin the returned `source_oid` and
`remote_oid` with `--expect-source` and `--expect-remote`. Pass `missing` for a
missing remote ref.

When blocked, inspect `git-fence status --json` and `git-fence lock status --json`. Do not delete transaction artifacts or Git index locks. Use the
installed recovery command's preview and confirmation procedure only after
understanding its proposed action. Stop when recovery cannot prove a safe action.

For environment failures, use `git-fence doctor --json`. The installed
`git-fence self-test --json` exercises a disposable repository without contacting
a remote or changing the caller's repository.
