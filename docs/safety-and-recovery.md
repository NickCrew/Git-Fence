# Safety and recovery

`git-fence` uses operation-specific transaction boundaries. Commit/patch journals,
working-file restore backups, copied-index edits, and native Git conflict state
have different recovery paths after interruption.

## Transactional commands

`commit` and `patch` prepare a commit through a separate Git index. They preserve
unrelated staged entries, publish the target ref with compare-and-swap semantics,
and maintain a durable recovery journal around the publication boundary.
`hunks` is a read-only selector: it constructs content-bound IDs, and `patch
--hunk` resolves those IDs back into patch input before entering the same
transaction.

The transaction protects these invariants:

- Only explicitly named files or allowed patch paths enter the commit.
- Existing staged changes outside those paths survive unchanged.
- HEAD must still match the starting value when the new commit is published.
- A competing Git Fence transaction cannot use the same active index at the same
  time.
- Cleanup either completes or leaves enough journal state for verified recovery.

The transaction does not make the filesystem, Git hooks, or remote services
atomic. A hook may observe the temporary index. An external process can still edit
working files while the command runs; the transaction detects relevant drift and
rejects unsafe publication.

Working-tree drift checks fingerprint tracked files outside the intended paths.
They do not scan untracked files because those files cannot enter the isolated
commit without changing an index, which is guarded separately.

## Guarded native Git commands

Push, fetch, sync, merge, rebase, cherry-pick, revert, stash, branch, and mutating worktree
commands run the shared mutation preflight, acquire the same transaction lock,
check the preflight again, and then call native Git. They do not use the commit
transaction journal because they do not publish an isolated-index commit.

| Command | Guard | Native Git behavior that remains |
| --- | --- | --- |
| `push` | Rejects detached HEAD, missing tracking remote, a refspec-less push to a differently named upstream, deletion and wildcard refspecs, unconditional force, and leased force to protected patterns. Preview returns exact source and remote object IDs. Pinned execution rechecks them and uses an explicit destination lease; leased force requires both values. | Network, remote hooks, server protection, and remote availability. |
| `fetch` | Holds the active-index transaction lock while updating refs. | Network, remote configuration, pruning semantics, and other worktrees with separate indexes. |
| `sync` | Holds one lock across a one-branch fetch, local-state recheck, fast-forward proof, and merge of the fetched commit ID. Requires the default index and a clean, attached branch. | Network failure and remote-tracking-ref updates. A rejected divergence leaves HEAD unchanged but may leave the tracking ref updated. |
| `merge` | Defaults to a provable fast-forward. Explicit `--no-ff` pins both parents, recomputes the merge-tree preview under the lock, and can require the conflict-free preview tree with `--expect-tree`. | Git creates the merge commit or stops in native merge state. Continue and confirmed abort remain available under the shared lock. |
| `resolve` | Requires an active merge, rebase, or validated single cherry-pick/revert and explicit unmerged paths. Execution requires a preview token binding HEAD, native metadata, index, selected contents, and prepared entries. | Atomically replaces the index with a prepared copy, preserving unselected entries. Native operation state remains active; no commit or continuation occurs. |
| `rebase` | Requires a clean, attached, non-protected branch; rejects merge commits; and requires confirmation when replayed commits are reachable from local remote-tracking refs. | Git rewrites commits and may stop with conflicts. Continue and confirmed abort remain available under the shared lock. |
| `stash drop` | Requires `--confirm`. | The stash entry is deleted by Git. |
| `branch switch` | Requires an empty porcelain status. | Git performs the switch. |
| `worktree remove` | Refuses the main worktree and requires confirmation with force. | `--force` can discard linked-worktree changes. |
| `worktree prune` | Offers `--dry-run`. | Git removes stale administrative records. |

## Files on disk

These names are Git Fence's on-disk transaction contract and must remain stable
after launch:

| Artifact | Purpose |
| --- | --- |
| `.git-fence.lock` adjacent to the active index | Exclusive transaction ownership and owner identity. |
| `.git-fence-transaction.json` adjacent to the active index | Durable phase, starting ref, commit object, and recovery paths. |
| `{index}.lock` | Git's own index lock. `git-fence` removes it only when ownership can be proven. |
| `{index}.git-fence-*` | Prepared or reconciliation indexes retained when recovery needs them. |

Linked worktrees and `GIT_INDEX_FILE` can select an index outside the repository
root. Use `git fence lock status --json` to obtain the exact artifact paths.

## Recover an interrupted transaction

1. Stop commit, patch, stash, branch, and worktree mutations in the repository.
2. Inspect the state:

   ```bash
   git fence status --json
   git fence lock status --json
   ```

