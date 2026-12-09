"""Guarded single-commit native revert lifecycle."""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

from .results import ReplayReport
from .sequencer import replay


def git_revert(commit: Optional[str] = None, *, mainline: Optional[int] = None,
               continue_operation: bool = False, abort: bool = False,
               expected_state: Optional[str] = None, expected_tree: Optional[str] = None,
               confirm: bool = False, dry_run: bool = False, show_diff: bool = False,
               cwd: Optional[Path] = None) -> Tuple[int, ReplayReport]:
    """Undo one ancestor commit, with explicit mainline selection for a merge."""
    action = 'invalid' if continue_operation and abort else 'continue' if continue_operation else 'abort' if abort else 'start'
    return replay('revert', commit, action=action, mainline=mainline,
                  expected_state=expected_state, expected_tree=expected_tree,
                  confirm=confirm, dry_run=dry_run, show_diff=show_diff, cwd=cwd)
