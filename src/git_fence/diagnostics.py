"""Machine-readable status, dry-run, lock, and recovery diagnostics."""

from __future__ import annotations

import hashlib
import os
import signal
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .run import run_git
from .results import LockStatus, RepositoryStatus, TransactionPreview
from .transaction import (
    OwnerLiveness,
    _unfinished_git_operation,
    acquire_transaction_lock,
    canonicalize_repo_paths,
    check_pid_liveness,
    cleanup_temp_index_checked,
    transaction_lock_path,
    current_hostname,
    create_temp_index,
    literal_pathspec,
    fingerprint_index,
    initialize_temp_index,
    isolated_git_env,
    load_transaction_lock_payload,
    load_transaction_journal,
    prepare_isolated_tree,
    recover_transaction as _recover_transaction,
    release_transaction_lock,
    resolve_active_index,
    transaction_journal_path,
)

DIAGNOSTICS_SCHEMA_VERSION = 2
TRANSACTION_PREVIEW_SCHEMA_VERSION = 1
PREVIEW_DIFF_LIMIT_BYTES = 1024 * 1024
_READ_ONLY_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0"}


def _head(repo_root: Path) -> Tuple[str, str]:
    code, out, _err = run_git(
        ["rev-parse", "--verify", "HEAD"], repo_root, env=_READ_ONLY_GIT_ENV
    )
    oid = out.strip() if code == 0 else ""
    code, out, _err = run_git(
        ["symbolic-ref", "-q", "HEAD"], repo_root, env=_READ_ONLY_GIT_ENV
    )
    ref = out.strip() if code == 0 else ""
    return oid, ref


def _staged_count(repo_root: Path) -> int:
    code, out, _err = run_git(
        ["diff", "--cached", "--name-only", "-z"],
        repo_root,
        env=_READ_ONLY_GIT_ENV,
    )
    if code != 0:
        return 0
    return len([item for item in out.split("\0") if item])


def _unrelated_staged_count(repo_root: Path, paths: List[str]) -> int:
    exclusions = [f":(exclude,literal){path}" for path in paths]
    code, out, _err = run_git(
        ["diff", "--cached", "--name-only", "-z", "--", ".", *exclusions],
        repo_root,
        env=_READ_ONLY_GIT_ENV,
    )
    if code != 0:
        return 0
    return len([item for item in out.split("\0") if item])


def _working_tree(repo_root: Path) -> Tuple[List[str], List[str]]:
    code, out, _err = run_git(
        ["status", "--porcelain", "-z"], repo_root, env=_READ_ONLY_GIT_ENV
    )
    if code != 0:
        return [], []
    entries = [item for item in out.split("\0") if item]
    paths: List[str] = []
    unmerged: List[str] = []
    unmerged_codes = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
    index = 0
    while index < len(entries):
        entry = entries[index]
        status_code = entry[:2]
        path = entry[3:]
        paths.append(path)
        if status_code in unmerged_codes:
            unmerged.append(path)
        index += 2 if "R" in status_code or "C" in status_code else 1
    return paths, unmerged


def _upstream_divergence(repo_root: Path) -> Tuple[str, Optional[int], Optional[int]]:
    code, out, _err = run_git(
        ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"],
        repo_root,
        env=_READ_ONLY_GIT_ENV,
    )
    if code != 0:
        return "", None, None
    upstream = out.strip()
    code, out, _err = run_git(
        ["rev-list", "--left-right", "--count", "HEAD...@{upstream}"],
        repo_root,
        env=_READ_ONLY_GIT_ENV,
    )
    if code != 0:
        return upstream, None, None
    try:
        ahead, behind = (int(value) for value in out.split())
    except (TypeError, ValueError):
        return upstream, None, None
    return upstream, ahead, behind


