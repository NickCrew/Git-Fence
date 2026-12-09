"""Supported Python API for transaction-safe Git operations.

Import public operations from this package root. Submodule-only names are internal
implementation details.
"""

from __future__ import annotations

from .branch import git_branch_create, git_branch_switch, git_branch_delete
from .commit import git_commit
from .diagnostics import (
    break_transaction_lock,
    lock_status,
    recover_transaction,
    repository_status,
    transaction_diff_preview,
    transaction_dry_run,
)
from .fetch import git_fetch
from .hunks import git_hunks, selected_hunk_diff
from .merge import (
    git_merge_abort,
    git_merge_continue,
    git_merge_continue_report,
    git_merge_ff_only,
    git_merge_no_ff,
    git_merge_preview,
)
from .merge_preserve import git_merge_preserve_unrelated
from .patch import git_patch
from .push import git_push, git_push_preview
from .rebase import (
    git_rebase_abort,
    git_rebase_continue,
    git_rebase_preview,
    git_rebase_start,
)
from .resolve import git_resolve
from .unstage import git_unstage
from .cherry_pick import git_cherry_pick
from .revert import git_revert
from .restore import git_restore, git_restore_recover
from .results import (
    GitCommandResult,
    HunkInventory,
    HunkRecord,
    LockStatus,
    MergePreview,
    MergeContinueReport,
    MutationPreflightState,
    OperationRecord,
    OperationResult,
    PreservingMergeReport,
    PushPreview,
    RepositoryStatus,
    RebasePreview,
    ResolveReport,
    UnstageReport,
    ReplayReport,
    RestoreReport,
    BranchDeleteReport,
    StashEntry,
    TransactionPreview,
    WorktreeRecord,
)
from .run import (
    check_dirty_tree,
    get_current_branch,
    get_tracking_remote,
    is_protected_branch,
    resolve_repo_root,
    run_git,
)
from .safety import (
    guarded_git_mutation,
    mutation_guard,
    mutation_preflight,
    signal_safe_operation,
)
from .stash import (
    git_stash_apply,
    git_stash_drop,
    git_stash_entries,
    git_stash_list,
    git_stash_save,
)
from .sync import git_sync
from .validate import check_atomicity, validate_commit_message
from .worktree import (
    WorktreeInfo,
    worktree_add,
    worktree_clear_base_dir,
    worktree_default_path,
    worktree_discover,
    worktree_get_base_dir,
    worktree_list,
    worktree_prune,
    worktree_remove,
    worktree_set_base_dir,
)

__all__ = [
    # run
    "run_git",
    "resolve_repo_root",
    "is_protected_branch",
    "check_dirty_tree",
    "get_current_branch",
    "get_tracking_remote",
    "mutation_preflight",
    "mutation_guard",
    "signal_safe_operation",
    "guarded_git_mutation",
    # validate
    "validate_commit_message",
    "check_atomicity",
    # result contracts
    "OperationResult",
    "PreservingMergeReport",
    "GitCommandResult",
    "HunkInventory",
    "HunkRecord",
    "LockStatus",
    "MergePreview",
    "MergeContinueReport",
    "MutationPreflightState",
    "OperationRecord",
    "PushPreview",
    "RepositoryStatus",
    "RebasePreview",
    "ResolveReport",
    "UnstageReport",
    "ReplayReport",
    "RestoreReport",
    "BranchDeleteReport",
    "TransactionPreview",
    "StashEntry",
    "WorktreeRecord",
    # commit / patch
    "git_commit",
    "git_hunks",
    "git_patch",
    "selected_hunk_diff",
    "repository_status",
    "transaction_dry_run",
    "transaction_diff_preview",
    "lock_status",
    "break_transaction_lock",
    "recover_transaction",
    # push
    "git_push",
    "git_push_preview",
    "git_fetch",
    "git_merge_ff_only",
    "git_merge_preserve_unrelated",
    "git_merge_preview",
    "git_merge_no_ff",
    "git_merge_continue",
    "git_merge_continue_report",
    "git_merge_abort",
    "git_resolve",
    "git_unstage",
    "git_cherry_pick",
    "git_revert",
    "git_restore",
    "git_restore_recover",
    "git_sync",
    "git_rebase_preview",
    "git_rebase_start",
    "git_rebase_continue",
    "git_rebase_abort",
    # stash
    "git_stash_save",
    "git_stash_apply",
    "git_stash_list",
    "git_stash_entries",
    "git_stash_drop",
    # branch
    "git_branch_create",
    "git_branch_delete",
    "git_branch_switch",
    # worktree
    "WorktreeInfo",
    "worktree_discover",
    "worktree_list",
    "worktree_add",
    "worktree_remove",
    "worktree_prune",
    "worktree_default_path",
    "worktree_get_base_dir",
    "worktree_set_base_dir",
    "worktree_clear_base_dir",
]
