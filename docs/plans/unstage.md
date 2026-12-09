# Implement explicit unstage

Status: implemented and locally verified with `mise run check` (603 tests,
package smoke, generated documentation, and links). Independent of sequencing
and restore. Follow the
[shared contract](README.md).

## Outcome and scope

Reset only explicitly selected index entries to HEAD while preserving working
file bytes, HEAD, and every unselected staged entry. This is an index-only
correction, not discard. Support multiple literal tracked/staged paths, including
staged additions and deletions. In an unborn repository, remove selected staged
entries because HEAD has no tree. Reject unmerged paths and active native
operations, directory/glob selection, sparse/hidden entries, and submodules in
this first version. Hunk unstaging and arbitrary source trees are deferred.

```text
git-fence unstage --files <path> [<path> ...] --dry-run [--show-diff] --json
git-fence unstage --files <path> [<path> ...] --expect-state <token> --json
```

No destructive confirmation is needed: working files remain unchanged. The
required state token binds the intended index correction.

## Implementation steps

1. Add `unstage.py`. Reuse path canonicalization and copied-index publication
   mechanics from `resolve.py`, extracting only narrowly reusable helpers.
   Do not route ordinary index edits through conflict-specific admission rules.
2. Snapshot repository, active index path/bytes, HEAD/ref or explicit unborn state,
   selected entries, and working-file fingerprints. Copy the complete active
   index. Replace selected entries with HEAD entries, removing entries absent from
   HEAD; use literal path semantics and disable optional index refresh writes.
   Preserve all unselected entries and their flags. A rename is two explicit
   paths: never silently expand the allowlist to its other endpoint.
3. Preview selected before/after entries, prepared index fingerprint, intended
   paths, and expected state. Optional diff shows the index correction, not an
   apparent worktree deletion. A staged addition becomes untracked on execution;
   disclose that outcome. All-already-unstaged selection returns a verified no-op.
4. Reprepare under the active-index lock, compare token, and verify unselected
   entries. Acquire Git's index lock through the existing owned-copy mechanism,
   recheck state, and atomically replace the active index. Verify entries, HEAD,
   and selected/unrelated working files. Release only locks owned by this call.
5. Return old/new index fingerprints and actual outcome. As with `resolve`, no
   durable transaction journal is introduced: replacement is one atomic index
   publication, and ambiguity afterward requires inspection rather than rollback.

## Failure and recovery

Before replacement, fail without changing the index and clean owned preparation
artifacts. After replacement, interruption, verification failure, or incomplete
cleanup returns exit 2. Inspect status and index entries before a fresh preview;
never apply the old index over new staging. Unknown Git index locks remain intact.
Working files are never intentionally written, including for unborn repositories.

## Acceptance tests

- Ordinary modifications, additions, deletions, binary files, mode changes,
  absent working files, and unborn HEAD unstage correctly without file changes.
- Partial staging is removed only for selected paths; unrelated staged entries
  survive byte/flag checks. Selecting one rename endpoint affects only that path.
- Dirty unrelated working files remain untouched; empty/no-op selections have
  defined CLI outcomes. Unknown paths, active conflicts, sparse state, and unsafe
  pathspecs reject before mutation.
- HEAD/index drift invalidates preview; injected concurrent index writes cannot
  bypass Git's index lock. Index-copy and replacement failures preserve state.
- Signals on both sides of replacement and cleanup failure yield accurate exit
  codes and no deletion of foreign locks. Linked worktrees and alternate indexes
  target only the resolved active index. Existing resolve tests still pass.