def lock_status(repo_root: Path) -> Tuple[int, LockStatus]:
    """Return versioned transaction lock and recovery-journal status."""
    active_index, err = resolve_active_index(repo_root)
    if err or active_index is None:
        return 1, {
            "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
            "error": err or "Failed to resolve git index",
        }
    lock_path = transaction_lock_path(active_index)
    journal_path = transaction_journal_path(active_index)
    git_lock_path = active_index.with_name(active_index.name + ".lock")
    lock: Dict[str, Any] = {"path": str(lock_path), "present": (lock_path.exists() or lock_path.is_symlink())}
    if (lock_path.exists() or lock_path.is_symlink()):
        payload, payload_err = load_transaction_lock_payload(lock_path)
        lock["valid"] = payload_err is None
        if payload is not None:
            liveness = OwnerLiveness.UNKNOWN
            if payload["hostname"] == current_hostname():
                liveness = check_pid_liveness(payload["pid"])
            lock.update(
                {
                    "schema_version": payload["schema_version"],
                    "pid": payload["pid"],
                    "hostname": payload["hostname"],
                    "created_at": payload["created_at"],
                    "owner_liveness": liveness.value,
                }
            )
        if payload_err:
            lock["error"] = payload_err

    recovery: Dict[str, Any] = {
        "path": str(journal_path),
        "present": (journal_path.exists() or journal_path.is_symlink()),
    }
    if (journal_path.exists() or journal_path.is_symlink()):
        journal, journal_err = load_transaction_journal(journal_path)
        recovery["valid"] = journal_err is None
        if journal is not None:
            if journal.get("operation") == "restore":
                recovery.update({
                    "operation": "restore", "transaction_id": journal["transaction_id"],
                    "phase": journal["phase"], "intent": journal["intent"],
                    "intended_paths": [journal["path"]], "backup_path": journal["backup"],
                    "prepared_path": journal["prepared"],
                })
            else:
                recovery.update({
                    "operation": "commit-or-patch", "transaction_id": journal["transaction_id"],
                    "phase": journal["phase"], "commit_oid": journal["commit_oid"],
                    "starting_ref": journal["starting_ref"], "prepared_index": journal["prepared_index"],
                    "reconcile_index": journal["reconcile_index"],
                    "reconcile_fingerprint": journal["reconcile_fingerprint"],
                })
        if journal_err:
            recovery["error"] = journal_err

    return 0, {
        "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
        "repository_root": str(repo_root),
        "active_index": str(active_index),
        "git_index_lock": {
            "path": str(git_lock_path),
            "present": (git_lock_path.exists() or git_lock_path.is_symlink()),
        },
        "lock": lock,
        "recovery": recovery,
    }


def repository_status(repo_root: Path) -> Tuple[int, RepositoryStatus]:
    """Return versioned ordinary-Git and transaction status."""
    code, status = lock_status(repo_root)
    if code != 0:
        return code, status
    head_oid, head_ref = _head(repo_root)
    working_paths, unmerged_paths = _working_tree(repo_root)
    unfinished = _unfinished_git_operation(repo_root)
    upstream, ahead, behind = _upstream_divergence(repo_root)
    if status["recovery"]["present"]:
        recommended_action = (
            "preview git fence lock recover --action finish or --action rollback"
            if status["recovery"].get("operation") == "restore"
            else "run git fence lock recover --confirm"
        )
    elif status["lock"]["present"]:
        recommended_action = "inspect with git fence lock status"
    elif status["git_index_lock"]["present"]:
        recommended_action = "inspect Git index.lock ownership"
    elif unfinished:
        recommended_action = f"finish or abort the Git {unfinished}"
    elif unmerged_paths:
        recommended_action = "resolve unmerged paths"
    else:
        recommended_action = "none"
    status.update(
        {
            "head": head_oid,
            "head_ref": head_ref,
            "staged_change_count": _staged_count(repo_root),
            "working_tree_change_count": len(working_paths),
            "working_tree_paths": working_paths,
            "unmerged_paths": unmerged_paths,
            "unfinished_operation": unfinished or "",
            "upstream": upstream,
            "ahead": ahead,
            "behind": behind,
            "recommended_action": recommended_action,
            "cleanup_complete": not status["lock"]["present"]
            and not status["recovery"]["present"]
            and not status["git_index_lock"]["present"]
            and not unfinished
            and not unmerged_paths,
        }
    )
    return 0, status


def transaction_dry_run(
    operation: str,
    files: List[str],
    *,
    repo_root: Path,
    cwd: Path,
    diff_content: Optional[str] = None,
) -> Tuple[int, TransactionPreview]:
    """Prepare bounded metadata without exposing file content."""
    code, result, _diff = _transaction_preview(
        operation,
        files,
        repo_root=repo_root,
        cwd=cwd,
        diff_content=diff_content,
        include_diff=False,
    )
    return code, result


def transaction_diff_preview(
    operation: str,
    files: List[str],
    *,
    repo_root: Path,
    cwd: Path,
    diff_content: Optional[str] = None,
) -> Tuple[int, TransactionPreview, bytes]:
    """Prepare an explicit, size-limited native diff preview."""
    return _transaction_preview(
        operation,
        files,
        repo_root=repo_root,
        cwd=cwd,
        diff_content=diff_content,
        include_diff=True,
    )


