"""Standalone ``git-atomic`` command-line interface.

This module depends only on the sibling Git package and the Python standard
library. The same source is packaged independently by ``packages/git-atomic``.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .branch import git_branch_create, git_branch_switch
from .commit import git_commit
from .diagnostics import (
    break_cortex_lock,
    lock_status,
    recover_cortex_transaction,
    repository_status,
    transaction_dry_run,
)
from .fetch import git_fetch
from .merge import git_merge_ff_only
from .patch import git_patch
from .push import git_push
from .run import resolve_repo_root
from .stash import git_stash_apply, git_stash_drop, git_stash_list, git_stash_save
from .worktree import (
    worktree_add,
    worktree_clear_base_dir,
    worktree_get_base_dir,
    worktree_list,
    worktree_prune,
    worktree_remove,
    worktree_set_base_dir,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the dependency-free standalone parser."""
    parser = argparse.ArgumentParser(prog="git-atomic")
    try:
        version = importlib.metadata.version("git-atomic")
    except importlib.metadata.PackageNotFoundError:
        version = "unknown"
    parser.add_argument("-C", "--repo", type=Path, help="Run as if started in PATH")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version}")
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status", help="Inspect repository transaction state")
    status.add_argument("--json", action="store_true")

    commit = sub.add_parser("commit", help="Commit complete intended files")
    commit.add_argument("message")
    commit.add_argument("files", nargs="+")
    commit.add_argument("--dry-run", action="store_true")
    commit.add_argument("--json", action="store_true")

    patch = sub.add_parser("patch", help="Commit intended patch hunks")
    patch.add_argument("message")
    patch.add_argument("files", nargs="+")
    patch.add_argument("--diff", action="append", required=True, dest="diff_files")
    patch.add_argument("--dry-run", action="store_true")
    patch.add_argument("--json", action="store_true")

    push = sub.add_parser("push", help="Push with protected-branch checks")
    push.add_argument("remote", nargs="?")
    push.add_argument("branch", nargs="?")
    push.add_argument(
        "--force",
        action="store_true",
        help="Rejected; use --force-with-lease",
    )
    push.add_argument("--force-with-lease", action="store_true")
    push.add_argument("-u", "--set-upstream", action="store_true")
    push.add_argument("--dry-run", action="store_true")
    push.add_argument("--json", action="store_true")

    fetch = sub.add_parser("fetch", help="Fetch under the shared transaction lock")
    fetch.add_argument("remote", nargs="?")
    fetch.add_argument("refspec", nargs="?")
    fetch.add_argument("--prune", action="store_true")
    fetch.add_argument("--dry-run", action="store_true")
    fetch.add_argument("--json", action="store_true")

    merge = sub.add_parser("merge", help="Fast-forward a clean working tree")
    merge.add_argument("ref")
    merge.add_argument("--ff-only", action="store_true", default=True)
    merge.add_argument("--dry-run", action="store_true")
    merge.add_argument("--json", action="store_true")

    stash = sub.add_parser("stash", help="Safe stash operations")
    stash_sub = stash.add_subparsers(dest="stash_command", required=True)
    stash_save = stash_sub.add_parser("save")
    stash_save.add_argument("message", nargs="?")
    stash_save.add_argument("--dry-run", action="store_true")
    stash_save.add_argument("--json", action="store_true")
    stash_apply = stash_sub.add_parser("apply")
    stash_apply.add_argument("index", nargs="?", type=int, default=0)
    stash_apply.add_argument("--dry-run", action="store_true")
    stash_apply.add_argument("--json", action="store_true")
    stash_list = stash_sub.add_parser("list")
    stash_list.add_argument("--json", action="store_true")
    stash_drop = stash_sub.add_parser("drop")
    stash_drop.add_argument("index", nargs="?", type=int, default=0)
    stash_drop.add_argument("--confirm", action="store_true")
    stash_drop.add_argument("--dry-run", action="store_true")
    stash_drop.add_argument("--json", action="store_true")

    branch = sub.add_parser("branch", help="Safe branch operations")
    branch_sub = branch.add_subparsers(dest="branch_command", required=True)
    branch_create = branch_sub.add_parser("create")
    branch_create.add_argument("name")
    branch_create.add_argument("--from", dest="from_ref")
    branch_create.add_argument("--dry-run", action="store_true")
    branch_create.add_argument("--json", action="store_true")
    branch_switch = branch_sub.add_parser("switch")
    branch_switch.add_argument("name")
    branch_switch.add_argument("--dry-run", action="store_true")
    branch_switch.add_argument("--json", action="store_true")

    worktree = sub.add_parser("worktree", help="Ordinary Git worktree operations")
    worktree_sub = worktree.add_subparsers(dest="worktree_command", required=True)
    worktree_list_parser = worktree_sub.add_parser("list")
    worktree_list_parser.add_argument("--json", action="store_true")
    worktree_add_parser = worktree_sub.add_parser("add")
    worktree_add_parser.add_argument("branch")
    worktree_add_parser.add_argument("--path")
    worktree_add_parser.add_argument("--base")
    worktree_add_parser.add_argument("--force", action="store_true")
    worktree_add_parser.add_argument("--dry-run", action="store_true")
    worktree_add_parser.add_argument("--json", action="store_true")
    worktree_remove_parser = worktree_sub.add_parser("remove")
    worktree_remove_parser.add_argument("target")
    worktree_remove_parser.add_argument("--force", action="store_true")
    worktree_remove_parser.add_argument("--confirm", action="store_true")
    worktree_remove_parser.add_argument("--dry-run", action="store_true")
    worktree_remove_parser.add_argument("--json", action="store_true")
    worktree_prune_parser = worktree_sub.add_parser("prune")
    worktree_prune_parser.add_argument("--dry-run", action="store_true")
    worktree_prune_parser.add_argument("--verbose", action="store_true")
    worktree_prune_parser.add_argument("--json", action="store_true")
    worktree_dir_parser = worktree_sub.add_parser("dir")
    worktree_dir_target = worktree_dir_parser.add_mutually_exclusive_group()
    worktree_dir_target.add_argument("path", nargs="?")
    worktree_dir_target.add_argument("--clear", action="store_true")
    worktree_dir_parser.add_argument("--dry-run", action="store_true")
    worktree_dir_parser.add_argument("--json", action="store_true")

    lock = sub.add_parser("lock", help="Inspect and recover transaction locks")
    lock_sub = lock.add_subparsers(dest="lock_command", required=True)
    lock_status_parser = lock_sub.add_parser("status")
    lock_status_parser.add_argument("--json", action="store_true")
    lock_break = lock_sub.add_parser("break")
    lock_break.add_argument("--confirm", action="store_true")
    lock_break.add_argument("--dry-run", action="store_true")
    lock_break.add_argument("--json", action="store_true")
    lock_recover = lock_sub.add_parser("recover")
    lock_recover.add_argument("--confirm", action="store_true")
    lock_recover.add_argument("--dry-run", action="store_true")
    lock_recover.add_argument("--json", action="store_true")
    return parser


