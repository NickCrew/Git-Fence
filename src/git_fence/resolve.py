"""Accept explicit conflict resolutions without advancing native Git state."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .results import ResolveReport
from .run import resolve_repo_root, run_git
from .safety import _native_operation_guard, _mutation_preflight
from .transaction import (
    TransactionInterrupted,
    _acquire_git_index_lock_from,
    _unfinished_git_operation,
    _unlink_git_lock_if_linked,
    canonicalize_repo_paths,
    cleanup_temp_index_checked,
    create_temp_index,
    fingerprint_index,
    isolated_git_env,
    literal_pathspec,
    resolve_active_index,
    transaction_signal_guard,
)

_OPERATIONS = frozenset({"merge", "rebase", "rebase (apply backend)"})
_METADATA = (
    "MERGE_HEAD", "MERGE_MSG", "MERGE_MODE", "AUTO_MERGE",
    "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer",
)


def _git(args: List[str], root: Path, env: Optional[Dict[str, str]] = None) -> str:
    code, output, error = run_git(args, root, env=env)
    if code:
        raise ValueError((error or output or "Git inspection failed").strip())
    return output


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=True).encode("ascii")
    ).hexdigest()


def _file_state(path: Path) -> Dict[str, Any]:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return {"kind": "missing"}
    if stat.S_ISLNK(mode):
        return {"kind": "symlink", "target": os.readlink(path)}
    if not stat.S_ISREG(mode):
        raise ValueError(f"Resolution path must be a file, symlink, or deletion: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return {"kind": "file", "mode": stat.S_IMODE(mode), "sha256": digest.hexdigest()}


def _raise_walk_error(error: OSError) -> None:
    raise error


def _metadata(root: Path) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for name in _METADATA:
        raw = _git(["rev-parse", "--path-format=absolute", "--git-path", name], root).strip()
        path = Path(raw)
        if path.is_symlink():
            raise ValueError(f"Native operation metadata is a symlink: {path}")
        if path.is_dir():
            files: Dict[str, Any] = {}
            for directory, directories, filenames in os.walk(path, onerror=_raise_walk_error):
                for entry in directories:
                    if (Path(directory) / entry).is_symlink():
                        raise ValueError("Native operation metadata contains a directory symlink")
                for entry in filenames:
                    item = Path(directory) / entry
                    files[item.relative_to(path).as_posix()] = _file_state(item)
            result[name] = files
        else:
            result[name] = _file_state(path)
    return result


def _snapshot(root: Path, index: Path, paths: List[str]) -> Dict[str, Any]:
    canonical, error = canonicalize_repo_paths(paths, cwd=root, repo_root=root)
    if error or canonical != paths:
        raise ValueError(error or "Resolution paths changed during preparation")
    code, ref, error = run_git(["symbolic-ref", "-q", "HEAD"], root)
    if code not in (0, 1):
        raise ValueError(error or "Cannot inspect HEAD reference")
    return {
        "repository_root": str(root), "active_index": str(index),
        "head": _git(["rev-parse", "--verify", "HEAD"], root).strip(),
        "head_ref": ref.strip(),
        "metadata": _metadata(root),
        "working_files": {path: _file_state(root / path) for path in paths},
        "index": fingerprint_index(index),
    }


def _entries(root: Path, env: Optional[Dict[str, str]] = None) -> Dict[str, List[str]]:
    entries: Dict[str, List[str]] = {}
    for record in _git(["ls-files", "--stage", "-z"], root, env).split("\0"):
        if record:
            info, path = record.split("\t", 1)
            entries.setdefault(path, []).append(info)
    return entries


def _prepare(
    root: Path, index: Path, paths: List[str], report: ResolveReport,
    *, dry_run: bool, expected_state: Optional[str], show_diff: bool,
) -> None:
    before = _snapshot(root, index, paths)
    original = _entries(root)
    conflicts = {path for path, entries in original.items()
                 if any(entry.split()[2] != "0" for entry in entries)}
    for path in paths:
        if path not in conflicts:
            raise ValueError(f"Path is not currently unmerged: {path}")
        if any(entry.startswith("160000 ") for entry in original[path]):
            raise ValueError(f"Submodule conflict resolutions are not supported: {path}")
    report["starting_head"] = before["head"]
    report["unfinished_operation"] = _unfinished_git_operation(root) or ""
    temporary, error = create_temp_index(index)
    if error or temporary is None:
        raise ValueError(error or "Cannot prepare resolution index")
    git_lock = index.with_name(index.name + ".lock")
    prepared_fingerprint = ""
    try:
        shutil.copyfile(index, temporary)
        env = isolated_git_env(temporary)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        _git([
            "-c", "core.splitIndex=false", "-c", "core.fsmonitor=false",
            "add", "--all", "--", *[literal_pathspec(path) for path in paths],
        ], root, env)
        prepared_fingerprint = fingerprint_index(temporary)
        prepared = _entries(root, env)
        if {path: entries for path, entries in original.items() if path not in paths} != {
            path: entries for path, entries in prepared.items() if path not in paths
        }:
            raise ValueError("Resolution preparation changed unrelated index entries")
        for path in paths:
            if any(entry.split()[2] != "0" for entry in prepared.get(path, [])):
                raise ValueError(f"Path remains unmerged after preparation: {path}")
        if _snapshot(root, index, paths) != before:
            raise ValueError("Repository state changed during resolution preparation")
        report["expected_state"] = _digest({"before": before, "prepared": prepared, "paths": paths})
        report["remaining_conflicts"] = sorted(conflicts.difference(paths))
        report["resolutions"] = [
            {"path": path, "action": "stage" if path in prepared else "delete",
             "entry": prepared.get(path, [""])[0]}
            for path in paths
        ]
        if show_diff:
            report["diff"] = _git([
                "diff", "--cached", "--no-ext-diff", "--no-textconv", "--binary",
                before["head"],
                "--", *[literal_pathspec(path) for path in paths],
            ], root, env)
        if fingerprint_index(temporary) != prepared_fingerprint:
            raise ValueError("Prepared resolution index changed during inspection")
        if dry_run:
            report["outcome"] = "ready"
            report["message"] = f"Resolution ready for {len(paths)} path(s)"
            return
        if expected_state != report["expected_state"]:
            raise ValueError("Resolution state changed after preview; preview again")
        identity, error = _acquire_git_index_lock_from(temporary, git_lock)
        if error:
            raise ValueError(error)
        with git_lock.open("r+b") as handle:
            os.fsync(handle.fileno())
        current = _snapshot(root, index, paths)
        lock_fingerprint = fingerprint_index(git_lock)
        lock_stat = git_lock.lstat()
        prepared_stat = temporary.lstat()
        if (current != before
                or not stat.S_ISREG(lock_stat.st_mode)
                or (lock_stat.st_dev, lock_stat.st_ino) != identity
                or lock_fingerprint != prepared_fingerprint
                or not stat.S_ISREG(prepared_stat.st_mode)
                or (prepared_stat.st_dev, prepared_stat.st_ino) != identity):
            raise ValueError("Resolution state or index lock changed before publication")
        os.replace(git_lock, index)
        report["outcome"] = "resolved"
        report["message"] = f"Marked {len(paths)} path(s) resolved; native operation remains active"
        if fingerprint_index(index) != prepared_fingerprint:
            raise ValueError("Index changed after resolution publication; inspect native Git state")
        after = _snapshot(root, index, paths)
        after["index"] = before["index"]
        if after != before:
            raise ValueError(
                "Native operation or working files changed after publication; inspect Git state"
            )
    except (OSError, ValueError, TransactionInterrupted):
        if prepared_fingerprint and fingerprint_index(index) == prepared_fingerprint:
            report["outcome"] = "resolved"
        raise
    finally:
        _unlink_git_lock_if_linked(git_lock, temporary)
        cleanup_error = cleanup_temp_index_checked(temporary)
        if cleanup_error:
            report["blockers"].append(cleanup_error)


def git_resolve(
    files: List[str], *, expected_state: Optional[str] = None,
    dry_run: bool = False, show_diff: bool = False, cwd: Optional[Path] = None,
) -> Tuple[int, ResolveReport]:
    """Preview or stage explicit resolutions in an active merge or rebase.

    Execution requires the preview's expected_state. Only the index is published;
    native operation metadata, refs, and working files are never intentionally changed.
    """
    root, error = resolve_repo_root(cwd)
    report: ResolveReport = {
        "schema_version": 1, "operation": "resolve", "outcome": "rejected",
        "repository_root": str(root) if root else "", "starting_head": "",
        "intended_paths": [], "unfinished_operation": "", "expected_state": "",
        "remaining_conflicts": [], "resolutions": [], "blockers": [],
        "cleanup_complete": False, "message": "", "exit_code": 1,
    }
    try:
        if error or root is None:
            raise ValueError(error or "Not a Git repository")
        if not files or any(not path or "\0" in path for path in files):
            raise ValueError("List explicit conflict file paths")
        if show_diff and not dry_run:
            raise ValueError("--show-diff requires --dry-run")
        if dry_run and expected_state is not None:
            raise ValueError("--expect-state is only valid during execution")
        if not dry_run and (expected_state is None or not re.fullmatch(r"[0-9a-f]{64}", expected_state)):
            raise ValueError("Execution requires --expect-state with the preview's 64-character token")
        paths, error = canonicalize_repo_paths(files, cwd=cwd or root, repo_root=root)
        if error or paths is None:
            raise ValueError(error or "Cannot resolve paths")
        paths = sorted(set(paths))
        report["intended_paths"] = paths
        if _unfinished_git_operation(root) not in _OPERATIONS:
            raise ValueError("Resolve requires an active merge or rebase")
        index, error = resolve_active_index(root)
        if error or index is None:
            raise ValueError(error or "Cannot resolve active index")
        git_lock = index.with_name(index.name + ".lock")
        if git_lock.exists() or git_lock.is_symlink():
            raise ValueError("Git index lock is present")
        with transaction_signal_guard():
            with _native_operation_guard(
                root, allowed_operations=_OPERATIONS, allow_unmerged_paths=True,
            ) as guard_error:
                if guard_error:
                    raise ValueError(guard_error)
                if _unfinished_git_operation(root) not in _OPERATIONS:
                    raise ValueError("Native operation changed before resolution preparation")
                _prepare(root, index, paths, report, dry_run=dry_run,
                         expected_state=expected_state, show_diff=show_diff)
    except (OSError, ValueError, TransactionInterrupted) as exc:
        report["blockers"].append(str(exc))
    if root is not None:
        code, state = _mutation_preflight(
            root, allowed_unfinished_operations=_OPERATIONS, allow_unmerged_paths=True,
        )
        symlink_lock = bool(
            state["active_index"] and Path(state["active_index"] + ".lock").is_symlink()
        )
        report["cleanup_complete"] = code == 0 and not symlink_lock and not any(
            "clean preview index" in blocker for blocker in report["blockers"]
        )
        if (code or symlink_lock) and not report["blockers"]:
            report["blockers"].extend(state["blockers"] or ["Git index lock is present"])
    success = not report["blockers"] and report["outcome"] in {"ready", "resolved"}
    report["exit_code"] = 0 if success else 1
    if not success:
        report["message"] = "; ".join(report["blockers"])
        if report["outcome"] == "resolved":
            report["message"] = (
                "Resolution index was published; inspect native Git state: " + report["message"]
            )
    return report["exit_code"], report
