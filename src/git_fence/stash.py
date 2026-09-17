"""Safe git stash operations.

Defaults to ``apply`` over ``pop`` (keeps the stash entry).
``drop`` requires an explicit ``confirm=True`` to prevent accidental loss.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import List, Optional, Tuple

from .results import StashEntry
from .run import resolve_repo_root, run_git
from .safety import guarded_git_mutation, mutation_preflight, signal_safe_operation


@signal_safe_operation
def git_stash_save(
    message: Optional[str] = None,
    *,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Stash current changes with an optional message."""
    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, err or "Not a git repository"

    code, state = mutation_preflight(repo_root)
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])
    if dry_run:
        code, output, status_error = run_git(
            ["status", "--porcelain"],
            repo_root,
            env={"GIT_OPTIONAL_LOCKS": "0"},
        )
        if code != 0:
            return 1, f"Failed to inspect changes: {(status_error or output).strip()}"
        if not output.strip():
            return 0, "No local changes to stash"
        return 0, "Stash save ready"

    args: List[str] = ["stash", "push"]
    if message:
        args.extend(["-m", message])

    code, out, stash_err = guarded_git_mutation(args, repo_root)
    if code != 0:
        detail = (stash_err or out or "").strip()
        return 1, f"Stash failed: {detail}"

    result = (out or "").strip()
    if "No local changes" in result:
        return 0, "No local changes to stash"
    return 0, result or "Changes stashed"


@signal_safe_operation
def git_stash_apply(
    index: int = 0,
    *,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Apply stash entry at *index* (keeps the stash)."""
    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, err or "Not a git repository"

    if index < 0:
        return 1, "Stash index cannot be negative"
    ref = f"stash@{{{index}}}"
    code, out, apply_err = run_git(["rev-parse", "--verify", ref], repo_root)
    if code != 0:
        return 1, f"Stash does not exist: {ref}"
    code, state = mutation_preflight(repo_root)
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])
    if dry_run:
        return 0, f"Stash apply ready: {ref}"
    code, out, apply_err = guarded_git_mutation(["stash", "apply", ref], repo_root)
    if code != 0:
        detail = (apply_err or out or "").strip()
        return 1, f"Stash apply failed: {detail}"

    return 0, f"Applied {ref}"


def git_stash_list(*, cwd: Optional[Path] = None) -> Tuple[int, str]:
    """List all stash entries."""
    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, err or "Not a git repository"

    work_cwd = cwd or repo_root
    code, out, list_err = run_git(["stash", "list"], work_cwd)
    if code != 0:
        detail = (list_err or out or "").strip()
        return 1, f"Stash list failed: {detail}"

    result = out.strip()
    if not result:
        return 0, "No stash entries"
    return 0, result


def git_stash_entries(
    *, cwd: Optional[Path] = None
) -> Tuple[int, List[StashEntry], str]:
    """Return structured stash entries and an error message when unsuccessful."""
    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, [], err or "Not a git repository"

    code, out, list_err = run_git(
        ["stash", "list", "--format=%gd%x00%H%x00%gs"], repo_root
    )
    if code != 0:
        detail = (list_err or out or "").strip()
        return 1, [], f"Stash list failed: {detail}"

    entries: List[StashEntry] = []
    for line in out.splitlines():
        parts = line.split("\0", 2)
        if len(parts) != 3:
            return 1, [], "Stash list returned an unsupported record"
        ref, oid, subject = parts
        match = re.fullmatch(r"stash@\{(\d+)\}", ref)
        if match is None:
            return 1, [], f"Stash list returned an unsupported ref: {ref}"
        entries.append(
            {
                "index": int(match.group(1)),
                "ref": ref,
                "oid": oid,
                "subject": subject,
            }
        )
    return 0, entries, ""


@signal_safe_operation
def git_stash_drop(
    index: int = 0,
    *,
    confirm: bool = False,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Drop stash entry at *index*.

    Requires ``confirm=True`` as a safety gate to prevent accidental loss.
    """
    if not confirm and not dry_run:
        return 1, "Use --confirm to drop stash entries"

    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, err or "Not a git repository"

    if index < 0:
        return 1, "Stash index cannot be negative"
    ref = f"stash@{{{index}}}"
    code, out, drop_err = run_git(["rev-parse", "--verify", ref], repo_root)
    if code != 0:
        return 1, f"Stash does not exist: {ref}"
    code, state = mutation_preflight(repo_root)
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])
    if dry_run:
        return 0, f"Stash drop ready: {ref}"
    code, out, drop_err = guarded_git_mutation(["stash", "drop", ref], repo_root)
    if code != 0:
        detail = (drop_err or out or "").strip()
        return 1, f"Stash drop failed: {detail}"

    return 0, f"Dropped {ref}"
