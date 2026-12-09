"""Backed-up restoration of one working file with a versioned recovery journal."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .index_edit import _digest, _entries, _file_state, _git as _controlled_git
from .results import RestoreReport
from .run import resolve_repo_root, run_git
from .safety import mutation_guard
from .sequencer import _metadata
from .transaction import (
    TransactionInterrupted, acquire_transaction_lock, release_transaction_lock,
    fingerprint_index, isolated_git_env, resolve_active_index,
    transaction_journal_path, transaction_lock_path, transaction_signal_guard,
    _remove_journal_durably,
    create_temp_index, cleanup_temp_index_checked,
)

RESTORE_JOURNAL_SCHEMA_VERSION = 3
_OID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')
_HASH = re.compile(r'[0-9a-f]{64}')


def _git(args: List[str], root: Path, env: Optional[Dict[str, str]] = None) -> str:
    environment = {'GIT_OPTIONAL_LOCKS': '0'}
    environment.update(env or {})
    return _controlled_git(args, root, environment)


def _canonical(root: Path, raw: str, cwd: Path) -> str:
    if not raw or '\0' in raw:
        raise ValueError('List one explicit literal tracked file')
    candidate = Path(os.path.abspath(str(cwd / raw))) if not Path(raw).is_absolute() else Path(os.path.abspath(raw))
    try:
        relative = candidate.relative_to(root)
    except ValueError:
        raise ValueError('Restore path is outside the repository')
    if not relative.parts or any(part.casefold() == '.git' for part in relative.parts):
        raise ValueError('Restore requires one working file outside Git metadata')
    for parent in candidate.parents:
        if parent == root:
            break
        if parent.is_symlink():
            raise ValueError('Restore path has a symlinked parent')
        if parent.exists() and not parent.is_dir():
            raise ValueError('Restore parent is not a directory')
    if candidate.is_symlink() or candidate.is_dir():
        raise ValueError('Restore accepts a regular file or tracked deletion')
    return relative.as_posix()


def _content_state(data: Optional[bytes], mode: int = 0) -> Dict[str, Any]:
    if data is None:
        return {'kind': 'missing', 'sha256': '', 'size': 0, 'mode': 0}
    return {'kind': 'file', 'sha256': hashlib.sha256(data).hexdigest(),
            'size': len(data), 'mode': mode}


def _read_regular(path: Path) -> Tuple[Optional[bytes], Dict[str, Any]]:
    try:
        before = path.lstat()
    except FileNotFoundError:
        return None, {'kind': 'missing', 'sha256': '', 'size': 0, 'mode': 0}
    if not stat.S_ISREG(before.st_mode):
        raise ValueError('Restore destination and artifacts must be regular files')
    descriptor = os.open(str(path), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(descriptor, 'rb') as handle:
        opened = os.fstat(handle.fileno())
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise ValueError('File identity changed while reading restore contents')
        data = handle.read()
        after = os.fstat(handle.fileno())
    current = path.lstat()
    if ((after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) !=
            (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            or (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino)):
        raise ValueError('File changed while reading restore contents')
    return data, _content_state(data, stat.S_IMODE(after.st_mode))


def _head(root: Path) -> Dict[str, str]:
    code, ref, error = run_git(['symbolic-ref', '-q', 'HEAD'], root)
    if code not in (0, 1):
        raise ValueError(error or 'Cannot inspect HEAD reference')
    head_code, oid, error = run_git(['rev-parse', '--verify', 'HEAD'], root)
    if head_code:
        exists, _, _ = run_git(['show-ref', '--verify', '--quiet', ref.strip()], root)
        if code or exists != 1:
            raise ValueError(error or 'Cannot inspect HEAD')
        oid = ''
    return {'oid': oid.strip(), 'ref': ref.strip()}


def _reserved(index: Path, location: Path) -> bool:
    if location == index:
        return True
    try:
        relative = location.relative_to(index.parent)
    except ValueError:
        return False
    return bool(relative.parts) and (relative.parts[0].startswith(index.name + '.git-fence')
                                     or relative.parts[0] == index.name + '.lock')


def _identity(path: Path) -> Dict[str, int]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {}
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Restore destination is not a regular file')
    return {'device': info.st_dev, 'inode': info.st_ino, 'mtime_ns': info.st_mtime_ns}


def _parents_state(root: Path, path: str) -> Dict[str, Any]:
    parents: Dict[str, Any] = {}
    for parent in (root / path).parents:
        if parent == root:
            break
        try:
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError('Restore parent is not a plain directory')
            parents[parent.relative_to(root).as_posix()] = {'device': info.st_dev, 'inode': info.st_ino}
        except FileNotFoundError:
            parents[parent.relative_to(root).as_posix()] = {'kind': 'missing'}
    return parents


def _snapshot(root: Path, index: Path, path: str, *, ignored_temporary: Optional[Path] = None) -> Dict[str, Any]:
    if _canonical(root, path, root) != path or _reserved(index, root / path):
        raise ValueError('Restore path aliases the active index or transaction metadata')
    data, destination = _read_regular(root / path)
    del data
    identity = _identity(root / path)
    parents = _parents_state(root, path)
    working: Dict[str, Any] = {}
    for item in _git(['ls-files', '--cached', '--others', '--exclude-standard', '-z'], root).split('\0'):
        location = root / item
        if not item or item == path or location == ignored_temporary or _reserved(index, location):
            continue
        if location.is_dir() and not location.is_symlink():
            working[item] = {'kind': 'directory'}
        else:
            working[item] = _file_state(location)
    return {'repository_root': str(root), 'active_index': str(index),
            'head': _head(root), 'index': fingerprint_index(index),
            'destination': destination, 'identity': identity, 'parents': parents,
            'working': working, 'metadata': _metadata(root),
            'configuration': _digest(_git(['config', '--null', '--list', '--show-origin'], root)),
            'attributes': _digest(_git(['check-attr', '-z', '-a', '--', path], root))}


def _tree_entry(root: Path, tree: str, path: str, *, validate: bool = True) -> Optional[Dict[str, str]]:
    if not tree:
        return None
    output = _git(['ls-tree', '-r', '-z', tree, '--', ':(literal)' + path], root)
    records = [item for item in output.split('\0') if item]
    if not records:
        return None
    if len(records) != 1:
        raise ValueError('Restore source does not identify one literal file')
    information, observed = records[0].split('\t', 1)
    mode, kind, oid = information.split()
    if observed != path or (validate and (kind != 'blob' or mode not in {'100644', '100755'})):
        raise ValueError('Restore rejects source symlinks, submodules, and directories')
    return {'mode': mode, 'oid': oid}


@contextmanager
def _source_index(root: Path, index: Path, source_oid: str, report: RestoreReport) -> Iterator[Dict[str, str]]:
    temporary, error = create_temp_index(index)
    if error or temporary is None:
        raise ValueError(error or 'Cannot prepare restore source index')
    try:
        env = isolated_git_env(temporary)
        if source_oid:
            _git(['read-tree', source_oid], root, env)
        elif index.exists():
            shutil.copyfile(index, temporary)
        else:
            _git(['read-tree', '--empty'], root, env)
        yield env
    finally:
        error = cleanup_temp_index_checked(temporary)
        if error:
            report['blockers'].append('Failed to clean restore source index: ' + error)


def _source_attributes(root: Path, index: Path, path: str, source_oid: str, report: RestoreReport) -> str:
    with _source_index(root, index, source_oid, report) as env:
        return _digest(_git(['check-attr', '--cached', '-z', '-a', '--', path], root, env))


def _prepare(root: Path, index: Path, path: str, source: Optional[str], report: RestoreReport,
             show_diff: bool) -> Dict[str, Any]:
    before = _snapshot(root, index, path)
    entries = _entries(root)
    stage = entries.get(path, [])
    if len(stage) > 1 or any(item.split()[2] != '0' for item in stage):
        raise ValueError('Unmerged entries are unsupported')
    current = None
    if stage:
        mode, oid, _ = stage[0].split()
        if mode not in {'100644', '100755'}:
            raise ValueError('Restore rejects symlinks and submodules')
        current = {'mode': mode, 'oid': oid}
    head_entry = _tree_entry(root, before['head']['oid'], path, validate=False)
    flags = _git(['ls-files', '-v', '-z', '--', ':(literal)' + path], root)
    if any(item and item[0] != 'H' for item in flags.split('\0')):
        raise ValueError('Sparse or hidden selected entries are unsupported')
    sparse_code, sparse, sparse_error = run_git(['config', '--bool', 'core.sparseCheckout'], root)
    if sparse_code not in (0, 1) or sparse.strip() == 'true':
        raise ValueError(sparse_error or 'Sparse checkout is unsupported')
    source_oid = ''
    if source is not None:
        if not source or source.startswith('-'):
            raise ValueError('Specify one explicit source commit')
        source_oid = _git(['rev-parse', '--verify', source + '^{commit}'], root).strip()
        if not _OID.fullmatch(source_oid):
            raise ValueError('Cannot resolve source commit')
        selected = _tree_entry(root, source_oid, path)
    else:
        selected = current
    if current is None and head_entry is None:
        if before['destination']['kind'] != 'missing':
            raise ValueError('Restore would overwrite an untracked destination')
        if selected is None:
            raise ValueError('Path is not tracked by the index, HEAD, or source')
    attributes = _git(['check-attr', '-z', 'filter', 'working-tree-encoding', '--', path], root).split('\0')
    for offset in range(0, len(attributes) - 2, 3):
        if attributes[offset + 2] not in {'unspecified', 'unset'}:
            raise ValueError('Custom content filters and encodings are unsupported')
    prepared_data: Optional[bytes] = None
    prepared_mode = 0
    directory = Path(tempfile.mkdtemp(prefix=index.name + '.git-fence-restore-preview-', dir=str(index.parent)))
    try:
        with _source_index(root, index, source_oid, report) as env:
            checkout_attributes = _git(['check-attr', '--cached', '-z', '-a', '--', path], root, env)
            values = _git(['check-attr', '--cached', '-z', 'filter', 'working-tree-encoding', '--', path], root, env).split('\0')
            if any(values[offset + 2] not in {'unspecified', 'unset'} for offset in range(0, len(values) - 2, 3)):
                raise ValueError('Source checkout requires unsupported filters or encodings')
            if selected:
                worktree = directory / 'files';worktree.mkdir()
                _git(['checkout-index', '--prefix=' + str(worktree) + os.sep, '--', path], root, env)
                prepared_data, state = _read_regular(worktree / path)
                prepared_mode = state['mode']
            if _git(['check-attr', '--cached', '-z', '-a', '--', path], root, env) != checkout_attributes:
                raise ValueError('Source attributes changed during restore preparation')
        new = _content_state(prepared_data, prepared_mode)
        old_data, old = _read_regular(root / path)
        if old != before['destination'] or _snapshot(root, index, path) != before:
            raise ValueError('Restore state changed during preparation')
        if source is not None and _git(['rev-parse', '--verify', source + '^{commit}'], root).strip() != source_oid:
            raise ValueError('Restore source changed during preparation')
        state = {'before': before, 'path': path, 'source': source,
                 'source_oid': source_oid, 'entry': selected, 'new': new,
                 'checkout_attributes': _digest(checkout_attributes)}
        report.update(intended_paths=[path], source=source or 'index', source_oid=source_oid,
                      starting_head=before['head']['oid'], old_index=before['index'],
                      blob_oid=selected['oid'] if selected else '', blob_mode=selected['mode'] if selected else '',
                      old_exists=old['kind'] == 'file', new_exists=new['kind'] == 'file',
                      old_content_sha256=old['sha256'], new_content_sha256=new['sha256'],
                      discarded_byte_count=0 if old == new else old['size'], old_mode=old['mode'],
                      new_byte_count=new['size'], intended_mode=new['mode'], deletion=selected is None,
                      expected_state=_digest({'operation': 'restore', **state}))
        if show_diff:
            left, right = directory / 'before', directory / 'after'
            left.write_bytes(old_data or b'');right.write_bytes(prepared_data or b'')
            if old['kind'] == 'file':
                left.chmod(old['mode'])
            if new['kind'] == 'file':
                right.chmod(new['mode'])
            code, output, error = run_git(['diff', '--no-index', '--no-ext-diff', '--no-textconv', '--binary',
                                          '--', str(left), str(right)], root)
            if code not in (0, 1):
                raise ValueError(error or 'Cannot display restore diff')
            report['diff'] = output
        return {'before': before, 'new': new, 'old_data': old_data, 'data': prepared_data,
                'checkout_attributes': _digest(checkout_attributes),
                'source': {'argument': source, 'commit_oid': source_oid,
                           'blob_oid': selected['oid'] if selected else '',
                           'mode': selected['mode'] if selected else ''}}
    finally:
        try:
            shutil.rmtree(directory)
        except OSError as exc:
            report['blockers'].append('Failed to clean restore preparation: ' + str(exc))


def _valid_state(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != {'kind', 'sha256', 'size', 'mode'}:
        return False
    if (type(value['size']) is not int or value['size'] < 0 or type(value['mode']) is not int
            or not 0 <= value['mode'] <= 0o7777):
        return False
    if value['kind'] == 'missing':
        return value['sha256'] == '' and value['size'] == 0 and value['mode'] == 0
    return value['kind'] == 'file' and isinstance(value['sha256'], str) and bool(_HASH.fullmatch(value['sha256']))


def _artifact_path(index: Path, raw: str, transaction_id: str, label: str) -> Path:
    path = Path(raw)
    prefix = index.name + '.git-fence-restore-' + label + '-' + transaction_id + '-'
    if (not path.is_absolute() or path.parent != index.parent
            or not re.fullmatch(re.escape(prefix) + r'[a-zA-Z0-9_-]+', path.name)
            or path.is_symlink()):
        raise ValueError('Restore recovery artifact has a foreign or unsafe path')
    return path


def validate_restore_journal(raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate the distinct restore variant without accepting commit-only fields."""
    try:
        required = {'schema_version', 'operation', 'transaction_id', 'phase', 'intent',
                    'repository_root', 'active_index', 'path', 'old', 'new', 'source',
                    'backup', 'prepared', 'destination_temp', 'context', 'checkout_attributes',
                    'created_directories'}
        if set(raw) != required or raw['schema_version'] != RESTORE_JOURNAL_SCHEMA_VERSION or raw['operation'] != 'restore':
            raise ValueError('Unsupported restore recovery journal shape or version')
        identifier = raw['transaction_id']
        if not isinstance(identifier, str) or not re.fullmatch('[0-9a-f]{32}', identifier):
            raise ValueError('Invalid restore transaction identity')
        if raw['phase'] not in {'prepared', 'replacement_started', 'verified'} or raw['intent'] not in {'restore', 'rollback'}:
            raise ValueError('Invalid restore recovery phase or intent')
        for key in ('repository_root', 'active_index', 'path', 'backup', 'prepared', 'destination_temp', 'checkout_attributes'):
            if not isinstance(raw[key], str) or '\0' in raw[key]:
                raise ValueError('Invalid restore recovery string field')
        root, index = Path(raw['repository_root']), Path(raw['active_index'])
        if not root.is_absolute() or root != root.resolve() or not index.is_absolute() or index != index.resolve():
            raise ValueError('Restore recovery paths must be canonical and absolute')
        if _canonical(root, raw['path'], root) != raw['path'] or _reserved(index, root / raw['path']):
            raise ValueError('Unsafe restore recovery destination')
        _artifact_path(index, raw['backup'], identifier, 'backup')
        _artifact_path(index, raw['prepared'], identifier, 'prepared')
        destination_temp = root.joinpath(raw['path']).parent / ('.git-fence-restore-' + identifier)
        if Path(raw['destination_temp']) != destination_temp or destination_temp.is_symlink():
            raise ValueError('Restore destination temporary path is foreign or unsafe')
        if not _valid_state(raw['old']) or not _valid_state(raw['new']):
            raise ValueError('Invalid restore content state')
        source = raw['source']
        if (not isinstance(source, dict) or set(source) != {'argument', 'commit_oid', 'blob_oid', 'mode'}
                or source['argument'] is not None and not isinstance(source['argument'], str)
                or not isinstance(source['commit_oid'], str) or source['commit_oid'] and not _OID.fullmatch(source['commit_oid'])
                or not isinstance(source['blob_oid'], str) or source['blob_oid'] and not _OID.fullmatch(source['blob_oid'])
                or source['mode'] not in {'', '100644', '100755'}):
            raise ValueError('Invalid restore source identity')
        if not _HASH.fullmatch(raw['checkout_attributes']):
            raise ValueError('Invalid restore attribute fingerprint')
        if (not isinstance(raw['context'], dict)
                or raw['context'].get('repository_root') != str(root)
                or raw['context'].get('active_index') != str(index)):
            raise ValueError('Restore context belongs to another repository or index')
        context = raw['context']
        context_fields = {'repository_root', 'active_index', 'head', 'index', 'destination',
                          'identity', 'parents', 'working', 'metadata', 'configuration', 'attributes'}
        if set(context) != context_fields or context['destination'] != raw['old']:
            raise ValueError('Restore context does not match the captured original')
        head = context['head']
        if (not isinstance(head, dict) or set(head) != {'oid', 'ref'}
                or not isinstance(head['oid'], str) or head['oid'] and not _OID.fullmatch(head['oid'])
                or not isinstance(head['ref'], str)):
            raise ValueError('Invalid restore HEAD snapshot')
        if (not isinstance(context['index'], str) or context['index'] != 'missing' and not _HASH.fullmatch(context['index'])
                or any(not isinstance(context[key], str) or not _HASH.fullmatch(context[key]) for key in ('configuration', 'attributes'))
                or any(not isinstance(context[key], dict) for key in ('identity', 'parents', 'working', 'metadata'))):
            raise ValueError('Invalid restore repository snapshot')
        if raw['new']['kind'] == 'file' and (not source['blob_oid'] or not source['mode']):
            raise ValueError('Restored file lacks a source blob identity')
        if raw['new']['kind'] == 'missing' and (source['blob_oid'] or source['mode']):
            raise ValueError('Restore deletion has an unexpected source blob')
        if (source['argument'] is None and source['commit_oid']
                or source['argument'] is not None and (not source['argument'] or not source['commit_oid'])):
            raise ValueError('Restore source argument and commit identity disagree')
        if not isinstance(raw['created_directories'], list):
            raise ValueError('Invalid created directory inventory')
        allowed_parents = {p.relative_to(root).as_posix() for p in (root / raw['path']).parents if p != root and root in p.parents}
        if any(not isinstance(p, str) or p not in allowed_parents for p in raw['created_directories']):
            raise ValueError('Restore created directory inventory contains foreign paths')
        return raw, None
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return None, 'Restore recovery journal is invalid: ' + str(exc)


