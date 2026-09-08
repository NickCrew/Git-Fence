"""Real-Git tests for guarded worktree operations."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from git_atomic.worktree import (
    worktree_add,
    worktree_clear_base_dir,
    worktree_discover,
    worktree_remove,
    worktree_set_base_dir,
)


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
class TestGitWorktree:
    def test_add_and_remove_worktree(self, repo: Path) -> None:
        code, message = worktree_add("feature", cwd=repo)
        target = repo / ".worktrees" / "feature"
        assert code == 0
        assert target.is_dir()
        assert ".worktrees/" in (repo / ".gitignore").read_text(encoding="utf-8")
        assert "Worktree ready" in message

        code, message = worktree_remove("feature", cwd=repo)
        assert code == 0
        assert not target.exists()
        assert "Removed" in message

    def test_add_existing_branch_and_new_branch_from_base(self, repo: Path) -> None:
        _git("branch", "existing", cwd=repo)
        assert worktree_add("existing", cwd=repo)[0] == 0
        existing = repo / ".worktrees" / "existing"
        assert _git("branch", "--show-current", cwd=existing) == "existing"

        code, message = worktree_add("from-base", base="main", cwd=repo)
        assert code == 0, message
        from_base = repo / ".worktrees" / "from-base"
        assert _git("branch", "--show-current", cwd=from_base) == "from-base"
        assert _git("merge-base", "--is-ancestor", "main", "from-base", cwd=repo) == ""

    def test_add_dry_run_has_no_filesystem_side_effects(self, repo: Path) -> None:
        code, message = worktree_add("feature", dry_run=True, cwd=repo)
        assert code == 0
        assert "ready" in message
        assert not (repo / ".worktrees").exists()
        assert not (repo / ".gitignore").exists()
        assert worktree_discover(repo)[1][0].is_main is True

    def test_failed_add_rolls_back_setup_files(self, repo: Path) -> None:
        original = b"tracked-entry\n"
        (repo / ".gitignore").write_bytes(original)
        code, _message = worktree_add(
            "feature", base="missing-ref", cwd=repo
        )
        assert code == 1
        assert (repo / ".gitignore").read_bytes() == original
        assert not (repo / ".worktrees").exists()

    def test_force_remove_requires_confirmation(self, repo: Path) -> None:
        assert worktree_add("feature", cwd=repo)[0] == 0
        target = repo / ".worktrees" / "feature"
        (target / "dirty.txt").write_text("dirty\n", encoding="utf-8")
        code, message = worktree_remove("feature", force=True, cwd=repo)
        assert code == 1
        assert "--confirm" in message
        assert target.exists()
        assert worktree_remove(
            "feature", force=True, confirm=True, cwd=repo
        )[0] == 0

    def test_directory_config_dry_run_and_clear(self, repo: Path) -> None:
        target = repo / "custom-worktrees"
        assert worktree_set_base_dir(str(target), repo, dry_run=True)[0] == 0
        assert not target.exists()
        assert subprocess.run(
            ["git", "config", "--get", "cortex.worktreeDir"], cwd=repo
        ).returncode != 0

        assert worktree_set_base_dir(str(target), cwd=repo)[0] == 0
        assert target.is_dir()
        assert worktree_clear_base_dir(repo, dry_run=True)[0] == 0
        assert _git("config", "--get", "cortex.worktreeDir", cwd=repo)
        assert worktree_clear_base_dir(cwd=repo)[0] == 0
