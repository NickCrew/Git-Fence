"""Guarded single-commit native cherry-pick lifecycle."""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

from .results import ReplayReport
from .sequencer import replay


def git_cherry_pick(commit: Optional[str] = None, *, continue_operation: bool = False,
                    abort: bool = False, expected_state: Optional[str] = None,
                    expected_tree: Optional[str] = None, confirm: bool = False,
                    dry_run: bool = False, show_diff: bool = False,
                    cwd: Optional[Path] = None) -> Tuple[int, ReplayReport]:
    """Preview, replay, continue, or abort one non-merge commit."""
    action = 'invalid' if continue_operation and abort else 'continue' if continue_operation else 'abort' if abort else 'start'
    return replay('cherry-pick', commit, action=action, expected_state=expected_state,
                  expected_tree=expected_tree, confirm=confirm, dry_run=dry_run,
                  show_diff=show_diff, cwd=cwd)
