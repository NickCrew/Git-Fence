"""Guarded, non-interactive Git rebase operations."""

from __future__ import annotations

from pathlib import Path
from typing import FrozenSet, List, Optional, Tuple

from .results import RebasePreview
from .run import (
    get_current_branch,
    is_protected_branch,
    protected_branch_patterns,
    resolve_repo_root,
    run_git,
)
from .safety import (
    _mutation_preflight,
    _rebase_mutation_guard,
    mutation_guard,
    mutation_preflight,
    signal_safe_operation,
)
from .transaction import _unfinished_git_operation


_REBASE_OPERATIONS: FrozenSet[str] = frozenset(
    {"rebase", "rebase (apply backend)"}
)
_NONINTERACTIVE_REBASE_ARGS = [
    "-c",
    "rebase.autoStash=false",
    "-c",
    "rebase.updateRefs=false",
    "-c",
    "commit.gpgSign=false",
    "-c",
    "rerere.autoupdate=false",
]


def _empty_preview(repo_root: Optional[Path], upstream: str) -> RebasePreview:
    return {
        "schema_version": 1,
        "operation": "rebase",
        "outcome": "rejected",
        "repository_root": str(repo_root) if repo_root is not None else "",
        "branch": "",
        "upstream": upstream,
        "starting_head": "",
        "upstream_head": "",
        "merge_base": "",
        "action": "",
        "commits_to_replay": [],
        "published_commits": [],
        "blockers": [],
        "cleanup_complete": False,
    }


def _resolve_commit(ref: str, repo_root: Path) -> Tuple[Optional[str], Optional[str]]:
    code, output, error = run_git(
        ["rev-parse", "--verify", f"{ref}^{{commit}}"], repo_root
    )
    if code != 0:
        detail = (error or output).strip()
        return None, f"Cannot resolve rebase upstream '{ref}': {detail}"
    return output.strip(), None


def _is_ancestor(
    ancestor: str, descendant: str, repo_root: Path
) -> Tuple[Optional[bool], Optional[str]]:
    code, output, error = run_git(
        ["merge-base", "--is-ancestor", ancestor, descendant], repo_root
    )
    if code == 0:
        return True, None
    if code == 1:
        return False, None
    return None, (error or output or "failed to compare commits").strip()


def _published_commits(
    commits: List[str], repo_root: Path
) -> Tuple[List[str], Optional[str]]:
    published: List[str] = []
    for commit in commits:
        code, output, error = run_git(
            [
                "for-each-ref",
                "--format=%(refname)",
                f"--contains={commit}",
                "refs/remotes",
            ],
            repo_root,
        )
        if code != 0:
            return published, (
                "Failed to inspect local remote-tracking refs: "
                f"{(error or output).strip()}"
            )
        if output.strip():
            published.append(commit)
    return published, None


