"""Safe git branch operations.

``switch`` refuses when the working tree is dirty.
``create`` does not switch - agents stay on their current branch.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

from .run import resolve_repo_root, run_git
from .safety import guarded_git_mutation, mutation_preflight, signal_safe_operation


@signal_safe_operation
def git_branch_create(
    name: str,
    *,
    from_ref: Optional[str] = None,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Create a new branch without switching to it.

    If *from_ref* is given the branch starts from that ref, otherwise from HEAD.
    """
    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, err or "Not a git repository"

    name = name.strip()
    if not name:
        return 1, "Branch name is required"

    code, _out, name_error = run_git(["check-ref-format", "--branch", name], repo_root)
    if code != 0:
        return 1, f"Invalid branch name: {name_error.strip()}"
    code, _out, _err = run_git(
        ["show-ref", "--verify", "--quiet", f"refs/heads/{name}"], repo_root
    )
    if code == 0:
        return 1, f"Branch already exists: {name}"
    if from_ref:
        if from_ref.startswith("-"):
            return 1, "Start ref cannot begin with '-'"
        code, out, ref_error = run_git(
            ["rev-parse", "--verify", f"{from_ref}^{{commit}}"], repo_root
        )
        if code != 0:
            return 1, f"Cannot resolve start ref '{from_ref}': {(ref_error or out).strip()}"

    code, state = mutation_preflight(repo_root)
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])
    if dry_run:
        suffix = f" from {from_ref}" if from_ref else ""
        return 0, f"Branch creation ready: {name}{suffix}"

    args: List[str] = ["branch", name]
    if from_ref:
        args.append(from_ref)

    code, out, branch_err = guarded_git_mutation(args, repo_root)
    if code != 0:
        detail = (branch_err or out or "").strip()
        return 1, f"Branch creation failed: {detail}"

    if from_ref:
        return 0, f"Created branch '{name}' from {from_ref}"
    return 0, f"Created branch '{name}'"


@signal_safe_operation
def git_branch_switch(
    name: str,
    *,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Switch to *name*.  Refuses if the working tree has uncommitted changes."""
    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, err or "Not a git repository"

    name = name.strip()
    if not name:
        return 1, "Branch name is required"

    code, state = mutation_preflight(repo_root, require_clean=True)
    if code != 0:
        dirty_files = list(state["dirty_paths"])
        file_list = "\n  ".join(str(item) for item in dirty_files[:10])
        suffix = ""
        if len(dirty_files) > 10:
            suffix = f"\n  ... and {len(dirty_files) - 10} more"
        if dirty_files:
            return 1, (
                "Working tree has uncommitted changes:\n"
                f"  {file_list}{suffix}\n"
                "Commit or stash before switching."
            )
        return 1, "; ".join(str(item) for item in state["blockers"])

    code, out, switch_err = run_git(
        ["show-ref", "--verify", f"refs/heads/{name}"], repo_root
    )
    if code != 0:
        return 1, f"Cannot resolve branch '{name}': {(switch_err or out).strip()}"
    if dry_run:
        return 0, f"Branch switch ready: {name}"

    code, out, switch_err = guarded_git_mutation(
        ["switch", "--", name], repo_root, require_clean=True
    )
    if code != 0:
        detail = (switch_err or out or "").strip()
        return 1, f"Switch failed: {detail}"

    return 0, f"Switched to branch '{name}'"