def _artifact_data(journal: Dict[str, Any], key: str, *, missing_ok: bool = False) -> Optional[bytes]:
    path = _artifact_path(Path(journal['active_index']), journal[key], journal['transaction_id'], key)
    data, state = _read_regular(path)
    expected = journal['old' if key == 'backup' else 'new']
    if data is None:
        if missing_ok:
            return None
        raise ValueError('Restore recovery artifact is missing: ' + str(path))
    digest = expected['sha256'] if expected['kind'] == 'file' else hashlib.sha256(b'').hexdigest()
    if state['sha256'] != digest or state['size'] != expected['size']:
        raise ValueError('Restore recovery artifact is corrupt: ' + str(path))
    return data


def _write_artifact(index: Path, identifier: str, label: str, data: bytes,
                    owned: Dict[Path, Tuple[int, int]]) -> Path:
    descriptor, raw = tempfile.mkstemp(prefix=index.name + '.git-fence-restore-' + label + '-' + identifier + '-',
                                      dir=str(index.parent))
    path = Path(raw)
    identity = os.fstat(descriptor)
    owned[path] = (identity.st_dev, identity.st_ino)
    with os.fdopen(descriptor, 'wb') as handle:
        handle.write(data);handle.flush();os.fsync(handle.fileno())
    return path


