# Implement guarded cherry-pick

Status: implemented and locally verified with `mise run check` (697 tests,
package smoke, generated documentation, and links). Follow the [shared contract](README.md).

## Outcome and scope

Replay one explicit non-merge commit onto the current attached branch without
allowing unrelated staged work, changing source selection after preview, or
silently continuing the wrong native operation. Require a clean index and working
tree at start. Reject root and merge commits in the first version, revision
ranges, multiple commits, detached/unborn HEAD, and non-default active indexes.
Do not fast-forward, skip empty changes, or automatically resolve conflicts.

Proposed surface:

```text
git-fence cherry-pick <commit> --dry-run [--show-diff] --json
git-fence cherry-pick <commit> --expect-state <token> [--expect-tree <tree>] --json
git-fence cherry-pick --continue --dry-run [--show-diff] --json
git-fence cherry-pick --continue --expect-state <token> --expect-tree <tree> --json
git-fence cherry-pick --abort --dry-run --json
git-fence cherry-pick --abort --expect-state <token> --confirm --json
```

Require the expected tree for conflict-free starts. Conflict-predicted starts
require only the state token and explicitly report that execution may stop with
native conflicts. Start records source OID and parent, HEAD/ref, affected paths,
source patch digest, predicted conflicts, and predicted result tree if available.

## Implementation steps

1. Add `cherry_pick.py` and a small internal `sequencer.py` for operation identity,
   snapshots, report construction, and matching-operation guards. The existing
   `transaction._unfinished_git_operation` detects cherry-pick, revert, and a
   generic sequencer, but is not sufficient proof of which action may continue.
   Validate markers and sequencer contents together; reject mixed, unknown, or
   multi-entry sequences. Do not simply allow every `sequencer` state.
2. Resolve the source once to a full OID. Compute the replay against HEAD in a
   disposable index/worktree or supported Git merge-tree mode with the source
   parent as base. Qualify the chosen mechanism against supported Git versions;
   reject unsupported preview capability rather than execute without a preview.
   Disable hooks, external drivers, signing, editors, autostash, and rerere
   autoupdate in prediction. Reject configurations whose semantics cannot be
   reproduced during execution. Preserve binary, mode, rename, and deletion
   semantics. Preview must not write native markers in the caller's worktree.
3. Under the shared lock, rebuild the snapshot and compare expectations. Execute
   native cherry-pick using the pinned OID, explicit noninteractive configuration,
   and no fast-forward. Preserve native conflict state. Verify parent, tree,
   attached ref, index, and cleared operation state on success. Hook-induced
   mismatches are post-publication failures, not proof that nothing changed.
4. Extend `resolve._OPERATIONS` through the validated operation classifier.
   Existing metadata snapshots already include `CHERRY_PICK_HEAD`, `REVERT_HEAD`,
   and `sequencer`; retain their binding. Resolution still stages only explicit
   unmerged paths and never advances the sequence.
5. Continue previews bind the entire staged tree and native metadata. Display all
   staged changes, including manually staged additions. Execute only for the
   matching single-commit state and verify the expected tree and parent afterward.
   Abort previews show the reset destination and files whose resolutions will be
   discarded. Pin current contents and metadata, require confirmation, and verify
   restored HEAD/index/worktree and cleared markers. Reject ambiguous abort state.

## Failure and recovery

Before Git starts, rejection leaves state unchanged. Once execution starts,
conflicts or empty replay stops retain native metadata and return exit 2 with
resolve/continue or abort guidance. Do not invent a successful no-op for an empty
replay. If native Git leaves no resumable marker, report the observed state and
inspection guidance instead of suggesting an unavailable continuation.

After publication, verify the new commit; interruption or mismatched hooks returns
exit 2 with before/after IDs and no automatic rollback. Guarded native replay
writes no Git Fence journal and makes no filesystem-wide atomicity claim.

## Acceptance tests

- Successful text, binary, deletion, rename, executable-bit, and non-ASCII-path
  replay creates exactly one commit with the prior HEAD as sole parent.
- Dirty/staged/untracked collision, missing source, merge/root source, locks,
  pending recovery, malformed metadata, and wrong-operation continuation reject.
- Source ref, HEAD, index, configuration, or metadata drift invalidates preview.
- Real conflict resolves through `resolve` and pinned continue; abort restores
  the starting state. Empty/already-applied changes never disappear silently.
- Hook failure, hook mutation, signals before/after native publication, stale
  index locks, and post-verification failure preserve inspectable evidence.
- Existing merge/rebase resolve and continuation tests remain green. Linked
  worktrees stay independent; alternate-index starts reject without changes.
