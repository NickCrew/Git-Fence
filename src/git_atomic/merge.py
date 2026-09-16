"""Guarded fast-forward and explicit merge-commit operations."""

from __future__ import annotations

import re
from pathlib import Path
from typing import FrozenSet, Optional, Tuple

from .results import MergePreview
from .run import resolve_repo_root, run_git
from .safety import (
    _mutation_preflight,
    _native_operation_guard,
    guarded_git_mutation,
    mutation_guard,
    mutation_preflight,
    signal_safe_operation,
)
from .transaction import _unfinished_git_operation


_MERGE_OPERATIONS: FrozenSet[str] = frozenset({"merge"})
_NONINTERACTIVE_MERGE_ARGS = [
    "-c",
    "merge.autoStash=false",
    "-c",
    "commit.gpgSign=false",
    "-c",
    "rerere.autoupdate=false",
]
_FULL_OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


def _resolve_commit(ref: str, repo_root: Path) -> Tuple[Optional[str], Optional[str]]:
    code, output, error = run_git(
        ["rev-parse", "--verify", f"{ref}^{{commit}}"], repo_root
    )
    if code != 0:
        detail = (error or output).strip()
        return None, f"Cannot resolve merge ref '{ref}': {detail}"
    return output.strip(), None


def _validate_fast_forward(repo_root: Path, ref: str) -> Optional[str]:
    if ref.startswith("-"):
        return "Merge ref cannot start with '-'"
    target, error = _resolve_commit(ref, repo_root)
    if error or target is None:
        return error or f"Cannot resolve merge ref '{ref}'"
    code, _output, compare_error = run_git(
        ["merge-base", "--is-ancestor", "HEAD", target], repo_root
    )
    if code == 1:
        return f"Merge would not be a fast-forward: {ref}"
    if code != 0:
        return f"Failed to validate fast-forward: {compare_error.strip()}"
    return None


def _empty_preview(repo_root: Optional[Path], ref: str) -> MergePreview:
    return {
        "schema_version": 1,
        "operation": "merge",
        "outcome": "rejected",
        "repository_root": str(repo_root) if repo_root is not None else "",
        "ref": ref,
        "starting_head": "",
        "target_head": "",
        "merge_base": "",
        "action": "",
        "merge_tree": "",
        "conflicts": [],
        "blockers": [],
        "cleanup_complete": False,
    }


def _build_merge_preview(
    ref: str,
    repo_root: Path,
    *,
    ignore_transaction_lock: bool = False,
) -> Tuple[int, MergePreview]:
    preview = _empty_preview(repo_root, ref)
    blockers = preview["blockers"]
    _code, state = mutation_preflight(
        repo_root,
        require_clean=True,
        ignore_transaction_lock=ignore_transaction_lock,
    )
    blockers.extend(str(item) for item in state["blockers"])
    cleanup_markers = (
        "transaction lock",
        "recovery journal",
        "Git index lock",
        "unfinished Git",
        "unmerged paths",
        "failed to inspect",
    )
    preview["cleanup_complete"] = not any(
        marker in blocker for marker in cleanup_markers for blocker in blockers
    )

    head, head_error = _resolve_commit("HEAD", repo_root)
    if head_error or head is None:
        blockers.append(head_error or "Cannot resolve HEAD")
    else:
        preview["starting_head"] = head

    target, target_error = _resolve_commit(ref, repo_root)
    if target_error or target is None:
        blockers.append(target_error or "Cannot resolve merge ref")
    else:
        preview["target_head"] = target

    if blockers or head is None or target is None:
        return 1, preview

    code, output, error = run_git(["merge-base", "--all", head, target], repo_root)
    merge_bases = [line.strip() for line in output.splitlines() if line.strip()]
    if code != 0 or not merge_bases:
        blockers.append(
            f"HEAD and merge ref have no usable merge base: {(error or output).strip()}"
        )
        return 1, preview
    if len(merge_bases) != 1:
        blockers.append("HEAD and merge ref have multiple merge bases")
        return 1, preview
    preview["merge_base"] = merge_bases[0]
    preview["action"] = (
        "up_to_date"
        if head == target or preview["merge_base"] == target
        else "merge_commit"
    )

    code, output, error = run_git(
        [
            "merge-tree",
            "--write-tree",
            "--name-only",
            "--no-messages",
            "-z",
            head,
            target,
        ],
        repo_root,
    )
    fields = [field for field in output.split("\0") if field]
    if code not in (0, 1) or not fields or not _FULL_OBJECT_ID.fullmatch(fields[0]):
        blockers.append(
            "Failed to preview merge tree: "
            f"{(error or output or 'unexpected merge-tree output').strip()}"
        )
        return 1, preview
    if code == 0:
        preview["merge_tree"] = fields[0]
    else:
        preview["conflicts"] = fields[1:]
    preview["outcome"] = "ready"
    return 0, preview


def git_merge_preview(
    ref: str,
    *,
    cwd: Optional[Path] = None,
) -> Tuple[int, MergePreview]:
    """Describe an explicit merge commit without changing repository state."""
    ref = ref.strip()
    repo_root, error = resolve_repo_root(cwd)
    preview = _empty_preview(repo_root, ref)
    if error or repo_root is None:
        preview["blockers"].append(error or "Not a git repository")
        return 1, preview
    if not ref:
        preview["blockers"].append("Merge ref is required")
        return 1, preview
    if ref.startswith("-"):
        preview["blockers"].append("Merge ref cannot start with '-'")
        return 1, preview
    return _build_merge_preview(ref, repo_root)


