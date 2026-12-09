# Python API

The names exported directly from `git_fence` form the supported Python API.
Import from the package root rather than from implementation modules:

```python
from git_fence import git_commit, repository_status
```

Names that are only available from modules such as `git_fence.transaction` are
implementation details and may change without notice. The package is pre-1.0, so
incompatible changes to the supported API may occur in a minor release and will be
recorded in the changelog.

## Install for Python use

Install the same package the command-line interface uses. The project registry
requires a GitLab credential, so follow
[Install with pip](getting-started.md#install-from-the-private-registry-with-pip)
rather than passing a bare `--index-url`, which returns `401 Unauthorized`.

The API requires Python 3.9 or newer and an installed `git` executable.
Signatures below use `X | None` and built-in collection types as compact notation;
callers on Python 3.9 can express the same annotations with `Optional`, `List`, and
`Tuple` from `typing`.

## Common conventions

- `cwd` accepts a `pathlib.Path` and defaults to the current directory. It may be
  the repository root or a directory inside the repository.
- High-level operations return `(exit_code, message)`. Treat any nonzero code as a
  failure and display or log the message.
- Inspection functions return an exit code plus structured data. Their dictionaries
  include `schema_version` when they are intended for automation.
- Mutation functions return failures as values instead of raising them for ordinary
  validation and Git errors. Programmer errors and exceptional process conditions
  may still raise Python exceptions.
- `dry_run=True` validates without performing the requested mutation. Push and fetch
  dry runs use Git's native preview and may contact the remote.
- Mutating operations share the transaction lock described in
  [Safety and recovery](safety-and-recovery.md). `git_commit` and `git_patch` also
  use the isolated-index transaction.

## Result contracts

These public typing contracts describe the existing tuple and dictionary return
shapes. They do not change runtime values, so callers that unpack tuples continue to
work.

### `OperationResult`

<!-- api:OperationResult -->

`tuple[int, str]`, the `(exit_code, message)` result returned by high-level
operations.

### `GitCommandResult`

<!-- api:GitCommandResult -->

`tuple[int, str, str]`, the `(return_code, stdout, stderr)` result returned by
low-level Git runners.

### `MutationPreflightState`

<!-- api:MutationPreflightState -->

A `TypedDict` containing `ready`, `blockers`, `dirty_paths`, and `active_index`.

### `OperationRecord`

<!-- api:OperationRecord -->

A `TypedDict` for versioned guarded-operation JSON. Collection commands may add
typed `stashes` or `worktrees` arrays and worktree base-directory fields. Merge
and rebase records may report an unfinished operation and its recovery action.

### `PushPreview`

<!-- api:PushPreview -->

A `TypedDict` for exact push planning, including the resolved source object,
fully qualified destination ref, current remote object or absence, force mode,
and blockers.

### `HunkRecord`

<!-- api:HunkRecord -->

A content-free `TypedDict` containing one hunk's full and short IDs, path, old
and new ranges, function context, and addition and deletion counts.

### `HunkInventory`

<!-- api:HunkInventory -->

A versioned `TypedDict` for hunk discovery, including HEAD, intended paths,
content-free hunk metadata, binary-file count, and blockers.

### `LockStatus`

<!-- api:LockStatus -->

A `TypedDict` for the versioned transaction lock and recovery record returned by
`lock_status`.

### `RepositoryStatus`

<!-- api:RepositoryStatus -->

A `TypedDict` for the versioned repository, lock, recovery, change, and divergence
record returned by `repository_status`.

### `TransactionPreview`

<!-- api:TransactionPreview -->

A `TypedDict` for commit and patch dry-run results, including blockers, intended
paths, starting state, prepared tree identity, bounded diff metadata, and recovery
artifacts. Patch content is never included.

### `RebasePreview`

<!-- api:RebasePreview -->

A `TypedDict` for rebase planning, including the branch, resolved commits, merge
base, graph action, commits to replay, published commits, and blockers.

### `MergePreview`

<!-- api:MergePreview -->

A `TypedDict` for explicit merge-commit planning, including resolved parents,
merge base, graph action, conflict paths, the exact conflict-free result tree,
and blockers. `merge_tree` is empty when conflicts are predicted.

### `MergeContinueReport`

<!-- api:MergeContinueReport -->

`MergeContinueReport` is the schema-version-2 continuation contract. It includes
`prepared_tree`, `expected_state`, ordered `expected_parents`, HEADs, blockers,
cleanup state, native operation state, recovery advice, and optional explicit
`diff` content. See [Automation](automation.md) for outcome and exit semantics.

### `StashEntry`

<!-- api:StashEntry -->

A `TypedDict` containing the numeric stash `index`, canonical `ref`, commit `oid`,
and reflog `subject`.

### `WorktreeRecord`

<!-- api:WorktreeRecord -->

A `TypedDict` containing a worktree's path, revision, branch, state flags, and
optional lock or prune reasons.

## Commit and patch operations

### `git_commit`

<!-- api:git_commit -->

```python
git_commit(
    message: str,
    files: list[str],
    *,
    force_lock: bool = False,
    expected_tree: str | None = None,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Commits the complete contents of explicit repository files through an isolated
index. Directories and `.` are rejected. Existing unrelated staging is preserved.
`force_lock=True` may replace a provably stale transaction lock, but never removes
Git's `index.lock`.
`expected_tree` rejects execution unless the newly prepared tree matches a full
object ID returned by preview.

```python
from pathlib import Path
from git_fence import git_commit

code, message = git_commit(
    "fix(parser): reject empty input",
    ["src/parser.py", "tests/test_parser.py"],
    cwd=Path.cwd(),
)
if code != 0:
    raise RuntimeError(message)
```

### `git_patch`

<!-- api:git_patch -->

```python
git_patch(
    message: str,
    files: list[str],
    diff_content: str,
    *,
    force_lock: bool = False,
    expected_tree: str | None = None,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Applies patch text to an isolated index and commits it. Every path in the patch must
appear in `files`. Intended paths with existing staged changes are rejected.
`expected_tree` provides the same preview-to-execution drift guard as `git_commit`.

### `git_hunks`

<!-- api:git_hunks -->

```python
git_hunks(
    files: list[str],
    *,
    selectors: Sequence[str] = (),
    cwd: Path | None = None,
) -> tuple[int, HunkInventory]
```

Returns content-free metadata for unstaged text hunks in explicit files. IDs are
bound to HEAD, the native diff header, and exact hunk content. Selectors may be
full IDs or unique hexadecimal prefixes of at least eight characters.

### `selected_hunk_diff`

<!-- api:selected_hunk_diff -->

```python
selected_hunk_diff(
    files: list[str],
    selectors: Sequence[str],
    *,
    cwd: Path | None = None,
) -> tuple[str | None, str | None]
```

Returns patch text for selected current hunks in original diff order. The first
tuple item contains source content, so callers must keep it out of unsafe logs.
Unknown, stale, duplicate, short, or ambiguous selectors return an error.

## Remote and integration operations

### `git_push`

<!-- api:git_push -->

```python
git_push(
    remote: str | None = None,
    branch: str | None = None,
    *,
    force: bool = False,
    force_with_lease: bool = False,
    set_upstream: bool = False,
    dry_run: bool = False,
    expected_source: str | None = None,
    expected_remote: str | None = None,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Pushes a branch or refspec under the shared mutation lock. An omitted remote is the
current branch's tracking remote. An omitted refspec pushes the current branch to
the same-named remote branch. With `push.default` unset, `simple`, `upstream`, or
`tracking`, it is rejected when the branch tracks a differently named branch on that
remote; `current` ignores the upstream name, and `nothing` and `matching` are
rejected. Name the refspec to update a differently named branch. Unconditional
force, deletion refspecs, wildcard refspecs, and lease force to configured protected
branches are rejected. `force=True` always returns an error; use
`force_with_lease=True` where policy permits it. Leased force requires
`expected_source` and `expected_remote` from `git_push_preview`. Exact execution
rechecks both values, pushes the source object directly, and uses an explicit
destination lease. Use `missing` when the preview reports no remote destination.

### `git_push_preview`

<!-- api:git_push_preview -->

```python
git_push_preview(
    remote: str | None = None,
    branch: str | None = None,
    *,
    force: bool = False,
    force_with_lease: bool = False,
    set_upstream: bool = False,
    cwd: Path | None = None,
) -> tuple[int, PushPreview]
```

Contacts the remote under the shared lock, runs native push dry-run, and returns
the exact local source object and remote destination state needed for pinned
execution. It does not update the remote.

### `git_fetch`

<!-- api:git_fetch -->

```python
git_fetch(
    remote: str | None = None,
    refspec: str | None = None,
    *,
    prune: bool = False,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Fetches from an explicit remote, or the current branch's tracking remote, under the
shared mutation lock. `prune=True` removes stale remote-tracking refs according to
Git's fetch behavior.

### `git_merge_ff_only`

<!-- api:git_merge_ff_only -->

```python
git_merge_ff_only(
    ref: str,
    *,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Fast-forwards a clean working tree to `ref`. It rejects unresolved refs, dirty
working trees, unfinished Git operations, unmerged paths, and any update that would
require a merge commit or conflict resolution.

### `PreservingMergeReport`

<!-- api:PreservingMergeReport -->

A separate schema-version-1 `TypedDict` for `merge.preserve_unrelated`. It includes
`starting_head`, `target_head`, `incoming_paths`, `preserved_paths`,
`expected_state`, `blockers`, `cleanup_complete`, `message`, and `exit_code`, plus
the common `operation`, `outcome`, and `repository_root` fields. Outcomes are
`ready`, `rejected`, `fast_forwarded`, or `attention_required`.

### `git_merge_preserve_unrelated`

<!-- api:git_merge_preserve_unrelated -->

```python
git_merge_preserve_unrelated(
    ref: str,
    *,
    expected_state: str | None = None,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, PreservingMergeReport]
```

Preview or execute a fast-forward while preserving disjoint local changes.
Execution requires the preview's `expected_state`; dry runs reject that argument.
Exit 1 rejects before native mutation or reports a verified native failure.
Exit 2 requires status/reflog inspection after interruption or failed verification
once native Git starts. See the [preserving workflow](workflows.md#fast-forward-while-preserving-unrelated-changes)
for supported states and concurrency limits.

### `git_merge_preview`

<!-- api:git_merge_preview -->

```python
git_merge_preview(
    ref: str,
    *,
    cwd: Path | None = None,
) -> tuple[int, MergePreview]
```

Returns a read-only plan for an explicit merge commit. The plan pins HEAD and the
target commit, reports predicted conflict paths, and returns the exact result tree
only when Git predicts a conflict-free merge.

### `git_merge_no_ff`

<!-- api:git_merge_no_ff -->

```python
git_merge_no_ff(
    ref: str,
    *,
    expected_tree: str | None = None,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Creates an explicit merge commit from a clean working tree. The operation
revalidates both parents and the merge-tree preview under the shared lock.
`expected_tree` binds execution to a conflict-free preview and is rejected during
dry-run or when conflicts are predicted. The command disables autostash,
automatic rerere staging, commit signing, and editor prompts. Native Git owns any
conflict state.

### `ResolveReport`

<!-- api:ResolveReport -->

A `TypedDict` for conflict staging previews and execution. It carries the
`expected_state` token, selected resolutions, remaining conflicts, blockers,
cleanup state, and publication outcome. Content is present only when explicitly
requested through `show_diff`.

### `git_resolve`

<!-- api:git_resolve -->

```python
git_resolve(
    files: list[str],
    *,
    expected_state: str | None = None,
    dry_run: bool = False,
    show_diff: bool = False,
    cwd: Path | None = None,
) -> tuple[int, ResolveReport]
```

Previews or stages explicit currently unmerged files during a merge, rebase,
or validated single-commit cherry-pick or revert.
Execution requires the preview's `expected_state`. The command preserves
unselected index entries and leaves native operation state active. A `resolved`
outcome can accompany a nonzero exit after publication; inspect the index and
cleanup state before continuing. See [Workflows](workflows.md) for the complete
preview, resolution, and continuation procedure.

### `git_merge_continue`

<!-- api:git_merge_continue -->

```python
git_merge_continue(
    *, expected_tree: str | None = None, expected_state: str | None = None,
    dry_run: bool = False, show_diff: bool = False, cwd: Path | None = None,
) -> tuple[int, str]
```

Continues an active merge after every unmerged path has been resolved and staged.
Automatic rerere staging, the commit editor, and commit signing are disabled.
Supplying either expectation requires both values from a continuation preview.
The tuple adapter returns a human-readable message; unpinned execution remains
available for compatibility.

### `git_merge_continue_report`

<!-- api:git_merge_continue_report -->

```python
git_merge_continue_report(
    *, expected_tree: str | None = None, expected_state: str | None = None,
    dry_run: bool = False, show_diff: bool = False, cwd: Path | None = None,
) -> tuple[int, MergeContinueReport]
```

Returns structured preview or execution evidence for the same operation.
Preview copies the complete staged index and binds HEAD/ref and native metadata.
`show_diff=True` requires `dry_run=True`. Stale expectations reject before
native execution. Hooks still run during execution; exit 2 requires inspection
of native Git state without automatic rollback or retry.

### `git_merge_abort`

<!-- api:git_merge_abort -->

```python
git_merge_abort(
    *,
    confirm: bool = False,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Restores the state recorded by Git when the merge began. Execution requires
`confirm=True`; a dry run does not.

### `git_sync`

<!-- api:git_sync -->

```python
git_sync(
    remote: str | None = None,
    branch: str | None = None,
    *,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Fetches one remote branch and fast-forwards the current branch to the exact
fetched commit while holding one shared mutation lock. Omit both names to use one
unambiguous configured upstream. The command rejects dirty or detached state,
alternate indexes, divergence, and changes to HEAD, branch identity, or the
tracking ref detected between fetch and merge.

### `git_rebase_preview`

<!-- api:git_rebase_preview -->

```python
git_rebase_preview(
    upstream: str,
    *,
    cwd: Path | None = None,
) -> tuple[int, RebasePreview]
```

Returns a read-only plan for rebasing the current branch onto `upstream`. The plan
reports whether Git would fast-forward, do nothing, or rewrite commits, and lists
candidate commits already reachable from local remote-tracking refs.

### `git_rebase_start`

<!-- api:git_rebase_start -->

```python
git_rebase_start(
    upstream: str,
    *,
    allow_rewrite_published: bool = False,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Starts a non-interactive rebase of a clean, attached, non-protected branch. It
rejects merge commits and published replay commits unless
`allow_rewrite_published=True`. Native Git owns any conflict state.

### `git_rebase_continue`

<!-- api:git_rebase_continue -->

```python
git_rebase_continue(*, cwd: Path | None = None) -> tuple[int, str]
```

Continues an active rebase after every unmerged path has been resolved and staged.
The commit editor and commit signing are disabled so automation cannot stop for a
prompt.

### `git_rebase_abort`

<!-- api:git_rebase_abort -->

```python
git_rebase_abort(
    *,
    confirm: bool = False,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Restores the branch and HEAD recorded by Git when the rebase began. Execution
requires `confirm=True`; a dry run does not.

## Stash operations

### `git_stash_save`

<!-- api:git_stash_save -->

```python
git_stash_save(
    message: str | None = None,
    *,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Saves current changes with an optional message. A successful no-op reports that
there are no local changes to stash.

### `git_stash_apply`

<!-- api:git_stash_apply -->

```python
git_stash_apply(
    index: int = 0,
    *,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Applies `stash@{index}` while retaining the stash entry. Negative and missing stash
indexes are rejected.

### `git_stash_list`

<!-- api:git_stash_list -->

```python
git_stash_list(*, cwd: Path | None = None) -> tuple[int, str]
```

Returns Git's stash listing as the message, or `No stash entries` when empty.

### `git_stash_entries`

<!-- api:git_stash_entries -->

```python
git_stash_entries(
    *,
    cwd: Path | None = None,
) -> tuple[int, list[StashEntry], str]
```

Returns `(exit_code, entries, error)`. Successful calls return a possibly empty list
and an empty error string. Failed calls return a nonzero code, an empty list, and an
error message. Use this function when Python callers need structured stash data;
`git_stash_list` remains compatible with its human-readable tuple result.

### `git_stash_drop`

<!-- api:git_stash_drop -->

```python
git_stash_drop(
    index: int = 0,
    *,
    confirm: bool = False,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Drops `stash@{index}`. Execution requires `confirm=True`; a dry run does not.

## Branch operations

### `git_branch_create`

<!-- api:git_branch_create -->

```python
git_branch_create(
    name: str,
    *,
    from_ref: str | None = None,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Creates a local branch without switching the current worktree. The branch starts at
HEAD unless `from_ref` is supplied.

### `git_branch_switch`

<!-- api:git_branch_switch -->

```python
git_branch_switch(
    name: str,
    *,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Switches to an existing local branch. The operation requires a clean working tree.

## Worktree operations

### `WorktreeInfo`

<!-- api:WorktreeInfo -->

```python
WorktreeInfo(
    path: Path,
    head: str,
    branch: str | None,
    locked: bool,
    prunable: bool,
    detached: bool,
    is_main: bool,
    lock_reason: str | None = None,
    prune_reason: str | None = None,
)
```

A dataclass describing one worktree. `branch` is the short local branch name when
available. `head` is the checked-out commit object ID. Lock and prune reasons are
populated when Git reports them.

### `worktree_discover`

<!-- api:worktree_discover -->

```python
worktree_discover(
    cwd: Path | None = None,
) -> tuple[Path | None, list[WorktreeInfo], str | None]
```

Returns `(repository_root, worktrees, error)`. On failure, the root is `None`, the
worktree list is empty, and `error` contains the diagnostic message.

### `worktree_list`

<!-- api:worktree_list -->

```python
worktree_list(cwd: Path | None = None) -> tuple[int, str]
```

Returns a human-readable listing with worktree paths, branches, HEADs, lock state,
and the selected worktree base directory.

### `worktree_add`

<!-- api:worktree_add -->

```python
worktree_add(
    branch: str,
    *,
    path: str | None = None,
    base: str | None = None,
    force: bool = False,
    ensure_gitignore: bool = True,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Adds a worktree for an existing branch or creates a new branch and worktree. Without
`path`, the target is derived from the configured base directory and branch name.
`base` applies only to a newly created branch. When the derived base is inside the
repository, `ensure_gitignore=True` adds it to `.gitignore` if necessary.

### `worktree_remove`

<!-- api:worktree_remove -->

```python
worktree_remove(
    target: str,
    *,
    force: bool = False,
    confirm: bool = False,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Removes a linked worktree selected by branch or path. It refuses the main worktree.
Forced execution requires `confirm=True` because it may discard local changes.

### `worktree_prune`

<!-- api:worktree_prune -->

```python
worktree_prune(
    *,
    dry_run: bool = False,
    verbose: bool = False,
    cwd: Path | None = None,
) -> tuple[int, str]
```

Prunes stale worktree administrative records. Use `dry_run=True` to ask Git what it
would remove before execution.

### `worktree_default_path`

<!-- api:worktree_default_path -->

```python
worktree_default_path(
    branch: str,
    cwd: Path | None = None,
) -> tuple[Path | None, str | None]
```

Returns the derived path for `branch`, or `(None, error)` when the repository or
branch path cannot be resolved. This function does not create the directory.

### `worktree_get_base_dir`

<!-- api:worktree_get_base_dir -->

```python
worktree_get_base_dir(
    cwd: Path | None = None,
) -> tuple[Path | None, str | None, str | None]
```

Returns `(base_directory, source, error)`. `source` identifies whether the value is
configured or selected by the default-directory policy.

### `worktree_set_base_dir`

<!-- api:worktree_set_base_dir -->

```python
worktree_set_base_dir(
    base_dir: str,
    cwd: Path | None = None,
    *,
    dry_run: bool = False,
) -> tuple[int, str]
```

Creates the base directory when necessary and records `fence.worktreeDir` in local
Git configuration. Relative paths are resolved from the repository root.

### `worktree_clear_base_dir`

<!-- api:worktree_clear_base_dir -->

```python
worktree_clear_base_dir(
    cwd: Path | None = None,
    *,
    dry_run: bool = False,
) -> tuple[int, str]
```

Removes `fence.worktreeDir` from local Git configuration. It does not remove the
directory or any worktree.

## Diagnostics and recovery

The structured dictionaries returned in this section are versioned. See
[Automation](automation.md) for representative schemas and field meanings.

### `repository_status`

<!-- api:repository_status -->

```python
repository_status(repo_root: Path) -> tuple[int, dict[str, Any]]
```

Returns ordinary repository state plus transaction state, including HEAD, upstream
divergence, staged and working-tree changes, locks, recovery artifacts, unfinished
operations, and a recommended action.

### `transaction_dry_run`

<!-- api:transaction_dry_run -->

```python
transaction_dry_run(
    operation: str,
    files: list[str],
    *,
    repo_root: Path,
    cwd: Path,
    diff_content: str | None = None,
) -> tuple[int, dict[str, Any]]
```

Prepares an isolated-index transaction without acquiring a lock or changing Git.
Supported `operation` values are `commit` and `patch`; other values are rejected.
Patch validation requires `diff_content`. The returned outcome is `ready` or
`rejected`, and content-safe metadata identifies the exact prepared tree and diff.

### `transaction_diff_preview`

<!-- api:transaction_diff_preview -->

```python
transaction_diff_preview(
    operation: str,
    files: list[str],
    *,
    repo_root: Path,
    cwd: Path,
    diff_content: str | None = None,
) -> tuple[int, TransactionPreview, bytes]
```

Returns the same metadata plus the explicit native diff bytes. The diff is returned
only when it does not exceed the fixed preview limit. Callers must treat it as
sensitive file content.

### `lock_status`

<!-- api:lock_status -->

```python
lock_status(repo_root: Path) -> tuple[int, dict[str, Any]]
```

Returns the active index path, Git index lock, shared transaction lock, and recovery
journal. When available, lock details include owner liveness.

### `break_transaction_lock`

<!-- api:break_transaction_lock -->

```python
break_transaction_lock(
    repo_root: Path,
    *,
    confirm: bool = False,
) -> tuple[int, str]
```

Removes only a confirmed, provably stale transaction lock when no recovery journal
exists. It refuses live or indeterminate owners and never removes Git's
`index.lock`.

### `recover_transaction`

<!-- api:recover_transaction -->

```python
recover_transaction(
    repo_root: Path,
    *,
    confirm: bool = False,
) -> tuple[int, str]
```

Reconciles an interrupted transaction from its durable journal. Recovery validates
the repository, active index, HEAD, and prepared transaction state before changing
anything. Execution requires `confirm=True`.

## Validation helpers

These helpers are advisory and do not run Git.

### `validate_commit_message`

<!-- api:validate_commit_message -->

```python
validate_commit_message(msg: str) -> list[str]
```

Returns warnings for an empty or non-conventional subject, an unknown type, or a
subject longer than 72 characters. An empty list means no warning was found.

### `check_atomicity`

<!-- api:check_atomicity -->

```python
check_atomicity(msg: str, files: list[str]) -> list[str]
```

Returns heuristic warnings when the message appears to describe multiple changes or
the file count exceeds the threshold for its Conventional Commit type. An empty
list means no warning was found, not that atomicity was proven.

## Repository and process helpers

These are lower-level primitives. Prefer the high-level operations above for normal
mutations because they compose validation, locking, and result messages.

### `run_git`

<!-- api:run_git -->

```python
run_git(
    args: list[str],
    cwd: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
) -> tuple[int, str, str]
```

Runs `git` with an argument list and returns `(return_code, stdout, stderr)`. The
optional environment mapping overlays the current environment. `input_text` supplies
text to the Git process through standard input without invoking a shell. The helper starts a
separate process group and terminates it if Python execution is interrupted. It
does not apply mutation locks or policy checks by itself.

### `resolve_repo_root`

<!-- api:resolve_repo_root -->

```python
resolve_repo_root(
    cwd: Path | None = None,
) -> tuple[Path | None, str | None]
```

Returns `(root, None)` on success or `(None, error)` when Git cannot resolve a
working-tree root.

### `is_protected_branch`

<!-- api:is_protected_branch -->

```python
is_protected_branch(
    branch: str,
    protected: frozenset[str] | None = None,
) -> bool
```

Performs exact membership against `protected`, defaulting to `main` and `master`.
This low-level helper does not read `fence.protectedBranches` and does not apply
the wildcard matching used by `git_push`.

### `check_dirty_tree`

<!-- api:check_dirty_tree -->

```python
check_dirty_tree(
    cwd: Path | None = None,
) -> tuple[bool, list[str]]
```

Returns whether `git status --porcelain` reports changes and the corresponding path
strings. If Git status itself fails, the current implementation returns
`(False, [])`; use `repository_status` when failure detail matters.

### `get_current_branch`

<!-- api:get_current_branch -->

```python
get_current_branch(cwd: Path | None = None) -> str | None
```

Returns the current short branch name, or `None` for detached HEAD and Git command
failures.

### `get_tracking_remote`

<!-- api:get_tracking_remote -->

```python
get_tracking_remote(
    branch: str,
    cwd: Path | None = None,
) -> str | None
```

Returns `branch.<name>.remote`, or `None` when it is not configured or cannot be
read. This function returns only the remote name, not the upstream branch.

## Mutation primitives

### `mutation_preflight`

<!-- api:mutation_preflight -->

```python
mutation_preflight(
    repo_root: Path,
    *,
    require_clean: bool = False,
    ignore_transaction_lock: bool = False,
) -> tuple[int, dict[str, object]]
```

Inspects transaction locks, the recovery journal, Git's index lock, unfinished Git
operations, unmerged paths, and optionally working-tree changes. The returned
dictionary contains `ready`, `blockers`, `dirty_paths`, and `active_index`.
`ignore_transaction_lock` exists for code that already owns the shared lock. Do not
use it to bypass another process's lock.

### `mutation_guard`

<!-- api:mutation_guard -->

```python
mutation_guard(
    repo_root: Path,
    *,
    require_clean: bool = False,
) -> Iterator[str | None]
```

A context manager that yields `None` while the caller owns the shared transaction
lock, or yields an error string without acquiring it. Callers must check the yielded
value before mutating Git:

```python
from git_fence import mutation_guard, run_git

with mutation_guard(repo_root, require_clean=True) as error:
    if error is not None:
        raise RuntimeError(error)
    code, stdout, stderr = run_git(["switch", "--", branch], repo_root)
```

### `signal_safe_operation`

<!-- api:signal_safe_operation -->

```python
signal_safe_operation(function: Operation) -> Operation
```

A decorator for functions returning `(exit_code, message)`. Supported termination
signals are converted to a nonzero operation result after transaction cleanup.

### `guarded_git_mutation`

<!-- api:guarded_git_mutation -->

```python
guarded_git_mutation(
    args: list[str],
    repo_root: Path,
    *,
    require_clean: bool = False,
) -> tuple[int, str, str]
```

Runs Git while holding the shared transaction lock and returns
`(return_code, stdout, stderr)`. A failed safety guard is returned in `stderr`. This
primitive does not add command-specific validation, so prefer a high-level operation
when one exists.

### `UnstageReport`

<!-- api:UnstageReport -->

A schema-version-1 `TypedDict` describing state-bound index correction. Includes
before/after entries, index fingerprints, expected state, blockers, cleanup,
recovery guidance, and opt-in diff content. See
[Unstage reports](automation.md#unstage-reports).

### `git_unstage`

<!-- api:git_unstage -->

```python
git_unstage(
    files: list[str], *, expected_state: str | None = None,
    dry_run: bool = False, show_diff: bool = False,
    cwd: Path | None = None,
) -> tuple[int, UnstageReport]
```

Previews or resets explicit literal index entries to HEAD while preserving
working files, refs, and unrelated staging. An unborn HEAD removes selected
entries. Execution requires the preview token. Returns `ready`, `unstaged`,
`noop`, or failure with inspection guidance. Exit 2 requires inspection rather
than automatic rollback or retry.


### `BranchDeleteReport`

<!-- api:BranchDeleteReport -->

A schema-version-1 `TypedDict` for conditional local-ref deletion, including the
old tip, integration target, worktree inventory, state token, cleanup status,
blockers, and deliberate recreation command intent. See
[Branch deletion reports](automation.md#branch-deletion-reports).

### `git_branch_delete`

<!-- api:git_branch_delete -->

```python
git_branch_delete(
    name: str, *, merged_into: str, expected_state: str | None = None,
    confirm: bool = False, dry_run: bool = False, cwd: Path | None = None,
) -> tuple[int, BranchDeleteReport]
```

Deletes one local branch only when its previewed tip is contained in the explicit
integration target and is not checked out in any registered worktree. Execution
requires the preview token and confirmation. Preserves branch configuration and
unrelated dirty files. Exit 2 requires inspection, with no automatic recreation.


### `ReplayReport`

<!-- api:ReplayReport -->

A schema-version-1 `TypedDict` shared by single-commit cherry-pick and revert
lifecycles. Includes resolved source/parent, prediction, full staged tree for
continuation, native abort destination, state token, observed HEAD IDs, cleanup,
blockers, recovery guidance, and opt-in diff. See
[Single-commit replay reports](automation.md#single-commit-replay-reports).

### `git_cherry_pick`

<!-- api:git_cherry_pick -->

```python
git_cherry_pick(
    commit: str | None = None, *, continue_operation: bool = False,
    abort: bool = False, expected_state: str | None = None,
    expected_tree: str | None = None, confirm: bool = False,
    dry_run: bool = False, show_diff: bool = False, cwd: Path | None = None,
) -> tuple[int, ReplayReport]
```

Replays one explicit non-root, non-merge commit or inspects/continues/aborts its
matching native state. Start requires a clean index/worktree and attached HEAD.
Execution requires state expectation and a complete predicted tree when available.
Continuation binds the entire staged tree. Abort requires confirmation. No journal
or automatic rollback is introduced. Exit 2 requires inspection of actual state.

### `git_revert`

<!-- api:git_revert -->

```python
git_revert(
    commit: str | None = None, *, mainline: int | None = None,
    continue_operation: bool = False, abort: bool = False,
    expected_state: str | None = None, expected_tree: str | None = None,
    confirm: bool = False, dry_run: bool = False,
    show_diff: bool = False, cwd: Path | None = None,
) -> tuple[int, ReplayReport]
```

Creates one inverse commit for an explicit non-root ancestor of HEAD. A merge
requires valid explicit mainline selection; ordinary commits reject mainline.
Shares the same state/tree expectations and matching-operation continuation and
confirmed abort contracts as `git_cherry_pick`.

### `RestoreReport`

<!-- api:RestoreReport -->

A schema-version-1 `TypedDict` for `restore` and `restore.recover`. Carries action,
outcome, intended path, source/blob IDs and mode, old/new byte digests and sizes,
discarded bytes, deletion status, state token, before/after HEAD and index,
backup/journal paths, created directories, context drift, recovery lock state,
blockers, cleanup status, recovery guidance, message and exit code. `diff` is
present only when requested in a restore preview.

### `git_restore`

<!-- api:git_restore -->

```python
git_restore(
    files: List[str], *, worktree: bool = True, source: Optional[str] = None,
    expected_state: Optional[str] = None, confirm: bool = False,
    dry_run: bool = False, show_diff: bool = False, cwd: Optional[Path] = None,
) -> Tuple[int, RestoreReport]
```

Prepare one literal tracked regular working file using a complete copied source
index and controlled checkout. Execution requires a preview token and confirmation,
a durable backup, and unchanged bound state. Preserves HEAD, index and unrelated
files. See [restore recovery](safety-and-recovery.md#working-file-restore-recovery)
for the retained journal and the concurrent-editor limitation.

### `git_restore_recover`

<!-- api:git_restore_recover -->

```python
git_restore_recover(
    *, action: str, expected_state: Optional[str] = None,
    confirm: bool = False, dry_run: bool = False, cwd: Optional[Path] = None,
) -> Tuple[int, RestoreReport]
```

Choose `finish` or `rollback`, preview, then execute with the token and confirmation.
Rejects edited destinations and unsafe evidence. Repeated completed recovery is a
no-op. This typed API exposes restore-specific recovery independently of the
legacy `recover_transaction(repo_root, confirm=False)` text adapter, which refuses
a restore journal without an explicit action.
