"""Clean-tree, fast-forward-only merge operations."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

from .run import resolve_repo_root, run_git
from .safety import guarded_git_mutation, mutation_preflight, signal_safe_operation


def _validate_fast_forward(repo_root: Path, ref: str) -> Optional[str]:
    if ref.startswith("-"):
        return "Merge ref cannot start with '-'"
    code, output, error = run_git(
        ["rev-parse", "--verify", f"{ref}^{{commit}}"], repo_root
    )
    if code != 0:
        return f"Cannot resolve merge ref '{ref}': {(error or output).strip()}"
    code, _output, error = run_git(
        ["merge-base", "--is-ancestor", "HEAD", ref], repo_root
    )
    if code == 1:
        return f"Merge would not be a fast-forward: {ref}"
    if code != 0:
        return f"Failed to validate fast-forward: {error.strip()}"
    return None


@signal_safe_operation
def git_merge_ff_only(
    ref: str,
    *,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Fast-forward a clean working tree to *ref*."""
    ref = ref.strip()
    if not ref:
        return 1, "Merge ref is required"
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"

    code, state = mutation_preflight(repo_root, require_clean=True)
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])
    validation_error = _validate_fast_forward(repo_root, ref)
    if validation_error:
        return 1, validation_error
    if dry_run:
        return 0, f"Fast-forward merge ready: {ref}"

    code, output, merge_error = guarded_git_mutation(
        ["merge", "--ff-only", "--", ref], repo_root, require_clean=True
    )
    if code != 0:
        return 1, f"Fast-forward merge failed: {(merge_error or output).strip()}"
    detail = output.strip()
    return 0, detail or f"Fast-forwarded to {ref}"