3. If `recovery.present` is `true`, run verified recovery:

   ```bash
   git fence lock recover --confirm
   ```

4. Inspect status again. Continue only when `cleanup_complete` is `true` and the
   resulting HEAD and staged changes match your intent.

Recovery refuses to guess when HEAD, the active index, unrelated staging, the
prepared index, or the journal has changed. Preserve the reported artifacts for
manual inspection if recovery returns `2`.

## Handle a stale transaction lock

Run `git fence lock status --json` first. `owner_liveness` may be `alive`, `dead`,
or `unknown`.

- Do not break a lock owned by a live process.
- Do not assume `unknown` means stale. Host or permission boundaries can prevent
  liveness checks.
- If the owner is confirmed dead and no journal exists, run
  `git fence lock break --confirm`.
- If a journal exists, use `lock recover`; `lock break` refuses that state.

## Handle Git's `index.lock`

`git-fence` does not treat an arbitrary `index.lock` as its own. Check for a live
Git process and inspect the repository before removing one manually. The recovery
path only removes an index lock when it can prove that the lock links to a
transaction-owned index.

## Unfinished Git operations

Commit and patch reject an active merge, cherry-pick, revert, or rebase. A merge
started through the wrapper can be continued after every conflict is resolved and
staged, or restored with a confirmed abort:

```bash
git-fence resolve --files path/to/resolved-file --dry-run --show-diff --json
git-fence resolve --files path/to/resolved-file --expect-state <expected-state-token>
git-fence merge --continue --dry-run --show-diff --json
git-fence merge --continue --expect-tree <prepared-tree-id> --expect-state <continuation-state-token> --json
git fence merge --abort --confirm
```

Use the continuation preview's values, not the resolution token. It describes
every staged entry and the expected merge parents. Stale expectations reject
before native execution. Exit 2 means native execution started and the result
needs status and reflog inspection; do not automatically retry or roll back.

Resolve or abort cherry-pick and revert operations with the corresponding Git
command, then verify the working tree and index before retrying `git fence`.

For a rebase started through the wrapper, resolve and stage conflicts before
continuing, or restore the original branch and HEAD with a confirmed abort:

```bash
git-fence resolve --files path/to/resolved-file --dry-run --show-diff --json
git-fence resolve --files path/to/resolved-file --expect-state <expected-state-token>
git fence rebase --continue
git fence rebase --abort --confirm
```

Conflict staging through `resolve` is not journaled. Before index replacement,
failure leaves the active index unchanged. After replacement, selected paths are
staged and native merge or rebase state remains the recovery record. Inspect
`outcome`, the index, and remaining conflicts after an interruption; `resolved`
can accompany a nonzero exit when publication completed before interruption or
cleanup failed. Ordinary caught interruptions clean temporary indexes and remove
only an index lock proven to belong to the prepared copy. A hard process kill can
leave locks or temporary indexes, so inspect their ownership before recovery.

Merge and rebase are not journaled by git-fence. Git's native operation state is
the recovery record until the operation finishes or is aborted.

## Index-only correction

`unstage` requires a preview token binding repository, active index bytes,
HEAD/ref (including unborn HEAD), selected entries, prepared entries, index
flags, and tracked/untracked working-file fingerprints. It prepares a complete
index copy, verifies unselected entries and flags, then acquires Git's index
lock and rechecks state before atomic replacement. Working files and refs are
never intentionally written. Preview invokes no filters or commit hooks.

There is no transaction journal for this single index publication. Before
publication, failures leave the active index unchanged. Once replacement starts,
interruption or unverifiable results return exit 2. Incomplete preparation
cleanup also returns exit 2. Inspect status and index entries before preparing
again; do not restore an old index over newer staging. Foreign index locks are
never removed. Raw Git and editors do not honor the Git Fence lock. Rechecks
detect observable drift but cannot exclude writes after the final check.


## Branch deletion and attachment coordination

`branch delete` binds the local branch tip, integration target identity and OID,
HEAD/ref, active-index fingerprint, protection configuration, branch configuration,
and complete registered worktree inventory. Under the common-directory lock and
then the active-index lock, it revalidates those observations. A native
`update-ref` transaction verifies the integration ref when applicable and deletes
the branch with its expected old OID. It verifies branch absence and unchanged
HEAD, index, configuration, target, and worktree inventory afterward.

The additional coordination lock is `branches.git-fence.lock` in the common Git
directory. Current `branch create`, `branch switch`, and `worktree add` acquire
it before any active-index lock, including when called from a linked worktree.
The existing active-index lock and journal protocols are unchanged. Ownership
metadata and release use the existing exclusive, ownership-checked lock mechanism.
A stale common lock fails closed. Inspect its hostname, PID, process identity,
and unchanged file identity before deliberate removal; never remove a live,
foreign, changed, or unprovably stale lock. Existing active-index lock recovery
commands do not silently remove this separate coordination lock.

