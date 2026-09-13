"""Real-Git contracts for exact isolated-index previews."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import git_atomic.diagnostics as diagnostics_module
from git_atomic.diagnostics import transaction_diff_preview
from git_atomic.standalone_cli import main


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _repo(path: Path) -> Path:
    _git("init", "-q", "-b", "main", cwd=path)
    _git("config", "user.name", "Test User", cwd=path)
    _git("config", "user.email", "test@example.com", cwd=path)
    _git("config", "commit.gpgsign", "false", cwd=path)
    _git("config", "core.autocrlf", "false", cwd=path)
    (path / "intended.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (path / "unrelated.txt").write_text("safe\n", encoding="utf-8")
    _git("add", "intended.txt", "unrelated.txt", cwd=path)
    _git("commit", "-qm", "initial", cwd=path)
    return path


@pytest.mark.integration
class TestExactPreview:
    def test_commit_json_is_content_safe_and_matches_committed_tree(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        secret = "PREVIEW_SECRET_84021"
        (repo / "intended.txt").write_text(f"one\n{secret}\nthree\n", encoding="utf-8")
        monkeypatch.chdir(repo)

        assert main(["commit", "fix: intended", "intended.txt", "--dry-run", "--json"]) == 0
        captured = capsys.readouterr()
        preview = json.loads(captured.out)

        assert preview["outcome"] == "ready"
        assert preview["content_included"] is False
        assert preview["changed_file_count"] == 1
        assert preview["diff_byte_count"] > 0
        assert secret not in captured.out
        assert secret not in captured.err
        assert len(preview["diff_sha256"]) == 64

        assert main(
            [
                "commit",
                "fix: intended",
                "intended.txt",
                "--expect-tree",
                preview["prepared_tree"],
            ]
        ) == 0
        capsys.readouterr()
        assert _git("rev-parse", "HEAD^{tree}", cwd=repo) == preview["prepared_tree"]

    def test_show_diff_is_explicit_and_excludes_unrelated_content(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        intended_secret = "INTENDED_SECRET_191"
        unrelated_secret = "UNRELATED_SECRET_922"
        (repo / "intended.txt").write_text(
            f"one\n{intended_secret}\nthree\n", encoding="utf-8"
        )
        (repo / "unrelated.txt").write_text(
            f"safe\n{unrelated_secret}\n", encoding="utf-8"
        )
        _git("add", "unrelated.txt", cwd=repo)
        head_before = _git("rev-parse", "HEAD", cwd=repo)
        index_before = (repo / ".git" / "index").read_bytes()
        monkeypatch.chdir(repo)

        assert main(
            ["commit", "fix: intended", "intended.txt", "--dry-run", "--show-diff"]
        ) == 0
        captured = capsys.readouterr()

        assert intended_secret in captured.out
        assert unrelated_secret not in captured.out + captured.err
        assert "may expose secrets" in captured.err
        assert _git("rev-parse", "HEAD", cwd=repo) == head_before
        assert (repo / ".git" / "index").read_bytes() == index_before

    def test_expect_tree_rejects_content_drift_without_committing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        (repo / "intended.txt").write_text("changed once\n", encoding="utf-8")
        monkeypatch.chdir(repo)
        assert main(["commit", "fix: intended", "intended.txt", "--dry-run", "--json"]) == 0
        preview = json.loads(capsys.readouterr().out)
        head_before = _git("rev-parse", "HEAD", cwd=repo)
        (repo / "intended.txt").write_text("changed twice\n", encoding="utf-8")

        assert main(
            [
                "commit",
                "fix: intended",
                "intended.txt",
                "--expect-tree",
                preview["prepared_tree"],
            ]
        ) == 1
        captured = capsys.readouterr()
        assert "does not match --expect-tree" in captured.err
        assert _git("rev-parse", "HEAD", cwd=repo) == head_before

    def test_patch_preview_tree_matches_commit_and_leaves_other_hunk(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        target = repo / "intended.txt"
        target.write_text("ONE\ntwo\nTHREE\n", encoding="utf-8")
        patch = repo / "first.diff"
        patch.write_text(
            "diff --git a/intended.txt b/intended.txt\n"
            "--- a/intended.txt\n"
            "+++ b/intended.txt\n"
            "@@ -1,2 +1,2 @@\n"
            "-one\n"
            "+ONE\n"
            " two\n",
            encoding="utf-8",
        )
        monkeypatch.chdir(repo)

        diff_content = patch.read_text(encoding="utf-8")
        preview_code, api_preview, preview_diff = transaction_diff_preview(
            "patch",
            ["intended.txt"],
            repo_root=repo,
            cwd=repo,
            diff_content=diff_content,
        )
        assert preview_code == 0

        assert main(
            [
                "patch",
                "fix: first hunk",
                "intended.txt",
                "--diff",
                str(patch),
                "--dry-run",
                "--json",
            ]
        ) == 0
        preview = json.loads(capsys.readouterr().out)
        assert main(
            [
                "patch",
                "fix: first hunk",
                "intended.txt",
                "--diff",
                str(patch),
                "--expect-tree",
                preview["prepared_tree"],
            ]
        ) == 0
        capsys.readouterr()

        assert _git("rev-parse", "HEAD^{tree}", cwd=repo) == preview["prepared_tree"]
        assert api_preview["prepared_tree"] == preview["prepared_tree"]
        published_diff = subprocess.run(
            [
                "git",
                "--no-pager",
                "show",
                "--format=",
                "--binary",
                "--full-index",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                "HEAD",
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        assert preview_diff == published_diff
        assert _git("show", "HEAD:intended.txt", cwd=repo) == "ONE\ntwo\nthree"
        assert target.read_text(encoding="utf-8") == "ONE\ntwo\nTHREE\n"

    def test_show_diff_limit_fails_without_partial_content(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        secret = "OVER_LIMIT_SECRET"
        (repo / "intended.txt").write_text(
            secret + ("x" * 2_000_000) + "\n", encoding="utf-8"
        )
        monkeypatch.setattr(diagnostics_module, "PREVIEW_DIFF_LIMIT_BYTES", 32)
        monkeypatch.chdir(repo)

        assert main(
            ["commit", "fix: intended", "intended.txt", "--dry-run", "--show-diff"]
        ) == 1
        captured = capsys.readouterr()
        assert secret not in captured.out + captured.err
        assert "exceeds the fixed output limit" in captured.err

    def test_show_diff_requires_dry_run(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = _repo(tmp_path)
        (repo / "intended.txt").write_text("changed\n", encoding="utf-8")
        monkeypatch.chdir(repo)

        assert main(["commit", "fix: intended", "intended.txt", "--show-diff"]) == 1
        assert "requires --dry-run" in capsys.readouterr().err

    def test_cleanup_failure_rejects_and_withholds_diff(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        repo = _repo(tmp_path)
        (repo / "intended.txt").write_text("changed\n", encoding="utf-8")
        monkeypatch.setattr(
            diagnostics_module,
            "cleanup_temp_index_checked",
            lambda _path: "injected cleanup failure",
        )

        code, result, diff = transaction_diff_preview(
            "commit", ["intended.txt"], repo_root=repo, cwd=repo
        )

        assert code == 1
        assert diff == b""
        assert result["cleanup_complete"] is False
        assert "injected cleanup failure" in result["blockers"]

    def test_patch_preview_interrupt_cleans_secret_patch_and_index(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        repo = _repo(tmp_path)
        target = repo / "intended.txt"
        target.write_text("changed\n", encoding="utf-8")
        diff_content = _git("diff", "--", "intended.txt", cwd=repo)
        created: list[Path] = []
        named_temp_file = diagnostics_module.tempfile.NamedTemporaryFile

        def tracking_temp_file(*args: object, **kwargs: object):
            handle = named_temp_file(*args, **kwargs)
            created.append(Path(handle.name))
            return handle

        def interrupt(*args: object, **kwargs: object):
            raise KeyboardInterrupt

        monkeypatch.setattr(
            diagnostics_module.tempfile, "NamedTemporaryFile", tracking_temp_file
        )
        monkeypatch.setattr(diagnostics_module, "_preview_diff", interrupt)

        with pytest.raises(KeyboardInterrupt):
            transaction_diff_preview(
                "patch",
                ["intended.txt"],
                repo_root=repo,
                cwd=repo,
                diff_content=diff_content,
            )

        assert created
        assert all(not path.exists() for path in created)
        assert not list((repo / ".git").glob("index.cortex-*"))

    def test_preview_bytes_equal_published_commit_diff(
        self,
        tmp_path: Path,
    ) -> None:
        repo = _repo(tmp_path)
        (repo / "intended.txt").write_bytes(b"changed\x00binary\n")

        code, preview, diff = transaction_diff_preview(
            "commit", ["intended.txt"], repo_root=repo, cwd=repo
        )
        assert code == 0
        assert preview["binary_file_count"] == 1
        assert main(
            [
                "-C",
                str(repo),
                "commit",
                "fix: binary",
                "intended.txt",
                "--expect-tree",
                preview["prepared_tree"],
            ]
        ) == 0
        expected = subprocess.run(
            [
                "git",
                "--no-pager",
                "show",
                "--format=",
                "--binary",
                "--full-index",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                "HEAD",
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        assert diff == expected

    @pytest.mark.parametrize(
        ("message", "path", "expected"),
        [
            ("", "intended.txt", "Commit message must not be empty"),
            ("fix: missing", "missing.txt", "File not found: missing.txt"),
        ],
    )
    def test_dry_run_uses_execution_input_validation(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        message: str,
        path: str,
        expected: str,
    ) -> None:
        repo = _repo(tmp_path)
        monkeypatch.chdir(repo)

        assert main(["commit", message, path, "--dry-run", "--json"]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["outcome"] == "rejected"
        assert expected in result["message"]

    def test_show_diff_and_json_are_mutually_exclusive(self) -> None:
        with pytest.raises(SystemExit) as raised:
            main(
                [
                    "commit",
                    "fix: intended",
                    "intended.txt",
                    "--dry-run",
                    "--show-diff",
                    "--json",
                ]
            )
        assert raised.value.code == 2
