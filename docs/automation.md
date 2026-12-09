# Automation

Use JSON output for decisions and human output for terminal workflows. JSON
contracts include `schema_version`; consumers should reject unknown major schema
versions instead of guessing.

## Environment diagnostics

```bash
git fence doctor --json
```

Doctor returns all checks in a fixed order. Repository checks remain present with
status `skipped` when the command runs outside a repository. A warning produces
`attention_required` with exit code `0`; a failed required probe produces exit code
`1`.

```json
{
  "schema_version": 2,
  "operation": "doctor",
  "outcome": "healthy",
  "exit_code": 0,
  "checks": [
    {
      "id": "runtime.git_fence_version",
      "status": "pass",
      "summary": "git-fence 0.6.0",
      "detail": "",
      "recommendation": ""
    }
  ],
  "recommended_action": "git fence status --json"
}
```

Check IDs and status values are machine-facing. Summaries and details are for
diagnosis and may become more specific without a schema change.

## Behavioral self-test

```bash
git fence self-test --json
```

Self-test creates a disposable repository and invokes the installed CLI through
Git command dispatch. It exercises commit preview and execution, live transaction
lock exclusion, fast-forward merge, explicit merge commit, and final cleanup. The
command does not run network commands or inspect the caller's repository.

Checks use stable identifiers and remain in a fixed order. A failed prerequisite
marks dependent checks as `skipped`; any failed check produces exit code `1`.
Diagnostic details omit the disposable repository path. `sandbox_removed` reports
whether final cleanup succeeded.

```json
{
  "schema_version": 2,
  "operation": "self-test",
  "outcome": "passed",
  "exit_code": 0,
  "version": "0.7.0",
  "platform": {
    "system": "Darwin",
    "machine": "arm64",
    "python": "3.13.11"
  },
  "sandbox_removed": true,
  "checks": [
    {
      "id": "commit.execute",
      "status": "pass",
      "summary": "Atomic commit execution succeeded",
      "detail": "previewed tree committed and repository is clean"
    }
  ]
}
```

The example abbreviates `checks`; actual output always includes every check.
Self-test does not qualify remote access, credentials, user hooks, signing,
conflict recovery, or repository-specific configuration.

## Repository status

```bash
git fence status --json
```

Representative shape:

```json
{
  "active_index": "/repo/.git/index",
  "cleanup_complete": true,
  "git_index_lock": {
    "path": "/repo/.git/index.lock",
    "present": false
  },
  "head": "0123456789abcdef",
  "head_ref": "refs/heads/main",
  "lock": {
    "path": "/repo/.git/index.git-fence.lock",
    "present": false
  },
  "recovery": {
    "path": "/repo/.git/index.git-fence-transaction.json",
    "present": false
  },
  "repository_root": "/repo",
  "recommended_action": "none",
  "schema_version": 2,
  "staged_change_count": 0,
  "unfinished_operation": "",
  "unmerged_paths": [],
  "upstream": "origin/main",
  "ahead": 0,
  "behind": 0,
  "working_tree_change_count": 0,
  "working_tree_paths": []
}
```

Paths depend on repository layout and the active index. Treat them as opaque
diagnostic values.

## Commit preview

```bash
git fence commit "fix(parser): reject empty input" src/parser.py \
  --dry-run --json
```

```json
{
  "active_index": "/repo/.git/index",
  "blockers": [],
  "cleanup_complete": true,
  "intended_paths": ["src/parser.py"],
  "operation": "commit",
  "outcome": "ready",
  "recovery_artifacts": [],
  "repository_root": "/repo",
  "schema_version": 1,
  "starting_head": "0123456789abcdef",
  "starting_head_ref": "refs/heads/main",
  "starting_index_fingerprint": "sha256-value",
  "unrelated_staged_change_count": 0
}
```

Rejected previews return a nonzero exit code and set `outcome` to `rejected`.
Read `blockers` or `error` rather than parsing human messages.

## Commit result

Running `commit` or `patch` with `--json` returns a mutation record:

```json
{
  "active_index": "/repo/.git/index",
  "cleanup_complete": true,
  "ending_head": "fedcba9876543210",
  "exit_code": 0,
  "intended_paths": ["src/parser.py"],
  "message": "Committed \"fix(parser): reject empty input\" with 1 file(s)",
  "operation": "commit",
  "outcome": "committed",
  "recovery_artifacts": [],
  "repository_root": "/repo",
  "schema_version": 1,
  "starting_head": "0123456789abcdef"
}
```

Possible mutation outcomes are `committed`, `rolled_back`, and
`recovery_required`.

## Push preview

`push --dry-run --json` returns the exact local source object and remote
destination value observed under the shared lock:

```json
{
  "blockers": [],
  "cleanup_complete": true,
  "destination_ref": "refs/heads/feature/example",
  "force_with_lease": false,
  "operation": "push",
  "outcome": "ready",
  "refspec": "feature/example",
  "remote": "origin",
  "remote_exists": true,
  "remote_oid": "0123456789abcdef",
  "repository_root": "/repo",
  "schema_version": 1,
  "source": "feature/example",
  "source_oid": "fedcba9876543210"
}
```

Pass `source_oid` through `--expect-source` and `remote_oid` through
`--expect-remote`. When `remote_exists` is false, pass `missing`. Execution
rejects drift, pushes the exact source object, and uses an explicit remote lease.
`--force-with-lease` requires both expectations.

## Guarded-operation result

`merge --preserve-unrelated --dry-run --json` and execution return the separate
`PreservingMergeReport` contract at schema version 1 with operation
`merge.preserve_unrelated`. Existing merge JSON contracts remain unchanged.
Review `starting_head`, `target_head`, `incoming_paths`, and `preserved_paths`;
execute with `--expect-state <expected_state>`. The SHA-256 state token also binds
the active index and local file contents. Outcomes are `ready`, `rejected`,
`fast_forwarded`, and `attention_required`. Exit 2 requires inspecting status and
reflog, without automatically retrying or rolling back. See the
[workflow and concurrency limits](workflows.md#fast-forward-while-preserving-unrelated-changes).

`resolve --dry-run --json` and execution return `ResolveReport` at schema version
1. Inspect `outcome`, `blockers`, `cleanup_complete`, `intended_paths`,
`resolutions`, and `remaining_conflicts`. Execution requires
`--expect-state <expected_state>` from a reviewed preview. The token is a SHA-256
state digest, not a tree ID, because a partial resolution can leave unmerged
entries. Outcomes are `ready`, `rejected`, or `resolved`. A nonzero exit with
`resolved` means the index was published before an interruption, verification
failure, or cleanup failure; inspect native state before continuing. The report
includes a `diff` only with explicit `--dry-run --show-diff`.

Push execution, fetch, sync, default fast-forward merge, merge and rebase
execution, stash, branch, worktree, and lock actions use a smaller common record
when `--json` is present:

```json
{
  "cleanup_complete": true,
  "ending_head": "fedcba9876543210",
  "exit_code": 0,
  "message": "Fast-forward merge ready: origin/main",
  "operation": "merge",
  "outcome": "ready",
  "repository_root": "/repo",
  "schema_version": 1,
  "starting_head": "0123456789abcdef"
}
```

A successful execution uses `succeeded`; a successful dry run uses `ready`; a
failed preflight or operation uses `rejected`.

### Sync evidence

`sync --json` adds fields that distinguish network preflight from a proven
fast-forward:

```json
{
  "branch": "main",
  "fast_forward_validated": false,
  "fetch_completed": false,
  "operation": "sync",
  "outcome": "ready",
  "remote": "origin",
  "remote_contacted": true,
  "remote_ref_updated": false,
  "schema_version": 1
}
```

For a dry run, `fetch_completed` and `fast_forward_validated` are `false` because
Git does not download an unseen remote commit. During execution, a completed fetch sets
`fetch_completed`; `remote_ref_updated` states whether the tracking ref changed;
and `fast_forward_validated` becomes `true` only after the fetched commit is
proven to be a descendant of HEAD. A non-fast-forward result can therefore report
a completed fetch and updated tracking ref while leaving HEAD unchanged.

An explicit merge-commit dry run returns `MergePreview` instead of the common
record:

```json
{
  "action": "merge_commit",
  "blockers": [],
  "cleanup_complete": true,
  "conflicts": [],
  "merge_base": "base-commit-id",
  "merge_tree": "result-tree-id",
  "operation": "merge",
  "outcome": "ready",
  "ref": "feature/topic",
  "repository_root": "/repo",
  "schema_version": 1,
  "starting_head": "current-head-id",
  "target_head": "resolved-target-id"
}
```

When conflicts are predicted, `conflicts` lists their paths and `merge_tree` is
empty because the final resolution does not exist yet. A merge that stops for
conflicts returns the common execution record with `attention_required`,
`unfinished_operation`, and `recovery_action`.

Rebase dry-run returns a richer plan with `branch`, `upstream`, `starting_head`,
`upstream_head`, `merge_base`, `action`, `commits_to_replay`,
`published_commits`, and `blockers`. Treat the commit list as the planned replay,
not proof that the operation will be conflict-free. A rebase that stops for
conflicts returns `attention_required`, sets `cleanup_complete` to `false`, and
reports `unfinished_operation` plus `recovery_action`.

`merge --continue --dry-run --json` returns a schema-version-2
`MergeContinueReport`. It includes `prepared_tree`, ordered `expected_parents`,
`starting_head`, `ending_head`, and `expected_state`, along with outcome,
blockers, cleanup state, and recovery advice. `--show-diff` explicitly adds
`diff` to JSON and may expose source contents. Execution accepts both
`--expect-tree <prepared_tree>` and `--expect-state <expected_state>` from this
preview; supplying just one is rejected. Both values are checked under the
shared lock before native Git runs. Existing unpinned continuation remains
supported. Other merge JSON contracts stay at version 1.

The tree represents the entire staged index; ownership of unrelated staging
must be resolved before execution. Native hooks run during execution and may
change the commit. Success requires matching tree, parents, HEAD ref, index
tree, and cleared merge state. A native failure with unchanged bound state returns 1 with
`rejected`. Interruption after Git starts or failed post-execution verification
returns 2 with `attention_required`; inspect status and reflog before another
action. Git Fence does not automatically retry or roll back.
Working contents are not bound by the token; failed hooks can still edit them.

Commit and patch dry-run JSON adds `prepared_tree`, `diff_sha256`,
`diff_byte_count`, `changed_file_count`, `binary_file_count`,
`preview_limit_bytes`, and `content_included`. `content_included` is always false:
patch text and changed lines are never placed in JSON. Automation can pass
`prepared_tree` back through `--expect-tree` during execution to reject drift.
The preview does not run hooks or signing, so a matching tree is not a guarantee
that execution will succeed.

### Structured collection records

`hunks --json` returns content-free metadata for current unstaged text hunks:

```json
{
  "binary_file_count": 0,
  "blockers": [],
  "cleanup_complete": true,
  "content_included": false,
  "hunks": [
    {
      "additions": 3,
      "context": "def parse(value):",
      "deletions": 1,
      "id": "full-sha256-hunk-id",
      "new_count": 5,
      "new_start": 20,
      "old_count": 3,
      "old_start": 20,
      "path": "src/parser.py",
      "short_id": "display-id"
    }
  ],
  "intended_paths": ["src/parser.py"],
  "operation": "hunks",
  "outcome": "ready",
  "repository_root": "/repo",
  "schema_version": 1,
  "starting_head": "0123456789abcdef"
}
```

Hunk IDs include HEAD, the file header, and exact hunk content. JSON never
contains patch lines. Use `hunks --hunk <id> --show-diff` when content output is
safe. Binary changes are counted but require `patch --diff`.

`stash list --json` adds a `stashes` array. Each entry contains `index`, `ref`,
`oid`, and `subject`. An empty stash list returns an empty array.

`worktree list --json` adds `base_directory`, `base_directory_source`, and a
`worktrees` array. Each worktree contains its path, HEAD, branch, lock and prune
state, detached state, and whether it is the main worktree.

These fields are structured values. The accompanying `message` is for people and
must not be parsed by automation.

## Shell example

This example requires `jq` and refuses to proceed when cleanup is incomplete:

```bash
status_json=$(git fence status --json) || exit $?
cleanup_complete=$(printf '%s\n' "$status_json" | jq -r '.cleanup_complete')

if [ "$cleanup_complete" != "true" ]; then
  printf '%s\n' "git-fence recovery is required" >&2
  exit 2
fi
```

Do not match success message text. Human messages may improve without a schema
change; JSON field meaning is the automation contract.

## Agent skill installation

`git-fence skill install --dry-run --json` previews filesystem installation
without requiring a Git repository. Schema version 1 reports `operation`
(`skill.install`), `target` (`claude`, `codex`, or `custom`), `mode` (`copy` or
`link`), absolute `source` and `destination`, `dry_run`, `outcome`, `exit_code`,
`changed`, `message`, and `cleanup_complete`.

Outcomes are `ready` for a successful preview, `unchanged` for an identical
installation, `succeeded` for a completed write, and `rejected` for an error.
Exit codes are 0 for success and 1 for installation errors; argparse rejects
invalid arguments with exit code 2. `changed` is true after a published
installation, even if cleanup needs attention. Inspect `cleanup_complete` after
errors for leftover temporary files or a preserved link backup. Installation
uses filesystem operations, without a Git transaction lock or recovery journal.
An interruption can leave an incomplete copy or temporary file; inspect the reported destination before retrying.

## Unstage reports

`unstage` emits one `UnstageReport` JSON record at schema version 1. It includes
`operation`, `action`, `outcome`, `intended_paths`, `starting_head`,
`expected_state`, `old_index`, `prepared_index`, `new_index`, `entries`,
`blockers`, `cleanup_complete`, `recovery_action`, `message`, and `exit_code`.
Each entry describes its before/after stage entries and `becomes_untracked`.
Content appears only with `--dry-run --show-diff`.

Preview returns `ready`. Execution requires its `expected_state` and returns
`unstaged` or `noop`. Rejection returns exit 1. Exit 2 means publication started
or preparation cleanup failed and inspection is required. `publication_started`
means replacement may have occurred; `unstaged` with exit 2 means publication
occurred but verification or cleanup failed. Use the numeric exit code and
blockers alongside outcome. Do not automatically retry an uncertain result.


## Branch deletion reports

`branch delete` returns one schema-version-1 `BranchDeleteReport`. It includes
`operation` (`branch.delete`), `action`, `outcome`, `branch_ref`, `old_tip`, `new_tip`,
`target_ref`, `target_oid`, `starting_head`, `ending_head`, `expected_state`,
`worktrees`, `ancestry_verified`, `local_observation_only`,
`configuration_preserved`, `cleanup_complete`, `blockers`, `recovery_command`,
`message`, and `exit_code`.

`new_tip` is null until inspected and an empty string for verified absence.
A ready preview returns `ready`; verified deletion returns `deleted`. Rejection
before mutation or a verified unchanged native failure returns exit 1. A result
requiring inspection after execution starts returns exit 2 with `deleted` or
`attention_required`. Do not equate a local remote-tracking target with current
server state. Recovery command fields are intent for a new guarded preview,
never an instruction to overwrite a reused branch name.


## Single-commit replay reports

`cherry-pick` and `revert` return `ReplayReport` at schema version 1. Every action
returns one JSON record with `operation`, `action` (`start`, `continue`, or `abort`),
`outcome`, `starting_head`, `ending_head`, `starting_ref`, `ending_ref`, `source_oid`,
`source_parent`, `mainline`, `parents`, `patch_sha256`, `intended_paths`,
`predicted_conflicts`, `prepared_tree`, `abort_head`, `auto_merge_tree`,
`expected_state`, `blockers`, `cleanup_complete`, `recovery_action`, `message`,
`exit_code`, and `repository_root`. Parent entries contain number, OID, and subject.
`auto_merge_tree` is null until verified, empty when absent, or a qualified auxiliary
tree OID. Diff content appears only with `--dry-run --show-diff`, together with
`diff_kind` (`prepared_tree`, `source_patch`, or `discarded_working_changes`).

A preview returns `ready` with exit 0. Execution requires the matching action's
state token; clean starts and continuations also require `prepared_tree` through
`--expect-tree`. Abort requires confirmation and a state token. Success returns
`completed` or `aborted`. Rejection before native execution returns exit 1.
`stopped` or `attention_required`, post-execution verification failure, and
incomplete preparation cleanup return exit 2. Always inspect exit code and blockers
alongside outcome. A stopped replay can mean conflicts, an empty change, or a native
failure; use observed recovery guidance and never automatically skip or retry.

## Working-file restore and recovery

`restore --worktree --files <path>` emits `RestoreReport` at schema version 1.
`--dry-run` requires neither confirmation nor an expectation. Execution requires
its `expected_state` and `--confirm`. Only `--show-diff` adds content. Metadata
includes source commit/blob/mode, old/new content SHA-256, existence, byte counts,
deletions, starting/ending HEAD and index fingerprints, cleanup and recovery state.
`discarded_byte_count` is the captured original size when bytes or mode change.
The state token binds destination identity, parents, attributes, source and context.

`lock status` and `status` now use diagnostics schema version 2. A present valid
journal has `recovery.operation` equal to `restore` or `commit-or-patch`.
The restore variant exposes transaction ID, phase, intent, intended path, backup
and prepared paths without inventing commit or reconciliation-index fields.
Commit/patch journals retain their existing schema version 2 on disk. Restore
journals use schema version 3 in the same protocol path. Older schema-2 readers
reject that version before interpreting recovery fields.

For restore journals, `lock recover --action finish|rollback --dry-run --json`
emits a schema-version-1 `RestoreReport` with operation `restore.recover`. Execute
with that preview's `--expect-state` and `--confirm`. A confirmed-dead same-host
lock is reported by `lock_recovery`; execution revalidates before reclaiming it.
A recovery preview can return 0 while `recovery_pending` is true and a dead lock
makes `cleanup_complete` false. No lock is broken by preview. An absent journal
returns an idempotent `noop` without altering files.

Recovery pins current context. Freshly previewed unrelated staging or HEAD drift
is acknowledged by `context_drift` and preserved. Destination edits outside the
captured old/prepared states, corrupt artifacts, foreign paths, and unsupported
journals return 2 and preserve evidence. Exit 2 also covers an interrupted write
or incomplete cleanup. Inspect the report and retained backup before another
explicit recovery preview.
