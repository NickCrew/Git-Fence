"""Real-Git tests for reviewed native merge continuation."""

import json
import os
import signal
import subprocess
from pathlib import Path

import pytest

import git_fence.merge as merging
from git_fence import git_merge_continue_report
from git_fence.standalone_cli import main
from git_fence.transaction import (
    resolve_active_index, transaction_journal_path, transaction_lock_path,
)

pytestmark = pytest.mark.integration


def git(repo, *args):
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def git_path(repo, name):
    return Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", name))


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "commit.gpgsign", "false")
    git(tmp_path, "config", "core.autocrlf", "false")
    (tmp_path / "file.txt").write_text("base\n")
    git(tmp_path, "add", "file.txt")
    git(tmp_path, "commit", "-qm", "base")
    git(tmp_path, "switch", "-qc", "topic")
    (tmp_path / "file.txt").write_text("topic\n")
    git(tmp_path, "commit", "-qam", "topic")
    git(tmp_path, "switch", "-q", "main")
    (tmp_path / "file.txt").write_text("main\n")
    git(tmp_path, "commit", "-qam", "main")
    stopped = subprocess.run(
        ["git", "merge", "--no-ff", "--no-edit", "topic"],
        cwd=tmp_path, capture_output=True,
    )
    assert stopped.returncode == 1
    (tmp_path / "file.txt").write_text("resolved\n")
    git(tmp_path, "add", "file.txt")
    return tmp_path


def state(repo):
    return {
        "head": git(repo, "rev-parse", "HEAD"),
        "ref": git(repo, "symbolic-ref", "HEAD"),
        "refs": git(repo, "show-ref"),
        "index": git_path(repo, "index").read_bytes(),
        "metadata": {name: git_path(repo, name).read_bytes() if git_path(repo, name).exists() else None
                     for name in ("MERGE_HEAD", "MERGE_MODE", "MERGE_MSG", "AUTO_MERGE")},
        "files": {str(p.relative_to(repo)): p.read_bytes()
                  for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts},
    }


def clean(repo):
    index, error = resolve_active_index(repo)
    assert not error and index is not None
    assert not transaction_lock_path(index).exists()
    assert not transaction_journal_path(index).exists()
    assert not index.with_name(index.name + ".lock").exists()
    assert not list(index.parent.glob(index.name + ".git-fence-*"))


def preview(repo, **kwargs):
    code, report = git_merge_continue_report(dry_run=True, cwd=repo, **kwargs)
    assert code == 0, report
    return report


def execute(repo, report):
    return git_merge_continue_report(
        expected_tree=report["prepared_tree"], expected_state=report["expected_state"], cwd=repo,
    )


def test_preview_is_read_only_and_pinned_execution_verifies_result(repo):
    (repo / "extra.bin").write_bytes(b"staged\x00data\n")
    git(repo, "add", "extra.bin")
    (repo / "file.txt").write_text("unstaged work\n")
    before = state(repo)
    report = preview(repo, show_diff=True)
    assert state(repo) == before
    assert report["schema_version"] == 2
    assert report["expected_parents"] == [before["head"], git(repo, "rev-parse", "topic")]
    assert "+resolved" in report["diff"] and "GIT binary patch" in report["diff"]
    clean(repo)
    code, result = execute(repo, report)
    assert code == 0, result
    assert result["outcome"] == "succeeded" and result["cleanup_complete"]
    assert git(repo, "rev-parse", "HEAD^{tree}") == report["prepared_tree"]
    assert git(repo, "show", "-s", "--format=%P", "HEAD").split() == report["expected_parents"]
    assert git(repo, "show", "HEAD:file.txt") == "resolved"
    assert (repo / "file.txt").read_text() == "unstaged work\n"
    assert not git_path(repo, "MERGE_HEAD").exists()
    clean(repo)


@pytest.mark.parametrize("drift", ["index", "message", "parents", "head", "ref"])
def test_stale_preview_rejected_before_mutation(repo, drift):
    report = preview(repo)
    if drift == "index":
        (repo / "file.txt").write_text("different resolution\n")
        git(repo, "add", "file.txt")
    elif drift == "message":
        git_path(repo, "MERGE_MSG").write_text("different message\n")
    elif drift == "parents":
        git_path(repo, "MERGE_HEAD").write_text(git(repo, "rev-parse", "HEAD~1") + "\n")
    elif drift == "head":
        git(repo, "update-ref", "HEAD", git(repo, "rev-parse", "HEAD~1"))
    else:
        git(repo, "branch", "other")
        git(repo, "symbolic-ref", "HEAD", "refs/heads/other")
    before = state(repo)
    code, result = execute(repo, report)
    assert code == 1, result
    assert "changed after preview" in result["message"]
    assert result["outcome"] == "rejected"
    assert state(repo) == before
    clean(repo)