Raw Git and older clients do not participate. Worktree inventory is rechecked
immediately before and after deletion, but an external checkout in the final
window cannot be excluded portably. Conditional ref deletion does not protect
against worktree attachment. Detected post-deletion drift, interruption, or an
unverifiable result returns exit 2. Preserve the recorded old tip and inspect
actual refs and worktrees. Do not recreate automatically: another process may
have reused the name. No Git Fence recovery journal is written for ref deletion.


## Single-commit cherry-pick and revert

These commands predict against an explicit merge base using Git's merge-tree
engine. Preparation binds repository, default active index, full HEAD/ref,
source and selected parent, source patch digest, affected paths, configuration,
attributes, working-file fingerprints, and native metadata. State is rebuilt under
the active-index transaction lock and compared immediately before native Git starts.
A complete tree is required for clean starts and all continuations. No Git Fence
journal is added. Native Git owns conflicts, empty-change stops, and abort state.

Continuations require a matching single-commit marker. Optional sequencer metadata
must agree on operation, source, original HEAD, abort safety, one todo entry, and
supported options. Mixed merge/rebase/replay state and unknown sequencing reject.
For a native single-commit marker without a sequencer directory, the native abort
destination is the currently attached HEAD, displayed and bound by the abort token.
Abort confirmation covers the previewed destination and discarded resolution paths.

After execution starts, interruption, native failure, or an unverifiable result
returns exit 2. Inspect the before/after HEAD IDs and actual native state. Resolve
and continue or abort only when a matching operation remains. If no marker remains,
inspect refs, index, and files instead of invoking an unavailable continuation.
There is no automatic reset, retry, or rollback after possible publication.

Execution disables signing, editors, rerere, and autostash. User commit hooks run
only during execution; hook-induced parent/tree/content mismatches require
inspection. Verified success checks a sole prior-HEAD parent, predicted tree, index,
working state, attached ref, and cleared active markers. Git versions that retain
an auxiliary `AUTO_MERGE` tree are qualified separately: it must match the committed
tree or the bound prior auxiliary state, and is reported as `auto_merge_tree`.
It does not authorize continuation. Raw Git and editors ignore Git Fence's lock;
rechecks detect observable drift but cannot provide universal exclusion.

## Working-file restore recovery

Restore writes a private raw backup and prepared contents next to the active index,
using `<index>.git-fence-restore-backup-<transaction>-<random>` and the corresponding
`prepared` name. These files can contain sensitive discarded content. Recovery
uses the existing `<index>.git-fence-transaction.json` journal path, with schema 3
and operation `restore`. Backups and the journal remain until verified cleanup.
Linked worktrees and alternate indexes keep their own backup locations.

Before publication, failures clean owned temporary artifacts and preserve the
working file. After the durable journal, interruptions or uncertain postconditions
return 2 and retain recovery evidence. Phases are `prepared`,
`replacement_started`, and `verified`; a verified journal can remain after partial
cleanup. No automatic rollback runs. Inspect `status --json` and explicitly preview
`lock recover --action finish` or `--action rollback`, then confirm with the matching
state token. Rollback restores captured bytes and mode only when the destination
still matches the original or prepared state. Intervening edits block recovery.
A recorded rollback intent survives a second interruption. Repeating completed
recovery is a no-op; interrupted verified cleanup can finish without rewriting.

Recovery rejects corrupt backups, unsafe paths, unknown versions, active/unknown
lock owners and every foreign Git index lock. A proven-dead same-host transaction
lock can be reclaimed only during pinned recovery execution. Current unrelated
staging, HEAD and files are preserved under a fresh recovery preview. The legacy
commit/patch recovery flow continues to use its own fields and schema 2.

The implementation fsyncs backup/prepared files and the journal before replacing
the destination, creates its replacement beside the destination, then uses atomic
rename and verifies bytes/mode and repository context. POSIX directory fsyncs are
also attempted. Local macOS tests exercise real rename/fsync and process-crash
recovery. Injected Windows-style permission failures preserve original content
and inspectable backup; native Windows and Linux qualification remains CI work.
This is process-crash recovery, with no universal power-loss durability claim.

Editors and raw Git do not honor the shared lock. The last identity/content check
and filesystem replacement cannot form a portable compare-and-swap. A concurrent
edit in that final window can still be overwritten; the captured backup protects
only the original bytes observed by this operation. Restore does not guarantee
concurrent-editor isolation. Missing tracked parent directories can be created
and are reported; empty directories may remain after rollback because recovery
does not delete directories whose ownership it cannot prove.