def _save(journal_path: Path, journal: Dict[str, Any], *, exclusive: bool = False) -> None:
    expected = getattr(journal, '_fingerprint', None)
    if not exclusive and (expected is None or fingerprint_index(journal_path) != expected):
        raise ValueError('Restore journal changed before phase publication')
    descriptor, raw = tempfile.mkstemp(prefix=journal_path.name + '.' + journal['transaction_id'] + '.',
                                      suffix='.tmp', dir=str(journal_path.parent))
    temporary = Path(raw)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(journal, handle, sort_keys=True, ensure_ascii=True)
            handle.write('\n');handle.flush();os.fsync(handle.fileno())
        if exclusive:
            os.link(temporary, journal_path)
        else:
            if fingerprint_index(journal_path) != expected:
                raise ValueError('Restore journal changed before atomic phase replacement')
            os.replace(temporary, journal_path)
        _sync_directory(journal_path.parent)
        data, _ = _read_regular(journal_path)
        if data is None or json.loads(data.decode('utf-8')) != dict(journal):
            raise ValueError('Restore journal changed immediately after publication')
        journal._fingerprint = hashlib.sha256(data).hexdigest()
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise OSError('Failed to clean restore journal preparation: ' + str(exc))


def _make_parents(root: Path, journal: Dict[str, Any], journal_path: Path,
                  expected: Dict[str, Any]) -> Dict[str, Any]:
    parent = root.joinpath(journal['path']).parent
    chain = []
    while parent != root:
        chain.append(parent);parent = parent.parent
    expected = dict(expected)
    for directory in reversed(chain):
        if (_canonical(root, journal['path'], root) != journal['path']
                or _parents_state(root, journal['path']) != expected):
            raise ValueError('Restore parent identity changed during preparation')
        if directory.exists():
            continue
        directory.mkdir()
        relative = directory.relative_to(root).as_posix()
        info = directory.lstat()
        expected[relative] = {'device': info.st_dev, 'inode': info.st_ino}
        journal['created_directories'].append(relative)
        _save(journal_path, journal)
    return expected


