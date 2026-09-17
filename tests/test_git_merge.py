"""Real-Git integration tests for guarded merge operations."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict

import pytest

import git_fence.merge as merge_module
from git_fence.merge import (
    git_merge_abort,
    git_merge_continue,
    git_merge_ff_only,
    git_merge_no_ff,
    git_merge_preview,
)
from git_fence.transaction import (
    transaction_lock_path,
    resolve_active_index,
    transaction_journal_path,
)


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _commit(repo: Path, path: str, content: str, message: str) -> str:
    (repo / path).write_text(content, encoding="utf-8")
    _git("add", "--", path, cwd=repo)
    _git("commit", "-qm", message, cwd=repo)
    return _git("rev-parse", "HEAD", cwd=repo)


def _repository_state(repo: Path) -> Dict[str, str]:
    return {
        "head": _git("rev-parse", "HEAD", cwd=repo),
        "branch": _git("branch", "--show-current", cwd=repo),
        "status": _git("status", "--porcelain=v1", cwd=repo),
        "refs": _git("show-ref", cwd=repo),
        "stash": _git("stash", "list", cwd=repo),
    }


def _git_path(repo: Path, name: str) -> Path:
    value = Path(_git("rev-parse", "--git-path", name, cwd=repo))
    return value if value.is_absolute() else repo / value


def _merge_in_progress(repo: Path) -> bool:
    return _git_path(repo, "MERGE_HEAD").exists()


def _assert_wrapper_artifacts_clean(repo: Path) -> None:
    active_index, error = resolve_active_index(repo)
    assert error is None and active_index is not None
    assert not transaction_lock_path(active_index).exists()
    assert not transaction_journal_path(active_index).exists()
    assert not active_index.with_name(active_index.name + ".lock").exists()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git("init", "-q", "-b", "main", cwd=tmp_path)
    _git("config", "user.name", "Test User", cwd=tmp_path)
    _git("config", "user.email", "test@example.com", cwd=tmp_path)
    _git("config", "commit.gpgsign", "false", cwd=tmp_path)
    _git("config", "core.autocrlf", "false", cwd=tmp_path)
    _git("config", "core.editor", "false", cwd=tmp_path)
    (tmp_path / "base.txt").write_text("base\n", encoding="utf-8")
    _git("add", "base.txt", cwd=tmp_path)
    _git("commit", "-qm", "base", cwd=tmp_path)
    _git("switch", "-c", "feature", cwd=tmp_path)
    (tmp_path / "feature.txt").write_text("feature\n", encoding="utf-8")
    _git("add", "feature.txt", cwd=tmp_path)
    _git("commit", "-qm", "feature", cwd=tmp_path)
    _git("switch", "main", cwd=tmp_path)
    return tmp_path


@pytest.mark.integration
class TestGitMergeFastForwardOnly:
    def test_dry_run_is_read_only_then_merge_fast_forwards(self, repo: Path) -> None:
        starting_head = _git("rev-parse", "HEAD", cwd=repo)
        code, message = git_merge_ff_only("feature", dry_run=True, cwd=repo)
        assert code == 0
        assert "ready" in message
        assert _git("rev-parse", "HEAD", cwd=repo) == starting_head

        assert git_merge_ff_only("feature", cwd=repo)[0] == 0
        assert _git("rev-parse", "HEAD", cwd=repo) == _git(
            "rev-parse", "feature", cwd=repo
        )

    def test_divergence_is_rejected_without_changing_head(self, repo: Path) -> None:
        (repo / "main.txt").write_text("main\n", encoding="utf-8")
        _git("add", "main.txt", cwd=repo)
        _git("commit", "-qm", "main", cwd=repo)
        starting_head = _git("rev-parse", "HEAD", cwd=repo)
        code, message = git_merge_ff_only("feature", cwd=repo)
        assert code == 1
        assert "not be a fast-forward" in message
        assert _git("rev-parse", "HEAD", cwd=repo) == starting_head

    def test_dirty_tree_and_missing_ref_are_rejected(self, repo: Path) -> None:
        (repo / "base.txt").write_text("dirty\n", encoding="utf-8")
        assert git_merge_ff_only("feature", cwd=repo)[0] == 1
        _git("reset", "--hard", "-q", cwd=repo)
        assert git_merge_ff_only("missing", cwd=repo)[0] == 1


@pytest.mark.integration
class TestGitMergePreview:
    def test_divergent_preview_reports_exact_plan_without_mutation(
        self, repo: Path
    ) -> None:
        main_head = _commit(repo, "main.txt", "main\n", "main")
        feature_head = _git("rev-parse", "feature", cwd=repo)
        merge_base = _git("merge-base", main_head, feature_head, cwd=repo)
        before = _repository_state(repo)

        code, preview = git_merge_preview("feature", cwd=repo)

        assert code == 0
        assert preview == {
            "schema_version": 1,
            "operation": "merge",
            "outcome": "ready",
            "repository_root": str(repo.resolve()),
            "ref": "feature",
            "starting_head": main_head,
            "target_head": feature_head,
            "merge_base": merge_base,
            "action": "merge_commit",
            "merge_tree": preview["merge_tree"],
            "conflicts": [],
            "blockers": [],
            "cleanup_complete": True,
        }
        assert preview["merge_tree"] == _git(
            "merge-tree", "--write-tree", main_head, feature_head, cwd=repo
        ).splitlines()[0]
        assert _repository_state(repo) == before
        assert not _merge_in_progress(repo)

    def test_conflict_preview_is_ready_without_claiming_final_tree(
        self, repo: Path
    ) -> None:
        _git("switch", "feature", cwd=repo)
        _commit(repo, "path with space.txt", "feature\n", "feature conflict")
        _git("switch", "main", cwd=repo)
        _commit(repo, "path with space.txt", "main\n", "main conflict")
        before = _repository_state(repo)

        code, preview = git_merge_preview("feature", cwd=repo)

        assert code == 0
        assert preview["outcome"] == "ready"
        assert preview["action"] == "merge_commit"
        assert preview["merge_tree"] == ""
        assert preview["conflicts"] == ["path with space.txt"]
        assert _repository_state(repo) == before
        assert not _merge_in_progress(repo)

    @pytest.mark.parametrize("ref", ["", "--interactive", "missing"])
    def test_invalid_ref_is_rejected_without_mutation(
        self, repo: Path, ref: str
    ) -> None:
        before = _repository_state(repo)

        code, preview = git_merge_preview(ref, cwd=repo)

        assert code == 1
        assert preview["outcome"] == "rejected"
        assert preview["blockers"]
        assert _repository_state(repo) == before


@pytest.mark.integration
class TestGitMergeNoFastForward:
    def test_divergent_merge_creates_two_parent_commit_matching_preview(
        self, repo: Path
    ) -> None:
        starting_head = _commit(repo, "main.txt", "main\n", "main")
        target_head = _git("rev-parse", "feature", cwd=repo)
        code, preview = git_merge_preview("feature", cwd=repo)
        assert code == 0

        code, _message = git_merge_no_ff(
            "feature", expected_tree=preview["merge_tree"], cwd=repo
        )

        assert code == 0
        assert _git("show", "-s", "--format=%P", "HEAD", cwd=repo).split() == [
            starting_head,
            target_head,
        ]
        assert _git("rev-parse", "HEAD^{tree}", cwd=repo) == preview["merge_tree"]
        assert _git("rev-parse", "feature", cwd=repo) == target_head
        assert _git("status", "--porcelain=v1", cwd=repo) == ""
        _assert_wrapper_artifacts_clean(repo)

    def test_no_ff_creates_merge_commit_for_fast_forwardable_target(
        self, repo: Path
    ) -> None:
        starting_head = _git("rev-parse", "HEAD", cwd=repo)
        target_head = _git("rev-parse", "feature", cwd=repo)

        assert git_merge_no_ff("feature", cwd=repo)[0] == 0

        assert _git("show", "-s", "--format=%P", "HEAD", cwd=repo).split() == [
            starting_head,
            target_head,
        ]

    def test_expected_tree_mismatch_and_dirty_tree_are_read_only(
        self, repo: Path
    ) -> None:
        _commit(repo, "main.txt", "main\n", "main")
        before = _repository_state(repo)

        code, message = git_merge_no_ff(
            "feature", expected_tree="0" * 40, cwd=repo
        )

        assert code == 1
        assert "changed after preview" in message
        assert _repository_state(repo) == before

        (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
        dirty_before = _repository_state(repo)
        assert git_merge_no_ff("feature", cwd=repo)[0] == 1
        assert _repository_state(repo) == dirty_before
        assert _git("stash", "list", cwd=repo) == ""

    def test_expected_tree_is_rejected_during_dry_run(self, repo: Path) -> None:
        _commit(repo, "main.txt", "main\n", "main")
        code, preview = git_merge_preview("feature", cwd=repo)
        assert code == 0
        before = _repository_state(repo)

        code, message = git_merge_no_ff(
            "feature",
            expected_tree=preview["merge_tree"],
            dry_run=True,
            cwd=repo,
        )

        assert code == 1
        assert "only valid during execution" in message
        assert _repository_state(repo) == before

    def test_conflict_preview_rejects_expected_tree(self, repo: Path) -> None:
        _git("switch", "feature", cwd=repo)
        _commit(repo, "base.txt", "feature\n", "feature conflict")
        _git("switch", "main", cwd=repo)
        _commit(repo, "base.txt", "main\n", "main conflict")
        before = _repository_state(repo)

        code, message = git_merge_no_ff(
            "feature", expected_tree="0" * 40, cwd=repo
        )

        assert code == 1
        assert "conflicts are predicted" in message
        assert _repository_state(repo) == before

    def test_target_movement_before_locked_preview_is_rejected(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first_target = _git("rev-parse", "feature", cwd=repo)
        _git("switch", "feature", cwd=repo)
        _git("commit", "--allow-empty", "-qm", "same-tree target", cwd=repo)
        second_target = _git("rev-parse", "HEAD", cwd=repo)
        _git("switch", "main", cwd=repo)
        _git("branch", "-f", "feature", first_target, cwd=repo)
        starting_head = _git("rev-parse", "HEAD", cwd=repo)
        real_build_preview = merge_module._build_merge_preview
        calls = 0

        def move_target_before_locked_preview(*args: object, **kwargs: object):
            nonlocal calls
            calls += 1
            if calls == 2:
                _git("update-ref", "refs/heads/feature", second_target, cwd=repo)
            return real_build_preview(*args, **kwargs)

        monkeypatch.setattr(
            merge_module, "_build_merge_preview", move_target_before_locked_preview
        )

        code, message = git_merge_no_ff("feature", cwd=repo)

        assert code == 1
        assert "inputs changed" in message
        assert _git("rev-parse", "HEAD", cwd=repo) == starting_head
        assert not _merge_in_progress(repo)
        _assert_wrapper_artifacts_clean(repo)


@pytest.mark.integration
class TestGitMergeConflictLifecycle:
    def _start_conflict(self, repo: Path) -> tuple[str, str]:
        _git("switch", "feature", cwd=repo)
        target_head = _commit(repo, "base.txt", "feature\n", "feature conflict")
        _git("switch", "main", cwd=repo)
        starting_head = _commit(repo, "base.txt", "main\n", "main conflict")
        code, message = git_merge_no_ff("feature", cwd=repo)
        assert code == 1
        assert "resolve conflicts" in message.lower()
        return starting_head, target_head

    def test_conflict_is_left_for_manual_resolution_and_continue(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        starting_head, target_head = self._start_conflict(repo)
        assert _git("rev-parse", "HEAD", cwd=repo) == starting_head
        assert _git("rev-parse", "MERGE_HEAD", cwd=repo) == target_head
        assert _git("diff", "--name-only", "--diff-filter=U", cwd=repo) == "base.txt"
        _assert_wrapper_artifacts_clean(repo)

        conflict_state = _repository_state(repo)
        code, message = git_merge_continue(cwd=repo)
        assert code == 1
        assert "unmerged" in message.lower()
        assert _repository_state(repo) == conflict_state

        (repo / "base.txt").write_text("resolved\n", encoding="utf-8")
        _git("add", "base.txt", cwd=repo)
        _git("config", "commit.gpgsign", "true", cwd=repo)
        monkeypatch.setenv("GIT_EDITOR", "false")
        code, _message = git_merge_continue(cwd=repo)

        assert code == 0
        assert not _merge_in_progress(repo)
        assert _git("show", "-s", "--format=%P", "HEAD", cwd=repo).split() == [
            starting_head,
            target_head,
        ]
        assert (repo / "base.txt").read_text(encoding="utf-8") == "resolved\n"
        assert _git("status", "--porcelain=v1", cwd=repo) == ""
        _assert_wrapper_artifacts_clean(repo)

    def test_abort_requires_confirmation_and_restores_original_state(
        self, repo: Path
    ) -> None:
        starting_head, _target_head = self._start_conflict(repo)
        conflict_state = _repository_state(repo)

        code, message = git_merge_abort(cwd=repo)
        assert code == 1
        assert "confirm" in message.lower()
        assert _repository_state(repo) == conflict_state

        assert git_merge_abort(dry_run=True, cwd=repo)[0] == 0
        assert _repository_state(repo) == conflict_state

        assert git_merge_abort(confirm=True, cwd=repo)[0] == 0
        assert not _merge_in_progress(repo)
        assert _git("rev-parse", "HEAD", cwd=repo) == starting_head
        assert _git("status", "--porcelain=v1", cwd=repo) == ""
        assert (repo / "base.txt").read_text(encoding="utf-8") == "main\n"
        _assert_wrapper_artifacts_clean(repo)

    def test_continue_and_abort_reject_without_active_merge(self, repo: Path) -> None:
        before = _repository_state(repo)

        assert git_merge_continue(cwd=repo)[0] == 1
        assert git_merge_abort(confirm=True, cwd=repo)[0] == 1
        assert _repository_state(repo) == before
