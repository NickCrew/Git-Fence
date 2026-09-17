"""Real-Git integration tests for guarded native rebase operations."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict, Tuple

import pytest

import git_fence.rebase as rebase_module
from git_fence.rebase import (
    git_rebase_abort,
    git_rebase_continue,
    git_rebase_preview,
    git_rebase_start,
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


def _rebase_in_progress(repo: Path) -> bool:
    return any(
        _git_path(repo, name).exists() for name in ("rebase-merge", "rebase-apply")
    )


def _assert_wrapper_artifacts_clean(repo: Path) -> None:
    active_index, error = resolve_active_index(repo)
    assert error is None and active_index is not None
    assert not transaction_lock_path(active_index).exists()
    assert not transaction_journal_path(active_index).exists()
    assert not active_index.with_name(active_index.name + ".lock").exists()


@pytest.fixture
def repository(tmp_path: Path) -> Tuple[Path, Path]:
    remote = tmp_path / "remote.git"
    _git("init", "-q", "--bare", str(remote), cwd=tmp_path)

    repo = tmp_path / "work"
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("config", "user.name", "Test User", cwd=repo)
    _git("config", "user.email", "test@example.com", cwd=repo)
    _git("config", "commit.gpgsign", "false", cwd=repo)
    _git("config", "core.autocrlf", "false", cwd=repo)
    _git("config", "core.editor", "false", cwd=repo)
    _commit(repo, "shared.txt", "base\n", "base")
    _git("remote", "add", "origin", str(remote), cwd=repo)
    _git("push", "-qu", "origin", "main", cwd=repo)
    _git("symbolic-ref", "HEAD", "refs/heads/main", cwd=remote)
    _git("switch", "-c", "feature", cwd=repo)
    return repo, remote


def _make_divergent_history(
    repo: Path, *, conflicting: bool = False
) -> Tuple[str, str]:
    feature_content = "feature\n" if conflicting else "feature file\n"
    feature_path = "shared.txt" if conflicting else "feature.txt"
    feature_head = _commit(repo, feature_path, feature_content, "feature change")

    _git("switch", "main", cwd=repo)
    main_content = "main\n" if conflicting else "main file\n"
    main_path = "shared.txt" if conflicting else "main.txt"
    main_head = _commit(repo, main_path, main_content, "main change")
    _git("switch", "feature", cwd=repo)
    return feature_head, main_head


@pytest.mark.integration
class TestGitRebasePreview:
    def test_identical_head_and_upstream_are_up_to_date(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository

        code, preview = git_rebase_preview("HEAD", cwd=repo)

        assert code == 0
        assert preview["action"] == "up_to_date"
        assert preview["commits_to_replay"] == []

    def test_dash_prefixed_upstream_is_rejected(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        before = _repository_state(repo)

        code, preview = git_rebase_preview("--interactive", cwd=repo)

        assert code == 1
        assert any("cannot start" in blocker for blocker in preview["blockers"])
        assert _repository_state(repo) == before

    def test_reports_replay_and_published_commits_without_mutation(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        merge_base = _git("rev-parse", "HEAD", cwd=repo)
        published = _commit(repo, "published.txt", "published\n", "published")
        _git("push", "-qu", "origin", "feature", cwd=repo)
        unpublished = _commit(repo, "local.txt", "local\n", "local")
        _git("switch", "main", cwd=repo)
        upstream_head = _commit(repo, "main.txt", "main\n", "main")
        _git("switch", "feature", cwd=repo)
        before = _repository_state(repo)

        code, preview = git_rebase_preview("main", cwd=repo)

        assert code == 0
        assert preview["schema_version"] == 1
        assert preview["operation"] == "rebase"
        assert preview["outcome"] == "ready"
        assert preview["repository_root"] == str(repo.resolve())
        assert preview["branch"] == "feature"
        assert preview["upstream"] == "main"
        assert preview["starting_head"] == unpublished
        assert preview["upstream_head"] == upstream_head
        assert preview["merge_base"] == merge_base
        assert preview["action"] == "rewrite"
        assert preview["commits_to_replay"] == [published, unpublished]
        assert preview["published_commits"] == [published]
        assert preview["blockers"] == []
        assert preview["cleanup_complete"] is True
        assert "conflicts" not in preview
        assert "conflict_prediction" not in preview
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)

    def test_missing_upstream_is_reported_without_mutation(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        before = _repository_state(repo)

        code, preview = git_rebase_preview("missing", cwd=repo)

        assert code == 1
        assert preview["outcome"] == "rejected"
        assert preview["blockers"]
        assert preview["cleanup_complete"] is True
        assert _repository_state(repo) == before

    @pytest.mark.parametrize(
        ("setup", "expected_action"),
        [("feature_ahead", "up_to_date"), ("feature_behind", "fast_forward")],
    )
    def test_reports_non_rewriting_actions(
        self,
        repository: Tuple[Path, Path],
        setup: str,
        expected_action: str,
    ) -> None:
        repo, _remote = repository
        if setup == "feature_ahead":
            _commit(repo, "feature.txt", "feature\n", "feature")
        else:
            _git("switch", "main", cwd=repo)
            _commit(repo, "main.txt", "main\n", "main")
            _git("switch", "feature", cwd=repo)
        before = _repository_state(repo)

        code, preview = git_rebase_preview("main", cwd=repo)

        assert code == 0
        assert preview["action"] == expected_action
        assert preview["commits_to_replay"] == []
        assert preview["published_commits"] == []
        assert _repository_state(repo) == before

    def test_merge_commit_in_replay_set_is_rejected_without_mutation(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        base = _git("rev-parse", "HEAD", cwd=repo)
        _commit(repo, "feature.txt", "feature\n", "feature")
        _git("switch", "-c", "side", base, cwd=repo)
        _commit(repo, "side.txt", "side\n", "side")
        _git("switch", "feature", cwd=repo)
        _git("merge", "-q", "--no-ff", "side", "-m", "merge side", cwd=repo)
        _git("switch", "main", cwd=repo)
        _commit(repo, "main.txt", "main\n", "main")
        _git("switch", "feature", cwd=repo)
        before = _repository_state(repo)

        code, preview = git_rebase_preview("main", cwd=repo)

        assert code == 1
        assert any("merge commit" in blocker.lower() for blocker in preview["blockers"])
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)


@pytest.mark.integration
class TestGitRebaseStart:
    @pytest.mark.parametrize("change", ["staged", "tracked_unstaged", "untracked"])
    def test_dirty_index_or_worktree_is_rejected_before_mutation(
        self, repository: Tuple[Path, Path], change: str
    ) -> None:
        repo, _remote = repository
        _make_divergent_history(repo)
        _git("config", "rebase.autostash", "true", cwd=repo)
        if change == "staged":
            (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
            _git("add", "dirty.txt", cwd=repo)
        elif change == "tracked_unstaged":
            (repo / "shared.txt").write_text("dirty\n", encoding="utf-8")
        else:
            (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
        before = _repository_state(repo)

        code, message = git_rebase_start("main", cwd=repo)

        assert code == 1
        assert "uncommitted" in message.lower() or "clean" in message.lower()
        assert _repository_state(repo) == before
        assert _git("stash", "list", cwd=repo) == ""
        assert _git("config", "--bool", "rebase.autostash", cwd=repo) == "true"
        assert not _rebase_in_progress(repo)

    def test_detached_head_is_rejected_before_mutation(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        _make_divergent_history(repo)
        _git("checkout", "--detach", "HEAD", cwd=repo)
        before = _repository_state(repo)

        code, message = git_rebase_start("main", cwd=repo)

        assert code == 1
        assert "detached" in message.lower()
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)

    def test_protected_branch_is_rejected_before_mutation(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        _make_divergent_history(repo)
        _git("switch", "main", cwd=repo)
        before = _repository_state(repo)

        code, message = git_rebase_start("feature", cwd=repo)

        assert code == 1
        assert "protected" in message.lower()
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)

    def test_custom_protected_branch_pattern_is_enforced(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        _make_divergent_history(repo)
        _git("config", "fence.protectedBranches", "feature*", cwd=repo)
        before = _repository_state(repo)

        code, message = git_rebase_start("main", cwd=repo)

        assert code == 1
        assert "protected" in message.lower()
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)

    @pytest.mark.parametrize("upstream", ["", "missing"])
    def test_upstream_must_be_explicit_and_resolvable(
        self, repository: Tuple[Path, Path], upstream: str
    ) -> None:
        repo, _remote = repository
        _make_divergent_history(repo)
        before = _repository_state(repo)

        code, _message = git_rebase_start(upstream, cwd=repo)

        assert code == 1
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)

    @pytest.mark.parametrize("artifact", ["merge", "journal", "lock", "index_lock"])
    def test_unfinished_git_or_transaction_artifact_blocks_start(
        self, repository: Tuple[Path, Path], artifact: str
    ) -> None:
        repo, _remote = repository
        _make_divergent_history(repo)
        if artifact == "merge":
            _git_path(repo, "MERGE_HEAD").write_text(
                _git("rev-parse", "main", cwd=repo) + "\n", encoding="ascii"
            )
        elif artifact == "journal":
            active_index, error = resolve_active_index(repo)
            assert error is None and active_index is not None
            transaction_journal_path(active_index).write_text("{}\n", encoding="utf-8")
        else:
            active_index, error = resolve_active_index(repo)
            assert error is None and active_index is not None
            path = (
                transaction_lock_path(active_index)
                if artifact == "lock"
                else active_index.with_name(active_index.name + ".lock")
            )
            path.write_text("held\n", encoding="utf-8")
        before = _repository_state(repo)

        code, message = git_rebase_start("main", cwd=repo)

        assert code == 1
        expected = {
            "merge": "unfinished",
            "journal": "journal",
            "lock": "lock",
            "index_lock": "index lock",
        }[artifact]
        assert expected in message.lower()
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)

    def test_dry_run_is_read_only(self, repository: Tuple[Path, Path]) -> None:
        repo, _remote = repository
        _make_divergent_history(repo)
        before = _repository_state(repo)

        code, message = git_rebase_start("main", dry_run=True, cwd=repo)

        assert code == 0
        assert "dry run" in message.lower() or "ready" in message.lower()
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)

    def test_fast_forward_moves_only_the_current_branch(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        feature_before = _git("rev-parse", "feature", cwd=repo)
        _git("switch", "main", cwd=repo)
        main_head = _commit(repo, "main.txt", "main\n", "main")
        _git("switch", "feature", cwd=repo)

        code, _message = git_rebase_start("main", cwd=repo)

        assert code == 0
        assert _git("branch", "--show-current", cwd=repo) == "feature"
        assert _git("rev-parse", "HEAD", cwd=repo) == main_head
        assert _git("rev-parse", "main", cwd=repo) == main_head
        assert main_head != feature_before
        assert _git("status", "--porcelain=v1", cwd=repo) == ""
        _assert_wrapper_artifacts_clean(repo)

    def test_published_replay_commit_requires_explicit_opt_in(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        _commit(repo, "published.txt", "published\n", "published")
        _git("push", "-qu", "origin", "feature", cwd=repo)
        _commit(repo, "local.txt", "local\n", "local")
        _git("switch", "main", cwd=repo)
        _commit(repo, "main.txt", "main\n", "main")
        _git("switch", "feature", cwd=repo)
        before = _repository_state(repo)

        code, message = git_rebase_start("main", cwd=repo)

        assert code == 1
        assert "published" in message.lower()
        assert _repository_state(repo) == before
        assert not _rebase_in_progress(repo)

        code, _message = git_rebase_start(
            "main", allow_rewrite_published=True, cwd=repo
        )
        assert code == 0
        assert _git("branch", "--show-current", cwd=repo) == "feature"
        assert _git("merge-base", "--is-ancestor", "main", "HEAD", cwd=repo) == ""
        assert _git("rev-parse", "HEAD", cwd=repo) != before["head"]
        assert not _rebase_in_progress(repo)

    def test_disables_autostash_and_update_refs_configuration(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        first_feature = _commit(repo, "one.txt", "one\n", "feature one")
        _git("branch", "dependent", first_feature, cwd=repo)
        _commit(repo, "two.txt", "two\n", "feature two")
        _git("switch", "main", cwd=repo)
        _commit(repo, "main.txt", "main\n", "main")
        _git("switch", "feature", cwd=repo)
        _git("config", "rebase.autostash", "true", cwd=repo)
        _git("config", "rebase.updateRefs", "true", cwd=repo)

        code, _message = git_rebase_start("main", cwd=repo)

        assert code == 0
        assert _git("rev-parse", "dependent", cwd=repo) == first_feature
        assert _git("stash", "list", cwd=repo) == ""
        assert _git("config", "--bool", "rebase.autostash", cwd=repo) == "true"
        assert _git("config", "--bool", "rebase.updateRefs", cwd=repo) == "true"

    def test_disables_update_refs_without_requiring_native_cli_flag(
        self,
        repository: Tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        repo, _remote = repository
        _make_divergent_history(repo)
        commands = []
        real_run_git = rebase_module.run_git

        def record_run_git(*args: object, **kwargs: object):
            command = args[0]
            assert isinstance(command, list)
            commands.append(command)
            return real_run_git(*args, **kwargs)

        monkeypatch.setattr(rebase_module, "run_git", record_run_git)

        code, _message = git_rebase_start("main", cwd=repo)

        assert code == 0
        native_rebases = [command for command in commands if "rebase" in command]
        assert len(native_rebases) == 1
        assert "rebase.updateRefs=false" in native_rebases[0]
        assert "--no-update-refs" not in native_rebases[0]


@pytest.mark.integration
class TestGitRebaseConflictLifecycle:
    def test_conflict_is_left_for_resolution_and_continue_rejects_unmerged_paths(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        original_head, _main_head = _make_divergent_history(repo, conflicting=True)

        code, message = git_rebase_start("main", cwd=repo)

        assert code == 1
        assert "conflict" in message.lower() or "resolve" in message.lower()
        assert _rebase_in_progress(repo)
        assert _git("diff", "--name-only", "--diff-filter=U", cwd=repo) == "shared.txt"
        _assert_wrapper_artifacts_clean(repo)

        conflicted_head = _git("rev-parse", "HEAD", cwd=repo)
        code, message = git_rebase_continue(cwd=repo)
        assert code == 1
        assert "unresolved" in message.lower() or "unmerged" in message.lower()
        assert _git("rev-parse", "HEAD", cwd=repo) == conflicted_head
        assert _rebase_in_progress(repo)

        (repo / "shared.txt").write_text("resolved\n", encoding="utf-8")
        _git("add", "shared.txt", cwd=repo)
        code, _message = git_rebase_continue(cwd=repo)
        assert code == 0
        assert not _rebase_in_progress(repo)
        assert _git("branch", "--show-current", cwd=repo) == "feature"
        assert _git("rev-parse", "HEAD", cwd=repo) != original_head
        assert _git("status", "--porcelain=v1", cwd=repo) == ""
        assert (repo / "shared.txt").read_text(encoding="utf-8") == "resolved\n"
        _assert_wrapper_artifacts_clean(repo)

    def test_continue_is_rejected_outside_a_rebase(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        before = _repository_state(repo)

        code, message = git_rebase_continue(cwd=repo)

        assert code == 1
        assert "rebase" in message.lower()
        assert _repository_state(repo) == before

    def test_abort_requires_confirmation_and_restores_original_state(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        original_head, _main_head = _make_divergent_history(repo, conflicting=True)
        assert git_rebase_start("main", cwd=repo)[0] == 1
        assert _rebase_in_progress(repo)
        conflict_state = _repository_state(repo)

        code, message = git_rebase_abort(cwd=repo)
        assert code == 1
        assert "confirm" in message.lower()
        assert _repository_state(repo) == conflict_state
        assert _rebase_in_progress(repo)

        code, message = git_rebase_abort(dry_run=True, cwd=repo)
        assert code == 0
        assert "dry run" in message.lower() or "ready" in message.lower()
        assert _repository_state(repo) == conflict_state
        assert _rebase_in_progress(repo)

        code, _message = git_rebase_abort(confirm=True, cwd=repo)
        assert code == 0
        assert not _rebase_in_progress(repo)
        assert _git("branch", "--show-current", cwd=repo) == "feature"
        assert _git("rev-parse", "HEAD", cwd=repo) == original_head
        assert _git("status", "--porcelain=v1", cwd=repo) == ""
        _assert_wrapper_artifacts_clean(repo)

    def test_abort_is_rejected_outside_a_rebase_even_when_confirmed(
        self, repository: Tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        before = _repository_state(repo)

        code, message = git_rebase_abort(confirm=True, cwd=repo)

        assert code == 1
        assert "rebase" in message.lower()
        assert _repository_state(repo) == before
