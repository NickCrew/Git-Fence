"""Real-Git single replay prediction, conflict identity, and durable boundaries."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from git_fence import git_cherry_pick, git_revert, git_resolve
from git_fence.standalone_cli import main
import git_fence.sequencer as module
from git_fence.transaction import TransactionInterrupted, resolve_active_index

pytestmark = pytest.mark.integration


def git(repo, *args, success=True):
    result = subprocess.run(['git', *args], cwd=repo, text=True, capture_output=True)
    if success:
        assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, 'init', '-qb', 'main')
    for key, value in [('user.name','Test'), ('user.email','test@example.com'),
                       ('commit.gpgsign','false'), ('core.autocrlf','false')]:
        git(tmp_path, 'config', key, value)
    (tmp_path / 'a').write_text('base\n')
    (tmp_path / 'b').write_text('base b\n')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'base')
    return tmp_path


def source(repo, conflict=False):
    git(repo, 'switch', '-qc', 'topic')
    (repo / 'a').write_text('topic\n')
    git(repo, 'commit', '-qam', 'topic')
    oid = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'switch', '-q', 'main')
    if conflict:
        (repo / 'a').write_text('main\n')
        git(repo, 'commit', '-qam', 'main')
    return oid


def preview(repo, operation, commit=None, **kwargs):
    index, error = resolve_active_index(repo)
    assert index and not error
    before = index.read_bytes()
    refs = git(repo, 'show-ref')
    metadata = module._metadata(repo)
    files = {p.name:p.read_bytes() for p in repo.iterdir() if p.is_file()}
    code, report = operation(commit, dry_run=True, cwd=repo, **kwargs)
    assert code == 0, json.dumps(report, indent=2)
    assert report['cleanup_complete']
    assert git(repo, 'show-ref') == refs
    assert index.read_bytes() == before
    assert module._metadata(repo) == metadata
    assert files == {p.name:p.read_bytes() for p in repo.iterdir() if p.is_file()}
    return report


def execute(repo, operation, commit=None, **kwargs):
    plan = preview(repo, operation, commit, **kwargs)
    code, result = operation(commit, cwd=repo, expected_state=plan['expected_state'],
                             expected_tree=plan['prepared_tree'] or None, **kwargs)
    assert code == 0, json.dumps(result, indent=2)
    assert result['cleanup_complete']
    return result


def test_cherry_text_binary_rename_delete_mode_unicode(repo):
    (repo / 'old').write_text('rename\n')
    (repo / 'remove').write_text('delete\n')
    (repo / 'exec').write_text('mode\n')
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'prepare files')
    git(repo, 'switch', '-qc', 'topic')
    git(repo, 'mv', 'old', 'renamed')
    git(repo, 'rm', 'remove')
    (repo / 'a').write_text('changed\n')
    (repo / 'binary').write_bytes(b'\x00\xff\x01')
    (repo / 'caf\u00e9').write_text('unicode\n')
    git(repo, 'add', '.')
    if os.name != 'nt':
        (repo / 'exec').chmod(0o755)
    git(repo, 'update-index', '--chmod=+x', 'exec')
    git(repo, 'commit', '-qm', 'source')
    oid = git(repo, 'rev-parse', 'HEAD')
    expected = git(repo, 'rev-parse', 'HEAD^{tree}')
    git(repo, 'switch', '-q', 'main')
    head = git(repo, 'rev-parse', 'HEAD')
    plan = preview(repo, git_cherry_pick, oid, show_diff=True)
    assert plan['prepared_tree'] == expected
    assert '+changed' in plan['diff']
    result = execute(repo, git_cherry_pick, oid)
    assert result['outcome'] == 'completed'
    assert git(repo, 'show', '-s', '--format=%P', 'HEAD') == head
    assert git(repo, 'rev-parse', 'HEAD^{tree}') == expected
    assert not (repo / 'remove').exists()
    assert (repo / 'renamed').read_text() == 'rename\n'
    assert (repo / 'binary').read_bytes() == b'\x00\xff\x01'
    assert '100755' in git(repo, 'ls-files', '--stage', 'exec')


def test_revert_preserves_later_unrelated_committed_change(repo):
    (repo / 'a').write_text('change\n')
    git(repo, 'commit', '-qam', 'change')
    target = git(repo, 'rev-parse', 'HEAD')
    (repo / 'b').write_text('later\n')
    git(repo, 'commit', '-qam', 'later')
    head = git(repo, 'rev-parse', 'HEAD')
    execute(repo, git_revert, target)
    assert (repo / 'a').read_text() == 'base\n'
    assert (repo / 'b').read_text() == 'later\n'
    assert git(repo, 'show', '-s', '--format=%P', 'HEAD') == head


@pytest.mark.parametrize('operation', [git_cherry_pick, git_revert])
def test_real_conflict_resolve_and_pinned_continue(repo, operation):
    if operation is git_cherry_pick:
        oid = source(repo, conflict=True)
    else:
        (repo / 'a').write_text('first\n')
        git(repo, 'commit', '-qam', 'target')
        oid = git(repo, 'rev-parse', 'HEAD')
        (repo / 'a').write_text('later\n')
        git(repo, 'commit', '-qam', 'later')
    head = git(repo, 'rev-parse', 'HEAD')
    plan = preview(repo, operation, oid)
    assert plan['predicted_conflicts'] and not plan['prepared_tree']
    code, result = operation(oid, expected_state=plan['expected_state'], cwd=repo)
    assert code == 2, result
    assert git(repo, 'rev-parse', 'HEAD') == head
    (repo / 'a').write_text('resolved\n')
    resolution = preview(repo, git_resolve, ['a'])
    code, report = git_resolve(['a'], expected_state=resolution['expected_state'], cwd=repo)
    assert code == 0, json.dumps(report, indent=2)
    (repo / 'manual').write_text('also staged\n')
    git(repo, 'add', 'manual')
    continuation = preview(repo, operation, continue_operation=True, show_diff=True)
    assert '+also staged' in continuation['diff']
    code, result = operation(continue_operation=True, expected_state=continuation['expected_state'],
                             expected_tree=continuation['prepared_tree'], cwd=repo)
    assert code == 0, json.dumps(result, indent=2)
    assert git(repo, 'show', '-s', '--format=%P', 'HEAD') == head
    assert (repo / 'a').read_text() == 'resolved\n'
    assert (repo / 'manual').read_text() == 'also staged\n'
    assert module.single_commit_operation(repo) is None


@pytest.mark.parametrize('operation', [git_cherry_pick, git_revert])
def test_confirmed_abort_restores_starting_state(repo, operation):
    if operation is git_cherry_pick:
        oid = source(repo, conflict=True)
    else:
        (repo / 'a').write_text('first\n')
        git(repo, 'commit', '-qam', 'target')
        oid = git(repo, 'rev-parse', 'HEAD')
        (repo / 'a').write_text('later\n')
        git(repo, 'commit', '-qam', 'later')
    head = git(repo, 'rev-parse', 'HEAD')
    content = (repo / 'a').read_bytes()
    plan = preview(repo, operation, oid)
    assert operation(oid, expected_state=plan['expected_state'], cwd=repo)[0] == 2
    plan = preview(repo, operation, abort=True)
    assert operation(abort=True, expected_state=plan['expected_state'], cwd=repo)[0] == 1
    code, result = operation(abort=True, expected_state=plan['expected_state'], confirm=True, cwd=repo)
    assert code == 0, json.dumps(result, indent=2)
    assert git(repo, 'rev-parse', 'HEAD') == head
    assert (repo / 'a').read_bytes() == content
    assert not git(repo, 'status', '--porcelain')


@pytest.mark.parametrize('operation', [git_cherry_pick, git_revert])
def test_empty_replay_never_succeeds_silently(repo, operation):
    oid = source(repo)
    execute(repo, git_cherry_pick, oid)
    if operation is git_revert:
        oid = git(repo, 'rev-parse', 'HEAD')
        execute(repo, git_revert, oid)
    plan = preview(repo, operation, oid)
    code, result = operation(oid, expected_state=plan['expected_state'],
                             expected_tree=plan['prepared_tree'], cwd=repo)
    assert code == 2, result
    assert result['outcome'] == 'stopped'


@pytest.mark.parametrize('operation', [git_cherry_pick, git_revert])
@pytest.mark.parametrize('state', ['root', 'missing', 'dirty', 'staged', 'detached', 'untracked'])
def test_start_rejections(repo, operation, state):
    root = git(repo, 'rev-parse', 'HEAD')
    oid = source(repo)
    if operation is git_revert:
        execute(repo, git_cherry_pick, oid)
    if state == 'root':
        oid = root
    elif state == 'missing':
        oid = 'does-not-exist'
    elif state == 'dirty':
        (repo / 'b').write_text('dirty\n')
    elif state == 'staged':
        (repo / 'b').write_text('staged\n');git(repo, 'add', 'b')
    elif state == 'detached':
        git(repo, 'switch', '--detach', '-q')
    else:
        (repo / 'untracked').write_text('valuable\n')
    before = git(repo, 'show-ref')
    index, _ = resolve_active_index(repo)
    contents = index.read_bytes()
    code, report = operation(oid, dry_run=True, cwd=repo)
    assert code == 1, report
    assert index.read_bytes() == contents
    assert git(repo, 'show-ref') == before


@pytest.mark.parametrize('mainline', [1, 2])
def test_merge_revert_each_explicit_mainline(repo, mainline):
    git(repo, 'switch', '-qc', 'side')
    (repo / 'a').write_text('side\n');git(repo, 'commit', '-qam', 'side')
    git(repo, 'switch', '-q', 'main')
    (repo / 'b').write_text('main\n');git(repo, 'commit', '-qam', 'main')
    git(repo, 'merge', '--no-ff', '-m', 'merge', 'side')
    merge = git(repo, 'rev-parse', 'HEAD')
    expected = git(repo, 'rev-parse', f'HEAD^{mainline}^{{tree}}')
    for invalid in (None, 0, 3):
        assert git_revert(merge, mainline=invalid, dry_run=True, cwd=repo)[0] == 1
    assert git_cherry_pick(merge, dry_run=True, cwd=repo)[0] == 1
    plan = preview(repo, git_revert, merge, mainline=mainline)
    assert len(plan['parents']) == 2 and plan['prepared_tree'] == expected
    assert plan['parents'][mainline - 1]['number'] == mainline
    assert plan['parents'][mainline - 1]['oid'] == plan['source_parent']
    execute(repo, git_revert, merge, mainline=mainline)
    assert git(repo, 'rev-parse', 'HEAD^{tree}') == expected
    assert git(repo, 'show', '-s', '--format=%P', 'HEAD') == merge


def test_nonancestor_revert_and_inapplicable_mainline_reject(repo):
    oid = source(repo)
    assert git_revert(oid, dry_run=True, cwd=repo)[0] == 1
    assert git_cherry_pick(oid, continue_operation=True, abort=True, dry_run=True, cwd=repo)[0] == 1
    execute(repo, git_cherry_pick, oid)
    assert git_revert(oid, mainline=1, dry_run=True, cwd=repo)[0] == 1


@pytest.mark.parametrize('change', ['source', 'head', 'index', 'configuration', 'working'])
def test_start_drift_invalidates_preview(repo, change):
    oid = source(repo)
    plan = preview(repo, git_cherry_pick, 'topic')
    if change == 'source':
        git(repo, 'update-ref', 'refs/heads/topic', 'main')
    elif change == 'head':
        (repo / 'b').write_text('new\n');git(repo, 'commit', '-qam', 'new')
    elif change == 'index':
        (repo / 'b').write_text('staged\n');git(repo, 'add', 'b')
    elif change == 'configuration':
        git(repo, 'config', 'merge.renames', 'false')
    else:
        (repo / 'b').write_text('working\n')
    head = git(repo, 'rev-parse', 'HEAD')
    code, result = git_cherry_pick('topic', expected_state=plan['expected_state'],
                                   expected_tree=plan['prepared_tree'], cwd=repo)
    assert code == 1, result
    assert git(repo, 'rev-parse', 'HEAD') == head


def test_alternate_index_rejects_and_linked_worktree_succeeds(repo, monkeypatch):
    oid = source(repo)
    active, error = resolve_active_index(repo)
    assert active and not error
    original = active.read_bytes()
    alternate = active.with_name('alternate')
    alternate.write_bytes(original)
    with monkeypatch.context() as env:
        env.setenv('GIT_INDEX_FILE', str(alternate))
        assert git_cherry_pick(oid, dry_run=True, cwd=repo)[0] == 1
    linked = repo.parent / (repo.name + '-linked')
    git(repo, 'worktree', 'add', '-b', 'linked', str(linked))
    execute(linked, git_cherry_pick, oid)
    assert active.read_bytes() == original
    assert (linked / 'a').read_text() == 'topic\n'


def test_wrong_operation_mixed_and_multi_entry_state_rejects(repo):
    oid = source(repo, conflict=True)
    plan = preview(repo, git_cherry_pick, oid)
    assert git_cherry_pick(oid, expected_state=plan['expected_state'], cwd=repo)[0] == 2
    assert git_revert(continue_operation=True, dry_run=True, cwd=repo)[0] == 1
    assert git_revert(abort=True, dry_run=True, cwd=repo)[0] == 1
    (repo / '.git/REVERT_HEAD').write_text(oid + '\n')
    assert git_cherry_pick(abort=True, dry_run=True, cwd=repo)[0] == 1
    (repo / '.git/REVERT_HEAD').unlink()
    seq = repo / '.git/sequencer';seq.mkdir()
    head = git(repo, 'rev-parse', 'HEAD')
    (seq / 'head').write_text(head + '\n')
    (seq / 'todo').write_text('pick ' + oid + ' first\npick ' + oid + ' second\n')
    assert git_cherry_pick(abort=True, dry_run=True, cwd=repo)[0] == 1
    (repo / 'a').write_text('resolved\n')
    assert git_resolve(['a'], dry_run=True, cwd=repo)[0] == 1


@pytest.mark.parametrize('mutation', [False, True])
def test_commit_hook_failure_or_mutation_requires_inspection(repo, mutation):
    oid = source(repo)
    hook = repo / '.git/hooks/prepare-commit-msg'
    git(repo, 'config', 'core.hooksPath', str(hook.parent))
    if mutation:
        hook.write_text('#!/bin/sh\necho manual > manual\ngit add manual\n')
    else:
        hook.write_text('#!/bin/sh\nexit 1\n')
    hook.chmod(0o755)
    plan = preview(repo, git_cherry_pick, oid)
    head = git(repo, 'rev-parse', 'HEAD')
    code, result = git_cherry_pick(oid, expected_state=plan['expected_state'],
                                   expected_tree=plan['prepared_tree'], cwd=repo)
    assert code == 2, result
    assert (git(repo, 'rev-parse', 'HEAD') != head) == mutation
    if mutation:
        assert (repo / 'manual').read_text() == 'manual\n'


@pytest.mark.parametrize('boundary', ['before', 'after'])
def test_interrupted_native_publication_is_inspectable(repo, monkeypatch, boundary):
    oid = source(repo)
    plan = preview(repo, git_cherry_pick, oid)
    head = git(repo, 'rev-parse', 'HEAD')
    original = module.run_git
    def interrupted(args, cwd=None, **kwargs):
        if 'cherry-pick' in args and '--no-ff' in args:
            if boundary == 'after':
                original(args, cwd, **kwargs)
            raise TransactionInterrupted('injected')
        return original(args, cwd, **kwargs)
    monkeypatch.setattr(module, 'run_git', interrupted)
    code, result = git_cherry_pick(oid, expected_state=plan['expected_state'],
                                   expected_tree=plan['prepared_tree'], cwd=repo)
    assert code == 2, result
    assert (git(repo, 'rev-parse', 'HEAD') != head) == (boundary == 'after')


def test_preview_never_runs_configured_filter(repo):
    import shlex
    oid = source(repo)
    probe = repo / '.git/probe'
    script = repo / '.git/filter'
    script.write_text('#!/bin/sh\necho ran >> ' + shlex.quote(probe.as_posix()) + '\ncat\n')
    script.chmod(0o755)
    (repo / '.git/info/attributes').write_text('* filter=hostile\n')
    git(repo, 'config', 'filter.hostile.clean', script.as_posix())
    (repo / 'b').write_text('dirty to force hashing\n')
    code, report = git_cherry_pick(oid, dry_run=True, cwd=repo)
    assert code == 1, report
    assert not probe.exists()


def test_ignored_untracked_collision_rejects(repo):
    git(repo, 'switch', '-qc', 'topic')
    (repo / 'new').write_text('source\n');git(repo, 'add', 'new');git(repo, 'commit', '-qm', 'add')
    oid = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'switch', '-q', 'main')
    (repo / '.git/info/exclude').write_text('new\n')
    (repo / 'new').write_text('precious ignored\n')
    code, report = git_cherry_pick(oid, dry_run=True, cwd=repo)
    assert code == 1, report
    assert (repo / 'new').read_text() == 'precious ignored\n'


def test_unsupported_preview_capability_never_executes(repo, monkeypatch):
    oid = source(repo)
    original = module.run_git
    def unsupported(args, cwd=None, **kwargs):
        if 'merge-tree' in args:
            return 129, '', 'unknown option merge-base'
        return original(args, cwd, **kwargs)
    monkeypatch.setattr(module, 'run_git', unsupported)
    head = git(repo, 'rev-parse', 'HEAD')
    assert git_cherry_pick(oid, dry_run=True, cwd=repo)[0] == 1
    assert git(repo, 'rev-parse', 'HEAD') == head


def test_cli_json_preview_and_execution(repo, capsys):
    oid = source(repo)
    assert main(['--repo', str(repo), 'cherry-pick', oid, '--dry-run', '--json']) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan['schema_version'] == 1 and 'diff' not in plan
    assert main(['--repo', str(repo), 'cherry-pick', oid, '--expect-state', plan['expected_state'],
                 '--expect-tree', plan['prepared_tree'], '--json']) == 0
    assert json.loads(capsys.readouterr().out)['outcome'] == 'completed'


@pytest.mark.parametrize('action', ['continue', 'abort'])
@pytest.mark.parametrize('change', ['working', 'index', 'metadata'])
def test_resolution_state_drift_rejects_before_action(repo, action, change):
    oid = source(repo, conflict=True)
    start = preview(repo, git_cherry_pick, oid)
    assert git_cherry_pick(oid, expected_state=start['expected_state'], cwd=repo)[0] == 2
    (repo / 'a').write_text('resolved\n')
    git(repo, 'add', 'a')
    options = {'continue_operation': True} if action == 'continue' else {'abort': True}
    plan = preview(repo, git_cherry_pick, **options)
    if change == 'working':
        (repo / 'a').write_text('new resolution\n')
    elif change == 'index':
        (repo / 'manual').write_text('new staging\n');git(repo, 'add', 'manual')
    else:
        message = repo / '.git/MERGE_MSG'
        message.write_text(message.read_text() + '\nnew message\n')
    head = git(repo, 'rev-parse', 'HEAD')
    code, report = git_cherry_pick(expected_state=plan['expected_state'],
                                   expected_tree=plan['prepared_tree'] or None,
                                   confirm=action == 'abort', cwd=repo, **options)
    assert code == 1, report
    assert git(repo, 'rev-parse', 'HEAD') == head
    assert module.single_commit_operation(repo)['operation'] == 'cherry-pick'


@pytest.mark.parametrize('operation', [git_cherry_pick, git_revert])
@pytest.mark.parametrize('action', ['continue', 'abort'])
@pytest.mark.parametrize('boundary', ['before', 'after'])
def test_interrupted_continuation_and_abort_preserve_actual_native_state(repo, monkeypatch, operation, action, boundary):
    if operation is git_cherry_pick:
        oid = source(repo, conflict=True)
    else:
        (repo / 'a').write_text('first\n');git(repo, 'commit', '-qam', 'target')
        oid = git(repo, 'rev-parse', 'HEAD')
        (repo / 'a').write_text('later\n');git(repo, 'commit', '-qam', 'later')
    head = git(repo, 'rev-parse', 'HEAD')
    original_contents = (repo / 'a').read_bytes()
    start = preview(repo, operation, oid)
    assert operation(oid, expected_state=start['expected_state'], cwd=repo)[0] == 2
    (repo / 'a').write_text('resolution\n');git(repo, 'add', 'a')
    options = {'continue_operation': True} if action == 'continue' else {'abort': True}
    plan = preview(repo, operation, **options)
    original = module.run_git
    name = 'cherry-pick' if operation is git_cherry_pick else 'revert'
    def interrupt(args, cwd=None, **kwargs):
        if name in args and '--' + action in args:
            if boundary == 'after':
                original(args, cwd, **kwargs)
            raise TransactionInterrupted('injected ' + action)
        return original(args, cwd, **kwargs)
    monkeypatch.setattr(module, 'run_git', interrupt)
    code, report = operation(expected_state=plan['expected_state'],
                              expected_tree=plan['prepared_tree'] or None,
                              confirm=action == 'abort', cwd=repo, **options)
    assert code == 2, report
    if action == 'continue':
        assert (git(repo, 'rev-parse', 'HEAD') != head) == (boundary == 'after')
        assert (repo / 'a').read_text() == 'resolution\n'
    else:
        assert git(repo, 'rev-parse', 'HEAD') == head
        assert (repo / 'a').read_bytes() == (original_contents if boundary == 'after' else b'resolution\n')
    identity = module.single_commit_operation(repo)
    assert (identity is None) == (boundary == 'after')


@pytest.mark.parametrize('blocker', ['transaction', 'index', 'journal'])
def test_locks_and_pending_recovery_reject_start(repo, blocker):
    from git_fence.transaction import transaction_lock_path, transaction_journal_path
    oid = source(repo)
    index, error = resolve_active_index(repo)
    assert index and not error
    path = (transaction_lock_path(index) if blocker == 'transaction' else
            transaction_journal_path(index) if blocker == 'journal' else index.with_name(index.name + '.lock'))
    path.write_text('foreign')
    head = git(repo, 'rev-parse', 'HEAD')
    assert git_cherry_pick(oid, dry_run=True, cwd=repo)[0] == 1
    assert path.read_text() == 'foreign'
    assert git(repo, 'rev-parse', 'HEAD') == head


@pytest.mark.parametrize('blocker', ['transaction', 'index', 'journal'])
def test_dangling_lock_or_journal_symlinks_fail_closed(repo, blocker):
    from git_fence.transaction import transaction_lock_path, transaction_journal_path
    oid = source(repo)
    index, error = resolve_active_index(repo)
    assert index and not error
    path = (transaction_lock_path(index) if blocker == 'transaction' else
            transaction_journal_path(index) if blocker == 'journal' else index.with_name(index.name + '.lock'))
    try:
        path.symlink_to(repo / '.git/missing')
    except OSError:
        pytest.skip('Host cannot create symlinks')
    assert git_cherry_pick(oid, dry_run=True, cwd=repo)[0] == 1
    assert path.is_symlink()


def test_source_ref_changes_during_prediction_rejects(repo, monkeypatch):
    oid = source(repo)
    original = module.run_git
    def move(args, cwd=None, **kwargs):
        result = original(args, cwd, **kwargs)
        if 'merge-tree' in args:
            git(repo, 'update-ref', 'refs/heads/topic', 'main')
        return result
    monkeypatch.setattr(module, 'run_git', move)
    head = git(repo, 'rev-parse', 'HEAD')
    code, report = git_cherry_pick('topic', dry_run=True, cwd=repo)
    assert code == 1 and 'Source selection changed' in report['message'], report
    assert git(repo, 'rev-parse', 'HEAD') == head


def test_linked_conflict_metadata_and_resolution_stay_independent(repo):
    oid = source(repo, conflict=True)
    head = git(repo, 'rev-parse', 'HEAD')
    linked = repo.parent / (repo.name + '-conflict-linked')
    git(repo, 'worktree', 'add', '-b', 'linked-conflict', str(linked))
    plan = preview(linked, git_cherry_pick, oid)
    assert git_cherry_pick(oid, expected_state=plan['expected_state'], cwd=linked)[0] == 2
    assert module.single_commit_operation(repo) is None
    assert module.single_commit_operation(linked)['source'] == oid
    (linked / 'a').write_text('linked resolution\n')
    resolution = preview(linked, git_resolve, ['a'])
    assert git_resolve(['a'], expected_state=resolution['expected_state'], cwd=linked)[0] == 0
    execute(linked, git_cherry_pick, continue_operation=True)
    assert git(repo, 'rev-parse', 'HEAD') == head
    assert (repo / 'a').read_text() == 'main\n'
    assert (linked / 'a').read_text() == 'linked resolution\n'


def test_sequencer_file_symlinks_reject_before_resolution_or_abort(repo):
    oid = source(repo, conflict=True)
    plan = preview(repo, git_cherry_pick, oid)
    assert git_cherry_pick(oid, expected_state=plan['expected_state'], cwd=repo)[0] == 2
    seq = repo / '.git/sequencer';seq.mkdir()
    (seq / 'head').write_text(git(repo, 'rev-parse', 'HEAD') + '\n')
    data = repo / '.git/external-todo';data.write_text('pick ' + oid + ' source\n')
    try:
        (seq / 'todo').symlink_to(data)
    except OSError:
        pytest.skip('Host cannot create symlinks')
    code, report = git_cherry_pick(abort=True, dry_run=True, cwd=repo)
    assert code == 1 and 'regular files' in report['message'], report
    assert git_resolve(['a'], dry_run=True, cwd=repo)[0] == 1
    assert data.read_text() == 'pick ' + oid + ' source\n'


@pytest.mark.parametrize('merge', [False, True])
def test_malformed_native_mainline_options_reject_without_mutation(repo, merge):
    if merge:
        git(repo, 'switch', '-qc', 'side')
        (repo / 'a').write_text('side\n');git(repo, 'commit', '-qam', 'side')
        git(repo, 'switch', '-q', 'main')
        (repo / 'b').write_text('main\n');git(repo, 'commit', '-qam', 'main')
        git(repo, 'merge', '--no-ff', '-m', 'merge', 'side')
    else:
        (repo / 'a').write_text('target\n');git(repo, 'commit', '-qam', 'target')
    target = git(repo, 'rev-parse', 'HEAD')
    (repo / '.git/REVERT_HEAD').write_text(target + '\n')
    seq = repo / '.git/sequencer';seq.mkdir()
    (seq / 'head').write_text(target + '\n')
    (seq / 'todo').write_text('revert ' + target + ' target\n')
    git(repo, 'config', '--file', str(seq / 'opts'), 'options.mainline', '\u0661' if merge else '1')
    active, error = resolve_active_index(repo)
    assert active and not error
    before = active.read_bytes()
    code, report = git_revert(abort=True, dry_run=True, cwd=repo)
    assert code == 1 and 'Invalid sequencer mainline' in report['message'], report
    assert active.read_bytes() == before
    assert git(repo, 'rev-parse', 'HEAD') == target
