# Safety and recovery

`git-atomic` has two kinds of commands. The distinction determines what can be
recovered after interruption.

## Transactional commands

`commit` and `patch` prepare a commit through a separate Git index. They preserve
unrelated staged entries, publish the target ref with compare-and-swap semantics,
and maintain a durable recovery journal around the publication boundary.

The transaction protects these invariants:

- Only explicitly named files or allowed patch paths enter the commit.
- Existing staged changes outside those paths survive unchanged.
- HEAD must still match the starting value when the new commit is published.
- A competing `git-atomic` or compatible Cortex transaction cannot use the same
  active index at the same time.
- Cleanup either completes or leaves enough journal state for verified recovery.

The transaction does not make the filesystem, Git hooks, or remote services
atomic. A hook may observe the temporary index. An external process can still edit
working files while the command runs; the transaction detects relevant drift and
rejects unsafe publication.

Working-tree drift checks fingerprint tracked files outside the intended paths.
They do not scan untracked files because those files cannot enter the isolated
commit without changing an index, which is guarded separately.

## Guarded native Git commands

Push, fetch, sync, merge, rebase, stash, branch, and mutating worktree
commands run the shared mutation preflight, acquire the same transaction lock,
check the preflight again, and then call native Git. They do not use the commit
transaction journal because they do not publish an isolated-index commit.

| Command | Guard | Native Git behavior that remains |
| --- | --- | --- |
| `push` | Rejects detached HEAD, missing tracking remote, deletion and wildcard refspecs, unconditional force flags and refspecs, and leased force to protected patterns. | Network, remote hooks, and server protection. |
| `fetch` | Holds the active-index transaction lock while updating refs. | Network, remote configuration, pruning semantics, and other worktrees with separate indexes. |
| `sync` | Holds one lock across a one-branch fetch, local-state recheck, fast-forward proof, and merge of the fetched commit ID. Requires the default index and a clean, attached branch. | Network failure and remote-tracking-ref updates. A rejected divergence leaves HEAD unchanged but may leave the tracking ref updated. |
| `merge` | Defaults to a provable fast-forward. Explicit `--no-ff` pins both parents, recomputes the merge-tree preview under the lock, and can require the conflict-free preview tree with `--expect-tree`. | Git creates the merge commit or stops in native merge state. Continue and confirmed abort remain available under the shared lock. |
| `rebase` | Requires a clean, attached, non-protected branch; rejects merge commits; and requires confirmation when replayed commits are reachable from local remote-tracking refs. | Git rewrites commits and may stop with conflicts. Continue and confirmed abort remain available under the shared lock. |
| `stash drop` | Requires `--confirm`. | The stash entry is deleted by Git. |
| `branch switch` | Requires an empty porcelain status. | Git performs the switch. |
| `worktree remove` | Refuses the main worktree and requires confirmation with force. | `--force` can discard linked-worktree changes. |
| `worktree prune` | Offers `--dry-run`. | Git removes stale administrative records. |

## Files on disk

The names are part of the interoperability contract with Cortex and must not be
changed:

| Artifact | Purpose |
| --- | --- |
| `.cortex.lock` adjacent to the active index | Exclusive transaction ownership and owner identity. |
| `.cortex-transaction.json` adjacent to the active index | Durable phase, starting ref, commit object, and recovery paths. |
| `{index}.lock` | Git's own index lock. `git-atomic` removes it only when ownership can be proven. |
| `{index}.cortex-*` | Prepared or reconciliation indexes retained when recovery needs them. |

Linked worktrees and `GIT_INDEX_FILE` can select an index outside the repository
root. Use `git atomic lock status --json` to obtain the exact artifact paths.

## Recover an interrupted transaction

1. Stop commit, patch, stash, branch, and worktree mutations in the repository.
2. Inspect the state:

   ```bash
   git atomic status --json
   git atomic lock status --json
   ```

3. If `recovery.present` is `true`, run verified recovery:

   ```bash
   git atomic lock recover --confirm
   ```

4. Inspect status again. Continue only when `cleanup_complete` is `true` and the
   resulting HEAD and staged changes match your intent.

Recovery refuses to guess when HEAD, the active index, unrelated staging, the
prepared index, or the journal has changed. Preserve the reported artifacts for
manual inspection if recovery returns `2`.

## Handle a stale transaction lock

Run `git atomic lock status --json` first. `owner_liveness` may be `alive`, `dead`,
or `unknown`.

- Do not break a lock owned by a live process.
- Do not assume `unknown` means stale. Host or permission boundaries can prevent
  liveness checks.
- If the owner is confirmed dead and no journal exists, run
  `git atomic lock break --confirm`.
- If a journal exists, use `lock recover`; `lock break` refuses that state.

## Handle Git's `index.lock`

`git-atomic` does not treat an arbitrary `index.lock` as its own. Check for a live
Git process and inspect the repository before removing one manually. The recovery
path only removes an index lock when it can prove that the lock links to a
transaction-owned index.

## Unfinished Git operations

Commit and patch reject an active merge, cherry-pick, revert, or rebase. A merge
started through the wrapper can be continued after every conflict is resolved and
staged, or restored with a confirmed abort:

```bash
git atomic merge --continue
git atomic merge --abort --confirm
```

Resolve or abort cherry-pick and revert operations with the corresponding Git
command, then verify the working tree and index before retrying `git atomic`.

For a rebase started through the wrapper, resolve and stage conflicts before
continuing, or restore the original branch and HEAD with a confirmed abort:

```bash
git atomic rebase --continue
git atomic rebase --abort --confirm
```

Merge and rebase are not journaled by git-atomic. Git's native operation state is
the recovery record until the operation finishes or is aborted.