def _build_rebase_preview(
    upstream: str,
    repo_root: Path,
    *,
    ignore_transaction_lock: bool = False,
) -> Tuple[int, RebasePreview]:
    preview = _empty_preview(repo_root, upstream)
    blockers: List[str] = preview["blockers"]

    code, state = mutation_preflight(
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

    branch = get_current_branch(repo_root)
    if not branch:
        blockers.append("Cannot rebase a detached HEAD")
    else:
        preview["branch"] = branch
        if is_protected_branch(branch, protected_branch_patterns(repo_root)):
            blockers.append(f"Refusing to rebase protected branch: {branch}")

    head, head_error = _resolve_commit("HEAD", repo_root)
    if head_error or head is None:
        blockers.append(head_error or "Cannot resolve HEAD")
    else:
        preview["starting_head"] = head

    upstream_head, upstream_error = _resolve_commit(upstream, repo_root)
    if upstream_error or upstream_head is None:
        blockers.append(upstream_error or "Cannot resolve rebase upstream")
    else:
        preview["upstream_head"] = upstream_head

    if blockers or head is None or upstream_head is None:
        return 1, preview

    code, output, error = run_git(
        ["merge-base", "--all", head, upstream_head], repo_root
    )
    merge_bases = [line.strip() for line in output.splitlines() if line.strip()]
    if code != 0 or not merge_bases:
        blockers.append(
            f"HEAD and upstream have no usable merge base: {(error or output).strip()}"
        )
        return 1, preview
    if len(merge_bases) != 1:
        blockers.append("HEAD and upstream have multiple merge bases")
        return 1, preview
    preview["merge_base"] = merge_bases[0]

    head_is_ancestor, compare_error = _is_ancestor(head, upstream_head, repo_root)
    if compare_error:
        blockers.append(f"Failed to compare HEAD and upstream: {compare_error}")
        return 1, preview
    upstream_is_ancestor, compare_error = _is_ancestor(
        upstream_head, head, repo_root
    )
    if compare_error:
        blockers.append(f"Failed to compare upstream and HEAD: {compare_error}")
        return 1, preview

    if head == upstream_head:
        preview["action"] = "up_to_date"
    elif head_is_ancestor:
        preview["action"] = "fast_forward"
    elif upstream_is_ancestor:
        preview["action"] = "up_to_date"
    else:
        preview["action"] = "rewrite"
        code, output, error = run_git(
            [
                "rev-list",
                "--reverse",
                "--cherry-pick",
                "--right-only",
                f"{upstream_head}...{head}",
            ],
            repo_root,
        )
        if code != 0:
            blockers.append(
                f"Failed to enumerate commits to replay: {(error or output).strip()}"
            )
            return 1, preview
        commits = [line.strip() for line in output.splitlines() if line.strip()]
        preview["commits_to_replay"] = commits

        code, output, error = run_git(
            ["rev-list", "--merges", f"{upstream_head}..{head}"], repo_root
        )
        if code != 0:
            blockers.append(
                f"Failed to inspect merge commits: {(error or output).strip()}"
            )
            return 1, preview
        if output.strip():
            blockers.append(
                "Rebase would rewrite merge commits; --rebase-merges is not supported"
            )
            return 1, preview
        published, published_error = _published_commits(commits, repo_root)
        if published_error:
            blockers.append(published_error)
            return 1, preview
        preview["published_commits"] = published

    preview["outcome"] = "ready"
    return 0, preview


def git_rebase_preview(
    upstream: str,
    *,
    cwd: Optional[Path] = None,
) -> Tuple[int, RebasePreview]:
    """Describe a deterministic, non-interactive rebase without mutation."""
    upstream = upstream.strip()
    repo_root, error = resolve_repo_root(cwd)
    preview = _empty_preview(repo_root, upstream)
    if error or repo_root is None:
        preview["blockers"].append(error or "Not a git repository")
        return 1, preview
    if not upstream:
        preview["blockers"].append("Rebase upstream is required")
        return 1, preview
    if upstream.startswith("-"):
        preview["blockers"].append("Rebase upstream cannot start with '-'")
        return 1, preview
    return _build_rebase_preview(upstream, repo_root)


def _preview_summary(preview: RebasePreview) -> str:
    action = preview["action"].replace("_", " ")
    count = len(preview["commits_to_replay"])
    published = len(preview["published_commits"])
    detail = f"{count} commit(s) to replay"
    if published:
        detail += f", {published} already published"
    return f"Rebase ready: {action}; {detail} onto {preview['upstream']}"


@signal_safe_operation
def git_rebase_start(
    upstream: str,
    *,
    allow_rewrite_published: bool = False,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Start a guarded, non-interactive rebase of the current branch."""
    upstream = upstream.strip()
    code, preview = git_rebase_preview(upstream, cwd=cwd)
    if code != 0:
        return 1, "; ".join(preview["blockers"])
    if preview["published_commits"] and not allow_rewrite_published:
        return 1, (
            "Rebase would rewrite commits reachable from local remote-tracking refs; "
            "use --confirm-rewrite-published after inspecting the preview"
        )
    if dry_run:
        return 0, _preview_summary(preview)

    repo_root = Path(preview["repository_root"])
    with mutation_guard(repo_root, require_clean=True) as guard_error:
        if guard_error:
            return 1, guard_error
        code, locked_preview = _build_rebase_preview(
            upstream, repo_root, ignore_transaction_lock=True
        )
        if code != 0:
            return 1, "; ".join(locked_preview["blockers"])
        if (
            locked_preview["published_commits"]
            and not allow_rewrite_published
        ):
            return 1, (
                "Rebase would rewrite commits reachable from local "
                "remote-tracking refs; "
                "use --confirm-rewrite-published after inspecting the preview"
            )
        args = [
            *_NONINTERACTIVE_REBASE_ARGS,
            "rebase",
            "--no-autostash",
            "--no-update-refs",
            "--no-fork-point",
            "--no-gpg-sign",
            "--no-rerere-autoupdate",
            locked_preview["upstream_head"],
        ]
        code, output, rebase_error = run_git(args, repo_root)

    if code != 0:
        detail = (rebase_error or output or "native Git rebase failed").strip()
        if _unfinished_git_operation(repo_root) in _REBASE_OPERATIONS:
            return 1, (
                f"Rebase stopped: {detail}. Resolve conflicts and run "
                "'git atomic rebase --continue', or run "
                "'git atomic rebase --abort --confirm'."
            )
        return 1, f"Rebase failed: {detail}"
    return 0, output.strip() or f"Rebased current branch onto {upstream}"


@signal_safe_operation
def git_rebase_continue(*, cwd: Optional[Path] = None) -> Tuple[int, str]:
    """Continue an active rebase after conflicts have been resolved."""
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"
    if _unfinished_git_operation(repo_root) not in _REBASE_OPERATIONS:
        return 1, "No rebase is in progress"

    with _rebase_mutation_guard(
        repo_root,
        rebase_operations=_REBASE_OPERATIONS,
    ) as guard_error:
        if guard_error:
            return 1, guard_error
        if _unfinished_git_operation(repo_root) not in _REBASE_OPERATIONS:
            return 1, "Rebase state changed before continuation"
        args = [
            *_NONINTERACTIVE_REBASE_ARGS,
            "-c",
            "core.editor=true",
            "rebase",
            "--continue",
        ]
        code, output, rebase_error = run_git(args, repo_root)

    if code != 0:
        detail = (rebase_error or output or "native Git rebase failed").strip()
        return 1, f"Rebase continue failed: {detail}"
    return 0, output.strip() or "Rebase continued"


@signal_safe_operation
def git_rebase_abort(
    *,
    confirm: bool = False,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Abort an active rebase after explicit confirmation."""
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"
    if _unfinished_git_operation(repo_root) not in _REBASE_OPERATIONS:
        return 1, "No rebase is in progress"

    code, state = _mutation_preflight(
        repo_root,
        allowed_unfinished_operations=_REBASE_OPERATIONS,
        allow_unmerged_paths=True,
    )
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])
    if dry_run:
        return 0, "Rebase abort ready"
    if not confirm:
        return 1, "Rebase abort requires --confirm"

    with _rebase_mutation_guard(
        repo_root,
        rebase_operations=_REBASE_OPERATIONS,
        allow_unmerged_paths=True,
    ) as guard_error:
        if guard_error:
            return 1, guard_error
        if _unfinished_git_operation(repo_root) not in _REBASE_OPERATIONS:
            return 1, "Rebase state changed before abort"
        code, output, rebase_error = run_git(["rebase", "--abort"], repo_root)

    if code != 0:
        detail = (rebase_error or output or "native Git rebase abort failed").strip()
        return 1, f"Rebase abort failed: {detail}"
    return 0, output.strip() or "Rebase aborted"
