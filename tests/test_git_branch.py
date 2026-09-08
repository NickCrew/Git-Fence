"""Real-Git tests for guarded branch operations."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from git_atomic.branch import git_branch_create, git_branch_switch
from git_atomic.transaction import resolve_active_index, transaction_journal_path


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
    (tmp_path / "file.txt").write_text("one\n", encoding="utf-8")
    _git("add", "file.txt", cwd=tmp_path)
    _git("commit", "-qm", "initial", cwd=tmp_path)
    return tmp_path


@pytest.mark.integration
class TestGitBranch:
    def test_create_does_not_switch(self, repo: Path) -> None:
        code, message = git_branch_create("feature", cwd=repo)
        assert code == 0
        assert "feature" in message
        assert _git("branch", "--show-current", cwd=repo) == "main"
        assert _git("rev-parse", "feature", cwd=repo) == _git(
            "rev-parse", "main", cwd=repo
        )

    def test_create_from_ref(self, repo: Path) -> None:
        code, _message = git_branch_create("feature", from_ref="main", cwd=repo)
        assert code == 0
        assert _git("rev-parse", "feature", cwd=repo) == _git(
            "rev-parse", "main", cwd=repo
        )

    def test_create_dry_run_is_read_only(self, repo: Path) -> None:
        code, message = git_branch_create("feature", dry_run=True, cwd=repo)
        assert code == 0
        assert "ready" in message
        assert subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", "refs/heads/feature"],
            cwd=repo,
        ).returncode != 0

    def test_invalid_or_existing_branch_is_rejected(self, repo: Path) -> None:
        assert git_branch_create("-invalid", cwd=repo)[0] == 1
        assert git_branch_create("main", cwd=repo)[0] == 1

    def test_switch_requires_clean_tree(self, repo: Path) -> None:
        _git("branch", "feature", cwd=repo)
        (repo / "file.txt").write_text("dirty\n", encoding="utf-8")
        code, message = git_branch_switch("feature", cwd=repo)
        assert code == 1
        assert "uncommitted" in message
        assert _git("branch", "--show-current", cwd=repo) == "main"

    def test_switch_and_dry_run(self, repo: Path) -> None:
        _git("branch", "feature", cwd=repo)
        assert git_branch_switch("feature", dry_run=True, cwd=repo)[0] == 0
        assert _git("branch", "--show-current", cwd=repo) == "main"
        assert git_branch_switch("feature", cwd=repo)[0] == 0
        assert _git("branch", "--show-current", cwd=repo) == "feature"

    def test_recovery_journal_blocks_create(self, repo: Path) -> None:
        active_index, error = resolve_active_index(repo)
        assert error is None and active_index is not None
        transaction_journal_path(active_index).write_text("{}\n", encoding="utf-8")
        code, message = git_branch_create("feature", cwd=repo)
        assert code == 1
        assert "recovery journal" in message
