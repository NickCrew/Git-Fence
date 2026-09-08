"""Real-Git tests for guarded stash operations."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from git_atomic.stash import (
    git_stash_apply,
    git_stash_drop,
    git_stash_list,
    git_stash_save,
)
from git_atomic.safety import mutation_preflight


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
class TestGitStash:
    def test_save_list_apply_and_drop(self, repo: Path) -> None:
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        code, _message = git_stash_save("wip", cwd=repo)
        assert code == 0
        assert (repo / "file.txt").read_text(encoding="utf-8") == "one\n"
        assert "wip" in git_stash_list(cwd=repo)[1]

        assert git_stash_apply(0, cwd=repo)[0] == 0
        assert (repo / "file.txt").read_text(encoding="utf-8") == "two\n"
        _git("reset", "--hard", "-q", cwd=repo)

        assert git_stash_drop(0, cwd=repo)[0] == 1
        assert git_stash_drop(0, confirm=True, cwd=repo)[0] == 0
        assert git_stash_list(cwd=repo)[1] == "No stash entries"

    def test_save_dry_run_and_no_changes(self, repo: Path) -> None:
        assert git_stash_save(dry_run=True, cwd=repo) == (
            0,
            "No local changes to stash",
        )
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        code, message = git_stash_save(dry_run=True, cwd=repo)
        assert code == 0
        assert "ready" in message
        assert git_stash_list(cwd=repo)[1] == "No stash entries"

    def test_apply_and_drop_dry_runs_are_read_only(self, repo: Path) -> None:
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        assert git_stash_save(cwd=repo)[0] == 0
        assert git_stash_apply(0, dry_run=True, cwd=repo)[0] == 0
        assert (repo / "file.txt").read_text(encoding="utf-8") == "one\n"
        assert git_stash_drop(0, dry_run=True, cwd=repo)[0] == 0
        assert "stash@{0}" in git_stash_list(cwd=repo)[1]

    def test_missing_and_negative_indexes_are_rejected(self, repo: Path) -> None:
        assert git_stash_apply(-1, cwd=repo)[0] == 1
        assert git_stash_apply(0, cwd=repo)[0] == 1
        assert git_stash_drop(-1, confirm=True, cwd=repo)[0] == 1

    def test_apply_conflict_preserves_stash_and_blocks_further_mutation(
        self, repo: Path
    ) -> None:
        (repo / "file.txt").write_text("stash\n", encoding="utf-8")
        assert git_stash_save("conflict", cwd=repo)[0] == 0
        (repo / "file.txt").write_text("head\n", encoding="utf-8")
        _git("add", "file.txt", cwd=repo)
        _git("commit", "-qm", "head", cwd=repo)

        code, message = git_stash_apply(0, cwd=repo)

        assert code == 1
        assert "conflict" in message.lower()
        assert "stash@{0}" in git_stash_list(cwd=repo)[1]
        code, state = mutation_preflight(repo)
        assert code == 1
        assert "unmerged paths are present" in state["blockers"]
