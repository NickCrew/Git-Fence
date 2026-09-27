# Tests

Run the maintained suite from the repository root:

```bash
mise run test
```

`test_git_transaction.py` covers the isolated-index mechanics and recovery
boundaries. Its working-tree fingerprint tests verify that tracked files are read
in bounded chunks, intended paths remain excluded, and home-style worktrees do not
scan untracked content.

`test_git_hunks.py` covers content-free hunk discovery, explicit content output,
stale-ID rejection, selector ordering, binary-file reporting, and selected-hunk
commits through the isolated-index transaction. `test_git_push.py` covers exact
source and destination pinning, explicit leased force, remote drift, upstream
configuration, and protected destinations against real bare remotes.
