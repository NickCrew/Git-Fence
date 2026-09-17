"""Real-Git integration tests for guarded fetch and fast-forward sync."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Callable

import pytest

import git_fence.safety as safety_module
import git_fence.sync as sync_module
from git_fence.sync import git_sync
from git_fence.standalone_cli import main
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


@pytest.fixture
def repositories(tmp_path: Path) -> tuple[Path, Path, Path]:
    remote = tmp_path / "remote.git"
    _git("init", "-q", "--bare", str(remote), cwd=tmp_path)

    seed = tmp_path / "seed"
    seed.mkdir()
    _git("init", "-q", "-b", "main", cwd=seed)
    _git("config", "user.name", "Seed", cwd=seed)
    _git("config", "user.email", "seed@example.com", cwd=seed)
    _git("config", "commit.gpgsign", "false", cwd=seed)
    _commit(seed, "base.txt", "base\n", "base")
    _git("remote", "add", "origin", str(remote), cwd=seed)
    _git("push", "-qu", "origin", "main", cwd=seed)
    _git("symbolic-ref", "HEAD", "refs/heads/main", cwd=remote)

    clone = tmp_path / "clone"
    _git("clone", "-q", str(remote), str(clone), cwd=tmp_path)
    _git("config", "user.name", "Clone", cwd=clone)
    _git("config", "user.email", "clone@example.com", cwd=clone)
    _git("config", "commit.gpgsign", "false", cwd=clone)
    return clone, seed, remote


def _advance_seed(seed: Path, name: str = "next") -> str:
    head = _commit(seed, f"{name}.txt", f"{name}\n", name)
    _git("push", "-q", cwd=seed)
    return head


def _git_path(repo: Path, name: str) -> Path:
    value = Path(_git("rev-parse", "--git-path", name, cwd=repo))
    return value if value.is_absolute() else repo / value


@pytest.mark.integration
class TestGitSync:
    def test_tracking_upstream_fast_forwards_while_one_lock_is_held(
        self,
        repositories: tuple[Path, Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clone, seed, _remote = repositories
        remote_head = _advance_seed(seed)
        active_index, error = resolve_active_index(clone)
        assert error is None and active_index is not None
        lock_path = transaction_lock_path(active_index)
        real_run_git = sync_module.run_git
        real_acquire = safety_module.acquire_transaction_lock
        real_release = safety_module.release_transaction_lock
        observed: list[tuple[str, bool]] = []
        acquired = 0
        released = 0

        def observe_acquire(*args: object, **kwargs: object) -> tuple[Path | None, str | None]:
            nonlocal acquired
            acquired += 1
            return real_acquire(*args, **kwargs)

        def observe_release(lock: Path) -> None:
            nonlocal released
            released += 1
            real_release(lock)

        def observe_run_git(
            args: list[str], cwd: Path, **kwargs: object
        ) -> tuple[int, str, str]:
            if args and args[0] in {"fetch", "merge"}:
                observed.append((args[0], lock_path.exists()))
            runner: Callable[..., tuple[int, str, str]] = real_run_git
            return runner(args, cwd, **kwargs)

        monkeypatch.setattr(sync_module, "run_git", observe_run_git)
        monkeypatch.setattr(safety_module, "acquire_transaction_lock", observe_acquire)
        monkeypatch.setattr(safety_module, "release_transaction_lock", observe_release)

        code, message = git_sync(cwd=clone)

        assert code == 0
        assert "Synced main with origin/main" in message
        assert _git("rev-parse", "HEAD", cwd=clone) == remote_head
        assert observed == [("fetch", True), ("merge", True)]
        assert (acquired, released) == (1, 1)
        assert not lock_path.exists()

    def test_explicit_remote_branch_syncs_branch_without_upstream(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        remote_head = _advance_seed(seed)
        _git("switch", "-c", "local-only", cwd=clone)

        code, _message = git_sync("origin", "main", cwd=clone)

        assert code == 0
        assert _git("rev-parse", "HEAD", cwd=clone) == remote_head

    def test_sync_does_not_fetch_tags(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        _git("tag", "unrelated-tag", cwd=seed)
        _git("push", "-q", "origin", "refs/tags/unrelated-tag", cwd=seed)

        code, _message = git_sync(cwd=clone)

        assert code == 0
        tag = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", "refs/tags/unrelated-tag"],
            cwd=clone,
            check=False,
        )
        assert tag.returncode == 1

    def test_dry_run_contacts_remote_without_updating_refs_or_head(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_head = _git("rev-parse", "HEAD", cwd=clone)
        starting_tracking = _git("rev-parse", "origin/main", cwd=clone)
        fetch_head = _git_path(clone, "FETCH_HEAD")
        starting_fetch_head = fetch_head.read_bytes() if fetch_head.exists() else None

        code, message = git_sync(dry_run=True, cwd=clone)

        assert code == 0
        assert "dry run" in message.lower()
        assert "validated during execution" in message
        assert _git("rev-parse", "HEAD", cwd=clone) == starting_head
        assert _git("rev-parse", "origin/main", cwd=clone) == starting_tracking
        ending_fetch_head = fetch_head.read_bytes() if fetch_head.exists() else None
        assert ending_fetch_head == starting_fetch_head

    def test_dirty_tree_is_rejected_before_fetch(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_tracking = _git("rev-parse", "origin/main", cwd=clone)
        (clone / "dirty.txt").write_text("dirty\n", encoding="utf-8")

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "uncommitted changes" in message
        assert _git("rev-parse", "origin/main", cwd=clone) == starting_tracking

    @pytest.mark.parametrize("artifact", ["journal", "index_lock"])
    def test_transaction_artifact_rejects_sync_before_fetch(
        self,
        repositories: tuple[Path, Path, Path],
        artifact: str,
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_tracking = _git("rev-parse", "origin/main", cwd=clone)
        active_index, error = resolve_active_index(clone)
        assert error is None and active_index is not None
        path = (
            transaction_journal_path(active_index)
            if artifact == "journal"
            else active_index.with_name(active_index.name + ".lock")
        )
        path.write_text("{}\n", encoding="utf-8")

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "lock" in message or "journal" in message
        assert _git("rev-parse", "origin/main", cwd=clone) == starting_tracking

    def test_unfinished_operation_rejects_sync_before_fetch(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_tracking = _git("rev-parse", "origin/main", cwd=clone)
        _git_path(clone, "MERGE_HEAD").write_text(
            _git("rev-parse", "HEAD", cwd=clone) + "\n",
            encoding="utf-8",
        )

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "unfinished Git merge" in message
        assert _git("rev-parse", "origin/main", cwd=clone) == starting_tracking

    def test_divergence_updates_tracking_ref_but_does_not_move_head(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        remote_head = _advance_seed(seed)
        local_head = _commit(clone, "local.txt", "local\n", "local")

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "not be a fast-forward" in message
        assert _git("rev-parse", "HEAD", cwd=clone) == local_head
        assert _git("rev-parse", "origin/main", cwd=clone) == remote_head

    def test_detached_head_is_rejected_before_fetch(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_tracking = _git("rev-parse", "origin/main", cwd=clone)
        _git("switch", "--detach", "HEAD", cwd=clone)

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "attached branch" in message
        assert _git("rev-parse", "origin/main", cwd=clone) == starting_tracking

    def test_missing_or_ambiguous_upstream_is_rejected(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, _seed, _remote = repositories
        _git("switch", "-c", "local-only", cwd=clone)

        code, message = git_sync(cwd=clone)
        assert code == 1
        assert "no tracking upstream" in message.lower()

        _git("config", "branch.local-only.remote", "origin", cwd=clone)
        _git("config", "--add", "branch.local-only.merge", "refs/heads/main", cwd=clone)
        _git("config", "--add", "branch.local-only.merge", "refs/heads/other", cwd=clone)
        code, message = git_sync(cwd=clone)
        assert code == 1
        assert "exactly one tracking branch" in message

        _git("config", "--unset-all", "branch.local-only.merge", cwd=clone)
        _git("config", "branch.local-only.merge", "refs/heads/main", cwd=clone)
        _git("config", "--add", "branch.local-only.remote", "backup", cwd=clone)
        code, message = git_sync(cwd=clone)
        assert code == 1
        assert "exactly one tracking remote" in message

    def test_remote_without_branch_is_rejected(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, _seed, _remote = repositories

        code, message = git_sync("origin", cwd=clone)

        assert code == 1
        assert "required together" in message.lower()

    def test_explicit_blank_target_is_rejected_before_fetch(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_head = _git("rev-parse", "HEAD", cwd=clone)
        starting_tracking = _git("rev-parse", "origin/main", cwd=clone)

        code, message = git_sync("", "", cwd=clone)

        assert code == 1
        assert "must not be blank" in message
        assert _git("rev-parse", "HEAD", cwd=clone) == starting_head
        assert _git("rev-parse", "origin/main", cwd=clone) == starting_tracking

    def test_fetch_failure_releases_lock_without_moving_head(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, _seed, _remote = repositories
        starting_head = _git("rev-parse", "HEAD", cwd=clone)
        active_index, error = resolve_active_index(clone)
        assert error is None and active_index is not None

        code, message = git_sync("origin", "missing", cwd=clone)

        assert code == 1
        assert "fetch failed" in message.lower()
        assert _git("rev-parse", "HEAD", cwd=clone) == starting_head
        assert not transaction_lock_path(active_index).exists()

    def test_same_oid_branch_switch_before_merge_is_rejected(
        self,
        repositories: tuple[Path, Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_head = _git("rev-parse", "HEAD", cwd=clone)
        real_run_git = sync_module.run_git
        target_reads = 0

        def switch_after_target_read(
            args: list[str], cwd: Path, **kwargs: object
        ) -> tuple[int, str, str]:
            nonlocal target_reads
            result = real_run_git(args, cwd, **kwargs)
            if args[:2] == ["rev-parse", "--verify"] and "refs/remotes/origin/main" in args[-1]:
                target_reads += 1
                if target_reads == 2:
                    _git("switch", "-q", "-c", "other", cwd=clone)
            return result

        monkeypatch.setattr(sync_module, "run_git", switch_after_target_read)

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "current branch moved" in message
        assert _git("branch", "--show-current", cwd=clone) == "other"
        assert _git("rev-parse", "HEAD", cwd=clone) == starting_head

    def test_tracking_target_move_before_merge_is_rejected(
        self,
        repositories: tuple[Path, Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_head = _git("rev-parse", "HEAD", cwd=clone)
        _git("switch", "-q", "-c", "replacement", cwd=clone)
        replacement = _commit(clone, "replacement.txt", "replacement\n", "replacement")
        _git("switch", "-q", "main", cwd=clone)
        real_run_git = sync_module.run_git

        def move_target_after_validation(
            args: list[str], cwd: Path, **kwargs: object
        ) -> tuple[int, str, str]:
            result = real_run_git(args, cwd, **kwargs)
            if args[:2] == ["merge-base", "--is-ancestor"]:
                _git("update-ref", "refs/remotes/origin/main", replacement, cwd=clone)
            return result

        monkeypatch.setattr(sync_module, "run_git", move_target_after_validation)

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "target moved" in message
        assert _git("rev-parse", "HEAD", cwd=clone) == starting_head

    def test_alternate_index_is_rejected_before_fetch(
        self,
        repositories: tuple[Path, Path, Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_tracking = _git("rev-parse", "origin/main", cwd=clone)
        monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "alternate-index"))

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "alternate GIT_INDEX_FILE" in message
        monkeypatch.delenv("GIT_INDEX_FILE")
        assert _git("rev-parse", "origin/main", cwd=clone) == starting_tracking

    def test_local_repository_tracking_remote_is_rejected(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, _seed, _remote = repositories
        _git("config", "branch.main.remote", ".", cwd=clone)

        code, message = git_sync(cwd=clone)

        assert code == 1
        assert "named remote" in message

    def test_dry_run_json_discloses_validation_limit(
        self,
        repositories: tuple[Path, Path, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        clone, seed, _remote = repositories
        _advance_seed(seed)
        starting_head = _git("rev-parse", "HEAD", cwd=clone)
        starting_tracking = _git("rev-parse", "origin/main", cwd=clone)

        code = main(["-C", str(clone), "sync", "--dry-run", "--json"])

        assert code == 0
        record = json.loads(capsys.readouterr().out)
        assert record["schema_version"] == 1
        assert record["operation"] == "sync"
        assert record["outcome"] == "ready"
        assert record["remote_contacted"] is True
        assert record["fetch_completed"] is False
        assert record["remote_ref_updated"] is False
        assert record["fast_forward_validated"] is False
        assert record["starting_head"] == starting_head
        assert record["ending_head"] == starting_head
        assert _git("rev-parse", "origin/main", cwd=clone) == starting_tracking

    def test_divergence_json_discloses_completed_fetch(
        self,
        repositories: tuple[Path, Path, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        clone, seed, _remote = repositories
        remote_head = _advance_seed(seed)
        local_head = _commit(clone, "local.txt", "local\n", "local")

        code = main(["-C", str(clone), "sync", "--json"])

        assert code == 1
        record = json.loads(capsys.readouterr().out)
        assert record["outcome"] == "rejected"
        assert record["remote_contacted"] is True
        assert record["fetch_completed"] is True
        assert record["remote_ref_updated"] is True
        assert record["fast_forward_validated"] is False
        assert record["target_head"] == remote_head
        assert record["starting_head"] == local_head
        assert record["ending_head"] == local_head

    def test_post_merge_drift_json_requires_attention(
        self,
        repositories: tuple[Path, Path, Path],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        clone, seed, _remote = repositories
        remote_head = _advance_seed(seed)
        real_run_git = sync_module.run_git

        def dirty_after_merge(
            args: list[str], cwd: Path, **kwargs: object
        ) -> tuple[int, str, str]:
            result = real_run_git(args, cwd, **kwargs)
            if args and args[0] == "merge" and result[0] == 0:
                (clone / "concurrent.txt").write_text("concurrent\n", encoding="utf-8")
            return result

        monkeypatch.setattr(sync_module, "run_git", dirty_after_merge)

        code = main(["-C", str(clone), "sync", "--json"])

        assert code == 2
        record = json.loads(capsys.readouterr().out)
        assert record["outcome"] == "attention_required"
        assert record["fast_forward_validated"] is True
        assert record["ending_head"] == remote_head
        assert record["recovery_action"] == "inspect git status and git reflog"
        assert "repository inspection is required" in record["message"]

    def test_post_merge_head_verification_failure_requires_attention(
        self,
        repositories: tuple[Path, Path, Path],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        clone, seed, _remote = repositories
        remote_head = _advance_seed(seed)
        real_run_git = sync_module.run_git
        merge_completed = False

        def fail_head_verification(
            args: list[str], cwd: Path, **kwargs: object
        ) -> tuple[int, str, str]:
            nonlocal merge_completed
            result = real_run_git(args, cwd, **kwargs)
            if args and args[0] == "merge" and result[0] == 0:
                merge_completed = True
            elif merge_completed and args[:2] == ["rev-parse", "--verify"]:
                merge_completed = False
                return 1, "", "injected HEAD read failure"
            return result

        monkeypatch.setattr(sync_module, "run_git", fail_head_verification)

        code = main(["-C", str(clone), "sync", "--json"])

        assert code == 2
        record = json.loads(capsys.readouterr().out)
        assert record["outcome"] == "attention_required"
        assert record["ending_head"] == remote_head
        assert record["recovery_action"] == "inspect git status and git reflog"
        assert "HEAD verification failed" in record["message"]