def _sync_directory(path: Path) -> None:
    if os.name != 'nt':
        descriptor = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _replace(root: Path, journal: Dict[str, Any], desired: Dict[str, Any], data: Optional[bytes],
             journal_path: Path, expected_destination: Dict[str, Any], expected_identity: Dict[str, int], expected_parents: Dict[str, Any],
             *, allow_existing: bool = False) -> Dict[str, Any]:
    index = Path(journal['active_index'])
    path = journal['path']
    if _canonical(root, path, root) != path:
        raise ValueError('Restore parent paths changed before replacement')
    _, current = _read_regular(root / path)
    if current != expected_destination or _identity(root / path) != expected_identity:
        raise ValueError('Destination changed before restore replacement')
    original_parents = _parents_state(root, path)
    if original_parents != expected_parents:
        raise ValueError('Restore parent identity changed before replacement')
    journal['phase'] = 'replacement_started';_save(journal_path, journal)
    if desired['kind'] == 'missing':
        if (_canonical(root, path, root) != path or _read_regular(root / path)[1] != expected_destination
                or _identity(root / path) != expected_identity or _parents_state(root, path) != original_parents):
            raise ValueError('Destination or parents changed before deletion')
        if current['kind'] == 'file':
            (root / path).unlink()
            _sync_directory((root / path).parent)
        return original_parents
    parents = _make_parents(root, journal, journal_path, original_parents)
    temporary = Path(journal['destination_temp'])
    if temporary.exists() or temporary.is_symlink():
        if not allow_existing:
            raise ValueError('Destination preparation path already exists; preserve it')
        existing, _ = _read_regular(temporary)
        if existing not in (data, _artifact_data(journal, 'backup'), _artifact_data(journal, 'prepared')):
            raise ValueError('Unknown destination preparation artifact; preserve it for inspection')
        temporary.unlink()
    descriptor = os.open(str(temporary), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, 'wb') as handle:
        handle.write(data or b'');handle.flush()
        os.chmod(str(temporary), desired['mode'])
        os.fsync(handle.fileno())
    if (_canonical(root, path, root) != path or _read_regular(root / path)[1] != expected_destination
            or _identity(root / path) != expected_identity or _parents_state(root, path) != parents):
        raise ValueError('Destination or parent changed before atomic replacement')
    os.replace(temporary, root / path)
    _sync_directory((root / path).parent)
    return parents