def _preview_summary(preview: MergePreview) -> str:
    if preview["conflicts"]:
        return (
            "Merge ready with predicted conflicts in "
            f"{len(preview['conflicts'])} path(s): {preview['ref']}"
        )
    return (
        f"Merge ready: {preview['action'].replace('_', ' ')}; "
        f"tree {preview['merge_tree']}"
    )


@signal_safe_operation
def git_merge_no_ff(
    ref: str,
    *,
    expected_tree: Optional[str] = None,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Run an explicit, non-interactive merge commit under the shared lock."""
    ref = ref.strip()
    code, preview = git_merge_preview(ref, cwd=cwd)
    if code != 0:
        return 1, "; ".join(preview["blockers"])
    if expected_tree is not None and dry_run:
        return 1, "--expect-tree is only valid during execution"
    if expected_tree is not None:
        expected_tree = expected_tree.strip().lower()
        if not _FULL_OBJECT_ID.fullmatch(expected_tree):
            return 1, "--expect-tree requires a full Git tree object ID"
        if preview["conflicts"]:
            return 1, "--expect-tree cannot be used when conflicts are predicted"
        if expected_tree != preview["merge_tree"]:
            return 1, (
                "Merge tree changed after preview: expected "
                f"{expected_tree}, found {preview['merge_tree']}"
            )
    if dry_run:
        return 0, _preview_summary(preview)

    repo_root = Path(preview["repository_root"])
    with mutation_guard(repo_root, require_clean=True) as guard_error:
        if guard_error:
            return 1, guard_error
        code, locked_preview = _build_merge_preview(
            ref, repo_root, ignore_transaction_lock=True
        )
        if code != 0:
            return 1, "; ".join(locked_preview["blockers"])
        if (
            locked_preview["starting_head"] != preview["starting_head"]
            or locked_preview["target_head"] != preview["target_head"]
        ):
            return 1, "Merge inputs changed after preview; run the preview again"
        if expected_tree is not None and expected_tree != locked_preview["merge_tree"]:
            return 1, (
                "Merge tree changed after preview: expected "
                f"{expected_tree}, found {locked_preview['merge_tree']}"
            )
        args = [
            *_NONINTERACTIVE_MERGE_ARGS,
            "merge",
            "--no-ff",
            "--no-edit",
            "--no-autostash",
            "--no-gpg-sign",
            "--no-rerere-autoupdate",
            "--strategy=ort",
            "--",
            locked_preview["target_head"],
        ]
        code, output, merge_error = run_git(
            args,
            repo_root,
            env={"GIT_EDITOR": "true", "GIT_MERGE_AUTOEDIT": "no"},
        )

    if code != 0:
        detail = (merge_error or output or "native Git merge failed").strip()
        if _unfinished_git_operation(repo_root) in _MERGE_OPERATIONS:
            return 1, (
                f"Merge stopped: {detail}. Resolve conflicts and run "
                "'git atomic merge --continue', or run "
                "'git atomic merge --abort --confirm'."
            )
        return 1, f"Merge failed: {detail}"

    code, actual_tree, error = run_git(["rev-parse", "HEAD^{tree}"], repo_root)
    if code != 0:
        return 2, (
            "Merge completed but its tree could not be verified: "
            f"{(error or actual_tree).strip()}"
        )
    if actual_tree.strip() != locked_preview["merge_tree"]:
        return 2, (
            "Merge completed but the resulting tree did not match the locked preview: "
            f"expected {locked_preview['merge_tree']}, found {actual_tree.strip()}"
        )
    return 0, output.strip() or f"Merged {ref} with an explicit merge commit"


@signal_safe_operation
def git_merge_continue(*, cwd: Optional[Path] = None) -> Tuple[int, str]:
    """Continue an active merge after conflicts have been resolved."""
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"
    if _unfinished_git_operation(repo_root) not in _MERGE_OPERATIONS:
        return 1, "No merge is in progress"
    with _native_operation_guard(
        repo_root, allowed_operations=_MERGE_OPERATIONS
    ) as guard_error:
        if guard_error:
            return 1, guard_error
        if _unfinished_git_operation(repo_root) not in _MERGE_OPERATIONS:
            return 1, "Merge state changed before continuation"
        args = [
            *_NONINTERACTIVE_MERGE_ARGS,
            "-c",
            "core.editor=true",
            "merge",
            "--continue",
        ]
        code, output, merge_error = run_git(
            args,
            repo_root,
            env={"GIT_EDITOR": "true", "GIT_MERGE_AUTOEDIT": "no"},
        )
    if code != 0:
        detail = (merge_error or output or "native Git merge failed").strip()
        return 1, f"Merge continue failed: {detail}"
    return 0, output.strip() or "Merge continued"


@signal_safe_operation
def git_merge_abort(
    *,
    confirm: bool = False,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Abort an active merge after explicit confirmation."""
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"
    if _unfinished_git_operation(repo_root) not in _MERGE_OPERATIONS:
        return 1, "No merge is in progress"
    code, state = _mutation_preflight(
        repo_root,
        allowed_unfinished_operations=_MERGE_OPERATIONS,
        allow_unmerged_paths=True,
    )
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])
    if dry_run:
        return 0, "Merge abort ready"
    if not confirm:
        return 1, "Merge abort requires --confirm"
    with _native_operation_guard(
        repo_root,
        allowed_operations=_MERGE_OPERATIONS,
        allow_unmerged_paths=True,
    ) as guard_error:
        if guard_error:
            return 1, guard_error
        if _unfinished_git_operation(repo_root) not in _MERGE_OPERATIONS:
            return 1, "Merge state changed before abort"
        code, output, merge_error = run_git(["merge", "--abort"], repo_root)
    if code != 0:
        detail = (merge_error or output or "native Git merge abort failed").strip()
        return 1, f"Merge abort failed: {detail}"
    return 0, output.strip() or "Merge aborted"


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
