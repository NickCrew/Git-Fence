"""Real-Git preservation and stale-preview tests for dirty fast-forwards."""

import json
import os
import signal
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

from git_fence import git_merge_preserve_unrelated
from git_fence.standalone_cli import main
import git_fence.merge_preserve as preserving
from git_fence.transaction import (
    TransactionInterrupted, resolve_active_index, transaction_lock_path,
    transaction_journal_path,
)


def git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "commit.gpgSign", "false")
    git(tmp_path, "config", "core.autocrlf", "false")
    for name in ("incoming.txt", "other.txt", "deleted.txt"):
        (tmp_path / name).write_text("base\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    git(tmp_path, "switch", "-qc", "topic")
    (tmp_path / "incoming.txt").write_text("incoming\n")
    git(tmp_path, "add", "incoming.txt")
    git(tmp_path, "commit", "-qm", "topic")
    git(tmp_path, "switch", "-q", "main")
    return tmp_path


def preview(repo):
    code, report = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    assert code == 0, report
    return report


def execute(repo, report):
    return git_merge_preserve_unrelated(
        "topic", expected_state=report["expected_state"], cwd=repo,
    )


def state(repo):
    index = Path(git(repo, "rev-parse", "--git-path", "index"))
    if not index.is_absolute():
        index = repo / index
    return {
        "head": git(repo, "rev-parse", "HEAD"),
        "refs": git(repo, "show-ref"),
        "index": index.read_bytes(),
        "files": {str(p.relative_to(repo)): p.read_bytes()
                  for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts},
    }


@pytest.mark.integration
def test_preserves_staged_unstaged_deleted_and_untracked_files(repo):
    (repo / "other.txt").write_bytes(b"staged\x00bytes\n")
    git(repo, "add", "other.txt")
    (repo / "other.txt").write_bytes(b"unstaged\x00bytes\n")
    (repo / "deleted.txt").unlink()
    (repo / "untracked.txt").write_bytes(b"untracked\r\n")
    git(repo, "config", "merge.autoStash", "true")
    before = state(repo)
    staged = git(repo, "ls-files", "--stage", "--", "other.txt", "deleted.txt")
    report = preview(repo)
    assert state(repo) == before
    assert report["incoming_paths"] == ["incoming.txt"]
    assert report["preserved_paths"] == ["deleted.txt", "other.txt", "untracked.txt"]
    code, result = execute(repo, report)
    assert code == 0, result
    assert result["outcome"] == "fast_forwarded"
    assert git(repo, "rev-parse", "HEAD") == git(repo, "rev-parse", "topic")
    assert git(repo, "ls-files", "--stage", "--", "other.txt", "deleted.txt") == staged
    after = state(repo)
    assert {k: v for k, v in before["files"].items() if k != "incoming.txt"} == {
        k: v for k, v in after["files"].items() if k != "incoming.txt"}
    assert git(repo, "stash", "list") == ""
    assert not (repo / ".git/index.lock").exists()
    index, error = resolve_active_index(repo)
    assert not error and index is not None
    assert not transaction_lock_path(index).exists()
    assert not transaction_journal_path(index).exists()


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["unstaged", "staged", "untracked", "ignored", "directory"])
def test_overlaps_rejected_without_mutation(repo, kind):
    if kind in ("unstaged", "staged"):
        (repo / "incoming.txt").write_text("mine\n")
        if kind == "staged":
            git(repo, "add", "incoming.txt")
    else:
        git(repo, "switch", "-q", "topic")
        (repo / "new").mkdir()
        (repo / "new/file").write_text("incoming\n")
        git(repo, "add", "new/file")
        git(repo, "commit", "-qm", "new path")
        git(repo, "switch", "-q", "main")
        if kind == "directory":
            (repo / "new").write_text("blocking parent\n")
        else:
            (repo / "new").mkdir()
            (repo / "new/file").write_text("untracked\n")
        if kind == "ignored":
            (repo / ".git/info/exclude").write_text("new/\n")
    before = state(repo)
    code, report = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    assert code == 1, report
    assert "overlap" in report["message"].lower()
    assert state(repo) == before


