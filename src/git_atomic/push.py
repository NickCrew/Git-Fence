"""Guarded Git push with destination-aware protected-branch enforcement."""

from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import List, Optional, Tuple

from .run import get_current_branch, resolve_repo_root, run_git
from .safety import guarded_git_mutation, mutation_preflight, signal_safe_operation

_DEFAULT_PROTECTED_PATTERNS = ("main", "master")


def _config_values(key: str, repo_root: Path) -> List[str]:
    code, output, _error = run_git(["config", "--get-all", key], repo_root)
    if code != 0:
        return []
    return [value.strip() for value in output.splitlines() if value.strip()]


def _tracking_target(
    branch: str, repo_root: Path
) -> Tuple[Optional[str], Optional[str]]:
    remotes = _config_values(f"branch.{branch}.remote", repo_root)
    merges = _config_values(f"branch.{branch}.merge", repo_root)
    remote = remotes[-1] if remotes else None
    merge = merges[-1] if merges else None
    if remote == ".":
        remote = None
    if merge and merge.startswith("refs/heads/"):
        merge = merge[len("refs/heads/") :]
    return remote, merge


def _refspec_parts(refspec: str) -> Tuple[str, str]:
    value = refspec[1:] if refspec.startswith("+") else refspec
    if ":" in value:
        source, destination = value.rsplit(":", 1)
        return source, destination
    return value, value


def _destination_branch(refspec: str) -> str:
    _source, destination = _refspec_parts(refspec)
    if destination.startswith("refs/heads/"):
        destination = destination[len("refs/heads/") :]
    return destination


def _protected_patterns(repo_root: Path) -> List[str]:
    configured = _config_values("git-atomic.protectedBranches", repo_root)
    return configured or list(_DEFAULT_PROTECTED_PATTERNS)


@signal_safe_operation
def git_push(
    remote: Optional[str] = None,
    branch: Optional[str] = None,
    *,
    force: bool = False,
    force_with_lease: bool = False,
    set_upstream: bool = False,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Push a branch or refspec without allowing unconditional force."""
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"

    current = get_current_branch(repo_root)
    if not current:
        return 1, "Cannot determine current branch (detached HEAD?)"

    if force:
        return 1, "Unconditional --force is not supported; use --force-with-lease"

    tracking_remote, tracking_branch = _tracking_target(current, repo_root)
    push_remote = remote or tracking_remote
    if not push_remote:
        return 1, (
            f"No tracking remote for branch '{current}'. "
            f"Try: git atomic push --set-upstream origin {current}"
        )

    if branch:
        refspec = branch
    elif remote:
        refspec = current
    elif tracking_branch:
        refspec = (
            current
            if tracking_branch == current
            else f"{current}:refs/heads/{tracking_branch}"
        )
    else:
        refspec = current

    if refspec.startswith("+"):
        return 1, "Unconditional force refspecs are not supported; use --force-with-lease"

    source, raw_destination = _refspec_parts(refspec)
    if not source:
        return 1, "Deleting remote refs is not supported"
    if not raw_destination:
        return 1, "Push destination cannot be empty"
    if any(character in refspec for character in "*?["):
        return 1, "Wildcard push refspecs are not supported"

    destination = _destination_branch(refspec)
    if ":" not in refspec:
        if source in {"HEAD", "@"}:
            destination = current
        elif source.startswith("refs/tags/"):
            destination = source
        else:
            local_branch = source
            if local_branch.startswith("refs/heads/"):
                local_branch = local_branch[len("refs/heads/") :]
            code, _output, _error = run_git(
                [
                    "show-ref",
                    "--verify",
                    "--quiet",
                    f"refs/heads/{local_branch}",
                ],
                repo_root,
            )
            if code != 0:
                return 1, (
                    "A one-sided push refspec must name a local branch, HEAD, "
                    "or a fully qualified tag"
                )
            destination = local_branch
    if force_with_lease and any(
        fnmatch.fnmatchcase(destination, pattern)
        for pattern in _protected_patterns(repo_root)
    ):
        return 1, f"Refusing to force-push to protected branch: {destination}"

    code, state = mutation_preflight(repo_root)
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])

    args: List[str] = ["push"]
    if dry_run:
        args.append("--dry-run")
    if force_with_lease:
        args.append("--force-with-lease")
    if set_upstream:
        args.append("--set-upstream")
    args.extend(["--", push_remote, refspec])

    code, output, push_error = guarded_git_mutation(args, repo_root)
    if code != 0:
        detail = (push_error or output or "").strip()
        return 1, f"Push failed: {detail}"

    action = "Push dry run ready" if dry_run else "Pushed"
    return 0, f"{action}: {refspec} to {push_remote}"
