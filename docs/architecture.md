# Architecture

The core commit path separates preparation from publication. Git builds the new
commit against an isolated index, then `git-fence` publishes the branch ref only
if HEAD still has the value observed at the start.

## Components

| Module | Responsibility |
| --- | --- |
| `standalone_cli.py` | Argument parsing, human output, and JSON adaptation. |
| `run.py` | Git subprocess execution, repository discovery, and shared queries. |
| `validate.py` | Commit-message and atomicity advice. |
| `commit.py` | Whole-file input validation and transaction dispatch. |
| `patch.py` | Patch input handling and transaction dispatch. |
| `hunks.py` | Content-bound unstaged-hunk discovery and selected-patch construction. |
| `transaction.py` | Locks, isolated indexes, commit creation, compare-and-swap publication, cleanup, and recovery. |
| `restore.py` | One-file checkout preparation, durable raw backup, schema-3 journal, and explicit finish/rollback. |
| `resolve.py`, `unstage.py`, `index_edit.py` | State-bound copied-index edits without commit publication. |
| `sequencer.py`, `cherry_pick.py`, `revert.py` | Validated single-commit native identity, prediction, resolution, continuation, and abort. |
| `branch_lock.py` | Common-directory exclusion for branch deletion and branch attachment operations. |
| `diagnostics.py` | Status, divergence, dry-run inspection, stale-lock handling, and recovery adapters. |
| `results.py` | Public tuple aliases and structured-result typing contracts. |
| `safety.py` | Shared mutation preflight and lock wrapper for ordinary Git mutations. |
| `push.py`, `fetch.py`, `sync.py`, `merge.py`, `rebase.py` | Remote publication, fetch, one-lock sync, guarded merges, and guarded history rewriting. |
| `stash.py`, `branch.py`, `worktree.py` | Narrow safety wrappers around ordinary Git commands. |

## Commit transaction

The success path is:

1. Resolve the repository root and active Git index.
2. Canonicalize the explicit file allowlist.
3. Reject unfinished Git operations, incompatible staged overlap, active locks,
   and pending recovery.
4. Acquire `.git-fence.lock` next to the active index.
5. Create and initialize a temporary index from HEAD.
6. Stage only the intended complete files or supplied patch.
7. Run Git's commit preparation and hooks against that index.
8. Write a durable journal before publication.
9. Update the current branch with `git update-ref <ref> <new> <expected>`.
10. Reconcile the ordinary index while preserving unrelated staged entries.
11. Verify HEAD, index fingerprints, and cleanup before removing the journal.

The expected old object ID in step 9 is the compare-and-swap condition. If another
process advances the branch after step 1, publication fails instead of replacing
that process's commit.

## Failure boundaries

Failures before ref publication roll back temporary state. Failures after
publication preserve the journal and prepared indexes, because deleting them
would erase the evidence needed to reconcile the active index safely.

The recovery routine rechecks the repository root, active index, target ref,
commit object, prepared index, unrelated staging, and fingerprints. It returns
exit code `2` when those checks cannot prove a single safe action.

## Concurrency

The lock is scoped to the active index rather than the repository directory. This
allows independent linked worktrees to use their own indexes while preventing two
compatible tools from mutating the same one.

The `.git-fence.lock`, `.git-fence-transaction.json`, and temporary-index names
form one mutual-exclusion and recovery protocol. Keep them stable after launch so
all Git Fence processes observe the same transaction boundary.

Guarded native commands use the same lock without writing a journal. They run
preflight before and after lock acquisition to close the inspection-to-execution
race. Transaction artifacts, Git's index lock, unfinished Git operations, and
unmerged paths block the mutation. Commands that move HEAD normally require a clean
working tree. Preserving fast-forwards and merge/rebase continuation and abort
are bounded exceptions. Continuation and abort admit only the matching native
Git state, then rely on Git to continue or restore that operation while the
shared lock is held.

`merge --continue` adds a schema-version-2 preview and execution report. Preview
copies the active index before writing its tree, preserving the ordinary index
bytes, refs, native metadata, and working files. The state token binds the
repository, active index path and bytes, HEAD/ref, native operation metadata,
prepared tree, and ordered expected parents. The optional diff compares HEAD
with the prepared tree and includes every staged entry. Preview does not run
hooks. Supplying either execution expectation requires both `--expect-tree`
and `--expect-state`. Unpinned execution remains available for compatibility.