def _verify_context(before: Dict[str, Any], after: Dict[str, Any], desired: Dict[str, Any],
                    expected_parents: Optional[Dict[str, Any]] = None) -> None:
    if expected_parents is not None and after['parents'] != expected_parents:
        raise ValueError('Restore parents changed after replacement')
    if after['destination'] != desired:
        raise ValueError('Restored bytes or mode do not match the prepared destination')
    for key in ('repository_root', 'active_index', 'head', 'index', 'working', 'metadata', 'configuration'):
        if before[key] != after[key]:
            raise ValueError('Unrelated repository state changed during restore: ' + key)


def _clean(journal: Dict[str, Any], journal_path: Path) -> None:
    if journal['phase'] != 'verified' or fingerprint_index(journal_path) != getattr(journal, '_fingerprint', None):
        raise ValueError('Restore journal changed before cleanup')
    # Publication temporaries are identified by transaction and immutable payload.
    immutable = set(journal).difference({'phase', 'intent', 'created_directories'})
    for temporary in journal_path.parent.glob(journal_path.name + '.' + journal['transaction_id'] + '.*.tmp'):
        identity = temporary.lstat()
        data, _ = _read_regular(temporary)
        raw = json.loads((data or b'').decode('utf-8'))
        validated, error = validate_restore_journal(raw) if isinstance(raw, dict) else (None, 'not an object')
        if error or validated is None or any(validated[key] != journal[key] for key in immutable):
            raise ValueError('Unknown journal preparation artifact; preserve it for inspection')
        current = temporary.lstat()
        if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
            raise ValueError('Journal preparation artifact changed before cleanup')
        temporary.unlink()
    # Verified journals may have missing artifacts after an interrupted cleanup.
    if journal['phase'] != 'verified' or fingerprint_index(journal_path) != getattr(journal, '_fingerprint', None):
        raise ValueError('Restore journal changed before cleanup')
    for key in ('backup', 'prepared'):
        _artifact_data(journal, key, missing_ok=True)
    temporary = Path(journal['destination_temp'])
    if temporary.exists() or temporary.is_symlink():
        data, state = _read_regular(temporary)
        valid = {journal['old']['sha256'], journal['new']['sha256'], hashlib.sha256(b'').hexdigest()}
        if state['sha256'] not in valid:
            raise ValueError('Unknown destination temporary content; preserve it for inspection')
        temporary.unlink()
    for key in ('backup', 'prepared'):
        if fingerprint_index(journal_path) != getattr(journal, '_fingerprint', None):
            raise ValueError('Restore journal changed during cleanup')
        try:
            Path(journal[key]).unlink()
        except FileNotFoundError:
            pass
    if fingerprint_index(journal_path) != getattr(journal, '_fingerprint', None):
        raise ValueError('Restore journal changed before final cleanup')
    error = _remove_journal_durably(journal_path)
    if error:
        raise OSError(error)


def _report(root: Optional[Path], operation: str, action: str) -> RestoreReport:
    return {
        'schema_version': 1, 'operation': operation, 'action': action, 'outcome': 'rejected',
        'repository_root': str(root) if root else '', 'intended_paths': [],
        'source': '', 'source_oid': '', 'blob_oid': '', 'blob_mode': '',
        'old_exists': False, 'new_exists': False, 'old_content_sha256': '', 'new_content_sha256': '',
        'discarded_byte_count': 0, 'old_mode': 0, 'intended_mode': 0, 'new_byte_count': 0,
        'deletion': False, 'expected_state': '', 'backup_path': None, 'journal_path': '',
        'starting_head': '', 'ending_head': '', 'old_index': '', 'new_index': '',
        'recovery_pending': False, 'context_drift': False, 'lock_recovery': 'none',
        'created_directories': [], 'blockers': [], 'cleanup_complete': False,
        'recovery_action': 'Inspect status and destination before preparing again',
        'message': '', 'exit_code': 1,
    }