@pytest.mark.integration
@pytest.mark.parametrize("drift", ["contents", "index", "target", "head", "new-untracked"])
def test_stale_preview_rejected(repo, drift):
    (repo / "other.txt").write_text("session\n")
    report = preview(repo)
    if drift == "contents":
        (repo / "other.txt").write_text("changed session\n")
    elif drift == "index":
        git(repo, "add", "other.txt")
    elif drift == "target":
        git(repo, "branch", "-f", "topic", "HEAD")
    elif drift == "head":
        git(repo, "checkout", "--detach", "-q")
    else:
        (repo / "new.txt").write_text("new\n")
    before = state(repo)
    code, result = execute(repo, report)
    assert code == 1, result
    assert "changed" in result["message"].lower()
    assert state(repo) == before


@pytest.mark.integration
def test_cli_preview_and_execution(repo, capsys):
    (repo / "other.txt").write_text("session\n")
    args = ["--repo", str(repo), "merge", "topic", "--preserve-unrelated", "--json"]
    assert main(args + ["--dry-run"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["operation"] == "merge.preserve_unrelated"
    assert report["schema_version"] == 1
    assert main(args + ["--expect-state", report["expected_state"]]) == 0
    assert json.loads(capsys.readouterr().out)["outcome"] == "fast_forwarded"


@pytest.mark.integration
@pytest.mark.parametrize("extra", [[], ["--expect-state", "bad"], ["--no-ff", "--dry-run"],
                                  ["--continue"], ["--abort"],
                                  ["--dry-run", "--expect-state", "a" * 64]])
def test_cli_invalid_combinations_are_read_only(repo, capsys, extra):
    before = state(repo)
    args = ["--repo", str(repo), "merge", "topic", "--preserve-unrelated", "--json"]
    assert main(args + extra) == 1
    json.loads(capsys.readouterr().out)
    assert state(repo) == before


@pytest.mark.integration
@pytest.mark.parametrize("blocker", ["index.lock", "index.git-fence.lock", "index.git-fence-transaction.json", "MERGE_HEAD"])
def test_existing_blockers_are_preserved(repo, blocker):
    path = repo / ".git" / blocker
    contents = git(repo, "rev-parse", "topic") if blocker == "MERGE_HEAD" else "existing owner\n"
    path.write_text(contents)
    before = state(repo)
    code, report = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    assert code == 1, report
    assert path.read_text() == contents
    assert state(repo) == before


@pytest.mark.integration
@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_hidden_index_changes_rejected(repo, flag):
    git(repo, "update-index", flag, "other.txt")
    (repo / "other.txt").write_text("hidden edit\n")
    before = state(repo)
    code, report = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    assert code == 1, report
    assert "assume-unchanged" in report["message"]
    assert state(repo) == before


@pytest.mark.integration
def test_casefold_collision_rejected(repo):
    git(repo, "switch", "-q", "topic")
    (repo / "NEW.txt").write_text("incoming\n")
    git(repo, "add", "NEW.txt")
    git(repo, "commit", "-qm", "new")
    git(repo, "switch", "-q", "main")
    git(repo, "config", "core.ignorecase", "true")
    (repo / "new.txt").write_text("session\n")
    before = state(repo)
    code, report = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    assert code == 1 and "overlap" in report["message"].lower()
    assert state(repo) == before


@pytest.mark.integration
@pytest.mark.parametrize("side", ["source", "destination"])
def test_incoming_rename_overlaps_both_sides(repo, side):
    git(repo, "switch", "-q", "topic")
    git(repo, "mv", "incoming.txt", "renamed.txt")
    git(repo, "commit", "-qm", "rename")
    git(repo, "switch", "-q", "main")
    name = "incoming.txt" if side == "source" else "renamed.txt"
    (repo / name).write_text("session\n")
    before = state(repo)
    code, report = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    assert code == 1 and "overlap" in report["message"].lower()
    assert state(repo) == before


@pytest.mark.integration
def test_incoming_additions_deletions_and_staged_local_rename(repo):
    git(repo, "switch", "-q", "topic")
    git(repo, "rm", "incoming.txt")
    (repo / "new.txt").write_bytes(b"new\x00file")
    git(repo, "add", "new.txt")
    git(repo, "commit", "-qm", "replace")
    git(repo, "switch", "-q", "main")
    git(repo, "mv", "other.txt", "renamed other.txt")
    (repo / "b[1].txt").write_bytes(b"literal\x00path")
    report = preview(repo)
    staged = git(repo, "ls-files", "--stage", "--", "renamed other.txt")
    code, result = execute(repo, report)
    assert code == 0, result
    assert not (repo / "incoming.txt").exists()
    assert (repo / "new.txt").read_bytes() == b"new\x00file"
    assert (repo / "b[1].txt").read_bytes() == b"literal\x00path"
    assert git(repo, "ls-files", "--stage", "--", "renamed other.txt") == staged


@pytest.mark.integration
def test_divergence_is_read_only(repo):
    (repo / "other.txt").write_text("diverged\n")
    git(repo, "add", "other.txt")
    git(repo, "commit", "-qm", "diverge")
    before = state(repo)
    code, report = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    assert code == 1 and "fast-forward" in report["message"]
    assert state(repo) == before


@pytest.mark.integration
def test_native_failure_preserves_repository(repo):
    (repo / "other.txt").write_text("session\n")
    git(repo, "config", "merge.verifySignatures", "true")
    report = preview(repo)
    before = state(repo)
    code, result = execute(repo, report)
    assert code == 1, result
    assert "Native fast-forward failed" in result["message"]
    assert state(repo) == before
    assert result["cleanup_complete"]


@pytest.mark.integration
def test_drift_after_lock_acquisition_is_rejected(repo, monkeypatch):
    report = preview(repo)
    real_guard = preserving.mutation_guard
    @contextmanager
    def drifting_guard(*args, **kwargs):
        with real_guard(*args, **kwargs) as error:
            (repo / "other.txt").write_text("concurrent edit\n")
            yield error
    monkeypatch.setattr(preserving, "mutation_guard", drifting_guard)
    head = git(repo, "rev-parse", "HEAD")
    code, result = execute(repo, report)
    assert code == 1 and "changed" in result["message"]
    assert git(repo, "rev-parse", "HEAD") == head
    assert (repo / "other.txt").read_text() == "concurrent edit\n"
    assert result["cleanup_complete"]


@pytest.mark.integration
def test_drift_during_final_inspection_is_rejected(repo, monkeypatch):
    report = preview(repo)
    real_snapshot = preserving._snapshot
    calls = 0
    def drifting_snapshot(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            (repo / "other.txt").write_text("concurrent edit\n")
        return real_snapshot(*args, **kwargs)
    monkeypatch.setattr(preserving, "_snapshot", drifting_snapshot)
    head = git(repo, "rev-parse", "HEAD")
    code, result = execute(repo, report)
    assert code == 1 and "changed" in result["message"]
    assert git(repo, "rev-parse", "HEAD") == head
    assert result["cleanup_complete"]


@pytest.mark.integration
@pytest.mark.parametrize("boundary", ["before", "after", "verification"])
def test_interruption_reports_uncertainty_without_rollback(repo, monkeypatch, boundary):
    (repo / "other.txt").write_text("session\n")
    report = preview(repo)
    head = git(repo, "rev-parse", "HEAD")
    target = git(repo, "rev-parse", "topic")
    real_run = preserving.run_git
    def interrupted_run(args, *rest, **kwargs):
        native = "merge" in args
        if native and boundary == "before":
            raise TransactionInterrupted("Interrupted before native Git")
        result = real_run(args, *rest, **kwargs)
        if native and boundary == "after":
            raise TransactionInterrupted("Interrupted after native Git")
        return result
    monkeypatch.setattr(preserving, "run_git", interrupted_run)
    if boundary == "verification":
        def interrupted_verify(*args, **kwargs):
            raise TransactionInterrupted("Interrupted during verification")
        monkeypatch.setattr(preserving, "_verify", interrupted_verify)
    code, result = execute(repo, report)
    assert code == 2 and result["outcome"] == "attention_required"
    assert git(repo, "rev-parse", "HEAD") == (head if boundary == "before" else target)
    assert (repo / "other.txt").read_text() == "session\n"
    assert result["cleanup_complete"]


@pytest.mark.integration
def test_real_signal_after_native_publication_preserves_work(repo, monkeypatch):
    if os.name == "nt":
        pytest.skip("POSIX signal delivery")
    (repo / "other.txt").write_text("session\n")
    report = preview(repo)
    real_run = preserving.run_git
    def signal_after_merge(args, *rest, **kwargs):
        result = real_run(args, *rest, **kwargs)
        if "merge" in args:
            os.kill(os.getpid(), signal.SIGTERM)
        return result
    monkeypatch.setattr(preserving, "run_git", signal_after_merge)
    code, result = execute(repo, report)
    assert code == 2 and result["outcome"] == "attention_required"
    assert git(repo, "rev-parse", "HEAD") == git(repo, "rev-parse", "topic")
    assert (repo / "other.txt").read_text() == "session\n"
    assert result["cleanup_complete"]


@pytest.mark.integration
@pytest.mark.parametrize("change", ["contents", "incoming-index", "new-file"])
def test_unexpected_post_merge_changes_require_inspection(repo, monkeypatch, change):
    (repo / "other.txt").write_text("session\n")
    report = preview(repo)
    real_run = preserving.run_git
    def mutate_after_merge(args, *rest, **kwargs):
        result = real_run(args, *rest, **kwargs)
        if "merge" in args:
            name = "unexpected.txt" if change == "new-file" else (
                "incoming.txt" if change == "incoming-index" else "other.txt")
            (repo / name).write_text("external edit\n")
            if change == "incoming-index":
                git(repo, "add", "incoming.txt")
        return result
    monkeypatch.setattr(preserving, "run_git", mutate_after_merge)
    code, result = execute(repo, report)
    assert code == 2 and result["outcome"] == "attention_required"
    assert git(repo, "rev-parse", "HEAD") == git(repo, "rev-parse", "topic")
    assert result["cleanup_complete"]


@pytest.mark.integration
def test_linked_worktree_uses_its_own_index_and_lock(repo, tmp_path):
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-qb", "linked", str(linked), "HEAD")
    (repo / "other.txt").write_text("main session\n")
    (linked / "other.txt").write_text("linked session\n")
    main_head = git(repo, "rev-parse", "HEAD")
    report = preview(linked)
    code, result = execute(linked, report)
    assert code == 0, result
    assert git(repo, "rev-parse", "HEAD") == main_head
    assert (repo / "other.txt").read_text() == "main session\n"
    assert (linked / "other.txt").read_text() == "linked session\n"
    assert result["cleanup_complete"]


@pytest.mark.integration
@pytest.mark.parametrize("special", ["sparse", "submodule"])
def test_unsupported_index_modes_are_rejected(repo, special):
    if special == "sparse":
        git(repo, "config", "core.sparseCheckout", "true")
    else:
        oid = git(repo, "rev-parse", "HEAD")
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{oid},submodule")
    before = state(repo)
    code, report = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    assert code == 1, report
    assert special in report["message"]
    assert state(repo) == before


@pytest.mark.integration
def test_detached_head_and_intent_to_add_are_preserved(repo):
    git(repo, "checkout", "--detach", "-q")
    (repo / "intent.txt").write_text("intent\n")
    git(repo, "add", "-N", "intent.txt")
    flags = git(repo, "ls-files", "--debug", "--", "intent.txt").split("flags:")[-1]
    report = preview(repo)
    code, result = execute(repo, report)
    assert code == 0, result
    assert git(repo, "rev-parse", "--symbolic-full-name", "HEAD") == "HEAD"
    assert git(repo, "ls-files", "--debug", "--", "intent.txt").split("flags:")[-1] == flags
    assert (repo / "intent.txt").read_text() == "intent\n"


@pytest.mark.integration
def test_preserves_symlink_without_reading_its_target(repo):
    path = repo / "local-link"
    try:
        path.symlink_to("missing-target")
    except OSError:
        pytest.skip("Symlink creation unavailable")
    report = preview(repo)
    code, result = execute(repo, report)
    assert code == 0, result
    assert path.is_symlink() and os.readlink(path) == "missing-target"


@pytest.mark.integration
def test_native_execution_uses_pinned_target(repo, monkeypatch):
    report = preview(repo)
    target = report["target_head"]
    real_run = preserving.run_git
    def move_ref_after_inspection(args, *rest, **kwargs):
        if "merge" in args:
            git(repo, "branch", "-f", "topic", "HEAD")
        return real_run(args, *rest, **kwargs)
    monkeypatch.setattr(preserving, "run_git", move_ref_after_inspection)
    code, result = execute(repo, report)
    assert code == 0, result
    assert git(repo, "rev-parse", "HEAD") == target
    assert git(repo, "rev-parse", "topic") != target


@pytest.mark.integration
def test_human_preview_contains_token_and_path_lists(repo, capsys):
    (repo / "other.txt").write_text("session\n")
    assert main(["--repo", str(repo), "merge", "topic", "--preserve-unrelated", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "Incoming: incoming.txt" in output
    assert "Preserved: other.txt" in output
    assert len(output.split("Expected state: ")[1].strip()) == 64


@pytest.mark.integration
def test_changed_intent_to_add_flag_requires_inspection(repo, monkeypatch):
    (repo / "intent.txt").write_text("intent\n")
    git(repo, "add", "-N", "intent.txt")
    oid = git(repo, "rev-parse", ":intent.txt")
    report = preview(repo)
    real_run = preserving.run_git
    def remove_intent_flag(args, *rest, **kwargs):
        result = real_run(args, *rest, **kwargs)
        if "merge" in args:
            git(repo, "update-index", "--cacheinfo", f"100644,{oid},intent.txt")
        return result
    monkeypatch.setattr(preserving, "run_git", remove_intent_flag)
    code, result = execute(repo, report)
    assert code == 2 and result["outcome"] == "attention_required"
    assert "Staged changes" in result["message"]
    assert (repo / "intent.txt").read_text() == "intent\n"


@pytest.mark.integration
@pytest.mark.parametrize("dry_run", [True, False])
def test_incomplete_cleanup_is_never_reported_as_success(repo, monkeypatch, dry_run):
    report = preview(repo)
    real_guard = preserving.mutation_guard
    marker = repo / ".git/index.lock"
    @contextmanager
    def guard_with_external_lock(*args, **kwargs):
        with real_guard(*args, **kwargs) as error:
            yield error
        marker.write_text("external owner\n")
    monkeypatch.setattr(preserving, "mutation_guard", guard_with_external_lock)
    if dry_run:
        code, result = git_merge_preserve_unrelated("topic", dry_run=True, cwd=repo)
    else:
        code, result = execute(repo, report)
    assert code == (1 if dry_run else 2)
    assert not result["cleanup_complete"]
    assert marker.read_text() == "external owner\n"
    assert result["outcome"] == ("rejected" if dry_run else "attention_required")
