"""Isolated, no-network behavioral self-test for an installed CLI."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .transaction import acquire_cortex_lock, release_cortex_lock


SELF_TEST_SCHEMA_VERSION = 1
SELF_TEST_CHECK_IDS = (
    "runtime.python",
    "runtime.git",
    "dispatch.git_atomic",
    "sandbox.initialize",
    "commit.preview",
    "commit.execute",
    "transaction.lock_guard",
    "merge.fast_forward",
    "merge.no_ff",
    "repository.cleanup",
    "sandbox.cleanup",
)
_FULL_OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_COMMAND_TIMEOUT_SECONDS = 30
_WINDOWS = os.name == "nt"


class _SelfTestFailure(RuntimeError):
    pass


def _check(
    check_id: str,
    status: str,
    summary: str,
    *,
    detail: str = "",
) -> Dict[str, str]:
    return {
        "id": check_id,
        "status": status,
        "summary": summary,
        "detail": detail,
    }


def _isolated_environment(sandbox: Path) -> Dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
        and key.upper() not in {"PYTHONHOME", "PYTHONPATH"}
    }
    home = sandbox / "home"
    config_home = sandbox / "config"
    home.mkdir()
    config_home.mkdir()
    global_config = sandbox / "global.gitconfig"
    global_config.write_text("", encoding="utf-8")
    environment.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "XDG_CONFIG_HOME": str(config_home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(global_config),
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_EDITOR": "true",
            "GIT_SEQUENCE_EDITOR": "true",
            "GIT_MERGE_AUTOEDIT": "no",
            "GIT_AUTHOR_NAME": "git-atomic self-test",
            "GIT_AUTHOR_EMAIL": "self-test@example.invalid",
            "GIT_COMMITTER_NAME": "git-atomic self-test",
            "GIT_COMMITTER_EMAIL": "self-test@example.invalid",
            "LC_ALL": "C",
            "LANG": "C",
        }
    )
    return environment


def _run_command(
    command: List[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
) -> Tuple[int, str, str]:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            text=True,
            errors="surrogateescape",
            timeout=_COMMAND_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 1, "", f"command timed out after {_COMMAND_TIMEOUT_SECONDS} seconds"
    except OSError as exc:
        return 1, "", str(exc)
    return result.returncode, result.stdout, result.stderr


def _sanitize(value: str, sandbox: Optional[Path]) -> str:
    detail = value.strip()
    if sandbox is not None:
        candidates = {
            str(sandbox),
            str(sandbox.resolve()),
            sandbox.as_posix(),
            sandbox.resolve().as_posix(),
        }
        for candidate in sorted(candidates, key=len, reverse=True):
            if candidate:
                detail = detail.replace(candidate, "<sandbox>")
    if len(detail) > 2000:
        detail = detail[:1997] + "..."
    return detail


def _require_success(
    command: List[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
) -> str:
    code, output, error = _run_command(command, cwd=cwd, env=env)
    if code != 0:
        raise _SelfTestFailure(error or output or f"command exited {code}")
    return output.strip()


def _require_json(
    command: List[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
) -> Dict[str, Any]:
    output = _require_success(command, cwd=cwd, env=env)
    try:
        value = json.loads(output)
    except json.JSONDecodeError as exc:
        raise _SelfTestFailure(f"command returned invalid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise _SelfTestFailure("command returned a non-object JSON value")
    return value


def _git(
    repo: Path,
    env: Mapping[str, str],
    *args: str,
) -> str:
    return _require_success(["git", *args], cwd=repo, env=env)


def _atomic_json(
    repo: Path,
    env: Mapping[str, str],
    *args: str,
) -> Dict[str, Any]:
    return _require_json(
        ["git", "atomic", "-C", str(repo), *args, "--json"],
        cwd=repo,
        env=env,
    )


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise _SelfTestFailure(message)


def _write(repo: Path, name: str, content: str) -> None:
    with (repo / name).open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def _retry_readonly_removal(
    function: Any,
    path: str,
    error_info: Any,
) -> None:
    error = error_info[1]
    if not _WINDOWS or not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE)
    function(path)


def _remove_sandbox(sandbox: Path) -> None:
    shutil.rmtree(sandbox, onerror=_retry_readonly_removal)


def _initialize_repository(repo: Path, env: Mapping[str, str]) -> None:
    repo.mkdir()
    _git(repo, env, "init", "-q", "-b", "main")
    _git(repo, env, "config", "user.name", "git-atomic self-test")
    _git(repo, env, "config", "user.email", "self-test@example.invalid")
    _git(repo, env, "config", "commit.gpgSign", "false")
    _git(repo, env, "config", "tag.gpgSign", "false")
    _git(repo, env, "config", "core.autocrlf", "false")
    hooks = repo / ".git" / "disabled-hooks"
    hooks.mkdir()
    _git(repo, env, "config", "core.hooksPath", str(hooks))
    _write(repo, "base.txt", "base\n")
    _git(repo, env, "add", "--", "base.txt")
    _git(repo, env, "commit", "-qm", "self-test base")


def _run_step(
    records: Dict[str, Dict[str, str]],
    check_id: str,
    summary: str,
    action: Any,
    *,
    sandbox: Optional[Path],
) -> bool:
    try:
        detail = action() or ""
    except Exception as exc:
        records[check_id] = _check(
            check_id,
            "failure",
            summary,
            detail=_sanitize(str(exc), sandbox),
        )
        return False
    records[check_id] = _check(
        check_id,
        "pass",
        summary,
        detail=_sanitize(str(detail), sandbox),
    )
    return True


def self_test_report(*, version: str = "unknown") -> Tuple[int, Dict[str, Any]]:
    """Run installed-command checks in a disposable repository without network."""
    records: Dict[str, Dict[str, str]] = {}
    sandbox: Optional[Path] = None
    sandbox_removed = False
    blocked = False
    repo: Optional[Path] = None
    environment: Optional[Dict[str, str]] = None
    prepared_tree = ""
    starting_head = ""
    target_head = ""
    fast_forward_head = ""

    try:
        try:
            sandbox = Path(tempfile.mkdtemp(prefix="git-atomic-self-test-"))
            environment = _isolated_environment(sandbox)
        except OSError as exc:
            records["sandbox.initialize"] = _check(
                "sandbox.initialize",
                "failure",
                "Create isolated repository",
                detail=_sanitize(str(exc), sandbox),
            )
            blocked = True

        if environment is None or sandbox is None:
            records["runtime.python"] = _check(
                "runtime.python",
                "skipped",
                "Inspect Python runtime",
                detail="sandbox unavailable",
            )
            records["runtime.git"] = _check(
                "runtime.git", "skipped", "Inspect Git runtime", detail="sandbox unavailable"
            )
            records["dispatch.git_atomic"] = _check(
                "dispatch.git_atomic",
                "skipped",
                "Verify installed Git dispatch",
                detail="sandbox unavailable",
            )
        else:
            def check_python() -> str:
                value = platform.python_version()
                _require(
                    tuple(int(item) for item in value.split(".")) >= (3, 9, 0),
                    "Python 3.9 or newer is required",
                )
                _require(version != "unknown", "installed package version is unavailable")
                return f"Python {value}; git-atomic {version}"

            if not _run_step(
                records,
                "runtime.python",
                "Python runtime and package metadata are available",
                check_python,
                sandbox=sandbox,
            ):
                blocked = True

            git_version = ""

            def check_git() -> str:
                nonlocal git_version
                git_version = _require_success(
                    ["git", "--version"], cwd=sandbox, env=environment
                )
                _require(git_version.startswith("git version "), "unexpected Git version output")
                return git_version

            if not blocked and not _run_step(
                records,
                "runtime.git",
                "Git runtime is available",
                check_git,
                sandbox=sandbox,
            ):
                blocked = True

            def check_dispatch() -> str:
                value = _require_success(
                    ["git", "atomic", "--version"], cwd=sandbox, env=environment
                )
                if version != "unknown":
                    _require(
                        value == f"git-atomic {version}",
                        f"Git dispatch resolved {value!r}, expected git-atomic {version}",
                    )
                else:
                    _require(value.startswith("git-atomic "), "unexpected dispatch version output")
                return value

            if not blocked and not _run_step(
                records,
                "dispatch.git_atomic",
                "Installed Git dispatch resolves correctly",
                check_dispatch,
                sandbox=sandbox,
            ):
                blocked = True

            if not blocked:
                repo = sandbox / "repository"
                if not _run_step(
                    records,
                    "sandbox.initialize",
                    "Isolated repository initialized",
                    lambda: _initialize_repository(repo, environment),
                    sandbox=sandbox,
                ):
                    blocked = True

        if not blocked and repo is not None and environment is not None:
            def preview_commit() -> str:
                nonlocal prepared_tree, starting_head
                starting_head = _git(repo, environment, "rev-parse", "HEAD")
                _write(repo, "commit.txt", "commit path\n")
                result = _atomic_json(
                    repo,
                    environment,
                    "commit",
                    "test(self-test): verify isolated commit",
                    "commit.txt",
                    "--dry-run",
                )
                prepared_tree = str(result.get("prepared_tree", ""))
                _require(result.get("operation") == "commit", "unexpected preview operation")
                _require(result.get("outcome") == "ready", "commit preview was not ready")
                _require(bool(_FULL_OBJECT_ID.fullmatch(prepared_tree)), "preview tree is invalid")
                _require(
                    _git(repo, environment, "rev-parse", "HEAD") == starting_head,
                    "commit preview changed HEAD",
                )
                return "exact tree prepared without changing HEAD"

            if not _run_step(
                records,
                "commit.preview",
                "Atomic commit preview succeeded",
                preview_commit,
                sandbox=sandbox,
            ):
                blocked = True

        if not blocked and repo is not None and environment is not None:
            def execute_commit() -> str:
                result = _atomic_json(
                    repo,
                    environment,
                    "commit",
                    "test(self-test): verify isolated commit",
                    "commit.txt",
                    "--expect-tree",
                    prepared_tree,
                )
                _require(result.get("outcome") == "committed", "commit did not publish")
                _require(
                    result.get("committed_tree") == prepared_tree,
                    "committed tree differs from preview",
                )
                _require(
                    _git(repo, environment, "rev-parse", "HEAD") != starting_head,
                    "commit execution did not advance HEAD",
                )
                _require(
                    _git(repo, environment, "status", "--porcelain=v1") == "",
                    "commit execution left repository changes",
                )
                return "previewed tree committed and repository is clean"

            if not _run_step(
                records,
                "commit.execute",
                "Atomic commit execution succeeded",
                execute_commit,
                sandbox=sandbox,
            ):
                blocked = True

        if not blocked and repo is not None and environment is not None:
            def lock_guard() -> str:
                nonlocal fast_forward_head, starting_head
                _git(repo, environment, "switch", "-qc", "ff-target")
                _write(repo, "fast-forward.txt", "fast forward\n")
                _git(repo, environment, "add", "--", "fast-forward.txt")
                _git(repo, environment, "commit", "-qm", "self-test fast-forward")
                fast_forward_head = _git(repo, environment, "rev-parse", "HEAD")
                _git(repo, environment, "switch", "-q", "main")
                starting_head = _git(repo, environment, "rev-parse", "HEAD")
                raw_index = _git(repo, environment, "rev-parse", "--git-path", "index")
                index_path = Path(raw_index)
                if not index_path.is_absolute():
                    index_path = repo / index_path
                index_path = index_path.resolve()
                lock_path, lock_error = acquire_cortex_lock(
                    repo_root=repo.resolve(),
                    active_index=index_path,
                )
                _require(
                    lock_path is not None,
                    lock_error or "failed to acquire transaction lock",
                )
                try:
                    lock_bytes = lock_path.read_bytes()
                    code, output, error = _run_command(
                        [
                            "git",
                            "atomic",
                            "-C",
                            str(repo),
                            "merge",
                            "ff-target",
                            "--json",
                        ],
                        cwd=repo,
                        env=environment,
                    )
                    _require(code != 0, "mutation unexpectedly ignored a live lock")
                    try:
                        result = json.loads(output)
                    except json.JSONDecodeError as exc:
                        detail = error or f"lock rejection returned invalid JSON: {exc}"
                        raise _SelfTestFailure(detail) from exc
                    _require(
                        result.get("outcome") == "rejected",
                        "lock rejection outcome is invalid",
                    )
                    _require(
                        _git(repo, environment, "rev-parse", "HEAD") == starting_head,
                        "lock rejection changed HEAD",
                    )
                    _require(
                        lock_path.read_bytes() == lock_bytes,
                        "lock rejection changed the held lock",
                    )
                finally:
                    release_cortex_lock(lock_path)
                _require(not lock_path.exists(), "owned transaction lock was not released")
                return "live transaction lock rejected mutation without changing HEAD"

            if not _run_step(
                records,
                "transaction.lock_guard",
                "Live transaction lock is enforced",
                lock_guard,
                sandbox=sandbox,
            ):
                blocked = True

        if not blocked and repo is not None and environment is not None:
            def fast_forward_merge() -> str:
                before = _git(repo, environment, "rev-parse", "HEAD")
                preview = _atomic_json(
                    repo, environment, "merge", "ff-target", "--dry-run"
                )
                _require(preview.get("outcome") == "ready", "merge preview was not ready")
                _require(
                    _git(repo, environment, "rev-parse", "HEAD") == before,
                    "fast-forward preview changed HEAD",
                )
                result = _atomic_json(repo, environment, "merge", "ff-target")
                _require(result.get("outcome") == "succeeded", "fast-forward failed")
                _require(
                    _git(repo, environment, "rev-parse", "HEAD") == fast_forward_head,
                    "fast-forward reached the wrong commit",
                )
                return "default merge previewed and fast-forwarded"

            if not _run_step(
                records,
                "merge.fast_forward",
                "Default fast-forward merge succeeded",
                fast_forward_merge,
                sandbox=sandbox,
            ):
                blocked = True

        if not blocked and repo is not None and environment is not None:
            def no_ff_merge() -> str:
                nonlocal starting_head, target_head
                _git(repo, environment, "switch", "-qc", "merge-target")
                _write(repo, "target.txt", "target\n")
                _git(repo, environment, "add", "--", "target.txt")
                _git(repo, environment, "commit", "-qm", "self-test target")
                target_head = _git(repo, environment, "rev-parse", "HEAD")
                _git(repo, environment, "switch", "-q", "main")
                _write(repo, "main.txt", "main\n")
                _git(repo, environment, "add", "--", "main.txt")
                _git(repo, environment, "commit", "-qm", "self-test main")
                starting_head = _git(repo, environment, "rev-parse", "HEAD")
                preview = _atomic_json(
                    repo,
                    environment,
                    "merge",
                    "merge-target",
                    "--no-ff",
                    "--dry-run",
                )
                tree = str(preview.get("merge_tree", ""))
                _require(preview.get("action") == "merge_commit", "unexpected merge action")
                _require(preview.get("conflicts") == [], "merge preview predicted conflicts")
                _require(bool(_FULL_OBJECT_ID.fullmatch(tree)), "merge preview tree is invalid")
                _require(preview.get("starting_head") == starting_head, "wrong first parent")
                _require(preview.get("target_head") == target_head, "wrong second parent")
                result = _atomic_json(
                    repo,
                    environment,
                    "merge",
                    "merge-target",
                    "--no-ff",
                    "--expect-tree",
                    tree,
                )
                _require(result.get("outcome") == "succeeded", "merge commit failed")
                parents = _git(repo, environment, "show", "-s", "--format=%P", "HEAD").split()
                _require(
                    parents == [starting_head, target_head],
                    "merge parents differ from preview",
                )
                _require(
                    _git(repo, environment, "rev-parse", "HEAD^{tree}") == tree,
                    "merge commit tree differs from preview",
                )
                return "pinned parents and preview tree matched the merge commit"

            if not _run_step(
                records,
                "merge.no_ff",
                "Explicit merge commit succeeded",
                no_ff_merge,
                sandbox=sandbox,
            ):
                blocked = True

        if not blocked and repo is not None and environment is not None:
            def repository_cleanup() -> str:
                status = _atomic_json(repo, environment, "status")
                _require(status.get("cleanup_complete") is True, "cleanup is incomplete")
                _require(status.get("working_tree_change_count") == 0, "working tree is dirty")
                _require(status.get("staged_change_count") == 0, "index has staged changes")
                _require(status.get("unfinished_operation") == "", "Git operation is unfinished")
                _require(not status.get("lock", {}).get("present"), "transaction lock remains")
                _require(not status.get("recovery", {}).get("present"), "recovery journal remains")
                _require(
                    not status.get("git_index_lock", {}).get("present"),
                    "Git index lock remains",
                )
                return "repository and transaction artifacts are clean"

            if not _run_step(
                records,
                "repository.cleanup",
                "Repository cleanup verified",
                repository_cleanup,
                sandbox=sandbox,
            ):
                blocked = True
    finally:
        if sandbox is None:
            sandbox_removed = True
            records["sandbox.cleanup"] = _check(
                "sandbox.cleanup", "pass", "No sandbox artifacts remain"
            )
        else:
            try:
                _remove_sandbox(sandbox)
                sandbox_removed = not sandbox.exists()
                if not sandbox_removed:
                    raise OSError("sandbox directory still exists after cleanup")
            except OSError as exc:
                records["sandbox.cleanup"] = _check(
                    "sandbox.cleanup",
                    "failure",
                    "Remove isolated repository",
                    detail=_sanitize(str(exc), sandbox),
                )
            else:
                records["sandbox.cleanup"] = _check(
                    "sandbox.cleanup", "pass", "Isolated repository removed"
                )

    for check_id in SELF_TEST_CHECK_IDS:
        if check_id not in records:
            records[check_id] = _check(
                check_id,
                "skipped",
                "Not run because an earlier check failed",
            )
    checks = [records[check_id] for check_id in SELF_TEST_CHECK_IDS]
    failed = any(item["status"] == "failure" for item in checks)
    exit_code = 1 if failed else 0
    return exit_code, {
        "schema_version": SELF_TEST_SCHEMA_VERSION,
        "operation": "self-test",
        "outcome": "failed" if failed else "passed",
        "exit_code": exit_code,
        "version": version,
        "platform": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "sandbox_removed": sandbox_removed,
        "checks": checks,
    }
