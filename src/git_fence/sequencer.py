"""Single-commit native replay identity, prediction, and guarded execution."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .index_edit import _digest, _file_state, _git as _controlled_git
from .results import ReplayReport
from .run import resolve_repo_root, run_git
from .safety import _native_operation_guard, _mutation_preflight
from .transaction import (
    TransactionInterrupted, _unfinished_git_operation,
    cleanup_temp_index_checked, create_temp_index, fingerprint_index,
    isolated_git_env, resolve_active_index, transaction_signal_guard,
)

_FULL_OID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')
_METADATA = ('MERGE_HEAD', 'MERGE_MSG', 'MERGE_MODE', 'AUTO_MERGE',
             'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer')
_NATIVE_ARGS = ['-c', 'commit.gpgSign=false', '-c', 'rerere.enabled=false',
                '-c', 'rerere.autoupdate=false', '-c', 'merge.autoStash=false',
                '-c', 'core.fsmonitor=false']
_NATIVE_ENV = {'GIT_EDITOR': 'true', 'GIT_SEQUENCE_EDITOR': 'true',
               'GIT_MERGE_AUTOEDIT': 'no', 'GIT_TERMINAL_PROMPT': '0'}


def _git(args: List[str], root: Path, env: Optional[Dict[str, str]] = None) -> str:
    environment = {'GIT_OPTIONAL_LOCKS': '0'}
    environment.update(env or {})
    return _controlled_git(args, root, environment)


def _raise_walk_error(error: OSError) -> None:
    raise error


def _metadata(root: Path) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    git_dir = Path(_git(['rev-parse', '--absolute-git-dir'], root).strip())
    for name in _METADATA:
        path = git_dir / name
        if path.is_symlink():
            raise ValueError('Native operation metadata is a symlink: ' + name)
        if path.is_dir():
            files: Dict[str, Any] = {}
            for directory, directories, filenames in os.walk(path, onerror=_raise_walk_error):
                for entry in directories:
                    if (Path(directory) / entry).is_symlink():
                        raise ValueError('Native metadata contains a directory symlink')
                for entry in filenames:
                    item = Path(directory) / entry
                    files[item.relative_to(path).as_posix()] = _file_state(item)
            result[name] = files
        else:
            result[name] = _file_state(path)
    return result


def _commit(root: Path, ref: str) -> str:
    if not ref or ref.startswith('-') or '\0' in ref:
        raise ValueError('Specify one explicit commit')
    oid = _git(['rev-parse', '--verify', ref + '^{commit}'], root).strip()
    if not _FULL_OID.fullmatch(oid):
        raise ValueError('Cannot resolve one full commit OID')
    return oid


def _parents(root: Path, oid: str) -> List[str]:
    return _git(['rev-list', '--parents', '-n', '1', oid], root).split()[1:]


def single_commit_operation(root: Path) -> Optional[Dict[str, str]]:
    """Classify only a matching, inspectable single native cherry-pick or revert."""
    metadata = _metadata(root)
    markers = [name for name in ('CHERRY_PICK_HEAD', 'REVERT_HEAD')
               if metadata[name].get('kind') != 'missing']
    sequence = metadata['sequencer']
    has_sequence = sequence.get('kind') != 'missing'
    if not markers:
        if has_sequence:
            raise ValueError('Unknown sequencer state has no single-commit marker')
        return None
    if (len(markers) != 1 or metadata['MERGE_HEAD'].get('kind') != 'missing'
            or metadata['rebase-merge'].get('kind') != 'missing'
            or metadata['rebase-apply'].get('kind') != 'missing'):
        raise ValueError('Mixed native operation metadata is unsupported')
    _configuration(root)
    git_dir = Path(_git(['rev-parse', '--absolute-git-dir'], root).strip())
    marker = markers[0]
    if metadata[marker].get('kind') != 'file':
        raise ValueError('Replay marker is not a regular file')
    source = (git_dir / marker).read_text(encoding='ascii').strip()
    if not _FULL_OID.fullmatch(source) or _commit(root, source) != source:
        raise ValueError('Replay marker must identify one full commit OID')
    operation = 'cherry-pick' if marker == 'CHERRY_PICK_HEAD' else 'revert'
    parents = _parents(root, source)
    if not parents or (operation == 'cherry-pick' and len(parents) != 1):
        raise ValueError('Replay marker identifies an unsupported source commit')
    head = _commit(root, 'HEAD')
    head_ref = _git(['symbolic-ref', '-q', 'HEAD'], root).strip()
    if not head_ref.startswith('refs/heads/'):
        raise ValueError('Replay requires an attached branch')
    destination = head
    if has_sequence:
        if not isinstance(sequence, dict) or 'todo' not in sequence or 'head' not in sequence:
            raise ValueError('Incomplete sequencer state')
        if set(sequence).difference({'head', 'todo', 'abort-safety', 'opts'}):
            raise ValueError('Unknown sequencer metadata')
        if any(state.get('kind') != 'file' for state in sequence.values()):
            raise ValueError('Sequencer metadata must contain only regular files')
        lines = [line for line in (git_dir / 'sequencer' / 'todo').read_text(
            encoding='utf-8', errors='surrogateescape').splitlines()
                 if line.strip() and not line.lstrip().startswith('#')]
        if len(lines) != 1:
            raise ValueError('Only a single-commit sequencer is supported')
        fields = lines[0].split(maxsplit=2)
        action = 'pick' if operation == 'cherry-pick' else 'revert'
        if len(fields) < 2 or fields[0] != action or _commit(root, fields[1]) != source:
            raise ValueError('Sequencer and replay marker disagree')
        destination = (git_dir / 'sequencer' / 'head').read_text(encoding='ascii').strip()
        if not _FULL_OID.fullmatch(destination) or destination != head:
            raise ValueError('Sequencer includes prior commits or a moved HEAD')
        if 'abort-safety' in sequence:
            safety = (git_dir / 'sequencer' / 'abort-safety').read_text(encoding='ascii').strip()
            if safety != destination:
                raise ValueError('Sequencer abort destination is ambiguous')
        if 'opts' in sequence:
            values = _git(['config', '--file', str(git_dir / 'sequencer' / 'opts'),
                           '--null', '--list'], root)
            allowed = {'options.no-commit': {'false'}, 'options.edit': {'false'},
                       'options.allow-ff': {'false'}, 'options.strategy': {'ort'},
                       'options.allow-empty': {'false'}, 'options.keep-redundant-commits': {'false'}}
            for item in values.split('\0'):
                if not item:
                    continue
                key, _, value = item.partition('\n')
                if key == 'options.mainline' and operation == 'revert':
                    if len(parents) == 1 or not re.fullmatch(r'[1-9][0-9]*', value) or not 1 <= int(value) <= len(parents):
                        raise ValueError('Invalid sequencer mainline')
                elif key not in allowed or value not in allowed[key]:
                    raise ValueError('Unsupported sequencer option: ' + key)
    return {'operation': operation, 'source': source, 'head': head,
            'head_ref': head_ref, 'abort_head': destination}


def _configuration(root: Path) -> str:
    storage_code, storage, storage_error = run_git(['config', '--get', 'extensions.refStorage'], root)
    if storage_code not in (0, 1) or storage.strip() not in {'', 'files'}:
        raise ValueError(storage_error or 'Replay requires the qualified files reference backend')
    code, output, error = run_git(['config', '--get-regexp',
                                 r'^(merge\..*\.driver|filter\..*\.(clean|smudge|process))$'], root)
    if code not in (0, 1):
        raise ValueError(error or 'Cannot inspect replay configuration')
    if output:
        raise ValueError('External merge drivers and content filters are unsupported for replay')
    config = _git(['config', '--null', '--list', '--show-origin'], root)
    replace_base = os.environ.get('GIT_REPLACE_REF_BASE', 'refs/replace/')
    replacements = _git(['for-each-ref', '--format=%(refname) %(objectname)', '--', replace_base], root)
    return _digest({'config': config, 'replace_base': replace_base,
                    'replacement_refs': replacements,
                    'no_replace': os.environ.get('GIT_NO_REPLACE_OBJECTS')})


def _snapshot(root: Path) -> Dict[str, Any]:
    index, error = resolve_active_index(root)
    if error or index is None:
        raise ValueError(error or 'Cannot resolve active index')
    default = Path(_git(['rev-parse', '--absolute-git-dir'], root).strip()) / 'index'
    if default.is_symlink() or index.resolve() != default.resolve():
        raise ValueError('Replay does not support a non-default active index')
    head = _commit(root, 'HEAD')
    ref = _git(['symbolic-ref', '-q', 'HEAD'], root).strip()
    if not ref.startswith('refs/heads/'):
        raise ValueError('Replay requires an attached branch')
    paths = _git(['ls-files', '--cached', '--others', '--exclude-standard', '-z'], root)
    flags = _git(['ls-files', '-v', '-z'], root)
    if any(record and record[0] not in {'H', 'M'} for record in flags.split('\0')):
        raise ValueError('Sparse or hidden index entries are unsupported for replay')
    return {'repository_root': str(root), 'active_index': str(index),
            'head': head, 'head_ref': ref, 'index': fingerprint_index(index),
            'working_files': {p: _file_state(root / p) for p in paths.split('\0') if p},
            'metadata': _metadata(root), 'configuration': _configuration(root)}


def _staged_tree(root: Path, snapshot: Dict[str, Any], report: ReplayReport) -> str:
    index = Path(snapshot['active_index'])
    temporary, error = create_temp_index(index)
    if error or temporary is None:
        raise ValueError(error or 'Cannot prepare continuation tree')
    try:
        shutil.copyfile(index, temporary)
        return _git(['write-tree'], root, isolated_git_env(temporary)).strip()
    finally:
        error = cleanup_temp_index_checked(temporary)
        if error:
            report['blockers'].append(error)
            raise ValueError(error)


def _prediction(root: Path, operation: str, source: str, mainline: Optional[int],
                snapshot: Dict[str, Any]) -> Dict[str, Any]:
    oid = _commit(root, source)
    parents = _parents(root, oid)
    if not parents:
        raise ValueError('Root commits are unsupported')
    if operation == 'cherry-pick':
        if len(parents) != 1 or mainline is not None:
            raise ValueError('Cherry-pick requires one non-merge commit')
        parent = parents[0]
        base, other = parent, oid
    else:
        if len(parents) == 1:
            if mainline is not None:
                raise ValueError('--mainline applies only to merge commits')
            parent = parents[0]
        else:
            if mainline is None or isinstance(mainline, bool) or not 1 <= mainline <= len(parents):
                raise ValueError('A merge revert requires a valid explicit --mainline')
            parent = parents[mainline - 1]
        code, _, error = run_git(['merge-base', '--is-ancestor', oid, snapshot['head']], root)
        if code:
            raise ValueError(error or 'Revert target must be an ancestor of HEAD')
        base, other = oid, parent
    patch = _git(['diff', '--no-ext-diff', '--no-textconv', '--binary', base, other, '--'], root)
    paths = [p for p in _git(['diff', '--name-only', '-z', base, other, '--'], root).split('\0') if p]
    attributes = _git(['check-attr', '-z', '-a', '--', *paths], root) if paths else ''
    fields = attributes.split('\0')
    for pos in range(0, len(fields) - 2, 3):
        if fields[pos + 1] == 'merge' and fields[pos + 2] not in {'set', 'unset', 'unspecified', 'text', 'binary', 'union'}:
            raise ValueError('Unsupported merge attribute for replay')
        if fields[pos + 1] in {'filter', 'working-tree-encoding'} and fields[pos + 2] not in {'unset', 'unspecified'}:
            raise ValueError('Unsupported content attributes for replay')
    code, output, error = run_git(
        [*_NATIVE_ARGS, '-c', 'core.hooksPath=' + os.devnull,
         'merge-tree', '--write-tree', '--name-only', '--no-messages', '-z',
         '--merge-base=' + base, snapshot['head'], other], root,
        env={'GIT_OPTIONAL_LOCKS': '0'},
    )
    fields = [item for item in output.split('\0') if item]
    if code not in (0, 1) or not fields or not _FULL_OID.fullmatch(fields[0]):
        raise ValueError('This Git cannot safely predict replay with an explicit merge base')
    return {'source': source, 'source_oid': oid, 'source_parent': parent,
            'parents': [{'number': number, 'oid': p, 'subject': _git(['show', '-s', '--format=%s', p], root).strip()}
                        for number, p in enumerate(parents, 1)], 'mainline': mainline,
            'patch_sha256': hashlib.sha256(patch.encode('utf-8', 'surrogateescape')).hexdigest(),
            'intended_paths': paths, 'attributes': attributes,
            'predicted_tree': fields[0] if code == 0 else '',
            'predicted_conflicts': fields[1:] if code else []}


def _prepare(root: Path, operation: str, action: str, source: Optional[str],
             mainline: Optional[int], show_diff: bool, report: ReplayReport) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    before = _snapshot(root)
    if action == 'start':
        if source is None:
            raise ValueError('Specify one explicit source commit')
        details = _prediction(root, operation, source, mainline, before)
        paths = set(details['intended_paths']) | set(details['predicted_conflicts'])
        if details['predicted_tree']:
            paths.update(p for p in _git(['diff', '--no-renames', '--name-only', '-z',
                                          before['head'], details['predicted_tree'], '--'], root).split('\0') if p)
        tracked = set(_git(['ls-tree', '-r', '--name-only', '-z', before['head']], root).split('\0'))
        for path in paths:
            location = root / path
            for parent in location.parents:
                if parent == root:
                    break
                if parent.is_symlink():
                    raise ValueError('Replay path has a symlinked parent: ' + path)
            if path not in tracked and (location.exists() or location.is_symlink()):
                raise ValueError('Replay would overwrite an untracked or ignored path: ' + path)
        details['intended_paths'] = sorted(paths)
    else:
        identity = single_commit_operation(root)
        if identity is None or identity['operation'] != operation:
            raise ValueError('No matching single-commit native ' + operation + ' is active')
        if source is not None or mainline is not None:
            raise ValueError('Source and mainline apply only to replay start')
        details = {'identity': identity, 'source_oid': identity['source'],
                   'predicted_tree': '', 'predicted_conflicts': [],
                   'intended_paths': [p for p in _git(['diff', '--name-only', '-z', 'HEAD', '--'], root).split('\0') if p]}
        if action == 'continue':
            if _git(['ls-files', '--unmerged', '-z'], root):
                raise ValueError('Resolve every unmerged path before continuation')
            details['predicted_tree'] = _staged_tree(root, before, report)
        else:
            details['abort_head'] = identity['abort_head']
    if action == 'start' and _commit(root, source or '') != details['source_oid']:
        raise ValueError('Source selection changed during replay preparation')
    if _snapshot(root) != before:
        raise ValueError('Repository state changed during replay preparation')
    report.update(starting_head=before['head'], starting_ref=before['head_ref'],
                  source_oid=details['source_oid'], source_parent=details.get('source_parent', ''),
                  mainline=mainline, parents=details.get('parents', []),
                  patch_sha256=details.get('patch_sha256', ''),
                  intended_paths=details['intended_paths'],
                  predicted_conflicts=details['predicted_conflicts'],
                  prepared_tree=details['predicted_tree'], abort_head=details.get('abort_head', ''),
                  expected_state=_digest({'operation': operation, 'action': action,
                                          'before': before, 'details': details}))
    if show_diff:
        if action == 'abort':
            report['diff'] = _git(['diff', '--no-ext-diff', '--no-textconv', '--binary', 'HEAD', '--'], root)
            report['diff_kind'] = 'discarded_working_changes'
        elif details['predicted_tree']:
            report['diff'] = _git(['diff', '--no-ext-diff', '--no-textconv', '--binary',
                                   before['head'], details['predicted_tree'], '--'], root)
            report['diff_kind'] = 'prepared_tree'
        else:
            left, right = ((details['source_parent'], details['source_oid'])
                           if operation == 'cherry-pick' else (details['source_oid'], details['source_parent']))
            report['diff'] = _git(['diff', '--no-ext-diff', '--no-textconv', '--binary', left, right, '--'], root)
            report['diff_kind'] = 'source_patch'
    if _snapshot(root) != before:
        raise ValueError('Repository state changed during replay inspection')
    return before, details


def _verify(root: Path, operation: str, action: str, before: Dict[str, Any],
            details: Dict[str, Any], report: ReplayReport) -> None:
    after = _snapshot(root)
    report['ending_head'] = after['head']
    report['ending_ref'] = after['head_ref']
    if after['head_ref'] != before['head_ref'] or after['configuration'] != before['configuration']:
        raise ValueError('Attached ref or configuration changed during replay')
    metadata = _metadata(root)
    if (any(state.get('kind') != 'missing' for name, state in metadata.items() if name != 'AUTO_MERGE')
            or _unfinished_git_operation(root) is not None or single_commit_operation(root) is not None):
        raise ValueError('Native replay metadata remains after execution')
    tree = _staged_tree(root, after, report)
    commit_tree = _git(['show', '-s', '--format=%T', 'HEAD'], root).strip()
    if metadata['AUTO_MERGE'].get('kind') != 'missing':
        auto_tree = _git(['rev-parse', '--verify', 'AUTO_MERGE^{tree}'], root).strip()
        if (auto_tree != commit_tree and metadata['AUTO_MERGE'] != before['metadata']['AUTO_MERGE']):
            raise ValueError('Unexpected auxiliary AUTO_MERGE ref after replay')
        report['auto_merge_tree'] = auto_tree
    else:
        report['auto_merge_tree'] = ''
    if action == 'abort':
        if after['head'] != details['abort_head'] or tree != commit_tree:
            raise ValueError('Abort did not restore the previewed HEAD and index')
        code, _, _ = run_git(['-c', 'core.fsmonitor=false', 'diff', '--quiet', '--no-ext-diff', '--no-textconv'], root,
                             env={'GIT_OPTIONAL_LOCKS': '0'})
        if code:
            raise ValueError('Abort left working changes requiring inspection')
        for path, state in before['working_files'].items():
            if path not in details['intended_paths'] and after['working_files'].get(path) != state:
                raise ValueError('Abort changed an unrelated working path')
        report.update(outcome='aborted', message='Native ' + operation + ' aborted to the previewed HEAD')
    else:
        expected_tree = details['predicted_tree']
        if not expected_tree:
            raise ValueError('Conflict-predicted replay unexpectedly published a commit; inspect its tree')
        if (after['head'] == before['head'] or _parents(root, after['head']) != [before['head']]
                or (expected_tree and commit_tree != expected_tree) or tree != commit_tree):
            raise ValueError('Published replay commit does not match the expected parent and tree')
        if action == 'continue':
            if after['working_files'] != before['working_files']:
                raise ValueError('Working contents changed during continuation')
        else:
            code, state = _mutation_preflight(root, require_clean=True, ignore_transaction_lock=True)
            if code:
                raise ValueError('Replay did not leave a clean index and working tree: ' + '; '.join(state['blockers']))
        report.update(outcome='completed', message='Verified one new ' + operation + ' commit')


def replay(operation: str, source: Optional[str], *, action: str = 'start',
           mainline: Optional[int] = None, expected_state: Optional[str] = None,
           expected_tree: Optional[str] = None, confirm: bool = False,
           dry_run: bool = False, show_diff: bool = False,
           cwd: Optional[Path] = None) -> Tuple[int, ReplayReport]:
    """Prepare and execute one pinned native replay action, with no journal."""
    root, error = resolve_repo_root(cwd)
    report: ReplayReport = {
        'schema_version': 1, 'operation': operation, 'action': action, 'outcome': 'rejected',
        'repository_root': str(root) if root else '', 'starting_head': '', 'ending_head': '',
        'starting_ref': '', 'ending_ref': '', 'source_oid': '', 'source_parent': '',
        'mainline': mainline, 'parents': [], 'patch_sha256': '', 'intended_paths': [],
        'predicted_conflicts': [], 'prepared_tree': '', 'abort_head': '', 'expected_state': '',
        'auto_merge_tree': None,
        'blockers': [], 'cleanup_complete': False, 'recovery_action': 'Inspect repository and native operation state',
        'message': '', 'exit_code': 1,
    }
    started = False
    try:
        if error or root is None:
            raise ValueError(error or 'Not a Git repository')
        if operation not in {'cherry-pick', 'revert'} or action not in {'start', 'continue', 'abort'}:
            raise ValueError('Invalid native replay operation or action')
        if show_diff and not dry_run:
            raise ValueError('--show-diff requires --dry-run')
        if dry_run and (expected_state is not None or expected_tree is not None or confirm):
            raise ValueError('Expectations and confirmation apply only to execution')
        if not dry_run and (expected_state is None or not re.fullmatch('[0-9a-f]{64}', expected_state)):
            raise ValueError('Execution requires --expect-state from preview')
        if expected_tree is not None and not _FULL_OID.fullmatch(expected_tree):
            raise ValueError('--expect-tree requires a full tree OID')
        if (action == 'abort' and not dry_run and not confirm) or (confirm and action != 'abort'):
            raise ValueError('Confirmation is required only for abort execution')
        if action == 'abort' and expected_tree is not None:
            raise ValueError('Abort uses a state expectation, not a tree expectation')
        allowed = frozenset({operation}) if action != 'start' else frozenset()
        with transaction_signal_guard():
            _configuration(root)
            code, state = _mutation_preflight(root, require_clean=action == 'start',
                                              allowed_unfinished_operations=allowed,
                                              allow_unmerged_paths=action == 'abort')
            if code:
                raise ValueError('; '.join(state['blockers']))
            before, details = _prepare(root, operation, action, source, mainline, show_diff, report)
            with _native_operation_guard(root, allowed_operations=allowed,
                                         allow_unmerged_paths=action == 'abort') as error:
                if error:
                    raise ValueError(error)
                code, state = _mutation_preflight(root, require_clean=action == 'start',
                                                  ignore_transaction_lock=True,
                                                  allowed_unfinished_operations=allowed,
                                                  allow_unmerged_paths=action == 'abort')
                if code:
                    raise ValueError('; '.join(state['blockers']))
                locked_before, locked_details = _prepare(root, operation, action, source, mainline, show_diff, report)
                if locked_before != before or locked_details != details:
                    raise ValueError('Replay state changed while acquiring the lock')
                if dry_run:
                    report.update(outcome='ready', message='Native ' + operation + ' ' + action + ' ready')
                else:
                    if expected_state != report['expected_state']:
                        raise ValueError('Replay state changed after preview; preview again')
                    if details['predicted_tree'] and expected_tree != details['predicted_tree']:
                        raise ValueError('Execution requires --expect-tree matching the complete prepared tree')
                    if not details['predicted_tree'] and expected_tree is not None:
                        raise ValueError('No complete result tree is available for this action')
                    if (action == 'start' and _commit(root, source or '') != details['source_oid']):
                        raise ValueError('Source selection changed immediately before replay')
                    if _snapshot(root) != before:
                        raise ValueError('Repository state changed immediately before replay')
                    if action == 'start':
                        args = [operation, '--no-edit']
                        if operation == 'cherry-pick':
                            args.append('--no-ff')
                        if mainline is not None:
                            args.extend(['--mainline', str(mainline)])
                        args.append(details['source_oid'])
                    else:
                        args = [operation, '--' + action]
                    started = True
                    code, _, _ = run_git([*_NATIVE_ARGS, *args], root, env=_NATIVE_ENV)
                    report['ending_head'] = _commit(root, 'HEAD')
                    if code:
                        report['outcome'] = 'stopped'
                        raise ValueError('Native ' + operation + ' stopped; inspect conflicts, empty changes, and native state')
                    _verify(root, operation, action, before, details, report)
    except (OSError, ValueError, UnicodeError, TransactionInterrupted) as exc:
        report['blockers'].append(str(exc))
    if root is not None:
        code, state = _mutation_preflight(root, allowed_unfinished_operations=frozenset({operation}),
                                          allow_unmerged_paths=True)
        report['cleanup_complete'] = not code and not any('clean preview index' in b for b in report['blockers'])
        if code and not report['blockers']:
            report['blockers'].extend(state['blockers'])
        try:
            identity = single_commit_operation(root)
            if identity and identity['operation'] == operation:
                report['recovery_action'] = 'Resolve explicit unmerged paths, then preview ' + operation + ' --continue; or preview confirmed --abort'
            elif _unfinished_git_operation(root) is None:
                report['recovery_action'] = 'Inspect HEAD, index, and working files; no matching replay continuation is available'
            report['ending_head'] = _commit(root, 'HEAD')
        except (OSError, ValueError, UnicodeError):
            report['recovery_action'] = 'Inspect malformed or mixed native operation metadata; do not retry automatically'
    success = not report['blockers'] and report['outcome'] in {'ready', 'completed', 'aborted'}
    report['exit_code'] = 0 if success else (2 if started or any('clean preview index' in b for b in report['blockers']) else 1)
    if report['blockers']:
        if started and report['outcome'] == 'rejected':
            report['outcome'] = 'attention_required'
        report['message'] = '; '.join(report['blockers'])
    return report['exit_code'], report
