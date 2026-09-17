"""Real-Git tests for shared mutation preflight and locking."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from git_fence.safety import guarded_git_mutation, mutation_preflight
from git_fence.transaction import transaction_lock_path, resolve_active_index


def _git(
    *args: str, cwd: Path, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=check,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git("init", "-q", "-b", "main", cwd=tmp_path)
    _git("config", "user.name", "Test User", cwd=tmp_path)
    _git("config", "user.email", "test@example.com", cwd=tmp_path)
    (tmp_path / "file.txt").write_text("one\n", encoding="utf-8")
    _git("add", "file.txt", cwd=tmp_path)
    _git("commit", "-qm", "initial", cwd=tmp_path)
    return tmp_path


@pytest.mark.integration
class TestMutationSafety:
    def test_preflight_does_not_refresh_index_bytes(self, repo: Path) -> None:
        target = repo / "file.txt"
        stat = target.stat()
        target.touch()
        target_stat = target.stat()
        if target_stat.st_mtime_ns == stat.st_mtime_ns:
            target.touch()
        active_index, error = resolve_active_index(repo)
        assert error is None and active_index is not None
        before = active_index.read_bytes()

        assert mutation_preflight(repo, require_clean=True)[0] == 0

        assert active_index.read_bytes() == before

    def test_require_clean_reports_dirty_paths(self, repo: Path) -> None:
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        code, state = mutation_preflight(repo, require_clean=True)
        assert code == 1
        assert state["dirty_paths"] == ["file.txt"]
        assert "working tree has uncommitted changes" in state["blockers"]

    def test_index_lock_blocks_mutation(self, repo: Path) -> None:
        active_index, error = resolve_active_index(repo)
        assert error is None and active_index is not None
        index_lock = active_index.with_name(active_index.name + ".lock")
        index_lock.write_text("locked\n", encoding="utf-8")
        code, _output, message = guarded_git_mutation(
            ["branch", "feature"], repo
        )
        assert code == 1
        assert "Git index lock" in message
        assert _git(
            "show-ref",
            "--verify",
            "--quiet",
            "refs/heads/feature",
            cwd=repo,
            check=False,
        ).returncode != 0

    def test_guard_releases_transaction_lock(self, repo: Path) -> None:
        active_index, error = resolve_active_index(repo)
        assert error is None and active_index is not None
        code, _output, _error = guarded_git_mutation(
            ["branch", "feature"], repo
        )
        assert code == 0
        assert not transaction_lock_path(active_index).exists()