def _path_fingerprint(repo_root: Path, paths: List[str]) -> Tuple[str, Optional[str]]:
    digest = hashlib.sha256()
    for path in sorted(paths):
        candidate = repo_root / path
        digest.update(path.encode("utf-8", errors="surrogateescape"))
        try:
            info = candidate.lstat()
            digest.update(str(stat.S_IFMT(info.st_mode)).encode("ascii"))
            if stat.S_ISLNK(info.st_mode):
                digest.update(
                    os.readlink(candidate).encode("utf-8", errors="surrogateescape")
                )
            elif stat.S_ISREG(info.st_mode):
                with candidate.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(65536), b""):
                        digest.update(chunk)
            else:
                digest.update(b"other")
        except FileNotFoundError:
            digest.update(b"missing")
        except OSError as exc:
            return "", f"Failed to inspect preview path {path}: {exc}"
    return digest.hexdigest(), None


def _cleanup_preview(temp_index: Path, patch_path: Optional[Path]) -> Optional[str]:
    errors: List[str] = []
    index_error = cleanup_temp_index_checked(temp_index)
    if index_error:
        errors.append(index_error)
    if patch_path is not None:
        try:
            patch_path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(f"Failed to clean preview patch {patch_path}: {exc}")
    return "; ".join(errors) if errors else None


def _finish_preview(
    code: int,
    result: TransactionPreview,
    diff: bytes,
    *,
    temp_index: Path,
    patch_path: Optional[Path],
) -> Tuple[int, TransactionPreview, bytes]:
    cleanup_error = _cleanup_preview(temp_index, patch_path)
    result["cleanup_complete"] = cleanup_error is None
    if cleanup_error:
        result["outcome"] = "rejected"
        result["blockers"].append(cleanup_error)
        return 1, result, b""
    return code, result, diff


