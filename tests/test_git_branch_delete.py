"""Conditional local-ref deletion and cross-worktree attachment coordination."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import git_fence.branch as module
from git_fence import git_branch_delete, git_branch_create, git_branch_switch, worktree_add
from git_fence.branch_lock import _common_lock_index
from git_fence.transaction import (TransactionInterrupted, acquire_transaction_lock,
                                  release_transaction_lock, resolve_active_index,
                                  transaction_lock_path)
from git_fence.standalone_cli import main

pytestmark = pytest.mark.integration


def git(root, *args):
    result = subprocess.run(['git', *args], cwd=root, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, 'init', '-qb', 'main')
    git(tmp_path, 'config', 'user.name', 'Test')
    git(tmp_path, 'config', 'user.email', 'test@example.com')
    git(tmp_path, 'config', 'commit.gpgsign', 'false')
    git(tmp_path, 'config', 'core.autocrlf', 'false')
    (tmp_path / 'a').write_text('base\n')
    git(tmp_path, 'add', 'a')
    git(tmp_path, 'commit', '-qm', 'base')
    git(tmp_path, 'branch', 'topic')
    return tmp_path


def preview(repo, name='topic', target='main'):
    index, _ = resolve_active_index(repo)
    before = index.read_bytes()
    refs = git(repo, 'show-ref')
    code, report = git_branch_delete(name, merged_into=target, dry_run=True, cwd=repo)
    assert code == 0, report
    assert refs == git(repo, 'show-ref')
    assert index.read_bytes() == before
    assert report['cleanup_complete']
    assert not transaction_lock_path(_common_lock_index(repo)).exists()
    return report


def delete(repo, name='topic', target='main'):
    report = preview(repo, name, target)
    code, result = git_branch_delete(name, merged_into=target,
                                     expected_state=report['expected_state'], confirm=True, cwd=repo)
    assert code == 0, result
    assert result['cleanup_complete']
    return result


def test_deletion_preserves_index_config_dirty_files_and_recreation(repo):
    tip = git(repo, 'rev-parse', 'topic')
    git(repo, 'config', 'branch.topic.description', 'keep this')
    (repo / 'a').write_text('dirty\n')
    git(repo, 'add', 'a')
    (repo / 'untracked').write_bytes(b'valuable\x00')
    index, _ = resolve_active_index(repo)
    before = index.read_bytes()
    result = delete(repo)
    assert result['old_tip'] == tip
    assert result['configuration_preserved']
    assert git(repo, 'config', 'branch.topic.description') == 'keep this'
    assert index.read_bytes() == before
    assert (repo / 'a').read_text() == 'dirty\n'
    assert (repo / 'untracked').read_bytes() == b'valuable\x00'
    assert 'refs/heads/topic' not in git(repo, 'show-ref')
    code, message = git_branch_create('topic', from_ref=tip, cwd=repo)
    assert code == 0, message
    assert git(repo, 'rev-parse', 'topic') == tip
    code, _ = git_branch_create('topic', from_ref=tip, cwd=repo)
    assert code == 1


@pytest.mark.parametrize('state', ['current', 'protected', 'missing', 'symbolic', 'self', 'unmerged', 'invalid'])
def test_preflight_rejections(repo, state):
    name, target = 'topic', 'main'
    if state == 'current':
        git(repo, 'switch', '-q', 'topic')
    elif state == 'protected':
        git(repo, 'config', 'fence.protectedBranches', 'topic')
    elif state == 'missing':
        name = 'missing'
    elif state == 'symbolic':
        git(repo, 'symbolic-ref', 'refs/heads/alias', 'refs/heads/topic')
        name = 'alias'
    elif state == 'self':
        target = 'topic'
    elif state == 'unmerged':
        git(repo, 'switch', '-q', 'topic')
        (repo / 'a').write_text('topic\n')
        git(repo, 'commit', '-qam', 'topic')
        git(repo, 'switch', '-q', 'main')
    else:
        name = 'bad ref'
    before = git(repo, 'show-ref')
    code, report = git_branch_delete(name, merged_into=target, dry_run=True, cwd=repo)
    assert code == 1, report
    assert git(repo, 'show-ref') == before


@pytest.mark.parametrize('kind', ['ordinary', 'locked', 'missing'])
def test_registered_checkout_rejects(repo, kind):
    linked = repo.parent / (repo.name + '-linked')
    git(repo, 'worktree', 'add', str(linked), 'topic')
    if kind == 'locked':
        git(repo, 'worktree', 'lock', str(linked))
    elif kind == 'missing':
        linked.rename(repo.parent / (repo.name + '-moved'))
    code, report = git_branch_delete('topic', merged_into='main', dry_run=True, cwd=repo)
    assert code == 1, report
    assert git(repo, 'rev-parse', 'topic')


@pytest.mark.parametrize('change', ['tip', 'target', 'protection', 'inventory', 'index', 'head'])
def test_preview_state_drift(repo, change):
    token = preview(repo)['expected_state']
    old = git(repo, 'rev-parse', 'main')
    if change in {'tip', 'target', 'head'}:
        (repo / 'a').write_text('new\n')
        git(repo, 'commit', '-qam', 'advance')
        if change == 'tip':
            git(repo, 'update-ref', 'refs/heads/topic', 'HEAD')
        if change == 'head':
            git(repo, 'switch', '--detach', '-q', old)
    elif change == 'protection':
        git(repo, 'config', 'fence.protectedBranches', 'other')
    elif change == 'inventory':
        git(repo, 'worktree', 'add', '-b', 'other', str(repo.parent / 'other'))
    else:
        (repo / 'a').write_text('stage\n')
        git(repo, 'add', 'a')
    before = git(repo, 'show-ref')
    code, result = git_branch_delete('topic', merged_into='main', expected_state=token, confirm=True, cwd=repo)
    assert code == 1, result
    assert git(repo, 'show-ref') == before


def test_local_remote_tracking_proof_without_fetch_and_packed_refs(repo):
    tip = git(repo, 'rev-parse', 'topic')
    git(repo, 'update-ref', 'refs/remotes/origin/integration', tip)
    git(repo, 'config', 'remote.origin.url', 'does-not-exist.invalid/repo')
    git(repo, 'pack-refs', '--all')
    result = delete(repo, target='refs/remotes/origin/integration')
    assert result['local_observation_only']
    assert result['target_oid'] == tip


def test_target_ref_cas_cannot_delete_after_target_moves(repo, monkeypatch):
    original = module.run_git
    # A second commit provides an OID different from the pinned target.
    (repo / 'a').write_text('new\n')
    git(repo, 'commit', '-qam', 'temporary')
    newer = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'reset', '--hard', 'HEAD~1')
    token = preview(repo)['expected_state']
    def race(args, cwd=None, **kwargs):
        if args[:1] == ['update-ref'] and '--stdin' in args:
            git(repo, 'update-ref', 'refs/heads/main', newer)
        return original(args, cwd, **kwargs)
    monkeypatch.setattr(module, 'run_git', race)
    code, result = git_branch_delete('topic', merged_into='main', expected_state=token, confirm=True, cwd=repo)
    assert code == 2, result
    assert git(repo, 'rev-parse', 'topic')
    assert git(repo, 'rev-parse', 'main') == newer


@pytest.mark.parametrize('boundary', ['before', 'after'])
def test_interruption_preserves_observed_refs(repo, monkeypatch, boundary):
    token = preview(repo)['expected_state']
    original = module.run_git
    def interrupted(args, cwd=None, **kwargs):
        if args[:1] == ['update-ref'] and '--stdin' in args:
            if boundary == 'after':
                original(args, cwd, **kwargs)
            raise TransactionInterrupted('injected')
        return original(args, cwd, **kwargs)
    monkeypatch.setattr(module, 'run_git', interrupted)
    code, result = git_branch_delete('topic', merged_into='main', expected_state=token, confirm=True, cwd=repo)
    assert code == 2, result
    assert result['old_tip']
    present = subprocess.run(['git', 'show-ref', '--verify', '--quiet', 'refs/heads/topic'], cwd=repo).returncode == 0
    assert present == (boundary == 'before')
    assert not transaction_lock_path(_common_lock_index(repo)).exists()


def test_native_ref_lock_failure_is_verified_unchanged(repo):
    token = preview(repo)['expected_state']
    lock = repo / '.git/refs/heads/topic.lock'
    lock.write_text('foreign')
    code, result = git_branch_delete('topic', merged_into='main', expected_state=token, confirm=True, cwd=repo)
    assert code == 1, result
    assert lock.read_text() == 'foreign'
    assert git(repo, 'rev-parse', 'topic')


def test_common_lock_coordinates_new_clients_across_worktrees(repo):
    linked = repo.parent / (repo.name + '-linked')
    git(repo, 'worktree', 'add', '-b', 'other', str(linked))
    common = _common_lock_index(repo)
    assert common == _common_lock_index(linked)
    lock, error = acquire_transaction_lock(repo_root=repo, active_index=common)
    assert lock and not error
    try:
        for root in (repo, linked):
            assert git_branch_create('blocked', cwd=root)[0] == 1
            assert git_branch_switch('topic', cwd=root)[0] == 1
            assert worktree_add('topic', path=str(repo.parent / 'blocked'), cwd=root)[0] == 1
            assert git_branch_delete('topic', merged_into='main', dry_run=True, cwd=root)[0] == 1
        assert not (repo.parent / 'blocked').exists()
    finally:
        release_transaction_lock(lock)
    delete(repo)


def test_cli_json(repo, capsys):
    assert main(['--repo', str(repo), 'branch', 'delete', 'topic', '--merged-into', 'main', '--dry-run', '--json']) == 0
    record = json.loads(capsys.readouterr().out)
    assert record['schema_version'] == 1
    assert main(['--repo', str(repo), 'branch', 'delete', 'topic', '--merged-into', 'main',
                 '--expect-state', record['expected_state'], '--confirm', '--json']) == 0
    assert json.loads(capsys.readouterr().out)['outcome'] == 'deleted'


def test_newer_branch_tip_is_never_deleted(repo, monkeypatch):
    (repo / 'a').write_text('new\n')
    git(repo, 'commit', '-qam', 'newer')
    newer = git(repo, 'rev-parse', 'HEAD')
    token = preview(repo)['expected_state']
    original = module.run_git
    def race(args, cwd=None, **kwargs):
        if args[:1] == ['update-ref'] and '--stdin' in args:
            git(repo, 'update-ref', 'refs/heads/topic', newer)
        return original(args, cwd, **kwargs)
    monkeypatch.setattr(module, 'run_git', race)
    code, result = git_branch_delete('topic', merged_into='main', expected_state=token, confirm=True, cwd=repo)
    assert code == 2, result
    assert git(repo, 'rev-parse', 'topic') == newer


def test_raw_git_attachment_race_is_reported_after_deletion(repo, monkeypatch):
    token = preview(repo)['expected_state']
    original = module.run_git
    linked = repo.parent / (repo.name + '-raced')
    def race(args, cwd=None, **kwargs):
        if args[:1] == ['update-ref'] and '--stdin' in args:
            git(repo, 'worktree', 'add', str(linked), 'topic')
        return original(args, cwd, **kwargs)
    monkeypatch.setattr(module, 'run_git', race)
    code, result = git_branch_delete('topic', merged_into='main', expected_state=token, confirm=True, cwd=repo)
    assert code == 2, result
    assert result['old_tip']
    assert linked.is_dir()
    assert (linked / 'a').read_text() == 'base\n'
    assert 'refs/heads/topic' not in git(repo, 'show-ref')


def test_reference_hook_does_not_run_in_preview_and_failure_preserves_ref(repo):
    import shlex
    probe = repo / '.git' / 'probe'
    hooks = repo / '.git/hooks'
    hook = hooks / 'reference-transaction'
    hook.write_text('#!/bin/sh\necho ran >> ' + shlex.quote(probe.as_posix()) + '\nexit 1\n')
    hook.chmod(0o755)
    token = preview(repo)['expected_state']
    assert not probe.exists()
    code, result = git_branch_delete('topic', merged_into='main', expected_state=token, confirm=True, cwd=repo)
    assert code == 1, result
    assert probe.exists()
    assert git(repo, 'rev-parse', 'topic')


def test_real_process_common_lock_blocks_other_worktrees(repo):
    linked = repo.parent / (repo.name + '-process-linked')
    git(repo, 'worktree', 'add', '-b', 'other', str(linked))
    script = '''from pathlib import Path
import sys
from git_fence.branch_lock import branch_coordination_guard
with branch_coordination_guard(Path(sys.argv[1])) as error:
    assert not error, error
    print('locked', flush=True)
    sys.stdin.readline()
'''
    process = subprocess.Popen([sys.executable, '-c', script, str(repo)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == 'locked'
        assert process.poll() is None
        assert git_branch_switch('topic', cwd=linked)[0] == 1
        assert worktree_add('topic', path=str(repo.parent / (repo.name + '-blocked')), cwd=linked)[0] == 1
        assert git_branch_delete('topic', merged_into='main', dry_run=True, cwd=linked)[0] == 1
        active, error = resolve_active_index(linked)
        assert active and not error
        assert not transaction_lock_path(active).exists()
    finally:
        _, stderr = process.communicate('\n', timeout=20)
        assert process.returncode == 0, stderr
    delete(repo)


def test_stdin_ref_transaction_uses_shared_runner(repo):
    from git_fence import run_git
    head = git(repo, 'rev-parse', 'HEAD')
    code, output, error = run_git(['update-ref', '--stdin'], repo,
                                 input_text='start\ncreate refs/heads/from-stdin ' + head + '\nprepare\ncommit\n')
    assert code == 0, error
    assert git(repo, 'rev-parse', 'from-stdin') == head


def test_success_from_linked_worktree_and_alternate_index(repo, monkeypatch):
    linked = repo.parent / (repo.name + '-success-linked')
    git(repo, 'worktree', 'add', '-b', 'other', str(linked))
    default_index, error = resolve_active_index(repo)
    assert default_index and not error
    default_bytes = default_index.read_bytes()
    active, error = resolve_active_index(linked)
    assert active and not error
    linked_bytes = active.read_bytes()
    alternate = active.with_name('alternate')
    alternate.write_bytes(linked_bytes)
    monkeypatch.setenv('GIT_INDEX_FILE', str(alternate))
    result = delete(linked)
    assert result['old_tip']
    assert alternate.read_bytes() == linked_bytes
    assert active.read_bytes() == linked_bytes
    assert default_index.read_bytes() == default_bytes
