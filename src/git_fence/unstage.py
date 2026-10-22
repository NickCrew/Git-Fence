"""State-bound, index-only correction of explicit literal paths."""

from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .index_edit import _digest, _entries, _file_state, _git
from .results import UnstageReport
from .run import resolve_repo_root, run_git
from .safety import mutation_guard, mutation_preflight
from .transaction import (
    TransactionInterrupted, _acquire_git_index_lock_from,
    _unlink_git_lock_if_linked, canonicalize_repo_paths,
    cleanup_temp_index_checked, create_temp_index, fingerprint_index,
    isolated_git_env, resolve_active_index, transaction_signal_guard,
)


def _snapshot(root: Path, index: Path, selected: List[str]) -> Dict[str, Any]:
    code, ref, error = run_git(['symbolic-ref', '-q', 'HEAD'], root)
    if code not in (0, 1):
        raise ValueError(error or 'Cannot inspect HEAD')
    head_code, head, error = run_git(['rev-parse', '--verify', 'HEAD'], root)
    if head_code:
        exists, _, _ = run_git(['show-ref', '--verify', '--quiet', ref.strip()], root)
        if code or exists != 1:
            raise ValueError(error or 'Cannot inspect HEAD')
        head = ''
    paths = _git(['ls-files', '--cached', '--others', '--exclude-standard', '-z'], root)
    return {
        'repository_root': str(root), 'active_index': str(index),
        'head': head.strip(), 'head_ref': ref.strip(),
        'index': fingerprint_index(index),
        'working_files': {p: _file_state(root / p) for p in sorted(set(paths.split('\0')) | set(selected)) if p},
        'flags': _git(['ls-files', '-v', '-z'], root),
    }


def _head_entries(root: Path, head: str) -> Dict[str, List[str]]:
    result: Dict[str, List[str]] = {}
    if head:
        for record in _git(['ls-tree', '-r', '-z', head], root).split('\0'):
            if record:
                info, path = record.split('\t', 1)
                mode, _, oid = info.split()
                result[path] = [f'{mode} {oid} 0']
    return result


