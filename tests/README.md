# Tests

Run the maintained suite from the repository root:

```bash
mise run test
```

`test_git_merge_continue.py` covers read-only continuation previews, exact tree
and parent verification, stale index/HEAD/ref/metadata rejection, shared locks,
real hooks, POSIX interruptions before and after publication, linked worktrees,
and schema-version-2 CLI output. It verifies refs, index bytes, native metadata,
working files, and artifact cleanup using real Git repositories.

`test_git_resolve.py` covers explicit conflict staging, partial and complete
merge resolution, both rebase backends, stale-state rejection, deletion and
binary resolutions, literal paths, native failures, locks, and interruption
before and after index publication, including real POSIX signals. It verifies refs, native metadata, working
files, unrelated index entries, and cleanup against real Git repositories.
Built-package smoke also resolves a conflict with the installed wheel and checks
the resulting merge content and both parents.

`test_git_transaction.py` covers the isolated-index mechanics and recovery
boundaries. Its working-tree fingerprint tests verify that tracked files are read
in bounded chunks, intended paths remain excluded, and home-style worktrees do not
scan untracked content.

`test_git_merge_preserve.py` covers state-bound fast-forwards with unrelated
staged, unstaged, deleted, and untracked files. It checks ignored and rename
collisions, stale previews, shared blockers, native failure, linked worktrees,
and interruption before and after native publication. Fault injection surrounds
real Git execution and checks resulting refs, index entries, file contents, and
lock cleanup, including real POSIX signal delivery.

`test_git_hunks.py` covers content-free hunk discovery, explicit content output,
stale-ID rejection, selector ordering, binary-file reporting, and selected-hunk
commits through the isolated-index transaction. `test_git_push.py` covers exact
source and destination pinning, explicit leased force, remote drift, upstream
configuration, `push.default` handling for refspec-less pushes (including a
worktree branch created from a remote base), and protected destinations against
real bare remotes.

`test_git_skill.py` covers default and custom destinations, copy and link
installation, repeated installs, overwrite protection, failure cleanup, and
structured CLI output. Windows link replacement tests verify rollback and
backup preservation when restoration fails. Package smoke verifies the skill in
both archives and installs it using the built wheel outside the source checkout.

The dedicated CI completion job requires every supported shell through
`GIT_FENCE_REQUIRED_COMPLETION_SHELLS`; local environments can still skip
unavailable interpreters. Package verification tests cover exact version
rejection and consumer installation against an authenticated local package
index, without publishing artifacts or using registry credentials.

Registry tests isolate all credential variables. Upload helpers require the
read-write identity pair; published-package verification requires the read-only
pair and keeps raw registry credentials out of installer subprocesses. The
release preflight refuses either missing pair before release creation.

`test_git_unstage.py` covers literal index corrections, modifications, additions,
deletions, partial staging, binary and non-ASCII paths, modes, absent working
files, unborn HEAD, no-op selection, one rename endpoint, unrelated staging,
state drift, native conflicts, foreign locks, publication signals, copy/cleanup
failures, linked worktrees, alternate indexes, and CLI JSON. Installed-package
smoke exercises preview and pinned execution from the wheel.


`test_git_branch_delete.py` covers local integration proof, protected/symbolic/current
refs, linked and missing worktree registrations, drift, packed refs, local
remote-tracking proof, native ref-lock failures, interruption, explicit recreation,
common-lock exclusion, and CLI JSON. Existing branch and worktree suites verify
that attachment operations preserve their contracts under common-lock ordering.


`test_git_replay.py` verifies real cherry-pick and revert predictions, text/binary,
rename/delete/mode/Unicode changes, selected merge mainlines, ancestor admission,
conflict identity, explicit resolution, complete staged continuation, confirmed
abort, empty stops, drift, hooks, interruption at native publication and reset,
foreign/dangling locks, linked worktrees, alternate-index rejection, unsupported
Git capability, filter-free preview, and JSON. Existing resolve/merge/rebase tests
retain their contracts under the shared native metadata classifier.


`test_git_restore.py` verifies index/commit checkout, deletion, binary/mode/CRLF
conversion, source attributes, missing directories, literal Unicode names, state
drift, unsafe inputs, filter rejection, backup/journal/replacement/verification/
cleanup failures, explicit finish and rollback, corrupted/foreign journals,
intervening edits, repeated recovery, a real process crash with a dead lock,
concurrent lock ownership, linked worktrees, alternate indexes, and CLI/diagnostics
variants. Replacement permission failure tests exercise the Windows-style error
path; platform CI qualifies native behavior. Package smoke restores a file and
recovers an interrupted restore using the installed wheel.