@pytest.mark.parametrize("marker", ["index.lock", "transaction", "journal"])
def test_shared_blockers_preserved(repo, marker):
    index, _ = resolve_active_index(repo)
    path = {"index.lock": index.with_name(index.name + ".lock"),
            "transaction": transaction_lock_path(index), "journal": transaction_journal_path(index)}[marker]
    path.write_text("owned elsewhere\n")
    before = state(repo)
    code, report = git_merge_continue_report(dry_run=True, cwd=repo)
    assert code == 1 and not report["cleanup_complete"]
    assert state(repo) == before and path.read_text() == "owned elsewhere\n"


def test_preview_cleanup_failure_blocks_execution(repo, monkeypatch):
    before = state(repo)
    original = merging.cleanup_temp_index_checked
    monkeypatch.setattr(
        merging, "cleanup_temp_index_checked",
        lambda _path: "Failed to clean preview index: injected cleanup failure",
    )
    code, report = git_merge_continue_report(cwd=repo)
    assert code == 1 and report["outcome"] == "rejected"
    assert not report["cleanup_complete"] and "cleanup failure" in report["message"]
    assert state(repo) == before
    index, _ = resolve_active_index(repo)
    leftovers = list(index.parent.glob(index.name + ".git-fence-*"))
    assert leftovers
    for temporary in leftovers:
        assert original(temporary) is None
    clean(repo)


def test_unresolved_index_rejected(repo):
    git(repo, "checkout", "-m", "--", "file.txt")
    before = state(repo)
    code, report = git_merge_continue_report(dry_run=True, cwd=repo)
    assert code == 1 and "unmerged" in report["message"]
    assert state(repo) == before
    clean(repo)


def test_state_rechecked_after_preparation(repo, monkeypatch):
    report = preview(repo)
    original = merging._prepare_continuation

    def race(*args, **kwargs):
        before = original(*args, **kwargs)
        git_path(repo, "MERGE_MSG").write_text("concurrent change\n")
        return before

    monkeypatch.setattr(merging, "_prepare_continuation", race)
    head = git(repo, "rev-parse", "HEAD")
    code, result = execute(repo, report)
    assert code == 1 and "changed before continuation" in result["message"]
    assert git(repo, "rev-parse", "HEAD") == head
    assert git_path(repo, "MERGE_HEAD").exists()
    clean(repo)


@pytest.mark.parametrize("drift", ["parents", "ref", "metadata", "index"])
def test_postpublication_state_mismatch_requires_inspection(repo, monkeypatch, drift):
    report = preview(repo)
    original = merging.run_git

    def change_after_git(args, *rest, **kwargs):
        result = original(args, *rest, **kwargs)
        if "--continue" in args:
            assert result[0] == 0
            if drift == "parents":
                replacement = subprocess.run(
                    ["git", "commit-tree", report["prepared_tree"], "-p", report["starting_head"]],
                    cwd=repo, input="different parents\n", text=True, capture_output=True, check=True,
                ).stdout.strip()
                git(repo, "update-ref", "HEAD", replacement)
            elif drift == "ref":
                git(repo, "branch", "moved")
                git(repo, "symbolic-ref", "HEAD", "refs/heads/moved")
            elif drift == "metadata":
                git_path(repo, "MERGE_MSG").write_text("leftover metadata\n")
            else:
                (repo / "file.txt").write_text("later staging\n")
                git(repo, "add", "file.txt")
        return result

    monkeypatch.setattr(merging, "run_git", change_after_git)
    code, result = execute(repo, report)
    assert code == 2 and result["outcome"] == "attention_required", result
    assert result["recovery_action"]
    assert git(repo, "rev-parse", "HEAD") != report["starting_head"]
    if drift == "metadata":
        assert git_path(repo, "MERGE_MSG").read_text() == "leftover metadata\n"
    clean(repo)


