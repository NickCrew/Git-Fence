"""Real-Git contracts for content-bound hunk discovery and selection."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from git_fence.hunks import git_hunks
from git_fence.standalone_cli import main


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _content(first: str = "line-01", last: str = "line-15") -> str:
    lines = [f"line-{number:02d}" for number in range(1, 16)]
    lines[0] = first
    lines[-1] = last
    return "\n".join(lines) + "\n"


def _repo(path: Path) -> Path:
    _git("init", "-q", "-b", "main", cwd=path)
    _git("config", "user.name", "Test User", cwd=path)
    _git("config", "user.email", "test@example.com", cwd=path)
    _git("config", "commit.gpgsign", "false", cwd=path)
    (path / "file.txt").write_text(_content(), encoding="utf-8")
    _git("add", "file.txt", cwd=path)
    _git("commit", "-qm", "initial", cwd=path)
    return path


@pytest.mark.integration
class TestGitHunks:
    def test_json_lists_content_bound_hunks_without_content(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        first_secret = "FIRST_SECRET_104"
        last_secret = "LAST_SECRET_209"
        (repo / "file.txt").write_text(
            _content(first_secret, last_secret), encoding="utf-8"
        )
        monkeypatch.chdir(repo)

        assert main(["hunks", "file.txt", "--json"]) == 0
        captured = capsys.readouterr()
        inventory = json.loads(captured.out)

        assert inventory["outcome"] == "ready"
        assert inventory["content_included"] is False
        assert len(inventory["hunks"]) == 2
        assert all(len(item["id"]) == 64 for item in inventory["hunks"])
        assert all(len(item["short_id"]) == 12 for item in inventory["hunks"])
        assert first_secret not in captured.out + captured.err
        assert last_secret not in captured.out + captured.err

    def test_show_diff_can_limit_content_to_one_hunk(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        first_secret = "FIRST_SECRET_314"
        last_secret = "LAST_SECRET_628"
        (repo / "file.txt").write_text(
            _content(first_secret, last_secret), encoding="utf-8"
        )
        code, inventory = git_hunks(["file.txt"], cwd=repo)
        assert code == 0
        first_id = inventory["hunks"][0]["short_id"]
        monkeypatch.chdir(repo)

        assert main(["hunks", "file.txt", "--hunk", first_id, "--show-diff"]) == 0
        captured = capsys.readouterr()

        assert first_secret in captured.out
        assert last_secret not in captured.out + captured.err
        assert "may expose secrets" in captured.err

    def test_patch_by_hunk_commits_only_selected_change(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        (repo / "file.txt").write_text(
            _content("FIRST", "LAST"), encoding="utf-8"
        )
        code, inventory = git_hunks(["file.txt"], cwd=repo)
        assert code == 0
        first_id = inventory["hunks"][0]["id"]
        monkeypatch.chdir(repo)

        assert main(
            [
                "patch",
                "fix: first hunk",
                "file.txt",
                "--hunk",
                first_id,
                "--dry-run",
                "--json",
            ]
        ) == 0
        preview = json.loads(capsys.readouterr().out)
        assert main(
            [
                "patch",
                "fix: first hunk",
                "file.txt",
                "--hunk",
                first_id,
                "--expect-tree",
                preview["prepared_tree"],
            ]
        ) == 0
        capsys.readouterr()

        committed = _git("show", "HEAD:file.txt", cwd=repo)
        assert committed.splitlines()[0] == "FIRST"
        assert committed.splitlines()[-1] == "line-15"
        worktree = (repo / "file.txt").read_text(encoding="utf-8")
        assert worktree.splitlines()[0] == "FIRST"
        assert worktree.splitlines()[-1] == "LAST"

    def test_stale_hunk_id_is_rejected_without_commit(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        (repo / "file.txt").write_text(
            _content("FIRST", "LAST"), encoding="utf-8"
        )
        code, inventory = git_hunks(["file.txt"], cwd=repo)
        assert code == 0
        stale_id = inventory["hunks"][0]["id"]
        starting_head = _git("rev-parse", "HEAD", cwd=repo)
        (repo / "file.txt").write_text(
            _content("CHANGED_AGAIN", "LAST"), encoding="utf-8"
        )
        monkeypatch.chdir(repo)

        assert main(
            ["patch", "fix: stale", "file.txt", "--hunk", stale_id]
        ) == 1
        captured = capsys.readouterr()

        assert "does not match the current diff" in captured.err
        assert _git("rev-parse", "HEAD", cwd=repo) == starting_head

    def test_reverse_selector_order_produces_valid_patch(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        (repo / "file.txt").write_text(
            _content("FIRST", "LAST"), encoding="utf-8"
        )
        code, inventory = git_hunks(["file.txt"], cwd=repo)
        assert code == 0
        first, second = inventory["hunks"]
        monkeypatch.chdir(repo)

        assert main(
            [
                "patch",
                "fix: both hunks",
                "file.txt",
                "--hunk",
                second["short_id"],
                "--hunk",
                first["short_id"],
            ]
        ) == 0
        capsys.readouterr()

        committed = _git("show", "HEAD:file.txt", cwd=repo)
        assert committed.splitlines()[0] == "FIRST"
        assert committed.splitlines()[-1] == "LAST"

    def test_binary_changes_are_counted_but_not_selectable(
        self, tmp_path: Path
    ) -> None:
        repo = _repo(tmp_path)
        binary = repo / "asset.bin"
        binary.write_bytes(b"\x00\x01\x02")
        _git("add", "asset.bin", cwd=repo)
        _git("commit", "-qm", "binary", cwd=repo)
        binary.write_bytes(b"\x00\x04\x05")

        code, inventory = git_hunks(["asset.bin"], cwd=repo)

        assert code == 0
        assert inventory["hunks"] == []
        assert inventory["binary_file_count"] == 1

    def test_quoted_path_hunk_can_be_selected_and_committed(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        target = repo / "space name.txt"
        target.write_text("before\n", encoding="utf-8")
        _git("add", "space name.txt", cwd=repo)
        _git("commit", "-qm", "space path", cwd=repo)
        target.write_text("after\n", encoding="utf-8")
        code, inventory = git_hunks(["space name.txt"], cwd=repo)
        assert code == 0
        assert inventory["hunks"][0]["path"] == "space name.txt"
        monkeypatch.chdir(repo)

        assert main(
            [
                "patch",
                "fix: quoted path",
                "space name.txt",
                "--hunk",
                inventory["hunks"][0]["short_id"],
            ]
        ) == 0
        capsys.readouterr()

        assert _git("show", "HEAD:space name.txt", cwd=repo) == "after"
