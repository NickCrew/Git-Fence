"""Real-Git tests for fast-forward-only merge."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from git_atomic.merge import git_merge_ff_only


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git("init", "-q", "-b", "main", cwd=tmp_path)
    _git("config", "user.name", "Test User", cwd=tmp_path)
    _git("config", "user.email", "test@example.com", cwd=tmp_path)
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
