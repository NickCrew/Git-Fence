"""Guarded Git fetch operations."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

from .run import get_current_branch, get_tracking_remote, resolve_repo_root
from .safety import guarded_git_mutation, signal_safe_operation


@signal_safe_operation
def git_fetch(
    remote: Optional[str] = None,
    refspec: Optional[str] = None,
    *,
    prune: bool = False,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Fetch from an explicit or tracking remote under the shared lock."""
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"

    fetch_remote = remote
    if not fetch_remote:
        current = get_current_branch(repo_root)
        if current:
            fetch_remote = get_tracking_remote(current, repo_root)
    if not fetch_remote:
        return 1, "No remote supplied and the current branch has no tracking remote"

    args: List[str] = ["fetch"]
    if dry_run:
        args.append("--dry-run")
    if prune:
        args.append("--prune")
    args.extend(["--", fetch_remote])
    if refspec:
        args.append(refspec)

    code, output, fetch_error = guarded_git_mutation(args, repo_root)
    if code != 0:
        return 1, f"Fetch failed: {(fetch_error or output).strip()}"
    action = "Fetch dry run ready" if dry_run else "Fetched"
    detail = output.strip()
    return 0, detail or f"{action} from {fetch_remote}"
