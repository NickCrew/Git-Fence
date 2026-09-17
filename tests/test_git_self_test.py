"""Real-command integration tests for the isolated self-test harness."""

from __future__ import annotations

import importlib.metadata
import json
import os
import shutil
import stat
import subprocess
import sysconfig
from pathlib import Path

import pytest

import git_fence.self_test as self_test_module
from git_fence.self_test import SELF_TEST_CHECK_IDS, self_test_report
from git_fence.standalone_cli import main


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _caller_state(repo: Path) -> dict[str, object]:
    files = {}
    for path in sorted(item for item in repo.rglob("*") if item.is_file()):
        files[str(path.relative_to(repo))] = (path.stat().st_mode, path.read_bytes())
    return {
        "head": _git("rev-parse", "HEAD", cwd=repo),
        "refs": _git("show-ref", cwd=repo),
        "status": subprocess.run(
            ["git", "status", "--porcelain=v1", "-z"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout,
        "files": files,
    }


@pytest.mark.unit
def test_remove_sandbox_deletes_read_only_file(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    read_only = sandbox / "read-only-object"
    read_only.write_bytes(b"git object")
    read_only.chmod(stat.S_IREAD)

    try:
        self_test_module._remove_sandbox(sandbox)
    finally:
        if read_only.exists():
            read_only.chmod(read_only.stat().st_mode | stat.S_IWRITE)

    assert not sandbox.exists()


@pytest.mark.unit
def test_windows_permission_retry_makes_path_writable_and_retries_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "read-only-object"
    target.write_bytes(b"git object")
    target.chmod(stat.S_IREAD)
    calls = []

    def remove(path: str) -> None:
        calls.append(path)
        assert Path(path).stat().st_mode & stat.S_IWRITE
        Path(path).unlink()

    monkeypatch.setattr(self_test_module, "_WINDOWS", True)
    error = PermissionError("read-only object")

    self_test_module._retry_readonly_removal(
        remove,
        str(target),
        (PermissionError, error, None),
    )

    assert calls == [str(target)]
    assert not target.exists()


@pytest.mark.unit
def test_permission_retry_propagates_other_errors_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "object"
    target.write_bytes(b"git object")
    calls = []

    def remove(path: str) -> None:
        calls.append(path)

    monkeypatch.setattr(self_test_module, "_WINDOWS", True)
    error = OSError("unexpected cleanup failure")

    with pytest.raises(OSError) as caught:
        self_test_module._retry_readonly_removal(
            remove,
            str(target),
            (OSError, error, None),
        )

    assert caught.value is error
    assert calls == []
    assert target.exists()


@pytest.mark.unit
def test_permission_retry_propagates_a_second_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "read-only-object"
    target.write_bytes(b"git object")
    target.chmod(stat.S_IREAD)
    retry_error = PermissionError("still denied")

    def reject(_path: str) -> None:
        raise retry_error

    monkeypatch.setattr(self_test_module, "_WINDOWS", True)

    with pytest.raises(PermissionError) as caught:
        self_test_module._retry_readonly_removal(
            reject,
            str(target),
            (PermissionError, PermissionError("read-only object"), None),
        )

    assert caught.value is retry_error


@pytest.mark.unit
def test_cleanup_retry_failure_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox = tmp_path / "git-fence-self-test-cleanup-failure"
    real_remove = self_test_module._remove_sandbox
    cleanup_error = PermissionError("still denied")

    def reject_cleanup(_sandbox: Path) -> None:
        raise cleanup_error

    monkeypatch.setattr(
        self_test_module.tempfile,
        "mkdtemp",
        lambda **_kwargs: str(sandbox.mkdir() or sandbox),
    )
    monkeypatch.setattr(self_test_module, "_remove_sandbox", reject_cleanup)

    try:
        code, report = self_test_report(
            version=importlib.metadata.version("git-fence")
        )
    finally:
        if sandbox.exists():
            real_remove(sandbox)

    checks = {item["id"]: item for item in report["checks"]}
    assert code == 1
    assert report["sandbox_removed"] is False
    assert checks["sandbox.cleanup"]["status"] == "failure"
    assert checks["sandbox.cleanup"]["detail"] == str(cleanup_error)


@pytest.fixture
def caller_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "caller"
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("config", "user.name", "Caller User", cwd=repo)
    _git("config", "user.email", "caller@example.com", cwd=repo)
    (repo / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    _git("add", "tracked.txt", cwd=repo)
    _git("commit", "-qm", "caller base", cwd=repo)
    (repo / "staged.txt").write_text("caller staged\n", encoding="utf-8")
    _git("add", "staged.txt", cwd=repo)
    (repo / "tracked.txt").write_text("caller dirty\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("caller untracked\n", encoding="utf-8")
    return repo


@pytest.mark.integration
def test_installed_self_test_passes_without_touching_caller_repository(
    caller_repo: Path, tmp_path: Path
) -> None:
    scripts_directory = Path(sysconfig.get_path("scripts"))
    assert shutil.which("git-fence", path=str(scripts_directory)) is not None
    hostile_home = tmp_path / "hostile-home"
    hostile_home.mkdir()
    hostile_hooks = tmp_path / "hostile-hooks"
    hostile_hooks.mkdir()
    hook_marker = tmp_path / "hook-ran"
    pre_commit = hostile_hooks / "pre-commit"
    pre_commit.write_text(
        f"#!/bin/sh\nprintf invoked > '{hook_marker}'\nexit 1\n",
        encoding="utf-8",
    )
    pre_commit.chmod(0o755)
    hostile_config = hostile_home / ".gitconfig"
    hostile_config.write_text(
        "[commit]\n\tgpgSign = true\n[user]\n\tuseConfigOnly = true\n",
        encoding="utf-8",
    )
    environment = os.environ.copy()
    environment["PATH"] = os.pathsep.join(
        [str(scripts_directory), environment.get("PATH", "")]
    )
    environment["HOME"] = str(hostile_home)
    environment["GIT_CONFIG_GLOBAL"] = str(hostile_config)
    environment["GIT_CONFIG_COUNT"] = "1"
    environment["GIT_CONFIG_KEY_0"] = "core.hooksPath"
    environment["GIT_CONFIG_VALUE_0"] = str(hostile_hooks)
    environment["GIT_DIR"] = str(caller_repo / ".git")
    environment["GIT_WORK_TREE"] = str(caller_repo)
    environment["GIT_INDEX_FILE"] = str(caller_repo / ".git" / "index")
    environment["GIT_EDITOR"] = "false"
    before = _caller_state(caller_repo)
    hostile_before = hostile_config.read_bytes()

    result = subprocess.run(
        ["git", "fence", "self-test", "--json"],
        cwd=caller_repo,
        capture_output=True,
        check=False,
        env=environment,
        text=True,
        timeout=90,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["schema_version"] == 2
    assert report["operation"] == "self-test"
    assert report["outcome"] == "passed"
    assert report["exit_code"] == 0
    assert report["sandbox_removed"] is True
    assert [check["id"] for check in report["checks"]] == list(
        SELF_TEST_CHECK_IDS
    )
    assert all(check["status"] == "pass" for check in report["checks"])
    assert all("git-fence-self-test" not in check["detail"] for check in report["checks"])
    assert _caller_state(caller_repo) == before
    assert hostile_config.read_bytes() == hostile_before
    assert not hook_marker.exists()


@pytest.mark.integration
def test_self_test_human_output_reports_each_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    scripts_directory = Path(sysconfig.get_path("scripts"))
    monkeypatch.setenv(
        "PATH",
        os.pathsep.join([str(scripts_directory), os.environ.get("PATH", "")]),
    )
    monkeypatch.chdir(tmp_path)

    code = main(["self-test"])

    assert code == 0
    output = capsys.readouterr().out
    for check_id in SELF_TEST_CHECK_IDS:
        assert f"PASS    {check_id}:" in output
    assert "Self-test passed" in output


@pytest.mark.unit
def test_failure_skips_dependent_checks_sanitizes_path_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox = tmp_path / "git-fence-self-test-secret"
    real_run = self_test_module._run_command

    def fail_commit_preview(*args: object, **kwargs: object):
        command = args[0]
        if isinstance(command, list) and "--dry-run" in command and "commit" in command:
            return 1, "", f"failure in {sandbox}"
        return real_run(*args, **kwargs)

    monkeypatch.setattr(
        self_test_module.tempfile,
        "mkdtemp",
        lambda **_kwargs: str(sandbox.mkdir() or sandbox),
    )
    monkeypatch.setattr(self_test_module, "_run_command", fail_commit_preview)

    code, report = self_test_report(version=importlib.metadata.version("git-fence"))

    assert code == 1
    checks = {item["id"]: item for item in report["checks"]}
    assert checks["commit.preview"]["status"] == "failure", json.dumps(
        report, indent=2
    )
    assert str(sandbox) not in checks["commit.preview"]["detail"]
    assert checks["commit.execute"]["status"] == "skipped"
    assert checks["sandbox.cleanup"]["status"] == "pass"
    assert report["sandbox_removed"] is True
    assert not sandbox.exists()