def _emit(code: int, message: str) -> int:
    stream = sys.stdout if code == 0 else sys.stderr
    stream.write(message + "\n")
    return code


def _emit_json(code: int, value: Any) -> int:
    sys.stdout.write(json.dumps(value, indent=2, sort_keys=True) + "\n")
    return code


def _read_diffs(paths: List[str]) -> tuple[Optional[str], Optional[str]]:
    parts: List[str] = []
    for raw in paths:
        if raw == "-":
            if sys.stdin.isatty():
                return None, "--diff - requires piped input"
            parts.append(sys.stdin.read())
            continue
        try:
            parts.append(Path(raw).read_text(encoding="utf-8"))
        except OSError as exc:
            return None, f"Cannot read diff file: {exc}"
    return "\n".join(parts), None


def _repository(cwd: Path) -> tuple[Optional[Path], Optional[str]]:
    return resolve_repo_root(cwd)


def _operation_json(
    operation: str,
    code: int,
    message: str,
    *,
    cwd: Path,
    dry_run: bool = False,
    starting_head: str = "",
) -> Dict[str, Any]:
    repo_root, _error = _repository(cwd)
    status: Dict[str, Any] = {}
    if repo_root is not None:
        _status_code, status = repository_status(repo_root)
    return {
        "schema_version": 1,
        "operation": operation,
        "repository_root": str(repo_root) if repo_root is not None else "",
        "outcome": (
            "ready"
            if code == 0 and dry_run
            else "succeeded" if code == 0 else "rejected"
        ),
        "exit_code": code,
        "message": message,
        "starting_head": starting_head,
        "ending_head": str(status.get("head", "")),
        "cleanup_complete": bool(status.get("cleanup_complete", False)),
    }


