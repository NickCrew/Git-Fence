# Implement guarded local branch deletion

Status: implemented and locally verified with `mise run check` (633 tests,
package smoke, generated documentation, and links). Independent of the other commands. Follow the
[shared contract](README.md).

## Outcome and scope

Delete one local branch only when its exact tip is contained in an explicitly
selected integration target and it is not checked out in any worktree. Prevent
force deletion, moving-tip deletion, and treating a stale merge assumption as
proof. No remote deletion, force option, bulk selection, or automatic pruning.
Dirty unrelated files are allowed because this operation changes only a ref.

```text
git-fence branch delete <name> --merged-into <ref> --dry-run --json
git-fence branch delete <name> --merged-into <ref> --expect-state <token> --confirm --json
```

## Implementation steps

1. Extend `branch.py` with a dedicated preview and execution function. Resolve
   exactly `refs/heads/<name>`; reject invalid names, symbolic refs, protected
   branches, missing refs, and the current branch. Resolve integration target to
   a full commit OID and reject using the branch being deleted as its own proof.
2. Enumerate all worktrees using machine-readable output, including locked,
   missing, and prunable registrations. Reject if any registration checks out the
   branch or cannot be inspected safely. Prove tip ancestry of the target OID.
   For remote-tracking targets explicitly report local observation only; do not
   fetch implicitly or claim the server still contains the commit.
3. Preview full branch ref, tip, target ref/OID, ancestry result, worktree inventory,
   and recovery command intent. Bind those values, repository identity, HEAD/ref,
   and protection configuration into expected state. Revalidate under shared lock.
4. Delete the ref with Git compare-and-swap against the previewed old OID, using
   `update-ref` transaction support to verify the target ref when applicable.
   Do not substitute `git branch -D`, which loses expected-old-value protection.
   Reject unsupported symbolic/ref backends unless qualified. Verify branch
   absence, unchanged target, HEAD/index, and worktrees before reporting success.
5. Keep branch-specific configuration unchanged in v1 and disclose that behavior.
   Removing configuration would create a second durable write needing a separate
   recovery contract. Document native ref/reflog deletion behavior and report the
   old tip OID so the user can deliberately recreate the branch with guarded
   branch creation. This is not durable archival retention of unreachable objects.

## Concurrency boundary

The active-index lock does not serialize linked worktrees. Introduce a common Git directory lock for branch deletion and Git Fence operations that can attach a
worktree to a branch (`branch switch`, `worktree add`, and relevant create paths).
Establish one lock order, common-directory lock before active-index lock, and test deadlock
avoidance. This is an additional coordination lock, not a rename or replacement
of the existing active-index protocol. Document lock ownership and stale recovery.

Raw Git and older Git Fence clients do not honor the additional lock. Recheck
worktree inventory immediately before and after ref deletion, report any detected
race as exit 2, and document that absolute exclusion of external concurrent branch
checkout is unavailable. Do not claim CAS on the branch ref protects worktree
attachment. If supporting older concurrent clients is required, deletion must
remain unavailable until that coordination requirement can be satisfied.

## Failure and recovery

Preflight/CAS rejection leaves the ref unchanged. After deletion, verification
failure or interruption returns exit 2 with the original ref/OID and observed
state. Do not recreate automatically because another process may have reused the
name. Re-preview explicit branch creation only if restoration is desired. No Git
Fence journal or index/worktree writes belong to the deletion itself.

## Acceptance tests

- A contained branch deletes; unmerged, protected, current, symbolic, missing,
  and self-target branches reject. Configuration and unrelated dirty files remain.
- Checked-out branches in linked, locked, and missing worktree registrations
  reject. Worktree inspection failures fail closed.
- Tip/target/protection/inventory drift rejects; conditional ref deletion cannot
  delete a newer tip. A local remote-tracking target never triggers network I/O.
- Parallel Git Fence switch/add/delete operations obey common-lock ordering and
  exclude attachment races; raw-Git races are detected where observable and never
  described as guaranteed exclusion.
- Native ref-lock failure, signals before/after deletion, and verification failure
  preserve evidence. Explicit recreation from the recorded OID works while the
  object exists, and never overwrites a concurrently recreated branch.
