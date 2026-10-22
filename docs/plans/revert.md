# Implement guarded revert

Status: implemented and locally verified with `mise run check` (697 tests,
package smoke, generated documentation, and links). Depends on the sequencing foundation in
[cherry-pick](cherry-pick.md) and follows the [shared contract](README.md).

## Outcome and scope

Undo one explicit commit by adding a new commit, preserving existing history.
Require attached, born HEAD and clean index/worktree. Support ordinary commits
and merge commits with an explicit valid `--mainline <parent-number>`. Reject
root commits initially, ranges, batches, no-commit mode, alternate indexes, and
implicit mainline selection. Require the target to be an ancestor of HEAD in
this first version; the command is an undo workflow, not arbitrary inverse patching.

```text
git-fence revert <commit> [--mainline <n>] --dry-run [--show-diff] --json
git-fence revert <commit> [--mainline <n>] --expect-state <token> [--expect-tree <tree>] --json
git-fence revert --continue --dry-run [--show-diff] --json
git-fence revert --continue --expect-state <token> --expect-tree <tree> --json
git-fence revert --abort --dry-run --json
git-fence revert --abort --expect-state <token> --confirm --json
```

## Implementation steps

1. Add `revert.py` using the shared classifier and native-operation guards.
   Enforce mutually exclusive start/continue/abort modes. Require mainline for
   merges, reject it for ordinary commits, and validate its range before preview.
2. Build the inverse change relative to the selected parent, applied to current
   HEAD in isolated preparation. The prediction must account for changes made
   since the target commit. Report target OID, selected parent OID, current HEAD,
   inverse patch digest, affected paths, conflicts, and complete predicted tree.
   Bind mainline and all prediction-relevant configuration to expected state.
   Require expected tree when prediction is conflict-free.
3. Revalidate under lock and invoke native revert against the exact target OID
   and parent number. Use the same noninteractive and configuration restrictions
   as cherry-pick. Verify one new commit, prior HEAD as sole parent, expected
   tree, clean index, and cleared native state. A merge revert creates an ordinary
   single-parent commit, not a replacement merge.
4. Admit verified revert conflicts through `resolve`. Continue binds the complete
   staged tree and revert metadata; abort binds current resolutions and original
   destination and requires confirmation. Reject a cherry-pick or generic unknown
   sequencer rather than dispatching to it.
5. Explain in workflows that reverting a merge reverses its changes relative to
   the selected mainline and affects what later merges consider already merged.
   Preview parent identities and subjects so this choice is inspectable.

## Failure and recovery

No Git Fence journal is added. Before execution, reject without mutation. Native
conflicts or empty/already-reverted stops return exit 2 with observed native state
and available resolve/continue/abort actions. Do not automatically skip. Verify
abort's destination and cleanup. After publication or interruption, retain actual
state and report before/after OIDs; never reset away a possibly published revert.

## Acceptance tests

- Reverting a normal commit reverses only its change while preserving later,
  unrelated committed edits and creates one correctly parented commit.
- Reverting a merge with each valid mainline produces the independently expected
  tree. Missing, out-of-range, or inapplicable mainline rejects unchanged.
- Non-ancestor, root, dirty, detached, alternate-index, locked, and pending-recovery
  starting states reject before mutation.
- Rename/delete, binary, mode changes, conflicts, repeated revert, and empty
  changes have explicit verified outcomes.
- Resolve/continue/abort work on real revert conflicts and reject cherry-pick,
  rebase, malformed sequencer, and drifted metadata.
- Target ref, HEAD, index, parent selection, and working-content drift reject;
  hooks, interruption, and verification failures produce inspection-required
  results without rollback. Existing sequencing contracts remain unchanged.
