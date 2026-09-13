"""Guarded fetch and fast-forward sync operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .run import get_current_branch, resolve_repo_root, run_git
from .safety import mutation_guard, mutation_preflight, signal_safe_operation
from .transaction import resolve_active_index


def _resolve_commit(repo_root: Path, ref: str) -> Tuple[Optional[str], Optional[str]]:
    code, output, error = run_git(
        ["rev-parse", "--verify", f"{ref}^{{commit}}"], repo_root
    )
    if code != 0:
        return None, (error or output or f"Cannot resolve {ref}").strip()
    commit = output.strip()
    if not commit:
        return None, f"Cannot resolve {ref}"
    return commit, None


def _tracking_branch(branch: str, repo_root: Path) -> Tuple[Optional[str], Optional[str]]:
    code, output, error = run_git(
        ["config", "--get-all", f"branch.{branch}.merge"], repo_root
    )
    if code != 0:
        return None, (error or output or "tracking branch is not configured").strip()
    configured = [value.strip() for value in output.splitlines() if value.strip()]
    if len(configured) != 1:
        return None, "Current branch must have exactly one tracking branch"
    prefix = "refs/heads/"
    if not configured[0].startswith(prefix):
        return None, "Tracking branch must refer to refs/heads/"
    return configured[0][len(prefix) :], None


def _tracking_remote(branch: str, repo_root: Path) -> Tuple[Optional[str], Optional[str]]:
    code, output, error = run_git(
        ["config", "--get-all", f"branch.{branch}.remote"], repo_root
    )
    if code != 0:
        return None, (error or output or "tracking remote is not configured").strip()
    configured = [value.strip() for value in output.splitlines() if value.strip()]
    if len(configured) != 1:
        return None, "Current branch must have exactly one tracking remote"
    return configured[0], None


def _resolve_target(
    repo_root: Path,
    current_branch: str,
    remote: Optional[str],
    branch: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    if (remote is None) != (branch is None):
        return None, None, None, "Remote and branch are required together"
    if remote is not None and (not remote.strip() or branch is None or not branch.strip()):
        return None, None, None, "Remote and branch must not be blank"

    resolved_remote = remote.strip() if remote is not None else ""
    resolved_branch = branch.strip() if branch is not None else ""
    if not resolved_remote:
        tracked_remote, remote_error = _tracking_remote(current_branch, repo_root)
        resolved_branch, branch_error = _tracking_branch(current_branch, repo_root)
        resolved_remote = tracked_remote or ""
        if remote_error or not resolved_remote or branch_error or not resolved_branch:
            detail = remote_error or branch_error or "tracking upstream is not configured"
            return None, None, None, f"Current branch has no tracking upstream: {detail}"
    if resolved_remote == ".":
        return None, None, None, "Sync requires a named remote, not the local repository"

    code, output, error = run_git(
        ["remote", "get-url", "--", resolved_remote], repo_root
    )
    if code != 0:
        detail = (error or output or "remote is not configured").strip()
        return None, None, None, f"Cannot resolve remote '{resolved_remote}': {detail}"

    code, output, error = run_git(
        ["check-ref-format", "--branch", resolved_branch], repo_root
    )
    if code != 0:
        detail = (error or output or "invalid branch name").strip()
        return None, None, None, f"Invalid sync branch '{resolved_branch}': {detail}"

    target_ref = f"refs/remotes/{resolved_remote}/{resolved_branch}"
    code, output, error = run_git(["check-ref-format", target_ref], repo_root)
    if code != 0:
        detail = (error or output or "invalid remote-tracking ref").strip()
        return None, None, None, f"Invalid sync target '{target_ref}': {detail}"
    return resolved_remote, resolved_branch, target_ref, None


def _validate_fast_forward(repo_root: Path, target: str) -> Optional[str]:
    code, _output, error = run_git(
        ["merge-base", "--is-ancestor", "HEAD", target], repo_root
    )
    if code == 1:
        return f"Sync would not be a fast-forward: {target}"
    if code != 0:
        return f"Failed to validate sync fast-forward: {error.strip()}"
    return None


@signal_safe_operation
def _git_sync(
    remote: Optional[str] = None,
    branch: Optional[str] = None,
    *,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
    _details: Optional[Dict[str, Any]] = None,
) -> Tuple[int, str]:
    """Fetch one branch and fast-forward the current branch under one lock."""
    details = _details if _details is not None else {}
    details.update(
        {
            "remote_contacted": False,
            "fetch_completed": False,
            "remote_ref_updated": False,
            "fast_forward_validated": False,
        }
    )
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"

    active_index, index_error = resolve_active_index(repo_root)
    code, output, git_dir_error = run_git(
        ["rev-parse", "--absolute-git-dir"], repo_root
    )
    if index_error or active_index is None or code != 0:
        detail = index_error or (git_dir_error or output).strip()
        return 1, detail or "Cannot resolve the active Git index"
    default_index = Path(output.strip()) / "index"
    if active_index.resolve(strict=False) != default_index.resolve(strict=False):
        return 1, "Sync does not support an alternate GIT_INDEX_FILE"

    with mutation_guard(repo_root, require_clean=True) as guard_error:
        if guard_error:
            return 1, guard_error

        current_branch = get_current_branch(repo_root)
        if not current_branch:
            return 1, "Sync requires an attached branch"
        starting_head, head_error = _resolve_commit(repo_root, "HEAD")
        if head_error or starting_head is None:
            return 1, f"Cannot resolve current HEAD: {head_error or 'unknown error'}"

        sync_remote, sync_branch, target_ref, target_error = _resolve_target(
            repo_root, current_branch, remote, branch
        )
        if target_error or sync_remote is None or sync_branch is None or target_ref is None:
            return 1, target_error or "Cannot resolve sync target"
        details["remote"] = sync_remote
        details["branch"] = sync_branch
        previous_target, _previous_target_error = _resolve_commit(repo_root, target_ref)

        refspec = f"+refs/heads/{sync_branch}:{target_ref}"
        fetch_args: List[str] = ["fetch", "--no-tags"]
        if dry_run:
            fetch_args.append("--dry-run")
        fetch_args.extend(["--", sync_remote, refspec])
        details["remote_contacted"] = True
        code, output, fetch_error = run_git(fetch_args, repo_root)
        if code != 0:
            return 1, f"Sync fetch failed: {(fetch_error or output).strip()}"
        if dry_run:
            return (
                0,
                f"Sync dry run ready for {sync_remote}/{sync_branch}; "
                "fast-forward will be validated during execution",
            )
        details["fetch_completed"] = True

        target_commit, commit_error = _resolve_commit(repo_root, target_ref)
        if commit_error or target_commit is None:
            return 1, f"Cannot resolve fetched sync target: {commit_error or 'unknown error'}"
        details["remote_ref_updated"] = previous_target != target_commit
        details["target_head"] = target_commit

        code, state = mutation_preflight(
            repo_root,
            require_clean=True,
            ignore_transaction_lock=True,
        )
        if code != 0:
            return 1, "Sync state changed after fetch: " + "; ".join(
                str(item) for item in state["blockers"]
            )
        if get_current_branch(repo_root) != current_branch:
            return 1, "Sync state changed after fetch: current branch moved"
        current_head, current_head_error = _resolve_commit(repo_root, "HEAD")
        if current_head_error or current_head != starting_head:
            return 1, "Sync state changed after fetch: HEAD moved"

        validation_error = _validate_fast_forward(repo_root, target_commit)
        if validation_error:
            return (
                1,
                f"Fetched {sync_remote}/{sync_branch} to {target_commit}, but "
                f"{validation_error.lower()}; HEAD remains {starting_head}",
            )
        details["fast_forward_validated"] = True

        current_target, current_target_error = _resolve_commit(repo_root, target_ref)
        if current_target_error or current_target != target_commit:
            return 1, "Sync target moved after fetch; refusing to update HEAD"
        if get_current_branch(repo_root) != current_branch:
            return 1, "Sync state changed before fast-forward: current branch moved"
        current_head, current_head_error = _resolve_commit(repo_root, "HEAD")
        if current_head_error or current_head != starting_head:
            return 1, "Sync state changed before fast-forward: HEAD moved"

        code, output, merge_error = run_git(
            ["merge", "--ff-only", "--", target_commit], repo_root
        )
        if code != 0:
            return 1, f"Sync fast-forward failed: {(merge_error or output).strip()}"
        ending_head, ending_error = _resolve_commit(repo_root, "HEAD")
        if ending_error or ending_head != target_commit:
            return 2, "Sync fast-forward completed, but HEAD verification failed"
        if get_current_branch(repo_root) != current_branch:
            return 2, "Sync reached the fetched commit, but the current branch changed"
        code, state = mutation_preflight(
            repo_root,
            require_clean=True,
            ignore_transaction_lock=True,
        )
        if code != 0:
            blockers = "; ".join(str(item) for item in state["blockers"])
            return (
                2,
                "Sync reached the fetched commit, but repository inspection "
                f"is required: {blockers}",
            )
        detail = output.strip()
        message = f"Synced {current_branch} with {sync_remote}/{sync_branch}"
        return 0, f"{message}\n{detail}" if detail else message


def git_sync(
    remote: Optional[str] = None,
    branch: Optional[str] = None,
    *,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Fetch one branch and fast-forward the current branch under one lock."""
    return _git_sync(remote, branch, dry_run=dry_run, cwd=cwd)


def _git_sync_with_details(
    remote: Optional[str] = None,
    branch: Optional[str] = None,
    *,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[Tuple[int, str], Dict[str, Any]]:
    details: Dict[str, Any] = {}
    result = _git_sync(
        remote,
        branch,
        dry_run=dry_run,
        cwd=cwd,
        _details=details,
    )
    return result, details
