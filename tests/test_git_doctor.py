"""Contracts for read-only environment diagnostics."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import git_atomic.doctor as doctor_module
from git_atomic.doctor import doctor_report
from git_atomic.standalone_cli import main
from git_atomic.transaction import cortex_lock_path, resolve_active_index


def _repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=path, check=True
    )
    subprocess.run(
        ["git", "commit", "--allow-empty", "-qm", "initial"], cwd=path, check=True
    )
    return path


def _check_map(report: dict[str, object]) -> dict[str, dict[str, str]]:
    checks = report["checks"]
    assert isinstance(checks, list)
    return {item["id"]: item for item in checks}


@pytest.mark.unit
class TestDoctorReport:
    def test_outside_repository_reports_runtime_and_stable_skips(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(doctor_module.shutil, "which", lambda _name: "/usr/bin/git")

        def fake_git(args: list[str], _cwd: Path, *, env: dict[str, str]):
            assert env == {"GIT_OPTIONAL_LOCKS": "0"}
            if args == ["--version"]:
                return 0, "git version 2.50.0\n", ""
            return 0, "git-atomic 0.6.0\n", ""

        monkeypatch.setattr(doctor_module, "run_git", fake_git)
        monkeypatch.setattr(
            doctor_module,
            "resolve_repo_root",
            lambda _cwd: (None, "not a repository"),
        )

        code, report = doctor_report(cwd=tmp_path, version="0.6.0")

        assert code == 0
        assert report["schema_version"] == 1
        assert report["operation"] == "doctor"
        assert report["outcome"] == "healthy"
        assert report["exit_code"] == code
        checks = _check_map(report)
        assert checks["runtime.git"]["status"] == "pass"
        assert checks["dispatch.git_atomic"]["status"] == "pass"
        assert checks["repository.discovery"]["status"] == "skipped"
        assert checks["repository.recovery"]["status"] == "skipped"

    def test_missing_git_fails_with_actionable_result(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(doctor_module.shutil, "which", lambda _name: None)

        code, report = doctor_report(cwd=tmp_path, version="0.6.0")

        assert code == 1
        assert report["outcome"] == "attention_required"
        assert report["recommended_action"] == "git --version"
        checks = _check_map(report)
        assert checks["runtime.git"]["status"] == "failure"
        assert checks["dispatch.git_atomic"]["status"] == "skipped"

    def test_dispatch_version_mismatch_is_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(doctor_module.shutil, "which", lambda _name: "/usr/bin/git")
        monkeypatch.setattr(
            doctor_module,
            "run_git",
            lambda args, _cwd, *, env: (
                (0, "git version 2.50.0\n", "")
                if args == ["--version"]
                else (0, "git-atomic 0.5.0\n", "")
            ),
        )
        monkeypatch.setattr(
            doctor_module,
            "resolve_repo_root",
            lambda _cwd: (None, "not a repository"),
        )

        code, report = doctor_report(cwd=tmp_path, version="0.6.0")

        assert code == 1
        assert report["outcome"] == "attention_required"
        assert _check_map(report)["dispatch.git_atomic"]["status"] == "failure"

    def test_unsupported_python_is_a_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(doctor_module, "_python_version", lambda: (3, 8, 20))
        monkeypatch.setattr(doctor_module.shutil, "which", lambda _name: None)

        code, report = doctor_report(cwd=tmp_path, version="0.6.0")

        assert code == 1
        assert _check_map(report)["runtime.python"]["status"] == "failure"

    def test_repository_checks_are_read_only_and_report_configuration(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _repo(tmp_path)
        subprocess.run(
            ["git", "config", "--add", "git-atomic.protectedBranches", "release/*"],
            cwd=repo,
            check=True,
        )
        index = repo / ".git" / "index"
        before = index.read_bytes()
        monkeypatch.setattr(doctor_module.shutil, "which", lambda _name: "/usr/bin/git")

        original_run_git = doctor_module.run_git

        def dispatch_git(args: list[str], cwd: Path, *, env: dict[str, str]):
            if args == ["atomic", "--version"]:
                return 0, "git-atomic 0.6.0\n", ""
            return original_run_git(args, cwd, env=env)

        monkeypatch.setattr(doctor_module, "run_git", dispatch_git)

        code, report = doctor_report(cwd=repo, version="0.6.0")

        assert code == 0
        assert report["outcome"] == "healthy"
        checks = _check_map(report)
        assert checks["repository.discovery"]["status"] == "pass"
        assert checks["repository.active_index"]["detail"] == str(index)
        assert checks["repository.protected_branches"]["detail"] == "release/*"
        assert checks["repository.worktree"]["status"] == "pass"
        assert checks["repository.locks"]["status"] == "pass"
        assert checks["repository.recovery"]["status"] == "pass"
        assert index.read_bytes() == before

    def test_malformed_lock_fails_without_changing_artifacts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _repo(tmp_path)
        active_index, error = resolve_active_index(repo)
        assert error is None
        assert active_index is not None
        lock = cortex_lock_path(active_index)
        lock.write_bytes(b"not-json\n")
        before_index = active_index.read_bytes()
        before_lock = lock.read_bytes()
        monkeypatch.setattr(doctor_module.shutil, "which", lambda _name: "/usr/bin/git")

        original_run_git = doctor_module.run_git

        def dispatch_git(args: list[str], cwd: Path, *, env: dict[str, str]):
            if args == ["atomic", "--version"]:
                return 0, "git-atomic 0.6.0\n", ""
            return original_run_git(args, cwd, env=env)

        monkeypatch.setattr(doctor_module, "run_git", dispatch_git)

        code, report = doctor_report(cwd=repo, version="0.6.0")

        assert code == 1
        assert report["recommended_action"] == "git atomic lock status --json"
        assert _check_map(report)["repository.locks"]["status"] == "failure"
        assert active_index.read_bytes() == before_index
        assert lock.read_bytes() == before_lock

    def test_unfinished_operation_warns_and_recommends_git_status(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _repo(tmp_path)
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        marker = repo / ".git" / "MERGE_HEAD"
        marker.write_text(head, encoding="ascii")
        monkeypatch.setattr(doctor_module.shutil, "which", lambda _name: "/usr/bin/git")

        original_run_git = doctor_module.run_git

        def dispatch_git(args: list[str], cwd: Path, *, env: dict[str, str]):
            if args == ["atomic", "--version"]:
                return 0, "git-atomic 0.6.0\n", ""
            return original_run_git(args, cwd, env=env)

        monkeypatch.setattr(doctor_module, "run_git", dispatch_git)

        code, report = doctor_report(cwd=repo, version="0.6.0")

        assert code == 0
        assert report["outcome"] == "attention_required"
        assert report["recommended_action"] == "git status"
        assert (
            _check_map(report)["repository.unfinished_operation"]["status"] == "warning"
        )
        assert marker.read_text(encoding="ascii") == head


@pytest.mark.integration
def test_doctor_cli_json_has_stable_check_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert main(["doctor", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)

    assert set(result) == {
        "schema_version",
        "operation",
        "outcome",
        "exit_code",
        "checks",
        "recommended_action",
    }
    assert all(
        set(item) == {"id", "status", "summary", "detail", "recommendation"}
        for item in result["checks"]
    )
    assert all(
        item["status"] in {"pass", "warning", "failure", "skipped"}
        for item in result["checks"]
    )
    assert [item["id"] for item in result["checks"]] == [
        "runtime.git_atomic_version",
        "runtime.python",
        "runtime.git",
        "dispatch.git_atomic",
        "repository.discovery",
        "repository.active_index",
        "repository.protected_branches",
        "repository.worktree",
        "repository.unfinished_operation",
        "repository.locks",
        "repository.recovery",
    ]


@pytest.mark.integration
def test_doctor_human_output_recommends_next_action(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["doctor"]) == 0
    output = capsys.readouterr().out

    assert "runtime.git_atomic_version" in output
    assert "repository.discovery" in output
    assert "Next command:" in output