def _emit_operation(
    operation: str,
    result: tuple[int, str],
    *,
    cwd: Path,
    as_json: bool,
    dry_run: bool = False,
    starting_head: str = "",
) -> int:
    code, message = result
    if as_json:
        return _emit_json(
            code,
            _operation_json(
                operation,
                code,
                message,
                cwd=cwd,
                dry_run=dry_run,
                starting_head=starting_head,
            ),
        )
    return _emit(code, message)


def _mutation_json(
    operation: str,
    files: List[str],
    code: int,
    message: str,
    *,
    starting_head: str,
    repo_root: Path,
) -> Any:
    _status_code, status = repository_status(repo_root)
    recovery = status.get("recovery", {})
    artifacts = []
    if recovery.get("present"):
        artifacts = [
            item
            for item in (
                recovery.get("path"),
                recovery.get("prepared_index"),
                recovery.get("reconcile_index"),
            )
            if item
        ]
    return {
        "schema_version": 1,
        "operation": operation,
        "repository_root": str(repo_root),
        "active_index": status.get("active_index", ""),
        "starting_head": starting_head,
        "ending_head": status.get("head", ""),
        "intended_paths": files,
        "outcome": (
            "committed"
            if code == 0
            else "recovery_required" if code == 2 else "rolled_back"
        ),
        "exit_code": code,
        "message": message,
        "cleanup_complete": status.get("cleanup_complete", False),
        "recovery_artifacts": artifacts,
    }


