# Tests

Run the maintained suite from the repository root:

```bash
mise run test
```

`test_git_transaction.py` covers the isolated-index mechanics and recovery
boundaries. Its working-tree fingerprint tests verify that tracked files are read
in bounded chunks, intended paths remain excluded, and home-style worktrees do not
scan untracked content.