def _preview_diff(
    repo_root: Path,
    env: Dict[str, str],
    *,
    include_diff: bool,
) -> Tuple[int, bytes, int, str, bool, str]:
    """Stream a native diff with bounded memory and optional byte capture."""
    command = [
        "git",
        "--no-pager",
        "diff",
        "--cached",
        "--binary",
        "--full-index",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--src-prefix=a/",
        "--dst-prefix=b/",
    ]
    run_env = os.environ.copy()
    run_env.update(env)
    process_options: Dict[str, Any] = {}
    if os.name == "nt":
        process_options["creationflags"] = int(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        process_options["start_new_session"] = True
    temp_dir = Path.home() / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    chunks: List[bytes] = []
    count = 0
    exceeded = False
    process: Optional[subprocess.Popen[bytes]] = None

    def terminate_process() -> None:
        if process is None or process.poll() is not None:
            return
        if os.name == "nt":
            subprocess.call(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            process.kill()
        except OSError:
            pass

    try:
        with tempfile.TemporaryFile(mode="w+b", dir=temp_dir) as stderr_file:
            process = subprocess.Popen(
                command,
                cwd=str(repo_root),
                env=run_env,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
                **process_options,
            )
            assert process.stdout is not None
            while True:
                chunk = process.stdout.read(65536)
                if not chunk:
                    break
                count += len(chunk)
                if include_diff and count > PREVIEW_DIFF_LIMIT_BYTES:
                    exceeded = True
                    terminate_process()
                    break
                digest.update(chunk)
                if include_diff:
                    chunks.append(chunk)
            process.stdout.close()
            process.wait()
            stderr_file.seek(0)
            stderr = stderr_file.read().decode("utf-8", errors="surrogateescape")
    except FileNotFoundError:
        return 127, b"", 0, "", False, "git not found"
    except OSError as exc:
        terminate_process()
        if process is not None:
            process.wait()
        return 1, b"", 0, "", False, str(exc)
    except BaseException:
        terminate_process()
        if process is not None:
            process.wait()
        raise
    if exceeded:
        return 1, b"", count, "", True, ""
    return process.returncode, b"".join(chunks), count, digest.hexdigest(), False, stderr


def _transaction_preview(
    operation: str,
    files: List[str],
    *,
    repo_root: Path,
    cwd: Path,
    diff_content: Optional[str],
    include_diff: bool,
) -> Tuple[int, TransactionPreview, bytes]:
    """Prepare an isolated tree and optional diff without publishing state."""
    if operation not in {"commit", "patch"}:
        return 1, {
            "schema_version": TRANSACTION_PREVIEW_SCHEMA_VERSION,
            "operation": operation,
            "outcome": "rejected",
            "error": f"Unsupported transaction operation: {operation}",
        }, b""
    active_index, err = resolve_active_index(repo_root)
    paths, path_err = canonicalize_repo_paths(files, cwd=cwd, repo_root=repo_root)
    if err or active_index is None or path_err or paths is None:
        return 1, {
            "schema_version": TRANSACTION_PREVIEW_SCHEMA_VERSION,
            "operation": operation,
            "outcome": "rejected",
            "error": err or path_err or "Failed to inspect transaction",
        }, b""
    head_oid, head_ref = _head(repo_root)
    unfinished = _unfinished_git_operation(repo_root)
    journal_path = transaction_journal_path(active_index)
    lock_path = transaction_lock_path(active_index)
    blockers: List[str] = []
    if unfinished:
        blockers.append(f"unfinished Git {unfinished}")
    if (lock_path.exists() or lock_path.is_symlink()):
        blockers.append("transaction lock is present")
    if active_index.with_name(active_index.name + ".lock").exists():
        blockers.append("Git index lock is present")
    if (journal_path.exists() or journal_path.is_symlink()):
        blockers.append("transaction recovery journal is present")
    specs = [literal_pathspec(path) for path in paths]
    if operation == "commit":
        staged_code, _out, _err = run_git(
            ["diff", "--cached", "--quiet", "--", *specs], repo_root
        )
        unstaged_code, _out, _err = run_git(
            ["diff", "--quiet", "--", *specs], repo_root
        )
        if staged_code not in (0, 1) or unstaged_code not in (0, 1):
            blockers.append("failed to inspect intended commit paths")
        elif staged_code == 1 and unstaged_code == 1:
            blockers.append("intended paths contain both staged and unstaged changes")
    else:
        overlap_code, _out, _err = run_git(
            ["diff", "--cached", "--quiet", "--", *specs], repo_root
        )
        if overlap_code not in (0, 1):
            blockers.append("failed to inspect staged patch overlap")
        elif overlap_code == 1:
            blockers.append("intended patch paths already contain staged changes")
        if diff_content is None or not diff_content.strip():
            blockers.append("patch content was not supplied for validation")

    result: TransactionPreview = {
        "schema_version": TRANSACTION_PREVIEW_SCHEMA_VERSION,
        "operation": operation,
        "outcome": "rejected",
        "repository_root": str(repo_root),
        "active_index": str(active_index),
        "starting_head": head_oid,
        "starting_head_ref": head_ref,
        "starting_index_fingerprint": fingerprint_index(active_index),
        "intended_paths": paths,
        "unrelated_staged_change_count": _unrelated_staged_count(repo_root, paths),
        "blockers": blockers,
        "cleanup_complete": False,
        "recovery_artifacts": [],
        "content_included": False,
        "preview_limit_bytes": PREVIEW_DIFF_LIMIT_BYTES,
    }
    if blockers:
        result["cleanup_complete"] = True
        return 1, result, b""

    path_fingerprint, fingerprint_err = _path_fingerprint(repo_root, paths)
    if fingerprint_err:
        result["blockers"].append(fingerprint_err)
        result["cleanup_complete"] = True
        return 1, result, b""

    temp_index, temp_err = create_temp_index(active_index)
    patch_path: Optional[Path] = None
    diff_bytes = b""
    if temp_err or temp_index is None:
        result["blockers"].append(temp_err or "failed to create preview index")
        result["cleanup_complete"] = True
        return 1, result, b""
    try:
        if operation == "patch":
            canonical_diff = (diff_content or "").replace("\r\n", "\n").replace(
                "\r", "\n"
            )
            temp_dir = Path.home() / "tmp"
            temp_dir.mkdir(parents=True, exist_ok=True)
            handle = tempfile.NamedTemporaryFile(
                mode="wb", suffix=".diff", delete=False, dir=temp_dir
            )
            patch_path = Path(handle.name)
            try:
                handle.write(canonical_diff.encode("utf-8"))
                if not canonical_diff.endswith("\n"):
                    handle.write(b"\n")
            finally:
                handle.close()
        env = isolated_git_env(temp_index)
        prepared_tree, prepare_err = prepare_isolated_tree(
            operation,
            repo_root=repo_root,
            env=env,
            paths=paths,
            files=files,
            diff_path=patch_path,
        )
        if prepare_err or prepared_tree is None:
            result["blockers"].append(prepare_err or "failed to prepare preview")
            return _finish_preview(
                1, result, b"", temp_index=temp_index, patch_path=patch_path
            )

        now_fingerprint, now_err = _path_fingerprint(repo_root, paths)
        if now_err or now_fingerprint != path_fingerprint:
            result["blockers"].append(
                now_err or "intended path content changed during preview"
            )
            return _finish_preview(
                1, result, b"", temp_index=temp_index, patch_path=patch_path
            )
        if fingerprint_index(active_index) != result["starting_index_fingerprint"]:
            result["blockers"].append("the Git index changed during preview")
            return _finish_preview(
                1, result, b"", temp_index=temp_index, patch_path=patch_path
            )
        current_head, current_ref = _head(repo_root)
        if current_head != head_oid or current_ref != head_ref:
            result["blockers"].append("HEAD changed during preview")
            return _finish_preview(
                1, result, b"", temp_index=temp_index, patch_path=patch_path
            )

        code, diff_bytes, diff_count, diff_sha256, exceeded, diff_err = _preview_diff(
            repo_root, env, include_diff=include_diff
        )
        if exceeded:
            result["blockers"].append(
                "preview diff exceeds the fixed output limit; narrow the intended paths"
            )
            return _finish_preview(
                1, result, b"", temp_index=temp_index, patch_path=patch_path
            )
        if code != 0:
            result["blockers"].append(
                f"failed to render preview diff: {(diff_err or '').strip()}"
            )
            return _finish_preview(
                1, result, b"", temp_index=temp_index, patch_path=patch_path
            )
        code, names, names_err = run_git(
            ["diff", "--cached", "--name-only", "-z"], repo_root, env=env
        )
        if code != 0:
            result["blockers"].append(
                f"failed to inspect preview paths: {(names_err or '').strip()}"
            )
            return _finish_preview(
                1, result, b"", temp_index=temp_index, patch_path=patch_path
            )
        code, numstat, numstat_err = run_git(
            ["diff", "--cached", "--numstat", "-z"], repo_root, env=env
        )
        if code != 0:
            result["blockers"].append(
                f"failed to inspect preview statistics: {(numstat_err or '').strip()}"
            )
            return _finish_preview(
                1, result, b"", temp_index=temp_index, patch_path=patch_path
            )
        result.update(
            {
                "outcome": "ready",
                "prepared_tree": prepared_tree,
                "diff_sha256": diff_sha256,
                "diff_byte_count": diff_count,
                "changed_file_count": len([name for name in names.split("\0") if name]),
                "binary_file_count": sum(
                    1
                    for entry in numstat.split("\0")
                    if entry.startswith("-\t-\t")
                ),
            }
        )
        return _finish_preview(
            0,
            result,
            diff_bytes if include_diff else b"",
            temp_index=temp_index,
            patch_path=patch_path,
        )
    finally:
        _cleanup_preview(temp_index, patch_path)


def break_transaction_lock(
    repo_root: Path,
    *,
    confirm: bool = False,
) -> Tuple[int, str]:
    """Break only a confirmed stale transaction lock with no pending recovery."""
    active_index, err = resolve_active_index(repo_root)
    if err or active_index is None:
        return 1, err or "Failed to resolve git index"
    lock_path = transaction_lock_path(active_index)
    if not (lock_path.exists() or lock_path.is_symlink()):
        return 0, "No transaction lock is present"
    journal = transaction_journal_path(active_index)
    if journal.exists() or journal.is_symlink():
        return 2, "A recovery journal is present; run lock recover instead"
    if not confirm:
        return 1, "Lock break requires --confirm"
    acquired, acquire_err = acquire_transaction_lock(
        repo_root=repo_root,
        active_index=active_index,
        force=True,
    )
    if acquire_err or acquired is None:
        return 1, acquire_err or "transaction lock could not be replaced"
    release_transaction_lock(acquired)
    return 0, f"Removed confirmed stale transaction lock: {lock_path}"


def recover_transaction(
    repo_root: Path,
    *,
    confirm: bool = False,
) -> Tuple[int, str]:
    """Public diagnostic adapter for durable transaction recovery."""
    return _recover_transaction(repo_root, confirm=confirm)
