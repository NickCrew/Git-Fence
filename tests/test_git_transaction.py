"""Unit tests for git_fence.transaction helpers."""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional
from unittest.mock import Mock

import pytest

from git_fence.transaction import (
    TRANSACTION_LOCK_SCHEMA_VERSION,
    MISSING_INDEX_FINGERPRINT,
    OwnerLiveness,
    _check_posix_pid_liveness,
    _check_windows_pid_liveness,
    _working_tree_fingerprint_excluding,
    acquire_transaction_lock,
    canonicalize_repo_path,
    check_pid_liveness,
    cleanup_temp_index,
    transaction_lock_path,
    create_temp_index,
    current_hostname,
    fingerprint_index,
    initialize_temp_index,
    isolated_git_env,
    literal_pathspec,
    release_transaction_lock,
    resolve_active_index,
    validate_replaceable_transaction_lock,
)
from git_fence.run import run_git

_TX = "git_fence.transaction"


def _git(*args: str, cwd: Path) -> None:
    code, _out, err = run_git(list(args), cwd)
    assert code == 0, err


def _init_repo(path: Path) -> Path:
    _git("init", "-q", cwd=path)
    _git("config", "user.email", "test@example.com", cwd=path)
    _git("config", "user.name", "Test User", cwd=path)
    _git("config", "commit.gpgsign", "false", cwd=path)
    return path


@pytest.mark.unit
class TestLiteralPathspec:
    def test_wraps_repo_relative_path(self) -> None:
        assert literal_pathspec("src/foo[bar].txt") == ":(literal)src/foo[bar].txt"

    def test_preserves_nested_path(self) -> None:
        assert literal_pathspec("a/b/c") == ":(literal)a/b/c"


@pytest.mark.unit
class TestIsolatedGitEnv:
    def test_sets_git_index_file(self, tmp_path: Path) -> None:
        index = tmp_path / "alt-index"
        env = isolated_git_env(index)
        assert env == {"GIT_INDEX_FILE": str(index)}


@pytest.mark.unit
class TestFingerprintIndex:
    def test_missing_index_uses_sentinel(self, tmp_path: Path) -> None:
        assert fingerprint_index(tmp_path / "index") == MISSING_INDEX_FINGERPRINT

    def test_directory_is_treated_as_missing(self, tmp_path: Path) -> None:
        target = tmp_path / "index"
        target.mkdir()
        assert fingerprint_index(target) == MISSING_INDEX_FINGERPRINT

    def test_digest_changes_with_content(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"alpha")
        first = fingerprint_index(index)
        index.write_bytes(b"beta")
        second = fingerprint_index(index)
        assert first != second
        assert first != MISSING_INDEX_FINGERPRINT

    def test_digest_is_stable_for_same_bytes(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"same")
        assert fingerprint_index(index) == fingerprint_index(index)


