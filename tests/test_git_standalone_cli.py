"""Tests for the separately packaged git-fence command surface."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sysconfig
from pathlib import Path

import pytest

from git_fence.standalone_cli import build_parser, main
from git_fence.transaction import (
    acquire_transaction_lock,
    release_transaction_lock,
    resolve_active_index,
)


@pytest.mark.integration
def test_git_dispatch_reaches_installed_cli_help() -> None:
    scripts_directory = Path(sysconfig.get_path("scripts"))
    installed_cli = shutil.which("git-fence", path=str(scripts_directory))
    assert installed_cli is not None
    environment = os.environ.copy()
    environment["PATH"] = os.pathsep.join(
        [str(scripts_directory), environment.get("PATH", "")]
    )

    result = subprocess.run(
        ["git", "fence", "-h"],
        capture_output=True,
        check=False,
        env=environment,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "usage: git-fence" in result.stdout
    assert "Commit complete intended files" in result.stdout
    assert "Fetch under the shared transaction lock" in result.stdout
    assert "Run as if started in PATH" in result.stdout


@pytest.mark.integration
def test_git_dispatch_applies_crlf_diff_file_through_installed_cli(
    tmp_path: Path,
) -> None:
    scripts_directory = Path(sysconfig.get_path("scripts"))
    installed_cli = shutil.which("git-fence", path=str(scripts_directory))
    assert installed_cli is not None
    environment = os.environ.copy()
    environment["PATH"] = os.pathsep.join(
        [str(scripts_directory), environment.get("PATH", "")]
    )

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "config", "commit.gpgsign", "false"],
        cwd=tmp_path,
        check=True,
    )
    disabled_hooks = tmp_path / ".git" / "no-hooks"
    disabled_hooks.mkdir()
    subprocess.run(
        ["git", "config", "core.hooksPath", str(disabled_hooks)],
        cwd=tmp_path,
        check=True,
    )
    target = tmp_path / "file.txt"
    target.write_bytes(b"one\ntwo\n")
    subprocess.run(["git", "add", "file.txt"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=tmp_path, check=True)
    target.write_bytes(b"ONE\ntwo\n")
    diff = subprocess.run(
        ["git", "diff", "--binary", "--", "file.txt"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    ).stdout
    diff_path = tmp_path / "change.diff"
    diff_path.write_bytes(diff.replace(b"\n", b"\r\n"))

    result = subprocess.run(
        [
            "git",
            "fence",
            "patch",
            "fix: canonical cli patch",
            "file.txt",
            "--diff",
            str(diff_path),
        ],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        env=environment,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    committed = subprocess.run(
        ["git", "show", "HEAD:file.txt"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    ).stdout
    assert committed == b"ONE\ntwo\n"


@pytest.mark.unit
class TestStandaloneParser:
    def test_exposes_initial_command_set(self) -> None:
        parser = build_parser()
        action = next(
            item
            for item in parser._actions
            if item.__class__.__name__ == "_SubParsersAction"
        )
        assert set(action.choices) == {
            "skill",
            "completion",
            "doctor",
            "self-test",
            "status",
            "hunks",
            "commit",
            "patch",
            "push",
            "fetch",
            "merge",
            "resolve",
            "unstage",
            "cherry-pick",
            "revert",
            "restore",
            "sync",
            "rebase",
            "stash",
            "branch",
            "worktree",
            "lock",
        }

    def test_command_help_explains_arguments_safety_and_example(self) -> None:
        parser = build_parser()
        commands = next(
            item for item in parser._actions if getattr(item, "choices", None)
        )
        help_text = commands.choices["push"].format_help()

        assert "Remote name; defaults to the tracking remote" in help_text
        assert "Unconditional force is rejected" in help_text
        assert "git fence push --set-upstream origin feature/example" in help_text

    def test_stash_list_json_returns_structured_entries(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmp_path,
            check=True,
        )
        target = tmp_path / "file.txt"
        target.write_text("one\n", encoding="utf-8")
        subprocess.run(["git", "add", "file.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "initial"], cwd=tmp_path, check=True)
        target.write_text("two\n", encoding="utf-8")
        subprocess.run(["git", "stash", "push", "-qm", "wip"], cwd=tmp_path, check=True)
        monkeypatch.chdir(tmp_path)

        assert main(["stash", "list", "--json"]) == 0
        result = json.loads(capsys.readouterr().out)

        assert result["message"] == "Found 1 stash entry(s)"
        assert result["stashes"][0]["index"] == 0
        assert result["stashes"][0]["ref"] == "stash@{0}"
        assert result["stashes"][0]["oid"]
        assert result["stashes"][0]["subject"] == "On main: wip"

    def test_worktree_list_json_returns_structured_entries(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmp_path,
            check=True,
        )
        target = tmp_path / "file.txt"
        target.write_text("one\n", encoding="utf-8")
        subprocess.run(["git", "add", "file.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "initial"], cwd=tmp_path, check=True)
        monkeypatch.chdir(tmp_path)

        assert main(["worktree", "list", "--json"]) == 0
        result = json.loads(capsys.readouterr().out)

        assert result["message"] == "Found 1 worktree(s)"
        assert result["base_directory"] == str(tmp_path / ".worktrees")
        assert result["base_directory_source"] == "auto"
        assert result["worktrees"] == [
            {
                "branch": "main",
                "detached": False,
                "head": result["ending_head"],
                "is_main": True,
                "lock_reason": None,
                "locked": False,
                "path": str(tmp_path),
                "prunable": False,
                "prune_reason": None,
            }
        ]

    @pytest.mark.parametrize(
        ("arguments", "collection"),
        [
            (["stash", "list", "--json"], "stashes"),
            (["worktree", "list", "--json"], "worktrees"),
        ],
    )
    def test_collection_json_failure_remains_structured(
        self,
        arguments: list[str],
        collection: str,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.chdir(tmp_path)

        assert main(arguments) == 1
        result = json.loads(capsys.readouterr().out)

        assert result["outcome"] == "rejected"
        assert result["exit_code"] == 1
        assert result[collection] == []

    def test_status_json_uses_versioned_contract(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        monkeypatch.chdir(tmp_path)

        code = main(["status", "--json"])

        assert code == 0
        result = json.loads(capsys.readouterr().out)
        assert result["schema_version"] == 2
        assert result["repository_root"] == str(tmp_path)
        assert result["cleanup_complete"] is True

    def test_repo_option_runs_outside_repository(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        outside = tmp_path / "outside"
        outside.mkdir()
        monkeypatch.chdir(outside)

        code = main(["-C", str(repo), "status", "--json"])

        assert code == 0
        assert json.loads(capsys.readouterr().out)["repository_root"] == str(repo)

    def test_merge_dry_run_json_has_common_contract(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmp_path,
            check=True,
        )
        target = tmp_path / "file.txt"
        target.write_text("one\n", encoding="utf-8")
        subprocess.run(["git", "add", "file.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "initial"], cwd=tmp_path, check=True)
        subprocess.run(["git", "branch", "feature"], cwd=tmp_path, check=True)
        monkeypatch.chdir(tmp_path)

        code = main(["merge", "feature", "--dry-run", "--json"])

        assert code == 0
        result = json.loads(capsys.readouterr().out)
        assert result["schema_version"] == 1
        assert result["operation"] == "merge"
        assert result["outcome"] == "ready"
        assert result["starting_head"] == result["ending_head"]

    def test_no_ff_merge_dry_run_json_reports_exact_plan(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmp_path,
            check=True,
        )
        (tmp_path / "base.txt").write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "add", "base.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "switch", "-q", "-c", "feature"], cwd=tmp_path, check=True
        )
        (tmp_path / "feature.txt").write_text("feature\n", encoding="utf-8")
        subprocess.run(["git", "add", "feature.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "feature"], cwd=tmp_path, check=True)
        subprocess.run(["git", "switch", "-q", "main"], cwd=tmp_path, check=True)
        (tmp_path / "main.txt").write_text("main\n", encoding="utf-8")
        subprocess.run(["git", "add", "main.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "main"], cwd=tmp_path, check=True)
        starting_head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        monkeypatch.chdir(tmp_path)

        code = main(["merge", "feature", "--no-ff", "--dry-run", "--json"])

        assert code == 0
        result = json.loads(capsys.readouterr().out)
        assert result["schema_version"] == 1
        assert result["operation"] == "merge"
        assert result["outcome"] == "ready"
        assert result["ref"] == "feature"
        assert result["starting_head"] == starting_head
        assert result["target_head"]
        assert result["merge_base"]
        assert result["action"] == "merge_commit"
        assert result["merge_tree"]
        assert result["conflicts"] == []
        assert result["blockers"] == []
        assert result["cleanup_complete"] is True

    @pytest.mark.parametrize(
        "arguments",
        [
            ["merge"],
            ["merge", "feature", "--expect-tree", "0" * 40],
            ["merge", "feature", "--no-ff", "--dry-run", "--expect-tree", "0" * 40],
            ["merge", "feature", "--continue"],
            ["merge", "--continue", "--dry-run"],
            ["merge", "feature", "--abort"],
            ["merge", "feature", "--confirm"],
        ],
    )
    def test_merge_action_option_combinations_are_rejected(
        self,
        arguments: list[str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
        monkeypatch.chdir(tmp_path)

        assert main([*arguments, "--json"]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["outcome"] == "rejected"

    def test_no_ff_conflict_json_reports_native_recovery_state(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmp_path,
            check=True,
        )
        target = tmp_path / "shared.txt"
        target.write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "add", "shared.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "switch", "-q", "-c", "feature"], cwd=tmp_path, check=True
        )
        target.write_text("feature\n", encoding="utf-8")
        subprocess.run(["git", "commit", "-qam", "feature"], cwd=tmp_path, check=True)
        subprocess.run(["git", "switch", "-q", "main"], cwd=tmp_path, check=True)
        target.write_text("main\n", encoding="utf-8")
        subprocess.run(["git", "commit", "-qam", "main"], cwd=tmp_path, check=True)
        starting_head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        monkeypatch.chdir(tmp_path)

        code = main(["merge", "feature", "--no-ff", "--json"])

        assert code == 1
        result = json.loads(capsys.readouterr().out)
        assert result["operation"] == "merge"
        assert result["outcome"] == "attention_required"
        assert result["starting_head"] == starting_head
        assert result["ending_head"] == starting_head
        assert result["unfinished_operation"] == "merge"
        assert result["recovery_action"] == "resolve and continue, or abort"
        assert main(["merge", "--abort", "--confirm"]) == 0

    def test_rebase_dry_run_json_reports_plan(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmp_path,
            check=True,
        )
        target = tmp_path / "file.txt"
        target.write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "add", "file.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "switch", "-q", "-c", "feature"], cwd=tmp_path, check=True
        )
        target.write_text("feature\n", encoding="utf-8")
        subprocess.run(["git", "commit", "-qam", "feature"], cwd=tmp_path, check=True)
        subprocess.run(["git", "switch", "-q", "main"], cwd=tmp_path, check=True)
        other = tmp_path / "main.txt"
        other.write_text("main\n", encoding="utf-8")
        subprocess.run(["git", "add", "main.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "main"], cwd=tmp_path, check=True)
        subprocess.run(["git", "switch", "-q", "feature"], cwd=tmp_path, check=True)
        starting_head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        monkeypatch.chdir(tmp_path)

        code = main(["rebase", "main", "--dry-run", "--json"])

        assert code == 0
        result = json.loads(capsys.readouterr().out)
        assert result["operation"] == "rebase"
        assert result["outcome"] == "ready"
        assert result["action"] == "rewrite"
        assert len(result["commits_to_replay"]) == 1
        assert result["starting_head"] == starting_head
        assert (
            subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=tmp_path,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            == starting_head
        )

    def test_rebase_conflict_json_reports_recovery_state(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmp_path,
            check=True,
        )
        target = tmp_path / "file.txt"
        target.write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "add", "file.txt"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "switch", "-q", "-c", "feature"], cwd=tmp_path, check=True
        )
        target.write_text("feature\n", encoding="utf-8")
        subprocess.run(["git", "commit", "-qam", "feature"], cwd=tmp_path, check=True)
        subprocess.run(["git", "switch", "-q", "main"], cwd=tmp_path, check=True)
        target.write_text("main\n", encoding="utf-8")
        subprocess.run(["git", "commit", "-qam", "main"], cwd=tmp_path, check=True)
        subprocess.run(["git", "switch", "-q", "feature"], cwd=tmp_path, check=True)
        monkeypatch.chdir(tmp_path)

        code = main(["rebase", "main", "--json"])

        assert code == 1
        result = json.loads(capsys.readouterr().out)
        assert result["outcome"] == "attention_required"
        assert result["cleanup_complete"] is False
        assert result["unfinished_operation"].startswith("rebase")
        assert result["recovery_action"] == "resolve and continue, or abort"

        assert main(["rebase", "--abort", "--confirm"]) == 0
        capsys.readouterr()

    def test_json_error_remains_machine_readable(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.chdir(tmp_path)
        code = main(["status", "--json"])
        assert code == 1
        result = json.loads(capsys.readouterr().out)
        assert result["outcome"] == "rejected"
        assert result["exit_code"] == 1

    def test_lock_break_dry_run_rejects_live_owner(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        active_index, error = resolve_active_index(tmp_path)
        assert error is None and active_index is not None
        lock, lock_error = acquire_transaction_lock(
            repo_root=tmp_path, active_index=active_index
        )
        assert lock_error is None and lock is not None
        monkeypatch.chdir(tmp_path)
        try:
            code = main(["lock", "break", "--dry-run", "--json"])
        finally:
            release_transaction_lock(lock)

        assert code == 1
        result = json.loads(capsys.readouterr().out)
        assert result["outcome"] == "rejected"
        assert "not confirmed dead" in result["message"]

    def test_commit_dry_run_does_not_create_commit(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        target = tmp_path / "new.txt"
        target.write_text("new\n", encoding="utf-8")
        monkeypatch.chdir(tmp_path)

        code = main(["commit", "feat: new", "new.txt", "--dry-run", "--json"])

        assert code == 0
        result = json.loads(capsys.readouterr().out)
        assert result["outcome"] == "ready"
        head = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=tmp_path,
            capture_output=True,
        )
        assert head.returncode != 0

    def test_commit_json_reports_transaction_outcome(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmp_path,
            check=True,
        )
        target = tmp_path / "new.txt"
        target.write_text("new\n", encoding="utf-8")
        monkeypatch.chdir(tmp_path)

        code = main(["commit", "feat: new", "new.txt", "--json"])

        assert code == 0
        result = json.loads(capsys.readouterr().out)
        assert result["schema_version"] == 1
        assert result["outcome"] == "committed"
        assert result["starting_head"] == ""
        assert result["ending_head"]
        assert (
            result["committed_tree"]
            == subprocess.run(
                ["git", "rev-parse", "HEAD^{tree}"],
                cwd=tmp_path,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
        )
        assert result["cleanup_complete"] is True
