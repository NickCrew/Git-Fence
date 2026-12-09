"""Serialize branch attachment and deletion across linked worktrees.

Always acquire this lock before an active-index transaction lock. Raw Git and
older clients do not participate in this coordination protocol.
"""

from __future__ import annotations

import functools
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, Optional, Tuple, TypeVar, cast

from .run import resolve_repo_root, run_git
from .transaction import acquire_transaction_lock, release_transaction_lock, transaction_lock_path

_OperationT = TypeVar('_OperationT', bound=Callable[..., Tuple[int, str]])


def _common_lock_index(root: Path) -> Path:
    code, output, error = run_git(
        ['rev-parse', '--path-format=absolute', '--git-common-dir'], root,
    )
    if code or not output.strip():
        raise ValueError(error or 'Cannot locate common Git directory')
    common = Path(output.strip())
    if not common.is_absolute():
        common = root / common
    return common.resolve() / 'branches'


@contextmanager
def branch_coordination_guard(root: Path) -> Iterator[Optional[str]]:
    """Hold the common-directory lock, without taking an active-index lock."""
    try:
        virtual_index = _common_lock_index(root)
    except (OSError, ValueError) as exc:
        yield str(exc)
        return
    lock, error = acquire_transaction_lock(repo_root=root, active_index=virtual_index)
    if error or lock is None:
        yield error or 'Cannot acquire branch coordination lock'
        return
    try:
        yield None
    finally:
        release_transaction_lock(lock)


def branch_attachment_operation(function: _OperationT) -> _OperationT:
    """Coordinate existing branch create/switch and worktree-add operations."""
    @functools.wraps(function)
    def wrapped(*args: object, **kwargs: object) -> Tuple[int, str]:
        cwd = cast(Optional[Path], kwargs.get('cwd'))
        root, error = resolve_repo_root(cwd)
        if error or root is None:
            return 1, error or 'Not a Git repository'
        with branch_coordination_guard(root) as error:
            if error:
                return 1, error
            result = function(*args, **kwargs)
        try:
            lock = transaction_lock_path(_common_lock_index(root))
        except (OSError, ValueError) as exc:
            return 2, 'Cannot verify branch coordination cleanup: ' + str(exc)
        if lock.exists() or lock.is_symlink():
            return 2, 'Branch coordination cleanup incomplete; inspect ' + str(lock)
        return result
    return cast(_OperationT, wrapped)