@pytest.mark.skipif(os.name == "nt", reason="POSIX hook scripts")
@pytest.mark.parametrize("kind", ["reject", "change-tree", "change-and-reject"])
def test_real_hooks_and_postpublication_mismatch(repo, kind):
    hook = git_path(repo, "hooks/pre-commit")
    script = "#!/bin/sh\n"
    if kind != "reject":
        script += "printf 'hook contents\\n' > file.txt\ngit add file.txt\n"
    script += "exit " + ("0" if kind == "change-tree" else "1") + "\n"
    hook.write_text(script)
    hook.chmod(0o755)
    report = preview(repo)
    before = state(repo)
    code, result = execute(repo, report)
    if kind == "reject":
        # Git can refresh the raw index even when a hook rejects the commit.
        after = state(repo)
        assert code == (1 if after == before else 2), result
        assert {k: v for k, v in after.items() if k != "index"} == {
            k: v for k, v in before.items() if k != "index"}
    else:
        assert code == 2 and result["outcome"] == "attention_required", result
        assert result["recovery_action"]
        if kind == "change-tree":
            assert git(repo, "rev-parse", "HEAD") != before["head"]
            assert git(repo, "show", "HEAD:file.txt") == "hook contents"
            assert not git_path(repo, "MERGE_HEAD").exists()
        else:
            assert git(repo, "rev-parse", "HEAD") == before["head"]
            assert git_path(repo, "MERGE_HEAD").exists()
    clean(repo)


def test_native_launch_failure_with_unchanged_state_is_rejected(repo, monkeypatch):
    report = preview(repo)
    before = state(repo)
    original = merging.run_git

    def fail(args, *rest, **kwargs):
        if "--continue" in args:
            return 1, "", "injected native launch failure"
        return original(args, *rest, **kwargs)

    monkeypatch.setattr(merging, "run_git", fail)
    code, result = execute(repo, report)
    assert code == 1 and result["outcome"] == "rejected", result
    assert "native launch failure" in result["message"]
    assert state(repo) == before
    clean(repo)


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("boundary", ["preparation", "native-start", "published"])
def test_interruptions_preserve_native_evidence(repo, monkeypatch, boundary):
    report = preview(repo)
    before = state(repo)
    original = merging.run_git

    def interrupt(args, *rest, **kwargs):
        if boundary == "preparation" and args == ["write-tree"]:
            os.kill(os.getpid(), signal.SIGTERM)
        if "--continue" in args:
            if boundary == "published":
                result = original(args, *rest, **kwargs)
                assert result[0] == 0
                os.kill(os.getpid(), signal.SIGTERM)
            if boundary == "native-start":
                os.kill(os.getpid(), signal.SIGTERM)
        return original(args, *rest, **kwargs)

    monkeypatch.setattr(merging, "run_git", interrupt)
    code, result = execute(repo, report)
    assert code == (1 if boundary == "preparation" else 2), result
    assert "signal" in result["message"]
    if boundary != "published":
        assert state(repo) == before
    else:
        assert git(repo, "rev-parse", "HEAD^{tree}") == report["prepared_tree"]
        assert not git_path(repo, "MERGE_HEAD").exists()
    clean(repo)


def test_linked_worktree_preview(repo):
    worktree = repo.parent / (repo.name + "-linked")
    git(repo, "worktree", "add", "-qb", "linked", str(worktree), "HEAD")
    stopped = subprocess.run(["git", "merge", "--no-ff", "topic"], cwd=worktree, capture_output=True)
    assert stopped.returncode == 1
    (worktree / "file.txt").write_text("linked resolution\n")
    git(worktree, "add", "file.txt")
    before = state(repo)
    report = preview(worktree)
    assert execute(worktree, report)[0] == 0
    after = state(repo)
    assert {k: v for k, v in after.items() if k != "refs"} == {
        k: v for k, v in before.items() if k != "refs"}
    clean(repo)
    clean(worktree)


def test_cli_preview_and_execution(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    assert main(["merge", "--continue", "--dry-run", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["schema_version"] == 2 and "diff" not in report
    assert main(["merge", "--continue", "--dry-run", "--show-diff", "--json"]) == 0
    explicit = json.loads(capsys.readouterr().out)
    assert "+resolved" in explicit["diff"]
    assert main(["merge", "--continue", "--expect-tree", report["prepared_tree"],
                 "--expect-state", report["expected_state"], "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == 2 and result["outcome"] == "succeeded"


@pytest.mark.parametrize("args", [
    ["--show-diff"], ["--expect-tree", "0" * 40], ["--expect-state", "0" * 64],
    ["--dry-run", "--expect-tree", "0" * 40, "--expect-state", "0" * 64],
    ["--expect-tree", "invalid", "--expect-state", "0" * 64],
    ["--no-ff"], ["--confirm"], ["--preserve-unrelated"], ["topic"],
])
def test_invalid_cli_options_are_read_only(repo, monkeypatch, capsys, args):
    monkeypatch.chdir(repo)
    before = state(repo)
    assert main(["merge", "--continue", *args, "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == 2 and result["outcome"] == "rejected"
    assert state(repo) == before
    clean(repo)