def _cleanup_owned(owned: Dict[Path, Tuple[int, int]], report: RestoreReport) -> None:
    for path, identity in owned.items():
        try:
            observed = path.lstat()
            if (observed.st_dev, observed.st_ino) != identity or not stat.S_ISREG(observed.st_mode):
                report['blockers'].append('Cannot clean changed restore preparation: ' + str(path))
            else:
                path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            report['blockers'].append('Failed to clean restore preparation: ' + str(exc))


def _finalize(root: Optional[Path], index: Optional[Path], report: RestoreReport,
              *, durable: bool, acquired: bool) -> Tuple[int, RestoreReport]:
    if index is not None:
        journal = transaction_journal_path(index)
        present = journal.exists() or journal.is_symlink()
        locked = transaction_lock_path(index).exists() or transaction_lock_path(index).is_symlink()
        report['journal_path'] = str(journal)
        report['recovery_pending'] = present
        report['cleanup_complete'] = (not present or (report['operation'] == 'restore.recover' and report['outcome'] == 'ready')) and not locked and not any(
            'clean restore' in item or 'clean preview' in item for item in report['blockers'])
        if root is not None:
            try:
                report['ending_head'] = _head(root)['oid']
                report['new_index'] = fingerprint_index(index)
            except (OSError, ValueError):
                if not report['blockers']:
                    report['blockers'].append('Cannot inspect repository after restore action')
        if present:
            report['recovery_action'] = 'Preview lock recover --action finish or --action rollback, then execute with its state token and --confirm'
    if acquired and not report['cleanup_complete'] and not report['blockers']:
        report['blockers'].append('Restore cleanup is incomplete; inspect journal and retained artifacts')
    success = not report['blockers'] and report['outcome'] in {'ready', 'restored', 'recovered', 'rolled_back', 'noop'}
    report['exit_code'] = 0 if success else (2 if durable or acquired and not report['cleanup_complete'] else 1)
    if any('clean restore' in item or 'clean preview' in item for item in report['blockers']):
        report['exit_code'] = 2
    if report['blockers']:
        if durable and report['outcome'] == 'rejected':
            report['outcome'] = 'recovery_required'
        report['message'] = '; '.join(report['blockers'])
    return report['exit_code'], report


def git_restore(files: List[str], *, worktree: bool = True, source: Optional[str] = None,
                expected_state: Optional[str] = None, confirm: bool = False,
                dry_run: bool = False, show_diff: bool = False,
                cwd: Optional[Path] = None) -> Tuple[int, RestoreReport]:
    """Replace one tracked working file after a pinned preview and durable backup."""
    root, error = resolve_repo_root(cwd)
    if root is not None:
        root = root.resolve()
    report = _report(root, 'restore', 'worktree')
    index: Optional[Path] = None
    owned: Dict[Path, Tuple[int, int]] = {}
    durable, acquired, publication_attempted = False, False, False
    try:
        if error or root is None:
            raise ValueError(error or 'Not a Git repository')
        if not worktree or len(files) != 1:
            raise ValueError('Restore requires --worktree and exactly one literal file')
        if show_diff and not dry_run:
            raise ValueError('--show-diff requires --dry-run')
        if dry_run and (expected_state is not None or confirm):
            raise ValueError('Expectation and confirmation apply only to execution')
        if not dry_run and (not confirm or expected_state is None or not _HASH.fullmatch(expected_state)):
            raise ValueError('Execution requires --expect-state from preview and --confirm')
        path = _canonical(root, files[0], cwd or root)
        index, error = resolve_active_index(root)
        if error or index is None:
            raise ValueError(error or 'Cannot resolve active index')
        from .safety import mutation_preflight
        code, state = mutation_preflight(root)
        if code:
            raise ValueError('; '.join(state['blockers']))
        with transaction_signal_guard():
            _prepare(root, index, path, source, report, show_diff)
            token = report['expected_state']
            if report['blockers']:
                raise ValueError('Restore preparation cleanup is incomplete')
            with mutation_guard(root) as error:
                if error:
                    raise ValueError(error)
                acquired = True
                locked = _prepare(root, index, path, source, report, show_diff)
                if report['blockers']:
                    raise ValueError('Restore preparation cleanup is incomplete')
                if report['expected_state'] != token:
                    raise ValueError('Restore state changed while acquiring the lock')
                if dry_run:
                    report.update(outcome='ready', message='Working-file restore ready; inspect discarded bytes and source')
                else:
                    if expected_state != token:
                        raise ValueError('Restore state changed after preview; preview again')
                    if locked['before']['destination'] == locked['new']:
                        report.update(outcome='noop', discarded_byte_count=0,
                                      message='Working file already matches the prepared source')
                    else:
                        identifier = uuid.uuid4().hex
                        backup = _write_artifact(index, identifier, 'backup', locked['old_data'] or b'', owned)
                        prepared = _write_artifact(index, identifier, 'prepared', locked['data'] or b'', owned)
                        journal_path = transaction_journal_path(index)
                        journal: Dict[str, Any] = {
                            'schema_version': RESTORE_JOURNAL_SCHEMA_VERSION, 'operation': 'restore',
                            'transaction_id': identifier, 'phase': 'prepared', 'intent': 'restore',
                            'repository_root': str(root), 'active_index': str(index), 'path': path,
                            'old': locked['before']['destination'], 'new': locked['new'],
                            'source': locked['source'], 'backup': str(backup), 'prepared': str(prepared),
                            'destination_temp': str((root / path).parent / ('.git-fence-restore-' + identifier)),
                            'context': locked['before'], 'checkout_attributes': locked['checkout_attributes'],
                            'created_directories': [],
                        }
                        journal = _RestoreJournal(journal)
                        report['backup_path'] = str(backup)
                        if (_snapshot(root, index, path) != locked['before']
                                or source is not None and _git(['rev-parse', '--verify', source + '^{commit}'], root).strip() != locked['source']['commit_oid']
                                or _source_attributes(root, index, path, locked['source']['commit_oid'], report) != locked['checkout_attributes']):
                            raise ValueError('Restore state changed before backup publication')
                        if report['blockers']:
                            raise ValueError('Restore preparation cleanup is incomplete')
                        publication_attempted = True
                        _save(journal_path, journal, exclusive=True)
                        durable = True
                        if (_snapshot(root, index, path) != locked['before']
                                or source is not None and _git(['rev-parse', '--verify', source + '^{commit}'], root).strip() != locked['source']['commit_oid']
                                or _source_attributes(root, index, path, locked['source']['commit_oid'], report) != locked['checkout_attributes']):
                            raise ValueError('Restore state changed after journaling; preserve the backup')
                        if report['blockers']:
                            raise ValueError('Restore preparation cleanup is incomplete')
                        parents = _replace(root, journal, journal['new'], locked['data'], journal_path,
                                           locked['before']['destination'], locked['before']['identity'], locked['before']['parents'])
                        _verify_context(locked['before'], _snapshot(root, index, path), journal['new'], parents)
                        journal['phase'] = 'verified';_save(journal_path, journal)
                        report['created_directories'] = list(journal['created_directories'])
                        report['outcome'] = 'restored'
                        _clean(journal, journal_path)
                        report['message'] = 'Restored one working file; HEAD, index, and unrelated files preserved'
    except (OSError, ValueError, UnicodeError, TransactionInterrupted) as exc:
        report['blockers'].append(str(exc))
    finally:
        if index is not None:
            journal_present = transaction_journal_path(index).exists() or transaction_journal_path(index).is_symlink()
            durable = durable or publication_attempted and journal_present
            if not durable:
                _cleanup_owned(owned, report)
        elif owned:
            _cleanup_owned(owned, report)
    return _finalize(root, index, report, durable=durable, acquired=acquired)


