"""Public typing contracts for git-fence results."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple, TypedDict

OperationResult = Tuple[int, str]
GitCommandResult = Tuple[int, str, str]


class PreservingMergeReport(TypedDict):
    """Versioned contract for state-bound preserving fast-forwards."""

    schema_version: int
    operation: str
    outcome: str
    repository_root: str
    starting_head: str
    target_head: str
    incoming_paths: List[str]
    preserved_paths: List[str]
    expected_state: str
    blockers: List[str]
    cleanup_complete: bool
    message: str
    exit_code: int


class ResolveReport(TypedDict, total=False):
    """Versioned preview and execution contract for conflict staging."""

    schema_version: int
    operation: str
    outcome: str
    repository_root: str
    starting_head: str
    intended_paths: List[str]
    unfinished_operation: str
    expected_state: str
    remaining_conflicts: List[str]
    resolutions: List[Dict[str, str]]
    blockers: List[str]
    cleanup_complete: bool
    message: str
    exit_code: int
    diff: str


class UnstageReport(TypedDict, total=False):
    """Versioned state-bound index correction report."""

    schema_version: int
    operation: str
    action: str
    outcome: str
    repository_root: str
    starting_head: str
    intended_paths: List[str]
    expected_state: str
    old_index: str
    prepared_index: str
    new_index: str
    entries: List[Dict[str, Any]]
    blockers: List[str]
    cleanup_complete: bool
    recovery_action: str
    message: str
    exit_code: int
    diff: str


class BranchDeleteReport(TypedDict, total=False):
    """Versioned conditional local-ref deletion report."""

    schema_version: int
    operation: str
    action: str
    repository_root: str
    outcome: str
    branch_ref: str
    old_tip: str
    new_tip: Optional[str]
    target_ref: str
    target_oid: str
    starting_head: str
    ending_head: str
    expected_state: str
    worktrees: List[Dict[str, str]]
    ancestry_verified: bool
    local_observation_only: bool
    configuration_preserved: bool
    cleanup_complete: bool
    blockers: List[str]
    recovery_command: List[str]
    message: str
    exit_code: int


class ReplayReport(TypedDict, total=False):
    """Single-commit native replay preview, execution, and recovery guidance."""

    schema_version: int
    operation: str
    action: str
    outcome: str
    repository_root: str
    starting_head: str
    ending_head: str
    starting_ref: str
    ending_ref: str
    source_oid: str
    source_parent: str
    mainline: Optional[int]
    parents: List[Dict[str, Any]]
    patch_sha256: str
    intended_paths: List[str]
    predicted_conflicts: List[str]
    prepared_tree: str
    abort_head: str
    auto_merge_tree: Optional[str]
    expected_state: str
    blockers: List[str]
    cleanup_complete: bool
    recovery_action: str
    message: str
    exit_code: int
    diff: str
    diff_kind: str


class RestoreReport(TypedDict, total=False):
    """One-file working restoration and explicit journal recovery report."""

    schema_version: int
    operation: str
    action: str
    outcome: str
    repository_root: str
    intended_paths: List[str]
    source: str
    source_oid: str
    blob_oid: str
    blob_mode: str
    old_exists: bool
    new_exists: bool
    old_content_sha256: str
    new_content_sha256: str
    discarded_byte_count: int
    old_mode: int
    intended_mode: int
    new_byte_count: int
    deletion: bool
    expected_state: str
    backup_path: Optional[str]
    journal_path: str
    starting_head: str
    ending_head: str
    old_index: str
    new_index: str
    recovery_pending: bool
    context_drift: bool
    lock_recovery: str
    created_directories: List[str]
    blockers: List[str]
    cleanup_complete: bool
    recovery_action: str
    message: str
    exit_code: int
    diff: str


class MutationPreflightState(TypedDict):
    """Structured result returned by :func:`mutation_preflight`."""

    ready: bool
    blockers: List[str]
    dirty_paths: List[str]
    active_index: str


class StashEntry(TypedDict):
    """One stash entry returned in structured CLI output."""

    index: int
    ref: str
    oid: str
    subject: str


class WorktreeRecord(TypedDict):
    """One worktree entry returned in structured CLI output."""

    path: str
    head: str
    branch: Optional[str]
    locked: bool
    prunable: bool
    detached: bool
    is_main: bool
    lock_reason: Optional[str]
    prune_reason: Optional[str]


class OperationRecord(TypedDict, total=False):
    """Versioned JSON record emitted for guarded operations."""

    schema_version: int
    operation: str
    repository_root: str
    outcome: str
    exit_code: int
    message: str
    starting_head: str
    ending_head: str
    cleanup_complete: bool
    unfinished_operation: str
    recovery_action: str
    remote: str
    branch: str
    target_head: str
    remote_contacted: bool
    fetch_completed: bool
    remote_ref_updated: bool
    fast_forward_validated: bool
    stashes: List[StashEntry]
    worktrees: List[WorktreeRecord]
    base_directory: str
    base_directory_source: str


class PushPreview(TypedDict):
    """Structured dry-run contract for a guarded push."""

    schema_version: int
    operation: str
    outcome: str
    repository_root: str
    remote: str
    refspec: str
    source: str
    source_oid: str
    destination_ref: str
    remote_oid: str
    remote_exists: bool
    force_with_lease: bool
    blockers: List[str]
    cleanup_complete: bool


class HunkRecord(TypedDict):
    """Content-free metadata for one unstaged text hunk."""

    id: str
    short_id: str
    path: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    context: str
    additions: int
    deletions: int


class HunkInventory(TypedDict):
    """Versioned read-only hunk discovery contract."""

    schema_version: int
    operation: str
    outcome: str
    repository_root: str
    starting_head: str
    intended_paths: List[str]
    hunks: List[HunkRecord]
    binary_file_count: int
    content_included: bool
    blockers: List[str]
    cleanup_complete: bool


class LockStatus(TypedDict, total=False):
    """Versioned transaction lock and recovery status contract."""

    schema_version: int
    repository_root: str
    active_index: str
    git_index_lock: Dict[str, Any]
    lock: Dict[str, Any]
    recovery: Dict[str, Any]
    error: str


class RepositoryStatus(LockStatus, total=False):
    """Versioned repository and transaction status contract."""

    head: str
    head_ref: str
    staged_change_count: int
    working_tree_change_count: int
    working_tree_paths: List[str]
    unmerged_paths: List[str]
    unfinished_operation: str
    upstream: str
    ahead: Optional[int]
    behind: Optional[int]
    recommended_action: str
    cleanup_complete: bool


class TransactionPreview(TypedDict, total=False):
    """Versioned dry-run contract for commit and patch transactions."""

    schema_version: int
    operation: str
    outcome: str
    error: str
    repository_root: str
    active_index: str
    starting_head: str
    starting_head_ref: str
    starting_index_fingerprint: str
    intended_paths: List[str]
    unrelated_staged_change_count: int
    blockers: List[str]
    cleanup_complete: bool
    recovery_artifacts: List[str]
    prepared_tree: str
    diff_sha256: str
    diff_byte_count: int
    changed_file_count: int
    binary_file_count: int
    content_included: bool
    preview_limit_bytes: int


class RebasePreview(TypedDict):
    """Structured dry-run contract for a guarded native rebase."""

    schema_version: int
    operation: str
    outcome: str
    repository_root: str
    branch: str
    upstream: str
    starting_head: str
    upstream_head: str
    merge_base: str
    action: str
    commits_to_replay: List[str]
    published_commits: List[str]
    blockers: List[str]
    cleanup_complete: bool


class MergePreview(TypedDict):
    """Structured dry-run contract for an explicit merge commit."""

    schema_version: int
    operation: str
    outcome: str
    repository_root: str
    ref: str
    starting_head: str
    target_head: str
    merge_base: str
    action: str
    merge_tree: str
    conflicts: List[str]
    blockers: List[str]
    cleanup_complete: bool


class MergeContinueReport(TypedDict, total=False):
    """Schema-version-2 preview and execution of a native merge continuation."""

    schema_version: int
    operation: str
    outcome: str
    repository_root: str
    starting_head: str
    ending_head: str
    expected_parents: List[str]
    prepared_tree: str
    expected_state: str
    blockers: List[str]
    cleanup_complete: bool
    unfinished_operation: str
    recovery_action: str
    message: str
    exit_code: int
    diff: str
