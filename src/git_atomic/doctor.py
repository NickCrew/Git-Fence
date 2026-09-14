"""Read-only environment and repository diagnostics for the CLI."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .diagnostics import repository_status
from .run import protected_branch_patterns, resolve_repo_root, run_git
from .worktree import worktree_discover, worktree_get_base_dir

DOCTOR_SCHEMA_VERSION = 1
_READ_ONLY_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0"}


def _python_version() -> Tuple[int, int, int]:
    return (
        sys.version_info.major,
        sys.version_info.minor,
        sys.version_info.micro,
    )


def _check(
    check_id: str,
    status: str,
    summary: str,
    *,
    detail: str = "",
    recommendation: str = "",
) -> Dict[str, str]:
    return {
        "id": check_id,
        "status": status,
        "summary": summary,
        "detail": detail,
        "recommendation": recommendation,
    }


def _skipped_repository_checks() -> List[Dict[str, str]]:
    return [
        _check(check_id, "skipped", "Not checked outside a Git repository")
        for check_id in (
            "repository.active_index",
            "repository.protected_branches",
            "repository.worktree",
            "repository.unfinished_operation",
            "repository.locks",
            "repository.recovery",
        )
    ]


def doctor_report(
    *,
    cwd: Optional[Path] = None,
    version: str = "unknown",
) -> Tuple[int, Dict[str, Any]]:
    """Return stable, read-only runtime and repository diagnostic checks."""
    location = cwd or Path.cwd()
    python_version = _python_version()
    python_supported = python_version >= (3, 9, 0)
    checks: List[Dict[str, str]] = [
        _check(
            "runtime.git_atomic_version",
            "pass" if version != "unknown" else "warning",
            f"git-atomic {version}",
            recommendation=(
                "python -m pip show git-atomic" if version == "unknown" else ""
            ),
        ),
        _check(
            "runtime.python",
            "pass" if python_supported else "failure",
            "Python " + ".".join(str(part) for part in python_version),
            detail=sys.executable,
            recommendation=("python3 --version" if not python_supported else ""),
        ),
    ]

    git_executable = shutil.which("git")
    if git_executable is None:
        checks.extend(
            [
                _check(
                    "runtime.git",
                    "failure",
                    "Git is not available on PATH",
                    recommendation="git --version",
                ),
                _check(
                    "dispatch.git_atomic",
                    "skipped",
                    "Git dispatch cannot be checked without Git",
                ),
                _check(
                    "repository.discovery",
                    "skipped",
                    "Repository discovery cannot be checked without Git",
                ),
                *_skipped_repository_checks(),
            ]
        )
        return _finish(checks)

    git_code, git_out, git_err = run_git(
        ["--version"], location, env=_READ_ONLY_GIT_ENV
    )
    if git_code == 0:
        checks.append(
            _check(
                "runtime.git",
                "pass",
                git_out.strip() or "Git is available",
                detail=git_executable,
            )
        )
    else:
        checks.append(
            _check(
                "runtime.git",
                "failure",
                "Git could not report its version",
                detail=(git_err or git_out).strip(),
                recommendation="git --version",
            )
        )

    dispatch_code, dispatch_out, dispatch_err = run_git(
        ["atomic", "--version"], location, env=_READ_ONLY_GIT_ENV
    )
    expected = f"git-atomic {version}"
    dispatch_value = dispatch_out.strip()
    if dispatch_code != 0:
        checks.append(
            _check(
                "dispatch.git_atomic",
                "failure",
                "git atomic dispatch is unavailable",
                detail=(dispatch_err or dispatch_out).strip(),
                recommendation="git-atomic --version",
            )
        )
    elif version != "unknown" and dispatch_value != expected:
        checks.append(
            _check(
                "dispatch.git_atomic",
                "failure",
                "git atomic dispatch resolves a different version",
                detail=dispatch_value,
                recommendation="git-atomic --version",
            )
        )
    else:
        checks.append(
            _check(
                "dispatch.git_atomic",
                "pass",
                "git atomic dispatch resolves correctly",
                detail=dispatch_value,
            )
        )

    repo_root, repo_error = resolve_repo_root(location)
    if repo_root is None:
        checks.append(
            _check(
                "repository.discovery",
                "skipped",
                "No Git repository found at the current path",
                detail=str(location.resolve()),
                recommendation="git atomic -C <repository> doctor",
            )
        )
        checks.extend(_skipped_repository_checks())
        return _finish(checks)

    checks.append(
        _check(
            "repository.discovery",
            "pass",
            "Git repository discovered",
            detail=str(repo_root),
        )
    )
    status_code, repository = repository_status(repo_root)
    if status_code != 0:
        detail = str(repository.get("error", repo_error or "status unavailable"))
        checks.extend(
            [
                _check(
                    "repository.active_index",
                    "failure",
                    "Active Git index could not be resolved",
                    detail=detail,
                    recommendation="git atomic status --json",
                ),
                *[
                    _check(check_id, "skipped", "Repository status is unavailable")
                    for check_id in (
                        "repository.protected_branches",
                        "repository.worktree",
                        "repository.unfinished_operation",
                        "repository.locks",
                        "repository.recovery",
                    )
                ],
            ]
        )
        return _finish(checks)

    checks.append(
        _check(
            "repository.active_index",
            "pass",
            "Active Git index resolved",
            detail=str(repository.get("active_index", "")),
        )
    )
    patterns = protected_branch_patterns(repo_root)
    checks.append(
        _check(
            "repository.protected_branches",
            "pass",
            "Protected branch patterns loaded",
            detail=", ".join(patterns),
        )
    )

    base_dir, source, base_error = worktree_get_base_dir(repo_root)
    _root, worktrees, discovery_error = worktree_discover(repo_root)
    if base_error or base_dir is None or discovery_error:
        checks.append(
            _check(
                "repository.worktree",
                "warning",
                "Worktree base directory could not be resolved",
                detail=base_error or discovery_error or "unknown error",
                recommendation="git atomic worktree list",
            )
        )
    else:
        current_position = "unknown"
        for index, entry in enumerate(worktrees):
            try:
                if entry.path.resolve() == repo_root.resolve():
                    current_position = "main" if index == 0 else "linked"
                    break
            except OSError:
                continue
        checks.append(
            _check(
                "repository.worktree",
                "pass",
                "Worktree base directory resolved",
                detail=(
                    f"current={repo_root} ({current_position}); "
                    f"base={base_dir} ({source})"
                ),
            )
        )

    unfinished = str(repository.get("unfinished_operation", ""))
    checks.append(
        _check(
            "repository.unfinished_operation",
            "warning" if unfinished else "pass",
            (
                f"Git {unfinished} is unfinished"
                if unfinished
                else "No unfinished Git operation"
            ),
            recommendation="git status" if unfinished else "",
        )
    )

    transaction_lock = repository.get("lock", {})
    git_index_lock = repository.get("git_index_lock", {})
    transaction_present = bool(transaction_lock.get("present"))
    git_index_present = bool(git_index_lock.get("present"))
    locks_present = transaction_present or git_index_present
    lock_invalid = transaction_present and transaction_lock.get("valid") is False
    lock_detail = (
        f"transaction={bool(transaction_lock.get('present'))}, "
        f"git_index={bool(git_index_lock.get('present'))}"
    )
    if lock_invalid:
        lock_detail = str(transaction_lock.get("error", lock_detail))
    checks.append(
        _check(
            "repository.locks",
            "failure" if lock_invalid else "warning" if locks_present else "pass",
            (
                "Transaction lock metadata is invalid"
                if lock_invalid
                else (
                    "Repository lock state needs inspection"
                    if locks_present
                    else "No repository locks found"
                )
            ),
            detail=lock_detail,
            recommendation="git atomic lock status --json" if locks_present else "",
        )
    )

    recovery = repository.get("recovery", {})
    recovery_present = bool(recovery.get("present"))
    recovery_invalid = recovery_present and recovery.get("valid") is False
    checks.append(
        _check(
            "repository.recovery",
            (
                "failure"
                if recovery_invalid
                else "warning" if recovery_present else "pass"
            ),
            (
                "Transaction recovery journal is invalid"
                if recovery_invalid
                else (
                    "Transaction recovery is required"
                    if recovery_present
                    else "No transaction recovery journal found"
                )
            ),
            detail=str(recovery.get("phase", "")),
            recommendation=(
                "git atomic lock status --json"
                if recovery_invalid
                else (
                    "git atomic lock recover --dry-run --json"
                    if recovery_present
                    else ""
                )
            ),
        )
    )
    return _finish(checks)


def _finish(checks: List[Dict[str, str]]) -> Tuple[int, Dict[str, Any]]:
    failure = any(item["status"] == "failure" for item in checks)
    attention = failure or any(item["status"] == "warning" for item in checks)
    priority = {
        "repository.recovery": 0,
        "repository.locks": 1,
        "repository.unfinished_operation": 2,
        "repository.worktree": 3,
        "runtime.python": 4,
        "runtime.git": 5,
        "dispatch.git_atomic": 6,
        "runtime.git_atomic_version": 7,
        "repository.discovery": 8,
    }
    actionable = [item for item in checks if item["recommendation"]]
    actionable.sort(
        key=lambda item: (
            0 if item["status"] == "failure" else 1,
            priority.get(item["id"], 99),
        )
    )
    if actionable:
        recommendation = actionable[0]["recommendation"]
    elif any(
        item["id"] == "repository.discovery" and item["status"] == "pass"
        for item in checks
    ):
        recommendation = "git atomic status --json"
    else:
        recommendation = "git atomic --help"
    exit_code = 1 if failure else 0
    return (
        exit_code,
        {
            "schema_version": DOCTOR_SCHEMA_VERSION,
            "operation": "doctor",
            "outcome": "attention_required" if attention else "healthy",
            "exit_code": exit_code,
            "checks": checks,
            "recommended_action": recommendation,
        },
    )
