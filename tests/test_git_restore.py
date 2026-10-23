"""Real byte restoration, durable backup boundaries, and explicit recovery."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from git_fence import git_restore, git_restore_recover, lock_status
import git_fence.restore as module
from git_fence.transaction import resolve_active_index, transaction_journal_path, TransactionInterrupted

pytestmark = pytest.mark.integration


def git(repo, *args):
    result = subprocess.run(['git', '--literal-pathspecs', *args], cwd=repo, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, 'init', '-qb', 'main')
    for key,value in [('user.name','Test'),('user.email','test@example.com'),
                      ('commit.gpgsign','false'),('core.autocrlf','false')]:
        git(tmp_path, 'config', key, value)
    (tmp_path / 'a').write_bytes(b'base\n')
    (tmp_path / 'keep').write_bytes(b'keep\n')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'base')
    return tmp_path


def index(repo):
    path,error = resolve_active_index(repo)
    assert path and not error
    return path


def assert_clean(repo):
    active = index(repo)
    assert not transaction_journal_path(active).exists()
    assert not list(active.parent.glob(active.name + '.git-fence-*'))


def preview(repo, *, source=None, show_diff=False):
    before = index(repo).read_bytes()
    old = (repo / 'a').read_bytes() if (repo / 'a').exists() else None
    head = git(repo, 'rev-parse', 'HEAD')
    code,report = git_restore(['a'], source=source, dry_run=True, show_diff=show_diff, cwd=repo)
    assert code == 0, json.dumps(report, indent=2)
    assert index(repo).read_bytes() == before
    assert ((repo / 'a').read_bytes() if (repo / 'a').exists() else None) == old
    assert git(repo, 'rev-parse', 'HEAD') == head
    assert report['cleanup_complete']
    assert_clean(repo)
    return report


def execute(repo, *, source=None):
    plan = preview(repo, source=source)
    code,result = git_restore(['a'], source=source, expected_state=plan['expected_state'], confirm=True, cwd=repo)
    assert code == 0, json.dumps(result, indent=2)
    assert result['cleanup_complete']
    assert_clean(repo)
    return result


def recover(repo, action):
    code,plan = git_restore_recover(action=action, dry_run=True, cwd=repo)
    assert code == 0, json.dumps(plan, indent=2)
    assert plan['cleanup_complete'] and plan['recovery_pending']
    code,result = git_restore_recover(action=action, expected_state=plan['expected_state'], confirm=True, cwd=repo)
    assert code == 0, json.dumps(result, indent=2)
    assert result['cleanup_complete']
    assert_clean(repo)
    return result


def test_index_source_preserves_all_staging_and_unrelated_files(repo):
    (repo / 'a').write_bytes(b'staged\n')
    (repo / 'keep').write_bytes(b'other staging\n')
    git(repo, 'add', '.')
    before = index(repo).read_bytes()
    (repo / 'a').write_bytes(b'valuable uncommitted bytes\x00\xff')
    (repo / 'keep').write_bytes(b'other working\n')
    (repo / 'untracked').write_bytes(b'also keep\n')
    plan = preview(repo, show_diff=True)
    assert plan['discarded_byte_count'] == len(b'valuable uncommitted bytes\x00\xff')
    assert plan['new_byte_count'] == len(b'staged\n')
    execute(repo)
    assert (repo / 'a').read_bytes() == b'staged\n'
    assert (repo / 'keep').read_bytes() == b'other working\n'
    assert (repo / 'untracked').read_bytes() == b'also keep\n'
    assert index(repo).read_bytes() == before


def test_commit_source_and_deletion(repo):
    base = git(repo, 'rev-parse', 'HEAD')
    (repo / 'a').write_bytes(b'new commit\n');git(repo, 'commit', '-qam', 'new')
    (repo / 'a').write_bytes(b'working\n')
    execute(repo, source=base)
    assert (repo / 'a').read_bytes() == b'base\n'
    git(repo, 'rm', '-f', 'a');git(repo, 'commit', '-qm', 'delete')
    removed = git(repo, 'rev-parse', 'HEAD')
    execute(repo, source=base)
    assert (repo / 'a').read_bytes() == b'base\n'
    # It is now untracked, so a new restore must not discard the collision.
    assert git_restore(['a'], source=removed, dry_run=True, cwd=repo)[0] == 1


def test_staged_deletion_from_index_removes_working_file_only(repo):
    git(repo, 'rm', '--cached', 'a')
    before = index(repo).read_bytes()
    execute(repo)
    assert not (repo / 'a').exists()
    assert index(repo).read_bytes() == before


def test_noop_and_missing_file_restoration(repo):
    assert execute(repo)['outcome'] == 'noop'
    (repo / 'a').unlink()
    execute(repo)
    assert (repo / 'a').read_bytes() == b'base\n'


@pytest.mark.parametrize('action', ['finish', 'rollback'])
@pytest.mark.parametrize('boundary', ['after_journal', 'before_replace', 'after_replace', 'verify', 'cleanup'])
def test_durable_faults_finish_or_rollback_preserve_captured_data(repo, monkeypatch, action, boundary):
    original = b'valuable original\x00\xff\n'
    (repo / 'a').write_bytes(original)
    token = preview(repo)['expected_state']
    with monkeypatch.context() as fault:
        if boundary == 'after_journal':
            saved = module._save
            def interrupted(path, journal, **kwargs):
                saved(path, journal, **kwargs)
                if kwargs.get('exclusive'):
                    raise TransactionInterrupted('after journal')
            fault.setattr(module, '_save', interrupted)
        elif boundary in {'before_replace', 'after_replace'}:
            replace = module.os.replace
            def interrupted(source, target):
                if Path(target) == repo / 'a':
                    if boundary == 'after_replace':
                        replace(source, target)
                    raise TransactionInterrupted(boundary)
                return replace(source, target)
            fault.setattr(module.os, 'replace', interrupted)
        elif boundary == 'verify':
            def fail(*args):
                raise ValueError('injected verification failure')
            fault.setattr(module, '_verify_context', fail)
        else:
            def fail(*args):
                raise OSError('injected cleanup failure')
            fault.setattr(module, '_clean', fail)
        code,result = git_restore(['a'], expected_state=token, confirm=True, cwd=repo)
        assert code == 2, result
    journal = transaction_journal_path(index(repo))
    data = json.loads(journal.read_text())
    assert data['schema_version'] == 3 and data['operation'] == 'restore'
    assert Path(data['backup']).read_bytes() == original
    assert Path(data['prepared']).read_bytes() == b'base\n'
    assert 'commit_oid' not in data and 'reconcile_index' not in data
    recover(repo, action)
    assert (repo / 'a').read_bytes() == (b'base\n' if action == 'finish' else original)
    code,repeated = git_restore_recover(action=action, expected_state=result['expected_state'], confirm=True, cwd=repo)
    assert code == 0 and repeated['outcome'] == 'noop'


def interrupt_after_journal(repo, monkeypatch):
    (repo / 'a').write_bytes(b'precious original\n')
    plan = preview(repo)
    with monkeypatch.context() as fault:
        saved = module._save
        def interrupted(path, journal, **kwargs):
            saved(path, journal, **kwargs)
            if kwargs.get('exclusive'):
                raise TransactionInterrupted('durable stop')
        fault.setattr(module, '_save', interrupted)
        code, report = git_restore(['a'], expected_state=plan['expected_state'], confirm=True, cwd=repo)
        assert code == 2, report
    path = transaction_journal_path(index(repo))
    return path, json.loads(path.read_text())


@pytest.mark.parametrize('attributes', ['working', 'staged', 'source'])
def test_crlf_checkout_uses_bound_attributes(repo, attributes):
    attr = repo / '.gitattributes'
    attr.write_text('a text eol=crlf\n')
    git(repo, 'add', '.gitattributes')
    git(repo, 'commit', '-qm', 'attributes')
    source = git(repo, 'rev-parse', 'HEAD') if attributes == 'source' else None
    if attributes == 'working':
        attr.write_text('a text eol=crlf\n# working\n')
    else:
        attr.unlink()  # Cached/source fallback must retain the EOL contract.
    (repo / 'a').write_bytes(b'discard\n')
    execute(repo, source=source)
    assert (repo / 'a').read_bytes() == b'base\r\n'


def test_binary_mode_and_literal_unicode_path_with_missing_parents(repo):
    name = 'nested/deep/\u00e9[1].bin'
    path = repo / name
    path.parent.mkdir(parents=True)
    path.write_bytes(b'\x00\xff\r\n\x10')
    path.chmod(0o755)
    git(repo, 'add', '--', name);git(repo, 'commit', '-qm', 'binary')
    shutil.rmtree(repo / 'nested')
    before = index(repo).read_bytes()
    code, plan = git_restore([name], dry_run=True, cwd=repo)
    assert code == 0, plan
    assert 'diff' not in plan and plan['new_byte_count'] == 5
    code, result = git_restore([name], expected_state=plan['expected_state'], confirm=True, cwd=repo)
    assert code == 0, result
    assert path.read_bytes() == b'\x00\xff\r\n\x10'
    if os.name != 'nt':
        assert stat.S_IMODE(path.stat().st_mode) == 0o755
    assert index(repo).read_bytes() == before
    assert_clean(repo)


def test_commit_source_deletes_currently_tracked_file_preserving_index(repo):
    git(repo, 'rm', 'a');git(repo, 'commit', '-qm', 'deleted source')
    source = git(repo, 'rev-parse', 'HEAD')
    (repo / 'a').write_bytes(b'new tracked\n');git(repo, 'add', 'a');git(repo, 'commit', '-qm', 'readded')
    (repo / 'a').write_bytes(b'precious\n')
    before = index(repo).read_bytes()
    execute(repo, source=source)
    assert not (repo / 'a').exists() and index(repo).read_bytes() == before


@pytest.mark.parametrize('drift', ['destination', 'index', 'head', 'attributes', 'config', 'source', 'identity', 'parent'])
def test_preview_state_drift_rejects_before_discard(repo, drift):
    (repo / 'a').write_bytes(b'precious\n')
    git(repo, 'branch', 'source')
    plan = preview(repo, source='source')
    if drift == 'destination':
        (repo / 'a').write_bytes(b'later edit\n')
    elif drift == 'index':
        (repo / 'keep').write_bytes(b'staged\n');git(repo, 'add', 'keep')
    elif drift == 'head':
        git(repo, 'commit', '--allow-empty', '-qm', 'move head')
    elif drift == 'attributes':
        (repo / '.gitattributes').write_text('a text eol=crlf\n')
    elif drift == 'config':
        git(repo, 'config', 'core.autocrlf', 'true')
    elif drift == 'source':
        git(repo, 'commit', '--allow-empty', '-qm', 'other');git(repo, 'branch', '-f', 'source')
    elif drift == 'identity':
        (repo / 'replacement').write_bytes(b'precious\n');os.replace(repo / 'replacement', repo / 'a')
    else:
        # A parent identity changes after preview, while the leaf bytes remain identical.
        # The root itself is the canonical repository identity, so exercise an internal parent.
        (repo / 'dir').mkdir();(repo / 'dir/a').write_bytes(b'base\n');git(repo, 'add', 'dir/a')
        (repo / 'dir/a').write_bytes(b'precious\n')
        code, plan = git_restore(['dir/a'], dry_run=True, cwd=repo);assert code == 0, plan
        (repo / 'dir').rename(repo / 'old-dir');(repo / 'dir').mkdir()
        shutil.copyfile(repo / 'old-dir/a', repo / 'dir/a')
        name = 'dir/a'
    name = 'dir/a' if drift == 'parent' else 'a'
    before = (repo / name).read_bytes();active = index(repo).read_bytes();head = git(repo, 'rev-parse', 'HEAD')
    code, report = git_restore([name], source=None if drift == 'parent' else 'source', expected_state=plan['expected_state'], confirm=True, cwd=repo)
    assert code == 1, report
    assert (repo / name).read_bytes() == before and index(repo).read_bytes() == active
    assert git(repo, 'rev-parse', 'HEAD') == head
    assert_clean(repo)


@pytest.mark.parametrize('kind', ['filter', 'encoding', 'directory', 'symlink', 'parent_symlink', 'hidden', 'glob', 'untracked'])
def test_unsupported_inputs_reject_without_discard_or_filters(repo, kind):
    name = 'a';probe = repo / '.git/filter-probe'
    if kind in {'filter', 'encoding'}:
        (repo / '.git/info/attributes').write_text('a ' + ('filter=hostile' if kind == 'filter' else 'working-tree-encoding=UTF-16') + '\n')
        git(repo, 'config', 'filter.hostile.clean', 'echo ran >> ' + str(probe))
        git(repo, 'config', 'filter.hostile.smudge', 'echo ran >> ' + str(probe))
    elif kind == 'directory':
        name = '.'
    elif kind == 'symlink':
        (repo / 'a').unlink()
        try: (repo / 'a').symlink_to('keep')
        except OSError: pytest.skip('Symlinks unavailable')
    elif kind == 'parent_symlink':
        try: (repo / 'link').symlink_to(repo, target_is_directory=True)
        except OSError: pytest.skip('Symlinks unavailable')
        name = 'link/a'
    elif kind == 'hidden':
        git(repo, 'update-index', '--assume-unchanged', 'a')
    elif kind == 'glob':
        name = '*'
    else:
        name = 'untracked';(repo / name).write_bytes(b'precious\n')
    before = index(repo).read_bytes();keep = (repo / 'keep').read_bytes()
    code, report = git_restore([name], dry_run=True, cwd=repo)
    assert code == 1, report
    assert index(repo).read_bytes() == before and (repo / 'keep').read_bytes() == keep
    assert not probe.exists()
    assert_clean(repo)


@pytest.mark.parametrize('boundary', ['backup', 'prepared', 'journal'])
def test_predurable_failures_leave_original_untouched(repo, monkeypatch, boundary):
    (repo / 'a').write_bytes(b'precious\n');plan = preview(repo)
    with monkeypatch.context() as fault:
        if boundary == 'journal':
            def fail(*args, **kwargs): raise OSError('journal write failed')
            fault.setattr(module, '_save', fail)
        else:
            original = module._write_artifact
            def fail(index, identifier, label, data, owned):
                if label == boundary: raise OSError('backup write failed')
                return original(index, identifier, label, data, owned)
            fault.setattr(module, '_write_artifact', fail)
        code, report = git_restore(['a'], expected_state=plan['expected_state'], confirm=True, cwd=repo)
        assert code == 1, report
    assert (repo / 'a').read_bytes() == b'precious\n'
    assert_clean(repo)


@pytest.mark.parametrize('corruption', ['destination', 'backup', 'foreign', 'version', 'context'])
def test_recovery_rejects_intervening_edits_and_invalid_evidence(repo, monkeypatch, corruption):
    path, journal = interrupt_after_journal(repo, monkeypatch)
    if corruption == 'destination':
        (repo / 'a').write_bytes(b'new intervening edit\n')
    elif corruption == 'backup':
        Path(journal['backup']).write_bytes(b'corrupt\n')
    else:
        if corruption == 'foreign': journal['backup'] = str(repo / 'keep')
        elif corruption == 'version': journal['schema_version'] = 999
        else: journal['context']['destination']['sha256'] = '0' * 64
        path.write_text(json.dumps(journal))
    before = (repo / 'a').read_bytes()
    for action in ('finish', 'rollback'):
        code, report = git_restore_recover(action=action, dry_run=True, cwd=repo)
        assert code == 2, report
        assert (repo / 'a').read_bytes() == before and path.exists()
        assert Path(journal['prepared']).exists()


def test_recovery_preview_drift_and_current_unrelated_staging_are_preserved(repo, monkeypatch):
    interrupt_after_journal(repo, monkeypatch)
    code, plan = git_restore_recover(action='finish', dry_run=True, cwd=repo);assert code == 0, plan
    (repo / 'keep').write_bytes(b'new stage\n');git(repo, 'add', 'keep')
    before = index(repo).read_bytes()
    assert git_restore_recover(action='finish', expected_state=plan['expected_state'], confirm=True, cwd=repo)[0] == 2
    code, plan = git_restore_recover(action='finish', dry_run=True, cwd=repo)
    assert code == 0 and plan['context_drift'], plan
    code, report = git_restore_recover(action='finish', expected_state=plan['expected_state'], confirm=True, cwd=repo)
    assert code == 0, report
    assert index(repo).read_bytes() == before and (repo / 'keep').read_bytes() == b'new stage\n'
    assert_clean(repo)


def test_windows_style_replacement_failure_retains_recoverable_backup(repo, monkeypatch):
    (repo / 'a').write_bytes(b'precious\n');plan = preview(repo)
    with monkeypatch.context() as fault:
        replace = module.os.replace
        def denied(source, destination):
            if Path(destination) == repo / 'a': raise PermissionError('destination held open')
            return replace(source, destination)
        fault.setattr(module.os, 'replace', denied)
        code, report = git_restore(['a'], expected_state=plan['expected_state'], confirm=True, cwd=repo)
        assert code == 2, report
    assert (repo / 'a').read_bytes() == b'precious\n'
    assert Path(report['backup_path']).read_bytes() == b'precious\n'
    recover(repo, 'finish')


@pytest.mark.parametrize('layout', ['linked', 'alternate'])
def test_linked_worktree_and_alternate_index_artifacts_stay_scoped(repo, monkeypatch, layout):
    original = index(repo);original_bytes = original.read_bytes()
    if layout == 'linked':
        linked = repo.parent / (repo.name + '-linked')
        git(repo, 'worktree', 'add', '-b', 'linked', str(linked))
        selected = linked
    else:
        alternate = repo / 'alternate-index'
        shutil.copyfile(original, alternate)
        monkeypatch.setenv('GIT_INDEX_FILE', str(alternate))
        selected = repo
    active = index(selected)
    (selected / 'a').write_bytes(b'precious original\n')
    path, journal = interrupt_after_journal(selected, monkeypatch)
    assert path.parent == active.parent and Path(journal['backup']).parent == active.parent
    assert Path(journal['backup']).name.startswith(active.name + '.git-fence-restore-')
    recover(selected, 'rollback')
    assert original.read_bytes() == original_bytes


def test_cli_json_and_diagnostics_restore_variant(repo, monkeypatch, capsys):
    from git_fence.standalone_cli import main
    (repo / 'a').write_bytes(b'precious\n')
    assert main(['--repo', str(repo), 'restore', '--worktree', '--files', 'a', '--dry-run', '--json']) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan['schema_version'] == 1 and 'diff' not in plan
    assert main(['--repo', str(repo), 'restore', '--worktree', '--files', 'a', '--expect-state', plan['expected_state'], '--confirm', '--json']) == 0
    assert json.loads(capsys.readouterr().out)['outcome'] == 'restored'
    interrupt_after_journal(repo, monkeypatch)
    code, status = lock_status(repo)
    assert code == 0 and status['schema_version'] == 2 and status['recovery']['operation'] == 'restore', status
    assert status['recovery']['valid'] and 'commit_oid' not in status['recovery']
    assert main(['--repo', str(repo), 'lock', 'recover', '--action', 'rollback', '--dry-run', '--json']) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan['operation'] == 'restore.recover'
    assert main(['--repo', str(repo), 'lock', 'recover', '--action', 'rollback', '--expect-state', plan['expected_state'], '--confirm', '--json']) == 0
    assert json.loads(capsys.readouterr().out)['outcome'] == 'rolled_back'


def test_real_process_crash_retains_backup_and_dead_lock_for_pinned_recovery(repo):
    import sys
    (repo / 'a').write_bytes(b'crash original\n')
    plan = preview(repo)
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(module.__file__).parent.parent)
    script = '''import os, sys
from pathlib import Path
import git_fence.restore as m
saved=m._save
def crash(path,journal,**kwargs):
    saved(path,journal,**kwargs)
    if kwargs.get('exclusive'): os._exit(77)
m._save=crash
m.git_restore(['a'],expected_state=sys.argv[2],confirm=True,cwd=Path(sys.argv[1]))
'''
    child = subprocess.run([sys.executable, '-c', script, str(repo), plan['expected_state']], env=env, capture_output=True, text=True)
    assert child.returncode == 77, child.stderr
    code, status = lock_status(repo)
    assert code == 0 and status['lock']['owner_liveness'] == 'dead', status
    assert status['recovery']['operation'] == 'restore'
    code, recovery = git_restore_recover(action='rollback', dry_run=True, cwd=repo)
    assert code == 0 and recovery['lock_recovery'] == 'confirmed_dead', recovery
    assert (repo / 'a').read_bytes() == b'crash original\n'
    code, result = git_restore_recover(action='rollback', expected_state=recovery['expected_state'], confirm=True, cwd=repo)
    assert code == 0 and result['cleanup_complete'], result
    assert (repo / 'a').read_bytes() == b'crash original\n'
    assert_clean(repo)


def test_real_concurrent_owner_and_foreign_git_index_lock_block_restore(repo):
    import sys
    env = os.environ.copy();env['PYTHONPATH'] = str(Path(module.__file__).parent.parent)
    script = '''import sys
from pathlib import Path
from git_fence.transaction import acquire_transaction_lock,resolve_active_index,release_transaction_lock
root=Path(sys.argv[1]);index,error=resolve_active_index(root)
lock,error=acquire_transaction_lock(repo_root=root,active_index=index)
assert lock and not error
print('locked',flush=True)
try: sys.stdin.readline()
finally: release_transaction_lock(lock)
'''
    child = subprocess.Popen([sys.executable, '-c', script, str(repo)], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == 'locked'
        assert git_restore(['a'], dry_run=True, cwd=repo)[0] == 1
    finally:
        _,error = child.communicate('\n', timeout=20)
    assert child.returncode == 0, error
    foreign = index(repo).with_name(index(repo).name + '.lock')
    foreign.write_bytes(b'foreign owner')
    assert git_restore(['a'], dry_run=True, cwd=repo)[0] == 1
    assert foreign.read_bytes() == b'foreign owner'


def test_recovery_interruption_and_partial_cleanup_converge(repo, monkeypatch):
    interrupt_after_journal(repo, monkeypatch)
    code, plan = git_restore_recover(action='finish', dry_run=True, cwd=repo);assert code == 0, plan
    with monkeypatch.context() as fault:
        def partial(journal, journal_path):
            Path(journal['backup']).unlink()
            raise TransactionInterrupted('partial verified cleanup')
        fault.setattr(module, '_clean', partial)
        code, report = git_restore_recover(action='finish', expected_state=plan['expected_state'], confirm=True, cwd=repo)
        assert code == 2, report
    assert (repo / 'a').read_bytes() == b'base\n'
    recover(repo, 'finish')
    assert (repo / 'a').read_bytes() == b'base\n'


def test_parent_symlink_and_journal_drift_at_durable_boundary_preserve_backup(repo, monkeypatch):
    (repo / 'dir').mkdir();(repo / 'dir/a').write_bytes(b'base\n');git(repo, 'add', 'dir/a')
    (repo / 'dir/a').write_bytes(b'precious\n')
    code, plan = git_restore(['dir/a'], dry_run=True, cwd=repo);assert code == 0, plan
    with monkeypatch.context() as fault:
        saved = module._save
        def swap(path, journal, **kwargs):
            saved(path, journal, **kwargs)
            if kwargs.get('exclusive'):
                (repo / 'dir').rename(repo / 'original-dir')
                try: (repo / 'dir').symlink_to(repo / 'original-dir', target_is_directory=True)
                except OSError: raise TransactionInterrupted('host lacks symlinks')
        fault.setattr(module, '_save', swap)
        code, report = git_restore(['dir/a'], expected_state=plan['expected_state'], confirm=True, cwd=repo)
        assert code == 2 and report['recovery_pending'], report
    assert (repo / 'original-dir/a').read_bytes() == b'precious\n'
    assert Path(report['backup_path']).read_bytes() == b'precious\n'
    assert git_restore_recover(action='finish', dry_run=True, cwd=repo)[0] == 2


def test_public_recovery_adapter_and_transaction_dispatch(repo, monkeypatch):
    from git_fence import recover_transaction as public_recover
    from git_fence.transaction import recover_transaction as core_recover
    assert public_recover(repo)[0] == 0
    interrupt_after_journal(repo, monkeypatch)
    assert public_recover(repo, confirm=True)[0] == 2
    code, plan = git_restore_recover(action='rollback', dry_run=True, cwd=repo)
    assert code == 0, plan
    code, message = core_recover(repo, action='rollback', expected_state=plan['expected_state'], confirm=True)
    assert code == 0, message
    assert (repo / 'a').read_bytes() == b'precious original\n'
    assert_clean(repo)


def test_source_index_cleanup_failure_reports_exit_two(repo, monkeypatch):
    (repo / 'a').write_bytes(b'precious\n')
    with monkeypatch.context() as fault:
        cleanup = module.cleanup_temp_index_checked
        def uncertain(path):
            cleanup(path)
            return 'injected source-index cleanup uncertainty'
        fault.setattr(module, 'cleanup_temp_index_checked', uncertain)
        code, report = git_restore(['a'], dry_run=True, cwd=repo)
        assert code == 2 and not report['cleanup_complete'], report
    assert (repo / 'a').read_bytes() == b'precious\n'
    assert_clean(repo)
