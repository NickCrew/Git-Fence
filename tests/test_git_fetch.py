"""Real-Git tests for guarded fetch."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from git_atomic.fetch import git_fetch


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


@pytest.fixture
def repositories(tmp_path: Path) -> tuple[Path, Path, Path]:
    remote = tmp_path / "remote.git"
    _git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    seed = tmp_path / "seed"
    seed.mkdir()
    _git("init", "-q", "-b", "main", cwd=seed)
    _git("config", "user.name", "Seed", cwd=seed)
    _git("config", "user.email", "seed@example.com", cwd=seed)
    (seed / "file.txt").write_text("one\n", encoding="utf-8")
    _git("add", "file.txt", cwd=seed)
    _git("commit", "-qm", "initial", cwd=seed)
    _git("remote", "add", "origin", str(remote), cwd=seed)
    _git("push", "-qu", "origin", "main", cwd=seed)
    _git("symbolic-ref", "HEAD", "refs/heads/main", cwd=remote)
    clone = tmp_path / "clone"
    _git("clone", "-q", str(remote), str(clone), cwd=tmp_path)
    return clone, seed, remote


@pytest.mark.integration
class TestGitFetch:
    def test_missing_remote_is_rejected(self, tmp_path: Path) -> None:
        _git("init", "-q", "-b", "main", cwd=tmp_path)
        code, message = git_fetch(cwd=tmp_path)
        assert code == 1
        assert "no tracking remote" in message

    def test_fetch_updates_tracking_ref_without_moving_head(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        starting_head = _git("rev-parse", "HEAD", cwd=clone)
        (seed / "next.txt").write_text("next\n", encoding="utf-8")
        _git("add", "next.txt", cwd=seed)
        _git("commit", "-qm", "next", cwd=seed)
        _git("push", "-q", cwd=seed)

        code, message = git_fetch(cwd=clone)
        assert code == 0
        assert "Fetched" in message or "origin/main" in message
        assert _git("rev-parse", "HEAD", cwd=clone) == starting_head
        assert _git("rev-parse", "origin/main", cwd=clone) == _git(
            "rev-parse", "HEAD", cwd=seed
        )

    def test_fetch_dry_run_does_not_update_tracking_ref(
        self, repositories: tuple[Path, Path, Path]
    ) -> None:
        clone, seed, _remote = repositories
        before = _git("rev-parse", "origin/main", cwd=clone)
        (seed / "next.txt").write_text("next\n", encoding="utf-8")
        _git("add", "next.txt", cwd=seed)
        _git("commit", "-qm", "next", cwd=seed)
        _git("push", "-q", cwd=seed)
        assert git_fetch(dry_run=True, cwd=clone)[0] == 0
        assert _git("rev-parse", "origin/main", cwd=clone) == before
