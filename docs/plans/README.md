# Guarded mutation implementation plans

Status: all five plans are implemented and locally verified with `mise run check`
(751 tests, installed-package smoke, generated docs/completions, links, and
whitespace checks). These plans cover the five requested workflow gaps; they do not authorize pushing or release.
Current behavior is documented in the [command reference](../command-reference.md).

## Delivery order

1. [Cherry-pick](cherry-pick.md): single-commit replay and native conflict lifecycle.
2. [Revert](revert.md): history-preserving undo, reusing the sequencing foundation.
3. [Scoped restore](restore.md): backed-up replacement of one working file.
4. [Unstage](unstage.md): explicit index-only correction.
5. [Branch deletion](branch-delete.md): conditional removal of an integrated ref.

Unstage and branch deletion are independent and can land earlier. Restore has
its own recovery work and must not hold up those smaller commands. Multi-commit
sequencing, hunk restoration, and force deletion are deferred deliberately.

## Common implementation contract

- Reuse `run_git`, repository discovery, active-index locks, and signal handling.
  Keep Python 3.9 compatibility and standard-library-only runtime dependencies.
- New operations require preview-bound execution via `--expect-state`. Where a
  complete resulting tree is available, also require `--expect-tree`. Reject
  missing expectations and state drift before mutation, then verify under lock.
- Bind tokens to repository, active index, HEAD/ref, operation arguments, resolved
  object IDs, and all state the specific operation can overwrite. Inspect before
  and after acquiring locks. Raw Git and editors do not honor Git Fence's lock;
  document the remaining race and detect it wherever possible.
- Preview must leave refs, active index, working files, and native operation state
  unchanged. Temporary preparation artifacts must be cleaned up and cleanup
  failures reported. Do not execute user hooks or external filters in preview.
- New structured reports start at schema version 1. Include operation/action,
  outcome, blockers, expectations, intended paths or refs, before/after IDs,
  cleanup status, and recovery guidance. Content is opt-in through `--show-diff`;
  JSON remains one structured record. Bump existing schemas if their shape changes.
- Exit 0 means verified success or a ready preview. Exit 1 means rejection or a
  verified unchanged failure. Exit 2 means conflicts, partial durable change,
  interruption after mutation starts, or an unverifiable postcondition requiring
  inspection. Do not automatically retry or roll back after an uncertain result.
- Existing lock and journal names remain unchanged. Reject active locks and pending
  recovery. Never remove another process's Git lock. A new recovery operation must
  be understood by diagnostics and must block older clients safely.

## Integration and acceptance for each command

Add behavior in the named module, typed results in `results.py`, public exports
in `__init__.py`, and parser, output adapter, and `_COMMAND_HELP` entries in
`standalone_cli.py`. Preserve existing command behavior and schemas unless a
specific compatibility change is documented.

Update workflows, safety/recovery, automation, Python API, and `tests/README.md`
where affected. Regenerate CLI reference and all shell completions using the
existing scripts. Extend parser, JSON, export, completion, and installed-package
coverage; do not hand-edit generated files.

Tests use real temporary repositories and assert refs, index entries, file bytes,
and native operation metadata. Use injected faults only to reach durable failure
boundaries, then inspect actual Git state. Cover linked worktrees and alternate
indexes explicitly; reject an unsupported configuration before mutation.

Run focused tests during development, then `mise run check` for each completed
implementation. Existing CI supplies Python 3.9, current Python, Linux, and Windows
coverage. Local passing checks are not evidence of release or installation on
other platforms. No version or changelog edits belong in these implementations.
