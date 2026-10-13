"""Real-Git conflict staging, state drift, and publication boundary tests."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import subprocess
from pathlib import Path

import pytest

import git_fence.resolve as resolve_module
from git_fence import git_merge_continue, git_rebase_continue, git_resolve
from git_fence.standalone_cli import main
from git_fence.transaction import (
    TransactionInterrupted, resolve_active_index, transaction_lock_path,
    transaction_journal_path,
)

pytestmark = pytest.mark.integration


def git(repo, *args, success=True):
    result = subprocess.run(["git", "--literal-pathspecs", *args], cwd=repo, capture_output=True, text=True)
    if success:
        assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def commit(repo, message):
    git(repo, "add", "--all")
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def index(repo):
    path, error = resolve_active_index(repo)
    assert not error and path
    return path


def clean_artifacts(repo):
    active = index(repo)
    assert not transaction_lock_path(active).exists()
    assert not transaction_journal_path(active).exists()
    assert not active.with_name(active.name + ".lock").exists()
    assert not list(active.parent.glob(active.name + ".git-fence-*"))


@pytest.fixture
def conflicted(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    for key, value in [("user.name", "Test"), ("user.email", "test@example.com"),
                       ("commit.gpgsign", "false"), ("core.autocrlf", "false")]:
        git(tmp_path, "config", key, value)
    for name in ["a.txt", "b[1].txt", "keep.txt", "unstaged.txt"]:
        (tmp_path / name).write_text("base\n")
    commit(tmp_path, "base")
    git(tmp_path, "switch", "-qc", "topic")
    for name in ["a.txt", "b[1].txt"]:
        (tmp_path / name).write_text("topic\n")
    commit(tmp_path, "topic")
    git(tmp_path, "switch", "-q", "main")
    for name in ["a.txt", "b[1].txt"]:
        (tmp_path / name).write_text("main\n")
    commit(tmp_path, "main")
    git(tmp_path, "merge", "--no-ff", "topic", success=False)
    assert git(tmp_path, "ls-files", "--unmerged")
    (tmp_path / "keep.txt").write_text("unrelated staged\n")
    git(tmp_path, "add", "--", "keep.txt")
    (tmp_path / "unstaged.txt").write_text("unrelated unstaged\n")
    (tmp_path / "untracked.txt").write_text("unrelated untracked\n")
    return tmp_path


def preview(repo, files):
    code, report = git_resolve(files, dry_run=True, cwd=repo)
    assert code == 0, report
    assert report["cleanup_complete"]
    assert "diff" not in report
    clean_artifacts(repo)
    return report["expected_state"]


def test_partial_then_complete_merge_preserves_unrelated_state(conflicted):
    repo = conflicted
    before = index(repo).read_bytes()
    head = git(repo, "rev-parse", "HEAD")
    other = git(repo, "rev-parse", "topic")
    native = resolve_module._metadata(repo)
    unrelated = git(repo, "ls-files", "--stage", "--", "keep.txt", "unstaged.txt", "b[1].txt")
    (repo / "a.txt").write_text("resolution\n")
    token = preview(repo, ["a.txt"])
    assert index(repo).read_bytes() == before
    code, report = git_resolve(["a.txt"], expected_state=token, cwd=repo)
    assert code == 0, report
    assert report["outcome"] == "resolved"
    assert report["remaining_conflicts"] == ["b[1].txt"]
    assert git(repo, "show", ":a.txt") == "resolution"
    assert git(repo, "ls-files", "--stage", "--", "keep.txt", "unstaged.txt", "b[1].txt") == unrelated
    assert git(repo, "rev-parse", "HEAD") == head
    assert resolve_module._metadata(repo) == native
    assert (repo / "unstaged.txt").read_text() == "unrelated unstaged\n"
    assert (repo / "untracked.txt").read_text() == "unrelated untracked\n"
    assert git_merge_continue(cwd=repo)[0] == 1
    (repo / "b[1].txt").write_text("other resolution\n")
    token = preview(repo, ["b[1].txt"])
    assert git_resolve(["b[1].txt"], expected_state=token, cwd=repo)[0] == 0
    assert git_merge_continue(cwd=repo)[0] == 0
    assert git(repo, "show", "-s", "--format=%P", "HEAD").split() == [head, other]
    assert git(repo, "show", "HEAD:keep.txt") == "unrelated staged"
    clean_artifacts(repo)


def test_resolution_flush_uses_a_writable_descriptor(conflicted, monkeypatch):
    repo = conflicted
    (repo / "a.txt").write_text("resolution\n")
    token = preview(repo, ["a.txt"])
    head = git(repo, "rev-parse", "HEAD")
    original_fsync = os.fsync

    def require_write_access(fd):
        # A zero-byte write checks real descriptor access without changing data.
        # Windows flushing rejects a descriptor opened only for reading.
        if stat.S_ISREG(os.fstat(fd).st_mode):
            os.write(fd, b"")
        original_fsync(fd)

    monkeypatch.setattr(os, "fsync", require_write_access)
    code, report = git_resolve(["a.txt"], expected_state=token, cwd=repo)

    assert code == 0, report["message"]
    assert report["outcome"] == "resolved" and report["cleanup_complete"]
    assert git(repo, "show", ":a.txt") == "resolution"
    assert git(repo, "rev-parse", "HEAD") == head
    clean_artifacts(repo)


@pytest.mark.parametrize("change", ["content", "index", "head", "head-ref", "metadata", "mode"])
def test_stale_preview_rejects_without_further_mutation(conflicted, change):
    repo = conflicted
    (repo / "a.txt").write_text("accepted\n")
    token = preview(repo, ["a.txt"])
    if change == "content":
        (repo / "a.txt").write_text("changed\n")
    elif change == "index":
        (repo / "keep.txt").write_text("new staging\n")
        git(repo, "add", "keep.txt")
    elif change == "head":
        git(repo, "update-ref", "HEAD", "HEAD~1")
    elif change == "head-ref":
        git(repo, "branch", "same-head")
        git(repo, "symbolic-ref", "HEAD", "refs/heads/same-head")
    elif change == "metadata":
        Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "MERGE_MSG")).write_text("changed message\n")
    else:
        if os.name == "nt":
            pytest.skip("Windows does not provide POSIX executable file modes")
        (repo / "a.txt").chmod(0o755)
    before = index(repo).read_bytes()
    code, report = git_resolve(["a.txt"], expected_state=token, cwd=repo)
    assert code == 1
    assert "changed after preview" in report["message"]
    assert report["outcome"] == "rejected"
    assert index(repo).read_bytes() == before
    clean_artifacts(repo)


def test_deletion_binary_and_explicit_diff(conflicted):
    repo = conflicted
    (repo / "a.txt").unlink()
    (repo / "b[1].txt").write_bytes(b"\0binary resolution\xff")
    before = index(repo).read_bytes()
    code, report = git_resolve(["a.txt", "b[1].txt"], dry_run=True, show_diff=True, cwd=repo)
    assert code == 0, report
    assert "deleted file" in report["diff"]
    assert "GIT binary patch" in report["diff"]
    assert report["resolutions"][0]["action"] == "delete"
    assert index(repo).read_bytes() == before
    assert git_resolve(["b[1].txt", "a.txt"], expected_state=report["expected_state"], cwd=repo)[0] == 0
    assert git(repo, "ls-files", "--", "a.txt") == ""
    result = subprocess.run(["git", "show", ":b[1].txt"], cwd=repo, capture_output=True)
    assert result.stdout == b"\0binary resolution\xff"
    assert not (repo / "a.txt").exists()
    clean_artifacts(repo)


@pytest.mark.parametrize("files", [[], [""], ["."], ["keep.txt"], ["../outside"], [":(glob)*"], ["a.txt\0"]])
def test_invalid_or_nonconflict_paths_preserve_index(conflicted, files):
    before = index(conflicted).read_bytes()
    code, report = git_resolve(files, dry_run=True, cwd=conflicted)
    assert code == 1 and report["blockers"]
    assert index(conflicted).read_bytes() == before
    clean_artifacts(conflicted)


@pytest.mark.parametrize("kwargs", [{}, {"expected_state": "bad"},
                                    {"dry_run": True, "expected_state": "0" * 64},
                                    {"show_diff": True, "expected_state": "0" * 64}])
def test_option_rejections_preserve_index(conflicted, kwargs):
    before = index(conflicted).read_bytes()
    assert git_resolve(["a.txt"], cwd=conflicted, **kwargs)[0] == 1
    assert index(conflicted).read_bytes() == before
    clean_artifacts(conflicted)


@pytest.mark.parametrize("lock", ["git", "fence", "journal"])
def test_existing_lock_or_recovery_is_preserved(conflicted, lock):
    active = index(conflicted)
    path = {"git": active.with_name(active.name + ".lock"),
            "fence": transaction_lock_path(active),
            "journal": transaction_journal_path(active)}[lock]
    path.write_text("external owner\n")
    before = active.read_bytes()
    code, report = git_resolve(["a.txt"], dry_run=True, cwd=conflicted)
    assert code == 1 and not report["cleanup_complete"]
    assert path.read_text() == "external owner\n"
    assert active.read_bytes() == before


def test_real_git_add_failure_preserves_index(conflicted):
    repo = conflicted
    (repo / ".gitattributes").write_text("a.txt filter=reject\n")
    git(repo, "config", "filter.reject.clean", "command-that-does-not-exist-git-fence")
    git(repo, "config", "filter.reject.required", "true")
    before = index(repo).read_bytes()
    code, report = git_resolve(["a.txt"], dry_run=True, cwd=repo)
    assert code == 1 and "filter" in report["message"]
    assert index(repo).read_bytes() == before
    clean_artifacts(repo)


@pytest.mark.parametrize("boundary", ["prepare", "lock", "published"])
def test_interruption_boundaries_preserve_native_recovery(conflicted, monkeypatch, boundary):
    repo = conflicted
    (repo / "a.txt").write_text("accepted\n")
    token = preview(repo, ["a.txt"])
    before = index(repo).read_bytes()
    metadata = resolve_module._metadata(repo)
    if boundary == "prepare":
        original = resolve_module.run_git
        def interrupted(args, *a, **kw):
            result = original(args, *a, **kw)
            if "add" in args:
                raise TransactionInterrupted("Interrupted during preparation")
            return result
        monkeypatch.setattr(resolve_module, "run_git", interrupted)
    elif boundary == "lock":
        original = resolve_module._acquire_git_index_lock_from
        def interrupted(*a, **kw):
            original(*a, **kw)
            raise TransactionInterrupted("Interrupted after lock acquisition")
        monkeypatch.setattr(resolve_module, "_acquire_git_index_lock_from", interrupted)
    else:
        original = os.replace
        def interrupted(source, destination):
            original(source, destination)
            if Path(source).name == "index.lock":
                raise TransactionInterrupted("Interrupted after publication")
        monkeypatch.setattr(os, "replace", interrupted)
    code, report = git_resolve(["a.txt"], expected_state=token, cwd=repo)
    assert code == 1 and "Interrupted" in report["message"]
    assert report["cleanup_complete"]
    assert resolve_module._metadata(repo) == metadata
    if boundary == "published":
        assert report["outcome"] == "resolved"
        assert git(repo, "show", ":a.txt") == "accepted"
    else:
        assert report["outcome"] == "rejected"
        assert index(repo).read_bytes() == before
    clean_artifacts(repo)


def test_file_changes_during_preparation_reject(conflicted, monkeypatch):
    before = index(conflicted).read_bytes()
    original = resolve_module.run_git
    def changed(args, *a, **kw):
        result = original(args, *a, **kw)
        if "add" in args:
            (conflicted / "a.txt").write_text("changed during preparation\n")
        return result
    monkeypatch.setattr(resolve_module, "run_git", changed)
    code, report = git_resolve(["a.txt"], dry_run=True, cwd=conflicted)
    assert code == 1 and "changed during" in report["message"]
    assert index(conflicted).read_bytes() == before
    clean_artifacts(conflicted)


def test_unknown_git_lock_appearing_before_publication_is_preserved(conflicted, monkeypatch):
    token = preview(conflicted, ["a.txt"])
    before = index(conflicted).read_bytes()
    path = index(conflicted).with_name("index.lock")
    original = resolve_module._acquire_git_index_lock_from
    def raced(*a, **kw):
        path.write_text("external owner\n")
        return original(*a, **kw)
    monkeypatch.setattr(resolve_module, "_acquire_git_index_lock_from", raced)
    code, report = git_resolve(["a.txt"], expected_state=token, cwd=conflicted)
    assert code == 1 and not report["cleanup_complete"]
    assert path.read_text() == "external owner\n"
    assert index(conflicted).read_bytes() == before


def test_cli_json_and_human_preview(conflicted, capsys):
    args = ["-C", str(conflicted), "resolve", "--files", "a.txt"]
    assert main([*args, "--dry-run", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["schema_version"] == 1 and report["operation"] == "resolve"
    assert "diff" not in report
    assert main([*args, "--dry-run", "--show-diff"]) == 0
    output = capsys.readouterr().out
    assert "Expected state:" in output and "diff --git" in output
    assert main([*args, "--expect-state", report["expected_state"], "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["outcome"] == "resolved" and report["cleanup_complete"]


@pytest.mark.parametrize("backend", ["merge", "apply"])
def test_rebase_resolution_and_continuation(conflicted, backend):
    repo = conflicted
    git(repo, "merge", "--abort")
    git(repo, "reset", "--hard", "-q")
    git(repo, "switch", "-q", "topic")
    git(repo, "rebase", "--" + backend, "main", success=False)
    (repo / "a.txt").write_text("rebased\n")
    (repo / "b[1].txt").write_text("rebased\n")
    token = preview(repo, ["a.txt", "b[1].txt"])
    assert git_resolve(["a.txt", "b[1].txt"], expected_state=token, cwd=repo)[0] == 0
    assert git_rebase_continue(cwd=repo)[0] == 0
    assert git(repo, "show", "HEAD:a.txt") == "rebased"
    clean_artifacts(repo)


def test_resolve_rejects_without_native_operation(conflicted):
    git(conflicted, "merge", "--abort")
    before = index(conflicted).read_bytes()
    code, report = git_resolve(["a.txt"], dry_run=True, cwd=conflicted)
    assert code == 1 and "active merge or rebase" in report["message"]
    assert index(conflicted).read_bytes() == before


def test_submodule_conflict_is_rejected(conflicted):
    repo = conflicted
    oid = git(repo, "rev-parse", "HEAD")
    entries = f"0 {'0' * len(oid)}\ta.txt\n160000 {oid} 2\ta.txt\n160000 {oid} 3\ta.txt\n"
    result = subprocess.run(["git", "update-index", "--index-info"], cwd=repo,
                            input=entries.encode("ascii"), capture_output=True)
    assert result.returncode == 0, result.stderr
    staged = git(repo, "ls-files", "--stage", "--", "a.txt").splitlines()
    assert len(staged) == 2 and all(entry.startswith("160000 ") for entry in staged)
    before = index(repo).read_bytes()
    code, report = git_resolve(["a.txt"], dry_run=True, cwd=repo)
    assert code == 1 and "Submodule" in report["message"]
    assert index(repo).read_bytes() == before
    clean_artifacts(repo)


def test_symlink_resolution_records_link_without_following_target(conflicted):
    repo = conflicted
    (repo / "a.txt").unlink()
    try:
        (repo / "a.txt").symlink_to("../missing-target")
    except OSError:
        pytest.skip("Symlink creation is unavailable")
    git(repo, "config", "core.symlinks", "true")
    token = preview(repo, ["a.txt"])
    assert git_resolve(["a.txt"], expected_state=token, cwd=repo)[0] == 0
    assert git(repo, "ls-files", "--stage", "a.txt").startswith("120000 ")
    assert git(repo, "show", ":a.txt") == "../missing-target"
    clean_artifacts(repo)


def test_paths_from_subdirectory_are_canonicalized(conflicted):
    child = conflicted / "child"
    child.mkdir()
    code, report = git_resolve(["../a.txt"], dry_run=True, cwd=child)
    assert code == 0 and report["intended_paths"] == ["a.txt"]
    assert git_resolve([str(conflicted / "a.txt")], expected_state=report["expected_state"], cwd=child)[0] == 0
    clean_artifacts(conflicted)


@pytest.mark.parametrize("change", ["head", "file", "lock", "index", "symlink-lock"])
def test_state_race_after_git_lock_acquisition_rejects(conflicted, monkeypatch, change):
    repo = conflicted
    token = preview(repo, ["a.txt"])
    original = resolve_module._acquire_git_index_lock_from
    active = index(repo)
    before = active.read_bytes()
    lock = active.with_name(active.name + ".lock")
    def raced(*args, **kwargs):
        result = original(*args, **kwargs)
        if change == "head":
            git(repo, "update-ref", "HEAD", "HEAD~1")
        elif change == "file":
            (repo / "a.txt").write_text("raced\n")
        elif change == "lock":
            lock.unlink()
            lock.write_text("foreign lock\n")
        elif change == "symlink-lock":
            lock.unlink()
            try:
                lock.symlink_to(args[0])
            except OSError:
                pytest.skip("Symlink creation is unavailable")
        else:
            active.write_bytes(before + b"external-change")
        return result
    monkeypatch.setattr(resolve_module, "_acquire_git_index_lock_from", raced)
    code, report = git_resolve(["a.txt"], expected_state=token, cwd=repo)
    assert code == 1 and report["outcome"] == "rejected"
    assert "changed before publication" in report["message"]
    assert active.read_bytes() == (before + b"external-change" if change == "index" else before)
    if change in {"lock", "symlink-lock"}:
        assert not report["cleanup_complete"]
        if change == "lock":
            assert lock.read_text() == "foreign lock\n"
        else:
            assert lock.is_symlink()
    else:
        assert not lock.exists()


def test_linked_worktree_uses_its_own_index(conflicted, tmp_path):
    root = conflicted
    git(root, "merge", "--abort")
    git(root, "reset", "--hard", "-q")
    linked = tmp_path / "linked"
    git(root, "worktree", "add", "-qb", "linked", str(linked), "main")
    git(linked, "merge", "topic", success=False)
    ordinary = index(root).read_bytes()
    token = preview(linked, ["a.txt"])
    assert git_resolve(["a.txt"], expected_state=token, cwd=linked)[0] == 0
    assert not git(linked, "ls-files", "--unmerged", "a.txt")
    assert index(root).read_bytes() == ordinary
    clean_artifacts(root)
    clean_artifacts(linked)


def test_alternate_index_is_resolved_without_changing_ordinary_index(conflicted, monkeypatch):
    ordinary = index(conflicted)
    before = ordinary.read_bytes()
    alternate = ordinary.parent / "alternate-index"
    shutil.copyfile(ordinary, alternate)
    monkeypatch.setenv("GIT_INDEX_FILE", str(alternate))
    token = preview(conflicted, ["a.txt"])
    assert git_resolve(["a.txt"], expected_state=token, cwd=conflicted)[0] == 0
    assert not git(conflicted, "ls-files", "--unmerged", "a.txt")
    assert ordinary.read_bytes() == before
    clean_artifacts(conflicted)


def test_dangling_git_index_lock_is_rejected_and_preserved(conflicted):
    active = index(conflicted)
    lock = active.with_name(active.name + ".lock")
    try:
        lock.symlink_to("missing-external-lock-target")
    except OSError:
        pytest.skip("Symlink creation is unavailable")
    before = active.read_bytes()
    code, report = git_resolve(["a.txt"], dry_run=True, cwd=conflicted)
    assert code == 1 and not report["cleanup_complete"]
    assert lock.is_symlink() and os.readlink(lock) == "missing-external-lock-target"
    assert active.read_bytes() == before


def test_prepared_index_tampering_is_rejected(conflicted, monkeypatch):
    before = index(conflicted).read_bytes()
    original = resolve_module._entries
    def changed(root, env=None):
        entries = original(root, env)
        if env is not None:
            resolve_module._git(["update-index", "--force-remove", "--", "keep.txt"], root, env)
        return entries
    monkeypatch.setattr(resolve_module, "_entries", changed)
    code, report = git_resolve(["a.txt"], dry_run=True, cwd=conflicted)
    assert code == 1 and "index changed during inspection" in report["message"]
    assert index(conflicted).read_bytes() == before
    clean_artifacts(conflicted)


def test_lock_replacement_during_final_snapshot_is_rejected(conflicted, monkeypatch):
    active = index(conflicted)
    before = active.read_bytes()
    token = preview(conflicted, ["a.txt"])
    lock = active.with_name(active.name + ".lock")
    original = resolve_module._snapshot
    def changed(*args):
        snapshot = original(*args)
        if lock.exists():
            prepared = next(active.parent.glob(active.name + ".git-fence-*"))
            lock.unlink()
            try:
                lock.symlink_to(prepared)
            except OSError:
                pytest.skip("Symlink creation is unavailable")
        return snapshot
    monkeypatch.setattr(resolve_module, "_snapshot", changed)
    code, report = git_resolve(["a.txt"], expected_state=token, cwd=conflicted)
    assert code == 1 and report["outcome"] == "rejected"
    assert not report["cleanup_complete"] and lock.is_symlink()
    assert active.read_bytes() == before


def test_cleanup_failure_reports_published_resolution(conflicted, monkeypatch):
    token = preview(conflicted, ["a.txt"])
    original = resolve_module.cleanup_temp_index_checked
    def failed(path):
        original(path)
        return "Failed to clean preview index: injected cleanup failure"
    monkeypatch.setattr(resolve_module, "cleanup_temp_index_checked", failed)
    code, report = git_resolve(["a.txt"], expected_state=token, cwd=conflicted)
    assert code == 1 and report["outcome"] == "resolved"
    assert not report["cleanup_complete"]
    assert not git(conflicted, "ls-files", "--unmerged", "a.txt")
    clean_artifacts(conflicted)


def test_split_index_resolution_preserves_other_entries(conflicted):
    git(conflicted, "update-index", "--split-index")
    unrelated = git(conflicted, "ls-files", "--stage", "--", "keep.txt", "b[1].txt")
    token = preview(conflicted, ["a.txt"])
    assert git_resolve(["a.txt"], expected_state=token, cwd=conflicted)[0] == 0
    assert git(conflicted, "ls-files", "--stage", "--", "keep.txt", "b[1].txt") == unrelated
    clean_artifacts(conflicted)


@pytest.mark.skipif(os.name == "nt", reason="POSIX process signal delivery")
@pytest.mark.parametrize("boundary", ["lock", "published"])
def test_real_sigterm_at_publication_boundary(conflicted, boundary):
    token = preview(conflicted, ["a.txt"])
    before = index(conflicted).read_bytes()
    script = '''
import json, os, signal, sys
from pathlib import Path
import git_fence.resolve as module
if sys.argv[3] == "lock":
    original = module._acquire_git_index_lock_from
    def interrupted(*args, **kwargs):
        result = original(*args, **kwargs)
        os.kill(os.getpid(), signal.SIGTERM)
        return result
    module._acquire_git_index_lock_from = interrupted
else:
    original = os.replace
    def interrupted(source, destination):
        original(source, destination)
        if Path(source).name == "index.lock":
            os.kill(os.getpid(), signal.SIGTERM)
    os.replace = interrupted
code, report = module.git_resolve(["a.txt"], expected_state=sys.argv[2], cwd=Path(sys.argv[1]))
print(json.dumps(report))
sys.exit(code)
'''
    result = subprocess.run([sys.executable, "-c", script, str(conflicted), token, boundary],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert report["outcome"] == ("resolved" if boundary == "published" else "rejected")
    assert report["cleanup_complete"]
    assert (index(conflicted).read_bytes() == before) == (boundary == "lock")
    assert git(conflicted, "rev-parse", "--verify", "MERGE_HEAD")
    clean_artifacts(conflicted)
