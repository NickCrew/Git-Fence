"""Real index publication, literal allowlists, and drift/failure boundaries."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

from git_fence import git_unstage, UnstageReport
import git_fence.unstage as module
from git_fence.standalone_cli import main
from git_fence.transaction import TransactionInterrupted, resolve_active_index

pytestmark = pytest.mark.integration


def git(repo, *args):
    result = subprocess.run(['git', '--literal-pathspecs', *args], cwd=repo,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'config', 'user.name', 'Test')
    git(tmp_path, 'config', 'user.email', 'test@example.com')
    git(tmp_path, 'config', 'commit.gpgsign', 'false')
    git(tmp_path, 'config', 'core.autocrlf', 'false')
    for name in ['a.txt', 'keep.txt', 'gone.txt', 'mode.txt', 'b[1].txt']:
        (tmp_path / name).write_bytes(b'base\n')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'base')
    return tmp_path


def index(repo):
    path, error = resolve_active_index(repo)
    assert path and not error
    return path


def artifacts_clean(repo):
    active = index(repo)
    assert not active.with_name(active.name + '.lock').exists()
    assert not list(active.parent.glob(active.name + '.git-fence-*'))
    assert not active.with_name('.git-fence.lock').exists()


def preview(repo, paths, **kwargs):
    before = index(repo).read_bytes() if index(repo).exists() else None
    code, report = git_unstage(paths, cwd=repo, dry_run=True, **kwargs)
    assert code == 0, report
    assert (index(repo).read_bytes() if index(repo).exists() else None) == before
    assert report['cleanup_complete']
    artifacts_clean(repo)
    return report


def execute(repo, paths, **kwargs):
    report = preview(repo, paths)
    code, result = git_unstage(paths, expected_state=report['expected_state'], cwd=repo, **kwargs)
    assert code == 0, result
    assert result['cleanup_complete']
    artifacts_clean(repo)
    return result


def test_modification_addition_deletion_binary_and_literal_paths(repo):
    head = git(repo, 'rev-parse', 'HEAD')
    (repo / 'a.txt').write_bytes(b'partial\n')
    (repo / 'new.bin').write_bytes(b'\x00\xffbinary')
    (repo / 'b[1].txt').write_bytes(b'literal\n')
    (repo / 'keep.txt').write_bytes(b'unrelated staged\n')
    (repo / 'gone.txt').unlink()
    git(repo, 'add', '-A')
    (repo / 'a.txt').write_bytes(b'unstaged after partial\n')
    (repo / 'keep.txt').write_bytes(b'unrelated unstaged\n')
    keep = git(repo, 'ls-files', '--stage', '--', 'keep.txt')
    paths = ['a.txt', 'new.bin', 'gone.txt', 'b[1].txt']
    contents = {p: (repo / p).read_bytes() if (repo / p).exists() else None for p in paths + ['keep.txt']}
    shown = preview(repo, paths, show_diff=True)
    assert '+base' in shown['diff']
    assert 'diff' not in preview(repo, paths)
    result = execute(repo, paths)
    assert result['outcome'] == 'unstaged'
    assert next(e for e in result['entries'] if e['path'] == 'new.bin')['becomes_untracked']
    assert git(repo, 'diff', '--cached', '--name-only') == 'keep.txt'
    assert git(repo, 'ls-files', '--stage', '--', 'keep.txt') == keep
    assert git(repo, 'rev-parse', 'HEAD') == head
    for p, content in contents.items():
        assert ((repo / p).read_bytes() if (repo / p).exists() else None) == content


def test_unborn_and_noop(tmp_path):
    git(tmp_path, 'init', '-q')
    (tmp_path / 'new').write_bytes(b'hello\x00')
    (tmp_path / 'other').write_bytes(b'keep')
    git(tmp_path, 'add', '.')
    execute(tmp_path, ['new'])
    assert git(tmp_path, 'ls-files') == 'other'
    assert (tmp_path / 'new').read_bytes() == b'hello\x00'


def test_noop_preserves_exact_index(repo):
    before = index(repo).read_bytes()
    result = execute(repo, ['a.txt'])
    assert result['outcome'] == 'noop'
    assert index(repo).read_bytes() == before


def test_one_rename_endpoint(repo):
    git(repo, 'mv', 'a.txt', 'renamed.txt')
    execute(repo, ['renamed.txt'])
    assert git(repo, 'diff', '--cached', '--name-status') == 'D\ta.txt'
    assert (repo / 'renamed.txt').read_bytes() == b'base\n'


@pytest.mark.parametrize('change', ['head', 'index', 'selected', 'unrelated'])
def test_preview_drift_rejects_without_replacement(repo, change):
    (repo / 'a.txt').write_text('staged\n')
    git(repo, 'add', 'a.txt')
    report = preview(repo, ['a.txt'])
    if change == 'head':
        git(repo, 'commit', '-qm', 'advance')
    elif change == 'index':
        (repo / 'keep.txt').write_text('staged other\n')
        git(repo, 'add', 'keep.txt')
    elif change == 'selected':
        (repo / 'a.txt').write_text('edited\n')
    else:
        (repo / 'keep.txt').write_text('edited other\n')
    before = index(repo).read_bytes()
    code, result = git_unstage(['a.txt'], expected_state=report['expected_state'], cwd=repo)
    assert code == 1, result
    assert index(repo).read_bytes() == before
    artifacts_clean(repo)


@pytest.mark.parametrize('paths', [[], ['unknown'], ['*.txt'], ['.'], ['../outside']])
def test_invalid_paths(repo, paths):
    before = index(repo).read_bytes()
    code, report = git_unstage(paths, cwd=repo, dry_run=True)
    assert code == 1, report
    assert index(repo).read_bytes() == before


def test_reject_hidden_entry(repo):
    git(repo, 'update-index', '--skip-worktree', 'a.txt')
    code, report = git_unstage(['a.txt'], dry_run=True, cwd=repo)
    assert code == 1 and 'hidden' in report['message']


def test_foreign_index_lock_preserved(repo):
    lock = index(repo).with_name(index(repo).name + '.lock')
    lock.write_text('foreign')
    code, report = git_unstage(['a.txt'], dry_run=True, cwd=repo)
    assert code == 1, report
    assert lock.read_text() == 'foreign'


@pytest.mark.parametrize('boundary', ['before', 'after'])
def test_signal_at_publication(repo, monkeypatch, boundary):
    (repo / 'a.txt').write_text('staged\n')
    git(repo, 'add', 'a.txt')
    token = preview(repo, ['a.txt'])['expected_state']
    original = module.os.replace
    def interrupt(source, destination):
        if boundary == 'after':
            original(source, destination)
        raise TransactionInterrupted('injected')
    monkeypatch.setattr(module.os, 'replace', interrupt)
    code, report = git_unstage(['a.txt'], expected_state=token, cwd=repo)
    assert code == 2, report
    assert git(repo, 'diff', '--cached', '--name-only') == ('a.txt' if boundary == 'before' else '')
    assert (repo / 'a.txt').read_text() == 'staged\n'
    artifacts_clean(repo)


def test_lock_race_preserves_foreign_owner(repo, monkeypatch):
    (repo / 'a.txt').write_text('staged\n')
    git(repo, 'add', 'a.txt')
    token = preview(repo, ['a.txt'])['expected_state']
    original = module._acquire_git_index_lock_from
    def race(source, lock):
        lock.write_text('foreign')
        return original(source, lock)
    monkeypatch.setattr(module, '_acquire_git_index_lock_from', race)
    before = index(repo).read_bytes()
    code, report = git_unstage(['a.txt'], expected_state=token, cwd=repo)
    assert code == 1, report
    assert index(repo).read_bytes() == before
    assert index(repo).with_name(index(repo).name + '.lock').read_text() == 'foreign'


def test_alternate_index_and_linked_worktree(repo, monkeypatch):
    alternate = repo / '.git' / 'alternate-index'
    alternate.write_bytes(index(repo).read_bytes())
    default = index(repo).read_bytes()
    with monkeypatch.context() as env:
        env.setenv('GIT_INDEX_FILE', str(alternate))
        (repo / 'a.txt').write_text('alternate staged\n')
        git(repo, 'add', 'a.txt')
        execute(repo, ['a.txt'])
    assert index(repo).read_bytes() == default
    linked = repo.parent / 'linked'
    git(repo, 'worktree', 'add', '-qb', 'linked', str(linked))
    (linked / 'a.txt').write_text('linked staging\n')
    git(linked, 'add', 'a.txt')
    execute(linked, ['a.txt'])
    assert index(repo).read_bytes() == default
    assert (linked / 'a.txt').read_text() == 'linked staging\n'


def test_cli_json(repo, capsys):
    assert main(['--repo', str(repo), 'unstage', '--files', 'a.txt', '--dry-run', '--json']) == 0
    result: UnstageReport = json.loads(capsys.readouterr().out)
    assert result['schema_version'] == 1
    assert result['operation'] == 'unstage'
    assert main(['--repo', str(repo), 'unstage', '--files', 'a.txt', '--expect-state', result['expected_state'], '--json']) == 0
    assert json.loads(capsys.readouterr().out)['outcome'] == 'noop'


def test_mode_absent_working_file_and_non_ascii(repo):
    git(repo, 'update-index', '--chmod=+x', 'mode.txt')
    (repo / 'a.txt').unlink()
    (repo / 'caf\u00e9.txt').write_bytes(b'new')
    git(repo, 'add', '--', 'caf\u00e9.txt')
    execute(repo, ['mode.txt', 'a.txt', 'caf\u00e9.txt'])
    assert git(repo, 'diff', '--cached', '--name-only') == ''
    assert not (repo / 'a.txt').exists()
    assert (repo / 'caf\u00e9.txt').read_bytes() == b'new'


def test_ignored_addition_and_no_filters(repo):
    (repo / '.gitignore').write_text('ignored\n')
    (repo / '.gitattributes').write_text('ignored filter=hostile\n')
    git(repo, 'config', 'filter.hostile.smudge', 'exit 97')
    git(repo, 'config', 'filter.hostile.clean', 'exit 97')
    (repo / 'ignored').write_bytes(b'valuable')
    git(repo, '-c', 'filter.hostile.clean=', 'add', '-f', 'ignored')
    execute(repo, ['ignored'])
    assert (repo / 'ignored').read_bytes() == b'valuable'


@pytest.mark.parametrize('boundary', ['copy', 'acquire', 'verify', 'cleanup'])
def test_fault_boundaries(repo, monkeypatch, boundary):
    (repo / 'a.txt').write_text('staged\n')
    git(repo, 'add', 'a.txt')
    token = preview(repo, ['a.txt'])['expected_state']
    before = index(repo).read_bytes()
    if boundary == 'copy':
        def fail(*args):
            raise OSError('copy failed')
        monkeypatch.setattr(module.shutil, 'copyfile', fail)
    elif boundary == 'acquire':
        monkeypatch.setattr(module, '_acquire_git_index_lock_from', lambda *args: (None, 'lock failed'))
    elif boundary == 'verify':
        original = module.os.replace
        def mutate(source, destination):
            original(source, destination)
            (repo / 'a.txt').write_text('concurrent edit\n')
        monkeypatch.setattr(module.os, 'replace', mutate)
    else:
        monkeypatch.setattr(module, 'cleanup_temp_index_checked', lambda *args: 'Failed to clean preview index: injected')
    code, report = git_unstage(['a.txt'], expected_state=token, cwd=repo)
    assert code == (1 if boundary in {'copy', 'acquire'} else 2), report
    if boundary in {'copy', 'acquire'}:
        assert index(repo).read_bytes() == before
    else:
        assert git(repo, 'diff', '--cached', '--name-only') == ''
    assert (repo / 'a.txt').read_text() == ('concurrent edit\n' if boundary == 'verify' else 'staged\n')


def test_race_after_owned_lock_rejects(repo, monkeypatch):
    (repo / 'a.txt').write_text('staged\n')
    git(repo, 'add', 'a.txt')
    token = preview(repo, ['a.txt'])['expected_state']
    before = index(repo).read_bytes()
    original = module._acquire_git_index_lock_from
    def mutate(source, lock):
        result = original(source, lock)
        (repo / 'keep.txt').write_text('concurrent edit\n')
        return result
    monkeypatch.setattr(module, '_acquire_git_index_lock_from', mutate)
    code, report = git_unstage(['a.txt'], expected_state=token, cwd=repo)
    assert code == 1, report
    assert index(repo).read_bytes() == before
    assert (repo / 'keep.txt').read_text() == 'concurrent edit\n'
    artifacts_clean(repo)


def test_conflicts_and_native_state_reject(repo):
    git(repo, 'switch', '-qc', 'topic')
    (repo / 'a.txt').write_text('topic\n')
    git(repo, 'commit', '-qam', 'topic')
    git(repo, 'switch', '-q', 'main')
    (repo / 'a.txt').write_text('main\n')
    git(repo, 'commit', '-qam', 'main')
    subprocess.run(['git', 'merge', 'topic'], cwd=repo, capture_output=True)
    before = index(repo).read_bytes()
    code, report = git_unstage(['a.txt'], dry_run=True, cwd=repo)
    assert code == 1, report
    assert index(repo).read_bytes() == before
    assert (repo / '.git' / 'MERGE_HEAD').exists()


def test_prepared_index_tampering_rejects(repo, monkeypatch):
    (repo / 'a.txt').write_text('staged\n')
    git(repo, 'add', 'a.txt')
    token = preview(repo, ['a.txt'])['expected_state']
    original = module._entries
    def tamper(root, env=None):
        entries = original(root, env)
        if env:
            module._git(['update-index', '--force-remove', '--', 'keep.txt'], root, env)
        return entries
    monkeypatch.setattr(module, '_entries', tamper)
    before = index(repo).read_bytes()
    code, report = git_unstage(['a.txt'], expected_state=token, cwd=repo)
    assert code == 1, report
    assert index(repo).read_bytes() == before
    artifacts_clean(repo)


@pytest.mark.parametrize('blocker', ['transaction_lock', 'journal', 'submodule'])
def test_other_mutation_blockers(repo, blocker):
    from git_fence.transaction import transaction_lock_path, transaction_journal_path
    if blocker == 'transaction_lock':
        transaction_lock_path(index(repo)).write_text('foreign')
    elif blocker == 'journal':
        transaction_journal_path(index(repo)).write_text('{}')
    else:
        head = git(repo, 'rev-parse', 'HEAD')
        git(repo, 'update-index', '--add', '--cacheinfo', '160000', head, 'submodule')
    before = index(repo).read_bytes()
    code, report = git_unstage(['submodule' if blocker == 'submodule' else 'a.txt'], dry_run=True, cwd=repo)
    assert code == 1, report
    assert index(repo).read_bytes() == before


def test_preview_does_not_run_index_hooks(repo):
    import shlex
    (repo / 'a.txt').write_text('staged\n')
    git(repo, 'add', 'a.txt')
    probe = repo / 'hook-ran'
    hooks = repo / '.git' / 'custom-hooks'
    hooks.mkdir()
    hook = hooks / 'post-index-change'
    hook.write_text('#!/bin/sh\necho ran >> ' + shlex.quote(str(probe)) + '\n')
    hook.chmod(0o755)
    git(repo, 'config', 'core.hooksPath', str(hooks))
    monitor = hooks / 'monitor'
    monitor.write_text('#!/bin/sh\necho ran >> ' + shlex.quote(str(probe)) + '\nprintf "token\\0"\n')
    monitor.chmod(0o755)
    git(repo, 'config', 'core.fsmonitor', str(monitor))
    preview(repo, ['a.txt'], show_diff=True)
    execute(repo, ['a.txt'])
    assert not probe.exists()


def test_replace_failure_verified_unchanged(repo, monkeypatch):
    (repo / 'a.txt').write_text('staged\n')
    git(repo, 'add', 'a.txt')
    token = preview(repo, ['a.txt'])['expected_state']
    before = index(repo).read_bytes()
    def fail(*args):
        raise OSError('replacement rejected')
    monkeypatch.setattr(module.os, 'replace', fail)
    code, report = git_unstage(['a.txt'], expected_state=token, cwd=repo)
    assert code == 1, report
    assert index(repo).read_bytes() == before
    artifacts_clean(repo)


def test_real_process_transaction_lock_excludes_unstage(repo):
    import sys
    script = '''import sys
from pathlib import Path
from git_fence.transaction import acquire_transaction_lock, release_transaction_lock, resolve_active_index
root = Path(sys.argv[1])
index, error = resolve_active_index(root)
assert index is not None and not error
lock, error = acquire_transaction_lock(repo_root=root, active_index=index)
assert lock is not None and not error
print('locked', flush=True)
sys.stdin.readline()
release_transaction_lock(lock)
'''
    process = subprocess.Popen([sys.executable, '-c', script, str(repo)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == 'locked'
        assert process.poll() is None
        before = index(repo).read_bytes()
        code, report = git_unstage(['a.txt'], dry_run=True, cwd=repo)
        assert code == 1 and 'transaction lock' in report['message'], report
        assert index(repo).read_bytes() == before
    finally:
        stdout, stderr = process.communicate('\n', timeout=20)
        assert process.returncode == 0, stderr
    preview(repo, ['a.txt'])


def test_unselected_intent_to_add_flags_survive_index_publication(repo):
    (repo / 'intent').write_bytes(b'unstaged intention\n')
    git(repo, 'add', '-N', 'intent')
    (repo / 'a.txt').write_bytes(b'selected staging\n')
    git(repo, 'add', 'a.txt')
    before = git(repo, 'ls-files', '--debug', '--', 'intent')
    execute(repo, ['a.txt'])
    assert git(repo, 'ls-files', '--debug', '--', 'intent') == before
    assert (repo / 'intent').read_bytes() == b'unstaged intention\n'
    assert git(repo, 'diff', '--cached', '--name-only') == ''