def main(argv: Optional[List[str]] = None) -> int:
    """Run the standalone CLI."""
    args = build_parser().parse_args(argv)
    command = args.command
    cwd = args.repo.resolve() if args.repo else Path.cwd()
    if command == "commit":
        if args.dry_run:
            repo, err = _repository(cwd)
            if err or repo is None:
                return _emit_operation(
                    "commit",
                    (1, err or "Not a git repository"),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=True,
                )
            code, result = transaction_dry_run(
                "commit", args.files, repo_root=repo, cwd=cwd
            )
            return (
                _emit_json(code, result)
                if args.json
                else _emit(
                    code,
                    "Dry run ready" if code == 0 else "; ".join(result["blockers"]),
                )
            )
        repo, err = _repository(cwd)
        if err or repo is None:
            return _emit_operation(
                "commit",
                (1, err or "Not a git repository"),
                cwd=cwd,
                as_json=args.json,
            )
        _status_code, before = repository_status(repo)
        code, message = git_commit(args.message, args.files, cwd=cwd)
        if args.json:
            return _emit_json(
                code,
                _mutation_json(
                    "commit",
                    args.files,
                    code,
                    message,
                    starting_head=str(before.get("head", "")),
                    repo_root=repo,
                ),
            )
        return _emit(code, message)
    if command == "patch":
        if args.dry_run:
            repo, err = _repository(cwd)
            if err or repo is None:
                return _emit_operation(
                    "patch",
                    (1, err or "Not a git repository"),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=True,
                )
            content, diff_err = _read_diffs(args.diff_files)
            if diff_err or content is None:
                return _emit_operation(
                    "patch",
                    (1, diff_err or "Patch input is unavailable"),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=True,
                )
            code, result = transaction_dry_run(
                "patch",
                args.files,
                repo_root=repo,
                cwd=cwd,
                diff_content=content,
            )
            return (
                _emit_json(code, result)
                if args.json
                else _emit(
                    code,
                    "Dry run ready" if code == 0 else "; ".join(result["blockers"]),
                )
            )
        content, err = _read_diffs(args.diff_files)
        if err or content is None:
            return _emit_operation(
                "patch",
                (1, err or "Patch input is unavailable"),
                cwd=cwd,
                as_json=args.json,
            )
        repo, repo_err = _repository(cwd)
        if repo_err or repo is None:
            return _emit_operation(
                "patch",
                (1, repo_err or "Not a git repository"),
                cwd=cwd,
                as_json=args.json,
            )
        _status_code, before = repository_status(repo)
        code, message = git_patch(args.message, args.files, content, cwd=cwd)
        if args.json:
            return _emit_json(
                code,
                _mutation_json(
                    "patch",
                    args.files,
                    code,
                    message,
                    starting_head=str(before.get("head", "")),
                    repo_root=repo,
                ),
            )
        return _emit(code, message)
    if command == "push":
        return _emit_operation(
            "push",
            git_push(
                args.remote,
                args.branch,
                force=args.force,
                force_with_lease=args.force_with_lease,
                set_upstream=args.set_upstream,
                dry_run=args.dry_run,
                cwd=cwd,
            ),
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    if command == "fetch":
        return _emit_operation(
            "fetch",
            git_fetch(
                args.remote,
                args.refspec,
                prune=args.prune,
                dry_run=args.dry_run,
                cwd=cwd,
            ),
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    if command == "merge":
        repo, _error = _repository(cwd)
        starting_head = ""
        if repo is not None:
            _status_code, before = repository_status(repo)
            starting_head = str(before.get("head", ""))
        return _emit_operation(
            "merge",
            git_merge_ff_only(args.ref, dry_run=args.dry_run, cwd=cwd),
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
            starting_head=starting_head,
        )
    if command == "stash":
        if args.stash_command == "save":
            result = git_stash_save(args.message, dry_run=args.dry_run, cwd=cwd)
            operation = "stash.save"
        if args.stash_command == "apply":
            result = git_stash_apply(args.index, dry_run=args.dry_run, cwd=cwd)
            operation = "stash.apply"
        if args.stash_command == "list":
            return _emit_operation(
                "stash.list",
                git_stash_list(cwd=cwd),
                cwd=cwd,
                as_json=args.json,
            )
        if args.stash_command == "drop":
            result = git_stash_drop(
                args.index,
                confirm=args.confirm,
                dry_run=args.dry_run,
                cwd=cwd,
            )
            operation = "stash.drop"
        return _emit_operation(
            operation,
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    if command == "branch":
        if args.branch_command == "create":
            result = git_branch_create(
                args.name,
                from_ref=args.from_ref,
                dry_run=args.dry_run,
                cwd=cwd,
            )
            operation = "branch.create"
        else:
            result = git_branch_switch(args.name, dry_run=args.dry_run, cwd=cwd)
            operation = "branch.switch"
        return _emit_operation(
            operation,
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    if command == "worktree":
        if args.worktree_command == "list":
            return _emit_operation(
                "worktree.list",
                worktree_list(cwd=cwd),
                cwd=cwd,
                as_json=args.json,
            )
        if args.worktree_command == "add":
            result = worktree_add(
                args.branch,
                path=args.path,
                base=args.base,
                force=args.force,
                dry_run=args.dry_run,
                cwd=cwd,
            )
            operation = "worktree.add"
        elif args.worktree_command == "remove":
            result = worktree_remove(
                args.target,
                force=args.force,
                confirm=args.confirm,
                dry_run=args.dry_run,
                cwd=cwd,
            )
            operation = "worktree.remove"
        elif args.worktree_command == "prune":
            result = worktree_prune(
                dry_run=args.dry_run, verbose=args.verbose, cwd=cwd
            )
            operation = "worktree.prune"
        elif args.clear:
            result = worktree_clear_base_dir(dry_run=args.dry_run, cwd=cwd)
            operation = "worktree.dir.clear"
        elif args.path:
            result = worktree_set_base_dir(
                args.path, dry_run=args.dry_run, cwd=cwd
            )
            operation = "worktree.dir.set"
        else:
            base_dir, source, dir_err = worktree_get_base_dir(cwd=cwd)
            result = (
                (1, dir_err)
                if dir_err
                else (0, f"{base_dir} ({source})")
            )
            operation = "worktree.dir.get"
        return _emit_operation(
            operation,
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )

    repo, err = _repository(cwd)
    if err or repo is None:
        if getattr(args, "json", False):
            return _emit_json(
                1,
                _operation_json(
                    command,
                    1,
                    err or "Not a git repository",
                    cwd=cwd,
                ),
            )
        return _emit(1, err or "Not a git repository")
    if command == "status":
        code, result = repository_status(repo)
        if args.json:
            return _emit_json(code, result)
        ahead = result.get("ahead")
        behind = result.get("behind")
        divergence = (
            f"ahead {ahead}, behind {behind}"
            if ahead is not None and behind is not None
            else "unavailable"
        )
        return _emit(
            code,
            "\n".join(
                [
                    f"HEAD: {result.get('head') or '(unborn)'}",
                    f"Branch: {result.get('head_ref') or '(detached)'}",
                    f"Upstream: {result.get('upstream') or '(none)'}",
                    f"Divergence: {divergence}",
                    "Working tree changes: "
                    f"{result.get('working_tree_change_count', 0)}",
                    f"Staged changes: {result.get('staged_change_count', 0)}",
                    f"Transaction lock: {'present' if result['lock']['present'] else 'absent'}",
                    "Recovery journal: "
                    f"{'present' if result['recovery']['present'] else 'absent'}",
                    f"Cleanup: {'complete' if result.get('cleanup_complete') else 'required'}",
                    f"Next action: {result.get('recommended_action', 'none')}",
                ]
            ),
        )
    if args.lock_command == "status":
        code, result = lock_status(repo)
        return (
            _emit_json(code, result)
            if args.json
            else _emit(
                code,
                f"transaction lock {'present' if result['lock']['present'] else 'absent'}; "
                f"Git index lock "
                f"{'present' if result['git_index_lock']['present'] else 'absent'}",
            )
        )
    if args.lock_command == "break":
        if args.dry_run:
            code, status = lock_status(repo)
            if code == 0 and status["recovery"]["present"]:
                result = (1, "Recovery journal is present; use lock recover")
            elif code == 0 and status["lock"]["present"]:
                lock = status["lock"]
                if not lock.get("valid"):
                    result = (1, "Transaction lock metadata is invalid")
                elif lock.get("owner_liveness") != "dead":
                    result = (
                        1,
                        "Transaction lock owner is not confirmed dead",
                    )
                else:
                    result = (0, "Lock break dry run ready")
            else:
                result = (code, "No transaction lock is present")
        else:
            result = break_cortex_lock(repo, confirm=args.confirm)
        return _emit_operation(
            "lock.break",
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    if args.dry_run:
        code, message = recover_cortex_transaction(repo, confirm=False)
        if code == 2 and "confirmation required" in message.lower():
            result = (
                0,
                message.replace(
                    "Recovery confirmation required", "Recovery dry run ready"
                ),
            )
        elif code == 0:
            result = (0, message)
        else:
            result = (1, message)
    else:
        result = recover_cortex_transaction(repo, confirm=args.confirm)
    return _emit_operation(
        "lock.recover",
        result,
        cwd=cwd,
        as_json=args.json,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    raise SystemExit(main())