@pytest.mark.unit
class TestWorkingTreeFingerprint:
    def test_tracks_all_unrelated_tracked_paths_without_reading_untracked_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _init_repo(tmp_path)
        always_clean = repo / "always-clean.txt"
        becomes_dirty = repo / "becomes-dirty.txt"
        intended = repo / "intended.txt"
        untracked = repo / "untracked.txt"
        always_clean.write_text("clean\n", encoding="utf-8")
        becomes_dirty.write_text("original\n", encoding="utf-8")
        intended.write_text("original\n", encoding="utf-8")
        _git(
            "add",
            "--",
            always_clean.name,
            becomes_dirty.name,
            intended.name,
            cwd=repo,
        )
        _git("commit", "-qm", "init", cwd=repo)

        original_open = Path.open
        opened: set[Path] = set()
        observed = {always_clean, becomes_dirty, intended, untracked}

        def tracking_open(path: Path, *args: Any, **kwargs: Any) -> Any:
            mode = args[0] if args else kwargs.get("mode", "r")
            if path in observed and mode == "rb":
                opened.add(path)
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", tracking_open)

        first, first_err = _working_tree_fingerprint_excluding(
            repo, [intended.name]
        )
        assert first_err is None
        assert first is not None

        intended.write_text("excluded update\n", encoding="utf-8")
        after_intended, intended_err = _working_tree_fingerprint_excluding(
            repo, [intended.name]
        )
        assert intended_err is None
        assert after_intended == first

        becomes_dirty.write_text("dirty working tree\n", encoding="utf-8")
        after_dirty, dirty_err = _working_tree_fingerprint_excluding(
            repo, [intended.name]
        )
        assert dirty_err is None
        assert after_dirty != after_intended

        becomes_dirty.write_text("updated dirty working tree\n", encoding="utf-8")
        after_dirty_update, dirty_update_err = _working_tree_fingerprint_excluding(
            repo, [intended.name]
        )
        assert dirty_update_err is None
        assert after_dirty_update != after_dirty

        untracked.write_text("untracked\n", encoding="utf-8")
        after_untracked, untracked_err = _working_tree_fingerprint_excluding(
            repo, [intended.name]
        )
        assert untracked_err is None
        assert after_untracked == after_dirty_update

        becomes_dirty.unlink()
        after_delete, delete_err = _working_tree_fingerprint_excluding(
            repo, [intended.name]
        )
        assert delete_err is None
        assert after_delete != after_dirty_update

        assert becomes_dirty in opened
        assert untracked not in opened
        assert intended not in opened
        assert always_clean in opened

    def test_reads_regular_files_in_bounded_chunks(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _init_repo(tmp_path)
        payload = repo / "payload.bin"
        payload.write_bytes(b"0123456789abcdef")
        _git("add", "--", payload.name, cwd=repo)
        _git("commit", "-qm", "init", cwd=repo)
        payload.write_bytes(b"fedcba9876543210")

        original_open = Path.open
        read_sizes: list[int] = []

        class BoundedReader:
            def __init__(self, handle: Any) -> None:
                self.handle = handle

            def __enter__(self) -> "BoundedReader":
                self.handle.__enter__()
                return self

            def __exit__(self, *args: Any) -> Any:
                return self.handle.__exit__(*args)

            def read(self, size: int = -1) -> bytes:
                assert size > 0, "working-tree fingerprints must use bounded reads"
                read_sizes.append(size)
                return self.handle.read(min(size, 7))

        def guarded_open(path: Path, *args: Any, **kwargs: Any) -> Any:
            handle = original_open(path, *args, **kwargs)
            mode = args[0] if args else kwargs.get("mode", "r")
            if path == payload and mode == "rb":
                return BoundedReader(handle)
            return handle

        monkeypatch.setattr(Path, "open", guarded_open)

        fingerprint, err = _working_tree_fingerprint_excluding(repo, [])

        assert err is None
        assert fingerprint is not None
        assert len(read_sizes) > 1

    def test_bare_home_worktree_does_not_read_untracked_tree(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        git_dir = tmp_path / "dotfiles.git"
        home.mkdir()
        code, _out, err = run_git(["init", "--bare", str(git_dir)], tmp_path)
        assert code == 0, err
        git_env = {"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(home)}
        for args in (
            ["config", "user.email", "test@example.com"],
            ["config", "user.name", "Test User"],
            ["config", "commit.gpgsign", "false"],
        ):
            code, _out, err = run_git(args, home, env=git_env)
            assert code == 0, err

        tracked = home / ".zshrc"
        tracked.write_text("prompt=v1\n", encoding="utf-8")
        code, _out, err = run_git(["add", "--", tracked.name], home, env=git_env)
        assert code == 0, err
        code, _out, err = run_git(["commit", "-qm", "init"], home, env=git_env)
        assert code == 0, err

        untracked = home / "Library" / "cache.bin"
        untracked.parent.mkdir()
        untracked.write_bytes(b"unrelated cache")
        original_open = Path.open

        def reject_untracked_open(path: Path, *args: Any, **kwargs: Any) -> Any:
            mode = args[0] if args else kwargs.get("mode", "r")
            if path == untracked and mode == "rb":
                raise AssertionError("untracked home content must not be fingerprinted")
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", reject_untracked_open)
        for key, value in git_env.items():
            monkeypatch.setenv(key, value)

        clean, clean_err = _working_tree_fingerprint_excluding(home, [])
        assert clean_err is None
        assert clean is not None

        tracked.write_text("prompt=v2\n", encoding="utf-8")
        dirty, dirty_err = _working_tree_fingerprint_excluding(home, [])
        assert dirty_err is None
        assert dirty != clean


@pytest.mark.unit
class TestTransactionLock:
    def test_lock_path_sits_beside_index(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        assert transaction_lock_path(index) == tmp_path / "index.git-fence.lock"

    def test_acquire_writes_owner_metadata(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock, err = acquire_transaction_lock(repo_root=tmp_path, active_index=index)
        assert err is None
        assert lock is not None
        assert lock.exists()
        payload = json.loads(lock.read_text(encoding="utf-8"))
        assert payload["schema_version"] == TRANSACTION_LOCK_SCHEMA_VERSION
        assert payload["pid"] == os.getpid()
        assert payload["hostname"] == current_hostname()
        assert payload["created_at"]
        assert payload["repository_root"] == str(tmp_path)
        assert payload["active_index"] == str(index)
        release_transaction_lock(lock)
        assert not lock.exists()

    def test_acquire_is_exclusive(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        first, err = acquire_transaction_lock(repo_root=tmp_path, active_index=index)
        assert err is None
        assert first is not None
        second, err2 = acquire_transaction_lock(repo_root=tmp_path, active_index=index)
        assert second is None
        assert err2 is not None
        assert "already held" in err2
        release_transaction_lock(first)

    def test_release_never_deletes_git_index_lock(self, tmp_path: Path) -> None:
        git_lock = tmp_path / "index.lock"
        git_lock.write_text("owned-by-git")
        release_transaction_lock(git_lock)
        assert git_lock.exists()
        assert git_lock.read_text() == "owned-by-git"

    def test_release_refuses_replaced_transaction_lock(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock, err = acquire_transaction_lock(repo_root=tmp_path, active_index=index)
        assert err is None
        assert lock is not None

        lock.unlink()
        lock.write_text("replacement", encoding="utf-8")
        release_transaction_lock(lock)

        assert lock.read_text(encoding="utf-8") == "replacement"


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _write_lock_payload(
    lock_path: Path,
    *,
    repo_root: Path,
    active_index: Path,
    schema_version: int = TRANSACTION_LOCK_SCHEMA_VERSION,
    pid: Optional[int] = None,
    hostname: Optional[str] = None,
    created_at: str = "2026-01-01T00:00:00+00:00",
    extra: Optional[str] = None,
) -> None:
    if extra is not None:
        lock_path.write_text(extra, encoding="utf-8")
        return
    payload = {
        "schema_version": schema_version,
        "pid": _dead_pid() if pid is None else pid,
        "hostname": current_hostname() if hostname is None else hostname,
        "created_at": created_at,
        "repository_root": str(repo_root),
        "active_index": str(active_index),
    }
    lock_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _fake_kernel32(*, open_result: int, wait_result: int) -> Mock:
    kernel32 = Mock()
    kernel32.OpenProcess.return_value = open_result
    kernel32.WaitForSingleObject.return_value = wait_result
    kernel32.CloseHandle.return_value = True
    return kernel32


@pytest.mark.unit
class TestPidLiveness:
    def test_posix_permission_denied_is_alive(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _denied(pid: int, sig: int) -> None:
            raise PermissionError()

        monkeypatch.setattr(os, "kill", _denied)
        assert _check_posix_pid_liveness(12345) is OwnerLiveness.ALIVE

    def test_posix_process_not_found_is_dead(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _missing(pid: int, sig: int) -> None:
            raise ProcessLookupError()

        monkeypatch.setattr(os, "kill", _missing)
        assert _check_posix_pid_liveness(12345) is OwnerLiveness.DEAD

    def test_posix_unexpected_oserror_is_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(pid: int, sig: int) -> None:
            raise OSError(errno.EIO if hasattr(errno, "EIO") else 5, "io")

        monkeypatch.setattr(os, "kill", _boom)
        assert _check_posix_pid_liveness(12345) is OwnerLiveness.UNKNOWN

    @pytest.mark.parametrize(
        ("wait_result", "expected"),
        [
            (0x00000000, OwnerLiveness.DEAD),
            (0x00000102, OwnerLiveness.ALIVE),
            (0xFFFFFFFF, OwnerLiveness.UNKNOWN),
        ],
    )
    def test_windows_uses_process_wait_state(
        self,
        monkeypatch: pytest.MonkeyPatch,
        wait_result: int,
        expected: OwnerLiveness,
    ) -> None:
        kernel32 = _fake_kernel32(open_result=123, wait_result=wait_result)
        monkeypatch.setattr(f"{_TX}._load_windows_kernel32", lambda: kernel32)

        assert _check_windows_pid_liveness(12345) is expected
        kernel32.OpenProcess.assert_called_once_with(0x00100000, False, 12345)
        kernel32.WaitForSingleObject.assert_called_once_with(123, 0)
        kernel32.CloseHandle.assert_called_once_with(123)

    @pytest.mark.parametrize(
        ("last_error", "expected"),
        [
            (87, OwnerLiveness.DEAD),
            (5, OwnerLiveness.ALIVE),
            (6, OwnerLiveness.UNKNOWN),
        ],
    )
    def test_windows_classifies_open_failure_conservatively(
        self,
        monkeypatch: pytest.MonkeyPatch,
        last_error: int,
        expected: OwnerLiveness,
    ) -> None:
        kernel32 = _fake_kernel32(open_result=0, wait_result=0xFFFFFFFF)
        monkeypatch.setattr(f"{_TX}._load_windows_kernel32", lambda: kernel32)
        monkeypatch.setattr(f"{_TX}._windows_last_error", lambda: last_error)

        assert _check_windows_pid_liveness(12345) is expected
        kernel32.WaitForSingleObject.assert_not_called()
        kernel32.CloseHandle.assert_not_called()

    def test_current_process_is_alive(self) -> None:
        assert check_pid_liveness(os.getpid()) is OwnerLiveness.ALIVE


@pytest.mark.unit
class TestTransactionLockRecovery:
    def test_force_replaces_dead_owner_lock(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        dead = _dead_pid()
        _write_lock_payload(lock_path, repo_root=tmp_path, active_index=index, pid=dead)
        original = lock_path.read_text(encoding="utf-8")

        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert err is None
        assert acquired == lock_path
        assert lock_path.exists()
        assert lock_path.read_text(encoding="utf-8") != original
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
        assert payload["pid"] == os.getpid()
        assert payload["hostname"] == current_hostname()
        assert payload["schema_version"] == TRANSACTION_LOCK_SCHEMA_VERSION
        release_transaction_lock(lock_path)

    def test_force_refuses_live_owner(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        live_pid = os.getpid()
        _write_lock_payload(
            lock_path, repo_root=tmp_path, active_index=index, pid=live_pid
        )
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "live process" in err
        assert str(live_pid) in err
        assert str(lock_path) in err
        assert lock_path.exists()

    def test_force_refuses_foreign_host(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        dead = _dead_pid()
        _write_lock_payload(
            lock_path,
            repo_root=tmp_path,
            active_index=index,
            pid=dead,
            hostname="other-host.example",
        )
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "another host" in err
        assert str(dead) in err
        assert str(lock_path) in err
        assert "other-host.example" not in err
        assert lock_path.exists()

    def test_force_treats_permission_denied_as_live(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            f"{_TX}.check_pid_liveness", lambda _pid: OwnerLiveness.ALIVE
        )
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        _write_lock_payload(lock_path, repo_root=tmp_path, active_index=index, pid=4242)
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "live process" in err
        assert "4242" in err
        assert lock_path.exists()

    def test_force_refuses_unknown_owner_liveness(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            f"{_TX}.check_pid_liveness", lambda _pid: OwnerLiveness.UNKNOWN
        )
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        _write_lock_payload(lock_path, repo_root=tmp_path, active_index=index, pid=4242)
        original = lock_path.read_bytes()

        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "Cannot confirm transaction lock owner is dead" in err
        assert "4242" in err
        assert str(lock_path) in err
        assert lock_path.exists()
        assert lock_path.read_bytes() == original

    def test_force_refuses_symlink_lock(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        target = tmp_path / "lock-target"
        target.write_bytes(b"target-payload")
        try:
            lock_path.symlink_to("lock-target")
        except (OSError, NotImplementedError):
            pytest.skip("platform cannot create symlinks")
        link_dest = lock_path.readlink()
        target_bytes = target.read_bytes()

        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "not a regular file" in err
        assert str(lock_path) in err
        assert lock_path.is_symlink()
        assert lock_path.readlink() == link_dest
        assert target.read_bytes() == target_bytes

    def test_force_refuses_directory_lock(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        lock_path.mkdir()

        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "not a regular file" in err
        assert str(lock_path) in err
        assert lock_path.is_dir()
        assert not lock_path.is_symlink()
        assert list(lock_path.iterdir()) == []

    def test_force_rejects_malformed_metadata(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        _write_lock_payload(
            lock_path,
            repo_root=tmp_path,
            active_index=index,
            extra="{not-json",
        )
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "malformed" in err
        assert lock_path.exists()
        assert lock_path.read_text(encoding="utf-8") == "{not-json"

    def test_force_rejects_missing_schema_fields(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        lock_path.write_text('{"schema_version": 2, "pid": 1}\n', encoding="utf-8")
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "malformed" in err
        assert lock_path.exists()

    def test_force_rejects_legacy_schema(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        legacy = {
            "schema_version": 1,
            "pid": _dead_pid(),
            "created_at": "2026-01-01T00:00:00+00:00",
            "repository_root": str(tmp_path),
            "active_index": str(index),
        }
        lock_path.write_text(json.dumps(legacy) + "\n", encoding="utf-8")
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "malformed" in err
        assert lock_path.exists()

    def test_force_rejects_mismatched_repository(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        other_root = tmp_path / "other-repo"
        other_root.mkdir()
        _write_lock_payload(lock_path, repo_root=other_root, active_index=index)
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "repository" in err
        assert lock_path.exists()

    def test_force_rejects_mismatched_index(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        other_index = tmp_path / "other-index"
        index.write_bytes(b"idx")
        other_index.write_bytes(b"other")
        lock_path = transaction_lock_path(index)
        _write_lock_payload(lock_path, repo_root=tmp_path, active_index=other_index)
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "active index" in err
        assert lock_path.exists()

    def test_force_refuses_changed_lock_race(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        lock_path = transaction_lock_path(index)
        _write_lock_payload(lock_path, repo_root=tmp_path, active_index=index)

        def _swap(path: Path) -> None:
            path.write_text("swapped-during-recovery\n", encoding="utf-8")

        monkeypatch.setattr(f"{_TX}.before_replace_transaction_lock", _swap)
        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert acquired is None
        assert err is not None
        assert "changed" in err
        assert lock_path.exists()
        assert lock_path.read_text(encoding="utf-8") == "swapped-during-recovery\n"

    def test_force_never_removes_git_owned_index_lock(self, tmp_path: Path) -> None:
        index = tmp_path / "index"
        index.write_bytes(b"idx")
        git_lock = tmp_path / "index.lock"
        git_lock.write_text("owned-by-git")
        lock_path = transaction_lock_path(index)
        _write_lock_payload(lock_path, repo_root=tmp_path, active_index=index)

        acquired, err = acquire_transaction_lock(
            repo_root=tmp_path, active_index=index, force=True
        )
        assert err is None
        assert acquired is not None
        assert git_lock.exists()
        assert git_lock.read_text() == "owned-by-git"
        release_transaction_lock(acquired)

        refusal = validate_replaceable_transaction_lock(
            git_lock, repo_root=tmp_path, active_index=index
        )
        assert refusal is not None
        assert "index.lock" in refusal
        assert git_lock.exists()


@pytest.mark.unit
class TestTempIndexCleanup:
    def test_removes_temp_index_and_its_lock(self, tmp_path: Path) -> None:
        temp_index = tmp_path / "index.git-fence-abc"
        temp_lock = tmp_path / "index.git-fence-abc.lock"
        temp_index.write_bytes(b"tmp")
        temp_lock.write_text("lock")
        cleanup_temp_index(temp_index)
        assert not temp_index.exists()
        assert not temp_lock.exists()

    def test_missing_files_are_not_an_error(self, tmp_path: Path) -> None:
        cleanup_temp_index(tmp_path / "index.git-fence-missing")

    def test_does_not_touch_git_owned_index_lock(self, tmp_path: Path) -> None:
        git_lock = tmp_path / "index.lock"
        git_lock.write_text("owned-by-git")
        # Safety guard: a mis-pointed cleanup must refuse this name.
        cleanup_temp_index(tmp_path / "index")
        assert git_lock.exists()

    def test_create_then_cleanup_leaves_no_artifacts(self, tmp_path: Path) -> None:
        active = tmp_path / "index"
        active.write_bytes(b"real")
        created, err = create_temp_index(active)
        assert err is None
        assert created is not None
        assert not created.exists()
        assert created.parent == tmp_path
        assert created.name.startswith("index.git-fence-")
        leftover_lock = Path(str(created) + ".lock")
        leftover_lock.write_text("git-temp-lock")
        cleanup_temp_index(created)
        assert not created.exists()
        assert not leftover_lock.exists()
        assert active.exists()

    def test_create_temp_index_returns_absent_path(self, tmp_path: Path) -> None:
        active = tmp_path / "index"
        active.write_bytes(b"real")
        created, err = create_temp_index(active)
        assert err is None
        assert created is not None
        assert not created.exists()
        assert not created.is_file()


@pytest.mark.unit
class TestCanonicalizeRepoPath:
    def test_relative_path_from_subdirectory(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        sub = repo / "pkg"
        sub.mkdir(parents=True)
        (sub / "mod.py").write_text("x")
        path, err = canonicalize_repo_path("mod.py", cwd=sub, repo_root=repo)
        assert err is None
        assert path == "pkg/mod.py"

    def test_absolute_path(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        target = repo / "a" / "b.txt"
        target.parent.mkdir(parents=True)
        target.write_text("x")
        path, err = canonicalize_repo_path(str(target), cwd=repo, repo_root=repo)
        assert err is None
        assert path == "a/b.txt"

    def test_symlink_keeps_link_path(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        target = repo / "target.txt"
        target.write_text("target")
        link = repo / "the-link"
        try:
            link.symlink_to("target.txt")
        except (OSError, NotImplementedError):
            pytest.skip("platform cannot create symlinks")
        path, err = canonicalize_repo_path("the-link", cwd=repo, repo_root=repo)
        assert err is None
        assert path == "the-link"

    def test_rejects_path_outside_repo(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        outside = tmp_path / "other.txt"
        outside.write_text("x")
        path, err = canonicalize_repo_path(str(outside), cwd=repo, repo_root=repo)
        assert path is None
        assert err is not None
        assert "outside" in err


@pytest.mark.unit
class TestResolveActiveIndex:
    def test_returns_absolute_index_path(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        index, err = resolve_active_index(repo)
        assert err is None
        assert index is not None
        assert index.is_absolute()
        assert index.name == "index"
        assert index.parent == (repo / ".git").resolve()

    def test_reports_git_failure(self, tmp_path: Path) -> None:
        index, err = resolve_active_index(tmp_path)
        assert index is None
        assert err is not None
        assert "Failed to resolve git index" in err


@pytest.mark.unit
class TestInitializeTempIndex:
    def test_unborn_repo_uses_empty_tree(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        active = (repo / ".git" / "index").resolve()
        created, err = create_temp_index(active)
        assert err is None
        assert created is not None
        assert not created.exists()
        try:
            init_err = initialize_temp_index(repo, isolated_git_env(created))
            assert init_err is None
            assert created.is_file()
            code, out, _err = run_git(
                ["ls-files"],
                repo,
                env=isolated_git_env(created),
            )
            assert code == 0
            assert out.strip() == ""
        finally:
            cleanup_temp_index(created)

    def test_copies_head_tree(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        tracked = repo / "tracked.txt"
        tracked.write_text("hello")
        _git("add", "--", "tracked.txt", cwd=repo)
        _git("commit", "-qm", "init", cwd=repo)
        active = (repo / ".git" / "index").resolve()
        created, err = create_temp_index(active)
        assert err is None
        assert created is not None
        assert not created.exists()
        try:
            init_err = initialize_temp_index(repo, isolated_git_env(created))
            assert init_err is None
            code, out, _err = run_git(
                ["ls-files"],
                repo,
                env=isolated_git_env(created),
            )
            assert code == 0
            assert out.strip() == "tracked.txt"
        finally:
            cleanup_temp_index(created)

    def test_initialize_uses_absent_path_from_create_temp_index(
        self, tmp_path: Path
    ) -> None:
        """``create_temp_index`` must hand ``read-tree`` a missing file.

        Some Git versions reject a leftover zero-byte file as a
        malformed index.  The reserved pathname is kept; the file is not.
        """
        repo = _init_repo(tmp_path)
        tracked = repo / "tracked.txt"
        tracked.write_text("hello")
        _git("add", "--", "tracked.txt", cwd=repo)
        _git("commit", "-qm", "init", cwd=repo)
        active = (repo / ".git" / "index").resolve()
        created, err = create_temp_index(active)
        assert err is None
        assert created is not None
        assert not created.exists()
        try:
            init_err = initialize_temp_index(repo, isolated_git_env(created))
            assert init_err is None
            assert created.is_file()
            assert created.stat().st_size > 0
        finally:
            cleanup_temp_index(created)


@pytest.mark.unit
class TestCleanupOnExceptionPath:
    def test_helpers_restore_to_clean_state_after_partial_setup(
        self, tmp_path: Path
    ) -> None:
        repo = _init_repo(tmp_path)
        active, err = resolve_active_index(repo)
        assert err is None
        assert active is not None
        lock: Optional[Path] = None
        temp: Optional[Path] = None
        try:
            lock, lock_err = acquire_transaction_lock(repo_root=repo, active_index=active)
            assert lock_err is None
            temp, temp_err = create_temp_index(active)
            assert temp_err is None
            assert temp is not None
            raise RuntimeError("synthetic failure after setup")
        except RuntimeError:
            if temp is not None:
                cleanup_temp_index(temp)
            if lock is not None:
                release_transaction_lock(lock)
        git_dir = repo / ".git"
        leftovers = [path for path in git_dir.iterdir() if ".transaction" in path.name]
        assert leftovers == []
        assert not (git_dir / "index.lock").exists()