Continuation prepares again under the shared lock and rejects stale expectations
before invoking native Git. It verifies the resulting tree, ordered parents,
HEAD ref, index tree, and cleared native operation state while still locked.
A native failure with unchanged bound state returns 1; interruption after native execution begins
or an unverifiable result returns 2 with `attention_required`. No automatic
rollback or retry occurs. Hooks and raw Git are not excluded by the shared lock,
so a hook-induced mismatch can be detected only after Git has published it.

`merge_preserve.py` admits disjoint local changes only for an explicit
`merge --preserve-unrelated`. Its separate schema-version-1 result contract
leaves existing merge JSON unchanged. The state token binds HEAD/ref, target,
active index bytes and entries, ignored-path inventory, and dirty file contents
and modes. Inspection uses NUL-delimited paths without rename detection, so both
rename endpoints participate in overlap checks. Parent/child collisions and case
aliases on case-insensitive repositories are rejected. Inspection repeats under
the active-index transaction lock before native Git receives the pinned target
OID, with autostash and submodule recursion disabled.

After execution it verifies HEAD/ref, the expected index, unrelated working
contents, and local change inventory. Native failure with a verified unchanged
state returns 1. Once Git starts, interruption or failed verification returns 2
and requires status/reflog inspection without automatic rollback. The lock does
not exclude editors, hooks, or raw Git. This is a guarded native operation, not
an isolated-index transaction or a promise of filesystem-wide atomicity.

`resolve.py` admits active merge and rebase conflicts under the same lock. It
copies the complete active index, stages only literal explicit unmerged paths,
and verifies all unselected entries. Its preview token binds HEAD and its ref,
the active index bytes, native operation metadata, selected working contents,
and prepared entries. Execution prepares again and requires the same token.
Publication takes Git's index lock by linking the prepared copy, rechecks state,
and atomically replaces the active index. It writes no journal and leaves refs,
working files, and native operation metadata intact. Failure before replacement
preserves the index; failure after replacement requires inspection of the staged
resolution and native operation state.

Push preview resolves the local source object, fully qualified destination ref,
and current remote object under the shared lock. Pinned execution rechecks both
values, names the source object directly in the refspec, and uses
`--force-with-lease=<ref>:<expected>` as a server-side compare-and-swap. A
non-force pinned update also proves the remote object is an ancestor of the
source before using that lease. Leased force requires an explicit previewed
remote value and remains blocked for protected destinations.

Hunk discovery is read-only. It derives IDs from HEAD, the canonical native diff
header, and exact hunk content. Selecting IDs rebuilds a patch in original diff
order, then hands that patch to the existing isolated-index transaction. The
transaction still owns path allowlisting, tree preview, hooks, publication,
index reconciliation, and recovery.

An explicit no-fast-forward merge resolves both parent commits and computes a
read-only merge-tree preview before acquiring the lock. Under the lock it resolves
both parents and recomputes the preview, rejecting parent drift before invoking
Git with the pinned target commit. Parent drift is always rejected; `--expect-tree`
also rejects a changed conflict-free result tree. A successful conflict-free merge
is checked against the locked preview tree. Conflict-producing merges leave
`MERGE_HEAD`, the index, and the worktree to native Git rather than creating a
separate recovery record.

## Process handling

Every Git subprocess runs in a process group. If Python is interrupted while
waiting for Git, the runner terminates the group before returning control. This
prevents a child Git or hook process from continuing to mutate repository state
after the caller believes the transaction has stopped.

## Working-file restore transaction

`restore.py` shares active-index exclusion and signal handling, but has a distinct
journal schema 3. A raw original backup and prepared checkout are fsynced next to
the active index before journal publication. Phases delimit preparation, possible
destination replacement, and verified cleanup. No commit, ref or index publication
occurs. Recovery uses explicit finish/rollback previews bound to the journal,
artifacts and current destination/context. Older journal readers reject schema 3.
The destination replacement uses an adjacent file and atomic rename. See
[restore recovery](safety-and-recovery.md#working-file-restore-recovery) for platform
limits and the unavoidable final-window editor race.
