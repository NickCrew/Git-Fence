"""Safe git branch operations.

``switch`` refuses when the working tree is dirty.
``create`` does not switch - agents stay on their current branch.
``delete`` requires preview-bound integration proof and excludes branch attachment.
"""

from __future__ import annotations

import re

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .run import resolve_repo_root, run_git, is_protected_branch, protected_branch_patterns
from .branch_lock import branch_attachment_operation, branch_coordination_guard, _common_lock_index
from .index_edit import _digest
from .results import BranchDeleteReport
from .transaction import (TransactionInterrupted, fingerprint_index, resolve_active_index,
                          transaction_lock_path, transaction_signal_guard)
from .safety import guarded_git_mutation, mutation_guard, mutation_preflight, signal_safe_operation


@signal_safe_operation
@branch_attachment_operation
def git_branch_create(
    name: str,
    *,
    from_ref: Optional[str] = None,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Create a new branch without switching to it.

    If *from_ref* is given the branch starts from that ref, otherwise from HEAD.
    """
    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, err or "Not a git repository"

    name = name.strip()
    if not name:
        return 1, "Branch name is required"

    code, _out, name_error = run_git(["check-ref-format", "--branch", name], repo_root)
    if code != 0:
        return 1, f"Invalid branch name: {name_error.strip()}"
    code, _out, _err = run_git(
        ["show-ref", "--verify", "--quiet", f"refs/heads/{name}"], repo_root
    )
    if code == 0:
        return 1, f"Branch already exists: {name}"
    if from_ref:
        if from_ref.startswith("-"):
            return 1, "Start ref cannot begin with '-'"
        code, out, ref_error = run_git(
            ["rev-parse", "--verify", f"{from_ref}^{{commit}}"], repo_root
        )
        if code != 0:
            return 1, f"Cannot resolve start ref '{from_ref}': {(ref_error or out).strip()}"

    code, state = mutation_preflight(repo_root)
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])
    if dry_run:
        suffix = f" from {from_ref}" if from_ref else ""
        return 0, f"Branch creation ready: {name}{suffix}"

    args: List[str] = ["branch", name]
    if from_ref:
        args.append(from_ref)

    code, out, branch_err = guarded_git_mutation(args, repo_root)
    if code != 0:
        detail = (branch_err or out or "").strip()
        return 1, f"Branch creation failed: {detail}"

    if from_ref:
        return 0, f"Created branch '{name}' from {from_ref}"
    return 0, f"Created branch '{name}'"


@signal_safe_operation
@branch_attachment_operation
def git_branch_switch(
    name: str,
    *,
    dry_run: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Switch to *name*.  Refuses if the working tree has uncommitted changes."""
    repo_root, err = resolve_repo_root(cwd)
    if err or repo_root is None:
        return 1, err or "Not a git repository"

    name = name.strip()
    if not name:
        return 1, "Branch name is required"

    code, state = mutation_preflight(repo_root, require_clean=True)
    if code != 0:
        dirty_files = list(state["dirty_paths"])
        file_list = "\n  ".join(str(item) for item in dirty_files[:10])
        suffix = ""
        if len(dirty_files) > 10:
            suffix = f"\n  ... and {len(dirty_files) - 10} more"
        if dirty_files:
            return 1, (
                "Working tree has uncommitted changes:\n"
                f"  {file_list}{suffix}\n"
                "Commit or stash before switching."
            )
        return 1, "; ".join(str(item) for item in state["blockers"])

    code, out, switch_err = run_git(
        ["show-ref", "--verify", f"refs/heads/{name}"], repo_root
    )
    if code != 0:
        return 1, f"Cannot resolve branch '{name}': {(switch_err or out).strip()}"
    if dry_run:
        return 0, f"Branch switch ready: {name}"

    code, out, switch_err = guarded_git_mutation(
        ["switch", "--", name], repo_root, require_clean=True
    )
    if code != 0:
        detail = (switch_err or out or "").strip()
        return 1, f"Switch failed: {detail}"

    return 0, f"Switched to branch '{name}'"


# Appended implementation of state-bound local branch deletion.


def _delete_git(root: Path, args: List[str]) -> str:
    code, output, error = run_git(args, root, env={'GIT_OPTIONAL_LOCKS': '0'})
    if code:
        raise ValueError((error or output or 'Git inspection failed').strip())
    return output


def _delete_inventory(root: Path) -> List[Dict[str, str]]:
    output = _delete_git(root, ['worktree', 'list', '--porcelain', '-z'])
    entries: List[Dict[str, str]] = []
    current: Dict[str, str] = {}
    for item in output.split('\0'):
        if not item:
            if current:
                entries.append(current)
                current = {}
            continue
        key, _, value = item.partition(' ')
        if key in current:
            raise ValueError('Duplicate worktree inventory field')
        current[key] = value
    if current:
        entries.append(current)
    if not entries:
        raise ValueError('Worktree inventory is empty')
    for entry in entries:
        location = Path(entry.get('worktree', ''))
        if not location.is_absolute() or not location.is_dir():
            raise ValueError('Cannot inspect a registered worktree: ' + str(location))
        if 'bare' not in entry:
            if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', entry.get('HEAD', '')):
                raise ValueError('Cannot inspect registered worktree HEAD')
            if 'branch' not in entry and 'detached' not in entry:
                raise ValueError('Unknown registered worktree attachment')
    return entries


def _delete_inspect(root: Path, name: str, merged_into: str,
                    *, allow_missing: bool = False) -> Dict[str, Any]:
    branch_ref = 'refs/heads/' + name
    _delete_git(root, ['check-ref-format', branch_ref])
    if name.startswith('-') or name != name.strip():
        raise ValueError('Invalid branch name')
    for args in (["config", "--get", "extensions.refStorage"],):
        code, output, error = run_git(args, root)
        if code not in (0, 1) or output.strip() not in ('', 'files'):
            raise ValueError(error or 'Unsupported reference storage backend')
    code, _, error = run_git(['symbolic-ref', '-q', branch_ref], root)
    if code != 1:
        raise ValueError(error or 'Symbolic branch refs are unsupported')
    code, tip, error = run_git(['show-ref', '--verify', '--hash', branch_ref], root)
    if code and not allow_missing:
        raise ValueError(error or 'Branch does not exist')
    if code:
        missing, _, missing_error = run_git(['show-ref', '--verify', '--quiet', branch_ref], root)
        if missing != 1:
            raise ValueError(missing_error or 'Cannot prove branch absence')
        tip = ''
    tip = tip.strip()
    # Fail closed on malformed protection configuration, rather than falling back.
    config_code, protection, config_error = run_git(['config', '--get-all', 'fence.protectedBranches'], root)
    if config_code not in (0, 1):
        raise ValueError(config_error or 'Cannot inspect branch protection')
    patterns = protected_branch_patterns(root)
    if is_protected_branch(name, patterns):
        raise ValueError('Refusing to delete protected branch: ' + name)
    if not merged_into or merged_into.startswith('-'):
        raise ValueError('Specify an integration target')
    target = _delete_git(root, ['rev-parse', '--verify', merged_into + '^{commit}']).strip()
    target_ref = _delete_git(root, ['rev-parse', '--symbolic-full-name', '--verify', merged_into]).strip()
    if target_ref and not target_ref.startswith('refs/'):
        target_ref = ''
    if target_ref == branch_ref:
        raise ValueError('A branch cannot be its own integration target')
    if target_ref:
        symbolic, _, error = run_git(['symbolic-ref', '-q', target_ref], root)
        if symbolic != 1:
            raise ValueError(error or 'Symbolic integration refs are unsupported')
    inventory = _delete_inventory(root)
    if any(entry.get('branch') == branch_ref for entry in inventory):
        raise ValueError('Branch is checked out in a registered worktree')
    head = _delete_git(root, ['rev-parse', '--verify', 'HEAD']).strip()
    code, head_ref, error = run_git(['symbolic-ref', '-q', 'HEAD'], root)
    if code not in (0, 1):
        raise ValueError(error or 'Cannot inspect HEAD reference')
    if tip:
        code, _, error = run_git(['merge-base', '--is-ancestor', tip, target], root)
        if code:
            raise ValueError(error or 'Branch tip is not contained in integration target')
    index, error = resolve_active_index(root)
    if error or index is None:
        raise ValueError(error or 'Cannot resolve active index')
    config_code, branch_config, config_error = run_git(['config', '--get-regexp', r'^branch\.'], root)
    if config_code not in (0, 1):
        raise ValueError(config_error or 'Cannot inspect branch configuration')
    return {
        'operation': 'branch.delete', 'repository_root': str(root),
        'common_lock_index': str(_common_lock_index(root)),
        'active_index': str(index), 'index': fingerprint_index(index),
        'name': name, 'branch_ref': branch_ref, 'branch_tip': tip,
        'merged_into': merged_into, 'target_ref': target_ref, 'target_oid': target,
        'head': head, 'head_ref': head_ref.strip(), 'worktrees': inventory,
        'protection': patterns, 'protection_config': protection,
        'branch_config': branch_config,
    }


def git_branch_delete(name: str, *, merged_into: str,
                      expected_state: Optional[str] = None, confirm: bool = False,
                      dry_run: bool = False, cwd: Optional[Path] = None) -> Tuple[int, BranchDeleteReport]:
    """Delete an integrated local branch with preview-bound conditional refs."""
    root, error = resolve_repo_root(cwd)
    report: BranchDeleteReport = {
        'schema_version': 1, 'operation': 'branch.delete', 'action': 'delete',
        'repository_root': str(root) if root else '', 'outcome': 'rejected',
        'branch_ref': '', 'old_tip': '', 'new_tip': None, 'target_ref': '', 'target_oid': '',
        'starting_head': '', 'ending_head': '', 'expected_state': '',
        'worktrees': [], 'ancestry_verified': False, 'local_observation_only': True,
        'configuration_preserved': True, 'cleanup_complete': False,
        'blockers': [], 'recovery_command': [], 'message': '', 'exit_code': 1,
    }
    started = False
    acquired = False
    try:
        if error or root is None:
            raise ValueError(error or 'Not a Git repository')
        if dry_run and (expected_state is not None or confirm):
            raise ValueError('Expectations and confirmation apply only to execution')
        if not dry_run and (not confirm or expected_state is None or
                            not re.fullmatch('[0-9a-f]{64}', expected_state)):
            raise ValueError('Execution requires --confirm and --expect-state from preview')
        with transaction_signal_guard():
            before = _delete_inspect(root, name, merged_into)
            with branch_coordination_guard(root) as error:
                if error:
                    raise ValueError(error)
                acquired = True
                with mutation_guard(root) as error:
                    if error:
                        raise ValueError(error)
                    state = _delete_inspect(root, name, merged_into)
                    if state != before:
                        raise ValueError('Branch state changed while acquiring locks')
                    token = _digest(state)
                    report.update(branch_ref=state['branch_ref'], old_tip=state['branch_tip'],
                                  target_ref=state['target_ref'], target_oid=state['target_oid'],
                                  starting_head=state['head'], expected_state=token,
                                  worktrees=state['worktrees'], ancestry_verified=True,
                                  recovery_command=['git-fence', 'branch', 'create', name,
                                                    '--from', state['branch_tip']])
                    if dry_run:
                        report.update(outcome='ready', message='Integrated branch deletion ready')
                    else:
                        if expected_state != token:
                            raise ValueError('Branch state changed after preview; preview again')
                        if _delete_inspect(root, name, merged_into) != state:
                            raise ValueError('Branch or worktree inventory changed before deletion')
                        commands = ['start']
                        if state['target_ref']:
                            commands.append('verify ' + state['target_ref'] + ' ' + state['target_oid'])
                        commands.extend(['delete ' + state['branch_ref'] + ' ' + state['branch_tip'],
                                         'prepare', 'commit', ''])
                        started = True
                        code, output, error = run_git(
                            ['update-ref', '--no-deref', '--stdin'], root,
                            input_text='\n'.join(commands),
                        )
                        if code:
                            if _delete_inspect(root, name, merged_into) == state:
                                started = False
                            raise ValueError(error or output or 'Conditional ref deletion failed')
                        report['outcome'] = 'deleted'
                        after = _delete_inspect(root, name, merged_into, allow_missing=True)
                        report['ending_head'] = after['head']
                        report['new_tip'] = after['branch_tip']
                        after['branch_tip'] = state['branch_tip']
                        if after != state:
                            raise ValueError('State changed after ref deletion; inspect branch and worktrees')
                        present, _, _ = run_git(['show-ref', '--verify', '--quiet', state['branch_ref']], root)
                        if present != 1:
                            raise ValueError('Branch exists after deletion; do not recreate or retry automatically')
                        report['message'] = 'Deleted integrated local branch; branch configuration preserved'
    except (OSError, ValueError, TransactionInterrupted) as exc:
        report['blockers'].append(str(exc))
    if root is not None:
        code, state = mutation_preflight(root)
        try:
            common_lock = transaction_lock_path(_common_lock_index(root))
            report['cleanup_complete'] = not code and not common_lock.exists() and not common_lock.is_symlink()
        except (OSError, ValueError):
            report['cleanup_complete'] = False
        if not report['cleanup_complete'] and not report['blockers']:
            report['blockers'].extend(state['blockers'] or ['Branch coordination cleanup is incomplete'])
    success = not report['blockers'] and report['outcome'] in {'ready', 'deleted'}
    report['exit_code'] = 0 if success else (2 if started or (acquired and not report['cleanup_complete']) else 1)
    if not success:
        if started and report['outcome'] != 'deleted':
            report['outcome'] = 'attention_required'
        report['message'] = '; '.join(report['blockers'])
    return report['exit_code'], report