def _flags(root: Path, env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    return {record[2:]: record[:1] for record in
            _git(['ls-files', '-v', '-z'], root, env).split('\0') if record}


def _prepare(root: Path, index: Path, paths: List[str], report: UnstageReport,
             dry_run: bool, expected_state: Optional[str], show_diff: bool) -> None:
    before = _snapshot(root, index, paths)
    original = _entries(root)
    head_entries = _head_entries(root, before['head'])
    flags = _flags(root)
    for path in paths:
        if path not in original and path not in head_entries:
            raise ValueError(f'Unknown tracked or staged file: {path}')
        if (root / path).is_dir():
            raise ValueError(f'List explicit files, not directories: {path}')
        for entry in original.get(path, []) + head_entries.get(path, []):
            if entry.startswith('160000 '):
                raise ValueError(f'Submodules are unsupported: {path}')
    if any(value != 'H' for value in flags.values()):
        raise ValueError('Sparse, hidden, or special index entries are unsupported')
    config_code, sparse, config_error = run_git(['config', '--bool', 'core.sparseCheckout'], root)
    if config_code not in (0, 1):
        raise ValueError(config_error or 'Cannot inspect sparse configuration')
    if sparse.strip() == 'true':
        raise ValueError('Sparse checkouts are unsupported')
    temporary, error = create_temp_index(index)
    if error or temporary is None:
        raise ValueError(error or 'Cannot prepare index')
    git_lock = index.with_name(index.name + '.lock')
    try:
        env = isolated_git_env(temporary)
        env['GIT_OPTIONAL_LOCKS'] = '0'
        if index.exists():
            shutil.copyfile(index, temporary)
        else:
            _git(['read-tree', '--empty'], root, env)
        old_tree = _git(['write-tree'], root, env).strip() if show_diff else ''
        for path in paths:
            if path in head_entries:
                mode, oid, _ = head_entries[path][0].split()
                _git(['-c', 'core.splitIndex=false', '-c', 'core.fsmonitor=false',
                      'update-index', '--add', '--cacheinfo', mode, oid, path], root, env)
            else:
                _git(['-c', 'core.splitIndex=false', '-c', 'core.fsmonitor=false',
                      'update-index', '--force-remove', '--', path], root, env)
        prepared = _entries(root, env)
        prepared_flags = _flags(root, env)
        for path in set(original) | set(prepared):
            if path not in paths and (original.get(path) != prepared.get(path)
                                      or flags.get(path) != prepared_flags.get(path)):
                raise ValueError('Preparation changed an unselected index entry or flag')
        for path in paths:
            if prepared.get(path, []) != head_entries.get(path, []):
                raise ValueError(f'Prepared entry does not match HEAD: {path}')
        if show_diff:
            # Diff the old and corrected index trees, with no external diff drivers.
            new_tree = _git(['write-tree'], root, env).strip()
            report['diff'] = _git(['diff', '--no-ext-diff', '--no-textconv', '--binary',
                                   old_tree, new_tree, '--'], root, env)
        fingerprint = fingerprint_index(temporary)
        if _snapshot(root, index, paths) != before:
            raise ValueError('Repository changed during preparation')
        report.update(starting_head=before['head'], old_index=before['index'],
                      prepared_index=fingerprint,
                      expected_state=_digest({'operation': 'unstage', 'before': before, 'paths': paths,
                                              'prepared': prepared, 'flags': prepared_flags}),
                      entries=[{'path': p, 'before': original.get(p, []),
                                'after': prepared.get(p, []),
                                'becomes_untracked': p in original and p not in prepared}
                               for p in paths])
        if (fingerprint_index(temporary) != fingerprint
                or _entries(root, env) != prepared or _flags(root, env) != prepared_flags):
            raise ValueError('Prepared index changed during inspection')
        if dry_run:
            report.update(outcome='ready', message=f'Unstage ready for {len(paths)} path(s)')
            return
        if expected_state != report['expected_state']:
            raise ValueError('Unstage state changed after preview; preview again')
        if original == prepared and flags == prepared_flags:
            report.update(outcome='noop', new_index=before['index'], message='Selected entries already match HEAD')
            return
        identity, error = _acquire_git_index_lock_from(temporary, git_lock)
        if error:
            raise ValueError(error)
        with git_lock.open('r+b') as handle:
            os.fsync(handle.fileno())
        lock_stat = git_lock.lstat()
        prepared_stat = temporary.lstat()
        if (_snapshot(root, index, paths) != before or not stat.S_ISREG(lock_stat.st_mode)
                or (lock_stat.st_dev, lock_stat.st_ino) != identity
                or (prepared_stat.st_dev, prepared_stat.st_ino) != identity
                or fingerprint_index(git_lock) != fingerprint):
            raise ValueError('State or owned index lock changed before publication')
        report['outcome'] = 'publication_started'
        try:
            os.replace(git_lock, index)
        except OSError:
            if _snapshot(root, index, paths) == before:
                report['outcome'] = 'rejected'
            raise
        report['new_index'] = fingerprint_index(index)
        after = _snapshot(root, index, paths)
        after['index'] = before['index']
        after['flags'] = before['flags']
        # A removed addition now appears in the untracked inventory, with identical bytes.
        if after != before or report['new_index'] != fingerprint:
            raise ValueError('Post-publication state changed; inspect index and working files')
        report.update(outcome='unstaged', message=f'Unstaged {len(paths)} path(s); working files preserved')
    finally:
        _unlink_git_lock_if_linked(git_lock, temporary)
        try:
            lock_stat, source_stat = git_lock.lstat(), temporary.lstat()
            if (lock_stat.st_dev, lock_stat.st_ino) == (source_stat.st_dev, source_stat.st_ino):
                report['blockers'].append('Failed to clean preview index lock: ' + str(git_lock))
        except FileNotFoundError:
            pass
        except OSError as exc:
            report['blockers'].append('Failed to clean preview index lock: ' + str(exc))
        error = cleanup_temp_index_checked(temporary)
        if error:
            report['blockers'].append(error)


def git_unstage(files: List[str], *, expected_state: Optional[str] = None,
                dry_run: bool = False, show_diff: bool = False,
                cwd: Optional[Path] = None) -> Tuple[int, UnstageReport]:
    """Reset selected index entries to HEAD, preserving working files and refs."""
    root, error = resolve_repo_root(cwd)
    report: UnstageReport = {
        'schema_version': 1, 'operation': 'unstage', 'action': 'unstage',
        'outcome': 'rejected', 'repository_root': str(root) if root else '',
        'starting_head': '', 'intended_paths': [], 'expected_state': '',
        'old_index': '', 'prepared_index': '', 'new_index': '', 'entries': [],
        'blockers': [], 'cleanup_complete': False, 'message': '', 'exit_code': 1,
        'recovery_action': 'Inspect status and index entries before a fresh preview; never restore an old index over new staging',
    }
    try:
        if error or root is None:
            raise ValueError(error or 'Not a Git repository')
        if not files or any(not p or '\0' in p for p in files):
            raise ValueError('List explicit tracked or staged files')
        if show_diff and not dry_run:
            raise ValueError('--show-diff requires --dry-run')
        if dry_run and expected_state is not None:
            raise ValueError('--expect-state is only valid during execution')
        if not dry_run and (expected_state is None or not re.fullmatch('[0-9a-f]{64}', expected_state)):
            raise ValueError('Execution requires --expect-state from preview')
        paths, error = canonicalize_repo_paths(files, cwd=cwd or root, repo_root=root)
        if error or paths is None:
            raise ValueError(error or 'Cannot canonicalize paths')
        paths = sorted(set(paths))
        report['intended_paths'] = paths
        index, error = resolve_active_index(root)
        if error or index is None:
            raise ValueError(error or 'Cannot resolve active index')
        if index.with_name(index.name + '.lock').is_symlink():
            raise ValueError('Git index lock is present')
        with transaction_signal_guard():
            with mutation_guard(root) as error:
                if error:
                    raise ValueError(error)
                _prepare(root, index, paths, report, dry_run, expected_state, show_diff)
    except (OSError, ValueError, TransactionInterrupted) as exc:
        report['blockers'].append(str(exc))
    if root is not None:
        code, state = mutation_preflight(root)
        report['cleanup_complete'] = not code and not any(
            'clean preview index' in b for b in report['blockers'])
        if code and not report['blockers']:
            report['blockers'].extend(state['blockers'])
    success = not report['blockers'] and report['outcome'] in {'ready', 'unstaged', 'noop'}
    report['exit_code'] = 0 if success else (2 if report['outcome'] in {
        'publication_started', 'unstaged'} or any('clean preview index' in b for b in report['blockers']) else 1)
    if report['blockers']:
        report['message'] = '; '.join(report['blockers'])
    return report['exit_code'], report