class _RestoreJournal(dict):
    _fingerprint: Optional[str] = None


def _read_restore_journal(path: Path) -> Tuple[_RestoreJournal, str]:
    data, _ = _read_regular(path)
    if data is None:
        raise ValueError('No restore recovery journal is present')
    raw = json.loads(data.decode('utf-8'))
    if not isinstance(raw, dict):
        raise ValueError('Recovery journal must contain an object')
    journal, error = validate_restore_journal(raw)
    if error or journal is None:
        raise ValueError(error or 'Restore recovery journal is invalid')
    result = _RestoreJournal(journal)
    result._fingerprint = hashlib.sha256(data).hexdigest()
    return result, result._fingerprint


def _lock_admission(root: Path, index: Path) -> Dict[str, str]:
    from .transaction import load_transaction_lock_payload, check_pid_liveness, current_hostname, OwnerLiveness
    git_lock = index.with_name(index.name + '.lock')
    if git_lock.exists() or git_lock.is_symlink():
        raise ValueError('Git index lock is present; its ownership is not proved')
    lock = transaction_lock_path(index)
    if not lock.exists() and not lock.is_symlink():
        return {'state': 'absent', 'fingerprint': ''}
    if lock.is_symlink():
        raise ValueError('Transaction lock is a symlink; preserve it for inspection')
    payload, error = load_transaction_lock_payload(lock)
    if (error or payload is None or Path(payload['repository_root']).resolve() != root
            or Path(payload['active_index']).resolve() != index
            or payload['hostname'] != current_hostname()
            or check_pid_liveness(payload['pid']) != OwnerLiveness.DEAD):
        raise ValueError(error or 'Recovery lock owner is not confirmed dead for this repository and index')
    return {'state': 'confirmed_dead', 'fingerprint': fingerprint_index(lock)}


