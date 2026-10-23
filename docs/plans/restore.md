# Implement scoped working-file restore

Status: implemented and locally verified with `mise run check` (751 tests,
installed-package smoke, generated docs/completions, links, and whitespace).
Follow the [shared contract](README.md). The new schema-3 restore recovery operation is
separate from commit/patch recovery and uses the existing journal path.

## Outcome and scope

Replace exactly one explicit tracked working file from the active index or an
explicit commit, preserving the active index, HEAD, and every unrelated file.
The first version accepts a regular file or tracked deletion and rejects
symlinks, symlinked parents, directories, globs, submodules, sparse/hidden entries,
filters, and untracked destination collisions. No hunk mode, multiple files,
combined staged/worktree restoration, or broad clean/reset behavior.

```text
git-fence restore --worktree --files <path> [--source <commit>] --dry-run [--show-diff] --json
git-fence restore --worktree --files <path> [--source <commit>] --expect-state <token> --confirm --json
```

Without `--source`, restore from the pinned stage-zero index entry. With source,
resolve a commit and use that exact tree entry; absence means a previewed deletion.
Use [unstage](unstage.md) for index-only changes.

## Implementation steps

1. Add `restore.py` and a restore-specific preparation/report type. Canonicalize
   the literal path and inspect object type, destination bytes/mode, path ancestry,
   attributes, index, HEAD/ref, and native state. Reject unfinished operations.
   Include old/new content digests, source blob/mode, deletion status, and discarded
   byte count in preview. Diff output is opt-in and binary-safe in metadata.
2. Prepare destination bytes without touching the working file. Honor built-in
   EOL conversion using a controlled temporary checkout, binding attributes and
   relevant configuration. Initially reject custom clean/smudge/process filters
   and unsupported encodings. Verify prepared bytes against preview. Do not use
   a plain blob copy that silently changes CRLF policy.
3. Extend the existing transaction journal with a versioned `restore` operation;
   do not reuse commit-only recovery fields or rename the journal. First prove
   older readers fail closed on the new variant. Add strict path validation,
   content hashes, original existence/mode, backup location, prepared destination,
   and phases `prepared`, `replacement_started`, `verified`. Keep backups next to
   the active index using the existing temporary-artifact prefix. Flush durable
   backup and journal before modifying the destination. Backup failure blocks.
4. Under shared lock, revalidate preview and capture the exact original bytes.
   Build a temporary replacement in the destination directory for same-filesystem
   atomic rename, or unlink for a previewed deletion. Recheck destination identity
   and parent paths immediately before replacement. Verify final bytes/mode,
   unchanged HEAD/index, and unrelated state before marking verified and cleaning
   journal and backup. Report cleanup failures as recovery-required.
5. Add restore dispatch to `recover_transaction` and diagnostics. Recovery offers
   explicit finish or rollback with preview/state binding and confirmation.
   Rollback may restore the backup only when the destination still matches the
   prepared result or proven pre-mutation state. If it differs from both, preserve
   backup/journal and return exit 2. Repeated recovery must be idempotent and must
   never overwrite intervening edits. Document backup sensitivity and location.

## Failure and recovery

Before a durable journal exists, remove owned temporary files and leave the
working file untouched. After journaling, retain evidence on interruption or
uncertainty. The journal supports process-crash recovery, not a universal claim
of power-loss durability across filesystems. Qualify fsync/rename behavior on each
supported platform and describe its actual limits.

Editors and raw Git do not take the shared lock. Rechecking cannot provide a
portable compare-and-swap on file contents: an edit in the final replacement
window remains possible. State that limitation explicitly; preserve the captured
backup and never claim concurrent-editor isolation. A requirement to guarantee
that isolation would block this implementation until a stronger mechanism exists.

## Acceptance tests

- Index and commit sources, deletion/restoration, binary bytes, modes, CRLF, and
  unrelated staged/unstaged edits yield the precise previewed working state.
- Source, index, HEAD, attributes, destination, parent symlink, or configuration
  drift rejects. Unsupported paths and filters reject without running filters.
- Faults before backup, after journal, before/after replacement, during verification,
  and during cleanup retain the correct recoverable state.
- Recovery finish/rollback and repeated recovery are safe; edited destinations,
  corrupted backups, foreign paths, and unknown journal versions fail closed.
- Real concurrent operations serialize through the lock; linked worktree and
  alternate-index backup locations remain isolated. Windows replacement failures
  preserve original content or an inspectable backup without false success.

## Local qualification

The macOS check exercised real file/directory fsync and rename, child-process
crash recovery, and the installed wheel. The schema-2 reader from commit
`178ac99` rejected the schema-3 restore variant as unsupported before interpreting
its fields. Python 3.9 syntax was checked locally; native Python 3.9, Linux, and
Windows execution remains covered by the configured CI matrix rather than this
local verification. Windows-style replacement permission errors were injected
and retained the original content and recoverable backup.
