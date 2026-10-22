"""Shared safety gates for ordinary mutating Git operations."""

from __future__ import annotations

import functools
from contextlib import contextmanager
from pathlib import Path
from typing import (
    Callable,
    FrozenSet,
    Iterator,
    List,
    Optional,
    Tuple,
    TypeVar,
    cast,
)

from .run import run_git
from .results import GitCommandResult, MutationPreflightState
from .transaction import (
    TransactionInterrupted,
    _unfinished_git_operation,
    acquire_transaction_lock,
    transaction_lock_path,
    release_transaction_lock,
    resolve_active_index,
    transaction_signal_guard,
    transaction_journal_path,
)

_READ_ONLY_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0"}
_OperationT = TypeVar("_OperationT", bound=Callable[..., Tuple[int, str]])


def signal_safe_operation(function: _OperationT) -> _OperationT:
    """Convert supported signals into a guarded operation failure."""

    @functools.wraps(function)
    def wrapped(*args: object, **kwargs: object) -> Tuple[int, str]:
        try:
            with transaction_signal_guard():
                return function(*args, **kwargs)
        except TransactionInterrupted as exc:
            return 1, str(exc)

    return cast(_OperationT, wrapped)


def _mutation_preflight(
    repo_root: Path,
    *,
    require_clean: bool = False,
    ignore_transaction_lock: bool = False,
    allowed_unfinished_operations: FrozenSet[str] = frozenset(),
    allow_unmerged_paths: bool = False,
) -> Tuple[int, MutationPreflightState]:
    """Inspect shared mutation blockers without changing repository state."""
    active_index, index_error = resolve_active_index(repo_root)
    blockers: List[str] = []
    if index_error or active_index is None:
        blockers.append(index_error or "failed to resolve Git index")
    else:
        if not ignore_transaction_lock and (transaction_lock_path(active_index).exists()
                                            or transaction_lock_path(active_index).is_symlink()):
            blockers.append("transaction lock is present")
        if (transaction_journal_path(active_index).exists()
                or transaction_journal_path(active_index).is_symlink()):
            blockers.append("transaction recovery journal is present")
        if (active_index.with_name(active_index.name + ".lock").exists()
                or active_index.with_name(active_index.name + ".lock").is_symlink()):
            blockers.append("Git index lock is present")

    unfinished = _unfinished_git_operation(repo_root)
    if unfinished and unfinished not in allowed_unfinished_operations:
        blockers.append(f"unfinished Git {unfinished}")
    code, output, error = run_git(
        ["-c", "core.fsmonitor=false", "ls-files", "--unmerged"],
        repo_root,
        env=_READ_ONLY_GIT_ENV,
    )
    if code != 0:
        blockers.append(
            f"failed to inspect unmerged paths: {(error or output).strip()}"
        )
    elif output.strip() and not allow_unmerged_paths:
        blockers.append("unmerged paths are present")

    dirty_paths: List[str] = []
    if require_clean:
        code, output, error = run_git(
            ["-c", "core.fsmonitor=false", "status", "--porcelain", "--untracked-files=normal"],
            repo_root,
            env=_READ_ONLY_GIT_ENV,
        )
        if code != 0:
            blockers.append(
                f"failed to inspect working tree: {(error or output).strip()}"
            )
        else:
            dirty_paths = [line[3:] for line in output.splitlines() if line.strip()]
            if dirty_paths:
                blockers.append("working tree has uncommitted changes")

    return (1 if blockers else 0), {
        "ready": not blockers,
        "blockers": blockers,
        "dirty_paths": dirty_paths,
        "active_index": str(active_index) if active_index is not None else "",
    }


def mutation_preflight(
    repo_root: Path,
    *,
    require_clean: bool = False,
    ignore_transaction_lock: bool = False,
) -> Tuple[int, MutationPreflightState]:
    """Inspect shared mutation blockers without changing repository state."""
    return _mutation_preflight(
        repo_root,
        require_clean=require_clean,
        ignore_transaction_lock=ignore_transaction_lock,
    )


@contextmanager
def mutation_guard(
    repo_root: Path,
    *,
    require_clean: bool = False,
) -> Iterator[Optional[str]]:
    """Yield an error or hold the shared transaction lock for a mutation."""
    code, state = mutation_preflight(repo_root, require_clean=require_clean)
    if code != 0:
        yield "; ".join(str(item) for item in state["blockers"])
        return

    active_index, index_error = resolve_active_index(repo_root)
    if index_error or active_index is None:
        yield index_error or "failed to resolve Git index"
        return

    lock, lock_error = acquire_transaction_lock(
        repo_root=repo_root,
        active_index=active_index,
    )
    if lock_error or lock is None:
        yield lock_error or "transaction lock could not be acquired"
        return

    try:
        code, state = mutation_preflight(
            repo_root,
            require_clean=require_clean,
            ignore_transaction_lock=True,
        )
        if code != 0:
            yield "; ".join(str(item) for item in state["blockers"])
            return
        yield None
    finally:
        release_transaction_lock(lock)


def guarded_git_mutation(
    args: List[str],
    repo_root: Path,
    *,
    require_clean: bool = False,
) -> GitCommandResult:
    """Run Git while holding the shared transaction lock."""
    with mutation_guard(repo_root, require_clean=require_clean) as guard_error:
        if guard_error:
            return 1, "", guard_error
        return run_git(args, repo_root)


@contextmanager
def _native_operation_guard(
    repo_root: Path,
    *,
    allowed_operations: FrozenSet[str],
    allow_unmerged_paths: bool = False,
) -> Iterator[Optional[str]]:
    """Hold the shared lock while resuming or aborting native Git state."""
    code, state = _mutation_preflight(
        repo_root,
        allowed_unfinished_operations=allowed_operations,
        allow_unmerged_paths=allow_unmerged_paths,
    )
    if code != 0:
        yield "; ".join(str(item) for item in state["blockers"])
        return

    active_index, index_error = resolve_active_index(repo_root)
    if index_error or active_index is None:
        yield index_error or "failed to resolve Git index"
        return

    lock, lock_error = acquire_transaction_lock(
        repo_root=repo_root,
        active_index=active_index,
    )
    if lock_error or lock is None:
        yield lock_error or "transaction lock could not be acquired"
        return

    try:
        code, state = _mutation_preflight(
            repo_root,
            ignore_transaction_lock=True,
            allowed_unfinished_operations=allowed_operations,
            allow_unmerged_paths=allow_unmerged_paths,
        )
        if code != 0:
            yield "; ".join(str(item) for item in state["blockers"])
            return
        yield None
    finally:
        release_transaction_lock(lock)


@contextmanager
def _rebase_mutation_guard(
    repo_root: Path,
    *,
    rebase_operations: FrozenSet[str],
    allow_unmerged_paths: bool = False,
) -> Iterator[Optional[str]]:
    """Compatibility wrapper for guarded native rebase state."""
    with _native_operation_guard(
        repo_root,
        allowed_operations=rebase_operations,
        allow_unmerged_paths=allow_unmerged_paths,
    ) as guard_error:
        yield guard_error