def _recovery_plan(root: Path, index: Path, action: str, report: RestoreReport) -> Dict[str, Any]:
    from .transaction import _unfinished_git_operation
    journal_path = transaction_journal_path(index)
    journal, fingerprint = _read_restore_journal(journal_path)
    if Path(journal['repository_root']) != root or Path(journal['active_index']) != index:
        raise ValueError('Restore journal belongs to another repository or active index')
    if _unfinished_git_operation(root) or _git(['ls-files', '--unmerged', '-z'], root):
        raise ValueError('Finish the active native Git operation before restore recovery')
    verified = journal['phase'] == 'verified'
    backup = _artifact_data(journal, 'backup', missing_ok=verified)
    prepared = _artifact_data(journal, 'prepared', missing_ok=verified)
    temporary = Path(journal['destination_temp'])
    artifact_states = {key: _file_state(Path(journal[key])) for key in ('backup', 'prepared')}
    artifact_states['destination_temp'] = _file_state(temporary)
    if artifact_states['destination_temp']['kind'] != 'missing':
        data, state = _read_regular(temporary)
        if state['sha256'] not in {journal['old']['sha256'], journal['new']['sha256'], hashlib.sha256(b'').hexdigest()}:
            raise ValueError('Destination preparation artifact is corrupt or foreign')
    current = _snapshot(root, index, journal['path'], ignored_temporary=temporary)
    if current['destination'] not in (journal['old'], journal['new']):
        raise ValueError('Destination has intervening edits; preserve journal and backup without overwriting it')
    intent = 'rollback' if action == 'rollback' else journal['intent']
    desired = journal['old'] if intent == 'rollback' else journal['new']
    needs_write = current['destination'] != desired
    if needs_write and (backup is None or prepared is None):
        raise ValueError('Recovery cannot replace content without both intact durable artifacts')
    descriptor = {'journal_sha256': fingerprint, 'current': current,
                  'artifacts': artifact_states, 'action': action, 'intent': intent,
                  'desired': desired}
    report.update(intended_paths=[journal['path']], backup_path=journal['backup'],
                  source='backup' if intent == 'rollback' else 'prepared',
                  source_oid=journal['source']['commit_oid'] if intent == 'restore' else '',
                  blob_oid=journal['source']['blob_oid'] if intent == 'restore' else '',
                  blob_mode=journal['source']['mode'] if intent == 'restore' else '',
                  old_exists=current['destination']['kind'] == 'file', new_exists=desired['kind'] == 'file',
                  old_content_sha256=current['destination']['sha256'], new_content_sha256=desired['sha256'],
                  discarded_byte_count=current['destination']['size'] if needs_write else 0,
                  old_mode=current['destination']['mode'], intended_mode=desired['mode'], new_byte_count=desired['size'],
                  deletion=desired['kind'] == 'missing', created_directories=list(journal['created_directories']),
                  starting_head=current['head']['oid'], old_index=current['index'],
                  context_drift=any(current[key] != journal['context'].get(key) for key in ('head', 'index', 'configuration', 'working')))
    return {'journal': journal, 'descriptor': descriptor, 'current': current,
            'desired': desired, 'data': backup if intent == 'rollback' else prepared,
            'intent': intent, 'needs_write': needs_write}


def git_restore_recover(*, action: str, expected_state: Optional[str] = None,
                        confirm: bool = False, dry_run: bool = False,
                        cwd: Optional[Path] = None) -> Tuple[int, RestoreReport]:
    """Preview and explicitly finish or roll back a backed-up file replacement."""
    root, error = resolve_repo_root(cwd)
    if root is not None:
        root = root.resolve()
    report = _report(root, 'restore.recover', action)
    index: Optional[Path] = None
    acquired = False
    durable = False
    lock: Optional[Path] = None
    try:
        if error or root is None:
            raise ValueError(error or 'Not a Git repository')
        if action not in {'finish', 'rollback'}:
            raise ValueError('Choose an explicit restore recovery action: finish or rollback')
        if dry_run and (confirm or expected_state is not None):
            raise ValueError('Confirmation and expectation apply only to execution')
        if not dry_run and (not confirm or expected_state is None or not _HASH.fullmatch(expected_state)):
            raise ValueError('Recovery execution requires its preview token and --confirm')
        index, error = resolve_active_index(root)
        if error or index is None:
            raise ValueError(error or 'Cannot resolve active index')
        journal_path = transaction_journal_path(index)
        if not journal_path.exists() and not journal_path.is_symlink():
            report.update(outcome='noop', message='No restore recovery journal is present',
                          expected_state=_digest({'operation': 'restore.recover', 'action': action,
                                                  'repository_root': str(root), 'active_index': str(index), 'journal': 'absent'}))
        else:
            durable = True
            with transaction_signal_guard():
                admission = _lock_admission(root, index)
                plan = _recovery_plan(root, index, action, report)
                token = _digest({'operation': 'restore.recover', 'lock': admission, **plan['descriptor']})
                report['expected_state'] = token
                report['lock_recovery'] = admission['state']
                if dry_run:
                    again = _recovery_plan(root, index, action, report)
                    if again['descriptor'] != plan['descriptor'] or _lock_admission(root, index) != admission:
                        raise ValueError('Restore recovery state changed during preview')
                    report.update(outcome='ready', message='Restore recovery ' + action + ' ready')
                else:
                    if expected_state != token:
                        raise ValueError('Restore recovery state changed after preview; preview again')
                    lock, error = acquire_transaction_lock(repo_root=root, active_index=index, force=True)
                    if error or lock is None:
                        raise ValueError(error or 'Cannot acquire restore recovery lock')
                    acquired = True
                    locked = _recovery_plan(root, index, action, report)
                    if locked['descriptor'] != plan['descriptor']:
                        raise ValueError('Restore recovery state changed while acquiring its lock')
                    report['expected_state'] = token
                    journal = locked['journal']
                    journal['intent'] = locked['intent']
                    parents = locked['current']['parents']
                    if locked['needs_write']:
                        parents = _replace(root, journal, locked['desired'], locked['data'], journal_path,
                                           locked['current']['destination'], locked['current']['identity'],
                                           locked['current']['parents'], allow_existing=True)
                    after = _snapshot(root, index, journal['path'], ignored_temporary=Path(journal['destination_temp']))
                    _verify_context(locked['current'], after, locked['desired'], parents)
                    journal['phase'] = 'verified';_save(journal_path, journal)
                    report['outcome'] = 'rolled_back' if locked['intent'] == 'rollback' else 'recovered'
                    _clean(journal, journal_path)
                    report['message'] = 'Restore recovery ' + action + ' verified; current HEAD and index preserved'
    except (OSError, ValueError, UnicodeError, TransactionInterrupted) as exc:
        report['blockers'].append(str(exc))
    finally:
        if lock is not None:
            release_transaction_lock(lock)
    return _finalize(root, index, report, durable=durable, acquired=acquired)
