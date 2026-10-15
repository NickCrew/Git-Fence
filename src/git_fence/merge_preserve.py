"""State-bound native fast-forwards with disjoint local changes.

Native Git owns index, worktree and ref updates. No stash or rollback is used.
An interrupted or unverifiable result requires inspection of status and reflog.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .merge import _resolve_commit
from .results import PreservingMergeReport
from .run import resolve_repo_root, run_git
from .safety import mutation_guard
from .transaction import (
    TransactionInterrupted, fingerprint_index, resolve_active_index,
    transaction_journal_path, transaction_lock_path, transaction_signal_guard,
)


def _git(root: Path, args: List[str]) -> str:
    code, output, error = run_git(
        ["-c", "core.fsmonitor=false", *args], root, env={"GIT_OPTIONAL_LOCKS": "0"},
    )
    if code:
        raise ValueError((error or output or "Git inspection failed").strip())
    return output


def _paths(output: str) -> List[str]:
    paths = sorted(set(path for path in output.split("\0") if path))
    if any("\n" in path or "\r" in path for path in paths):
        raise ValueError("Preserving merges do not support newline-containing paths")
    return paths


def _entries(root: Path) -> Dict[str, str]:
    entries = {}
    for record in _git(root, ["ls-files", "--stage", "-z"]).split("\0"):
        if record:
            info, path = record.split("\t", 1)
            mode, _oid, stage = info.split()
            if mode in ("160000", "040000") or stage != "0":
                raise ValueError("Preserving merges require a resolved index without submodules")
            entries[path] = info
    return entries


def _file_state(root: Path, name: str) -> Dict[str, Any]:
    path = root / name
    for parent in path.parents:
        if parent == root:
            break
        if parent.is_symlink():
            raise ValueError(f"Preserved path has a symlink parent: {name}")
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return {"kind": "missing"}
    if stat.S_ISLNK(mode):
        return {"kind": "symlink", "target": os.readlink(path)}
    if not stat.S_ISREG(mode):
        raise ValueError(f"Preserved path must be a file, symlink, or deletion: {name}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return {"kind": "file", "mode": stat.S_IMODE(mode), "sha256": digest.hexdigest()}


def _flags(root: Path) -> Dict[str, str]:
    flags = {}
    for record in _git(root, ["ls-files", "-v", "-z"]).split("\0"):
        if record:
            flag, path = record[0], record[2:]
            if flag.islower() or flag == "S":
                raise ValueError("Preserving merges do not support assume-unchanged or sparse indexes")
            flags[path] = flag
    return flags


def _bool_config(root: Path, name: str) -> bool:
    code, value, error = run_git(["config", "--bool", "--get", name], root)
    if code not in (0, 1):
        raise ValueError(error or f"Cannot inspect {name}")
    return value.strip() == "true"


def _local_paths(root: Path, head: str) -> Tuple[List[str], List[str]]:
    diff = ["diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z"]
    dirty = set(_paths(_git(root, [*diff, "--"])))
    dirty.update(_paths(_git(root, [*diff, "--cached", head, "--"])))
    dirty.update(_paths(_git(root, ["ls-files", "--others", "--exclude-standard", "-z"])))
    ignored = _paths(_git(root, [
        "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z",
    ]))
    return sorted(dirty), ignored


def _staged_changes(root: Path, head: str) -> str:
    # Intent-to-add changes commit semantics without changing ls-files --stage.
    return _git(root, [
        "diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames",
        "--no-ext-diff", "--no-textconv", "--ita-invisible-in-index", head, "--",
    ])


def _snapshot(root: Path, ref: str, index: Path) -> Dict[str, Any]:
    if _bool_config(root, "core.sparseCheckout"):
        raise ValueError("Preserving merges do not support sparse checkouts")
    head = _git(root, ["rev-parse", "--verify", "HEAD"]).strip()
    target, error = _resolve_commit(ref, root)
    if error or target is None:
        raise ValueError(error or "Cannot resolve target")
    code, head_ref, error = run_git(["symbolic-ref", "-q", "HEAD"], root)
    if code not in (0, 1):
        raise ValueError(error or "Cannot resolve HEAD reference")
    incoming = _paths(_git(root, [
        "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z",
        head, target, "--",
    ]))
    target_entries = {}
    for record in _git(root, ["ls-tree", "-r", "-z", target]).split("\0"):
        if record:
            info, path = record.split("\t", 1)
            mode, _kind, oid = info.split()
            if mode == "160000":
                raise ValueError("Preserving merges do not support submodule trees")
            target_entries[path] = f"{mode} {oid} 0"
    dirty, ignored = _local_paths(root, head)
    ignorecase = _bool_config(root, "core.ignorecase")

    def key(path: str) -> str:
        path = unicodedata.normalize("NFC", path.rstrip("/"))
        return path.casefold() if ignorecase else path

    overlap = sorted({local for local in [*dirty, *ignored] for change in incoming
                      if key(local) == key(change)
                      or key(local).startswith(key(change) + "/")
                      or key(change).startswith(key(local) + "/")})
    if overlap:
        raise ValueError("Incoming paths overlap local changes: " + ", ".join(overlap))
    return {
        "root": str(root), "active_index": str(index), "index": fingerprint_index(index),
        "head": head, "head_ref": head_ref.strip(), "ref": ref, "target": target,
        "incoming": incoming, "ignored": ignored, "ignorecase": ignorecase,
        "entries": _entries(root), "flags": _flags(root),
        "staged_changes": _staged_changes(root, head),
        "target_entries": target_entries,
        "files": {path: _file_state(root, path) for path in sorted(dirty)},
    }


def _verify(root: Path, before: Dict[str, Any], head: str, *, merged: bool) -> None:
    if _git(root, ["rev-parse", "HEAD"]).strip() != head:
        raise ValueError("HEAD differs from the expected native merge result")
    if _git(root, ["rev-parse", "--symbolic-full-name", "HEAD"]).strip() != (
        before["head_ref"] or "HEAD"
    ):
        raise ValueError("HEAD reference changed during native merge")
    incoming = set(before["incoming"])
    expected_entries = dict(before["entries"])
    if merged:
        for path in incoming:
            expected_entries.pop(path, None)
            if path in before["target_entries"]:
                expected_entries[path] = before["target_entries"][path]
    if _entries(root) != expected_entries:
        raise ValueError("Index differs from the expected native merge result")
    flags = _flags(root)
    if {p: v for p, v in flags.items() if p not in incoming} != {
        p: v for p, v in before["flags"].items() if p not in incoming
    }:
        raise ValueError("Unrelated index flags changed during native merge")
    if _staged_changes(root, head) != before["staged_changes"]:
        raise ValueError("Staged changes differ from the expected native merge result")
    if {path: _file_state(root, path) for path in before["files"]} != before["files"]:
        raise ValueError("Preserved working files changed during native merge")
    dirty, _ignored = _local_paths(root, head)
    if dirty != sorted(before["files"]):
        raise ValueError("Local changes differ from the expected native merge result")


def git_merge_preserve_unrelated(
    ref: str, *, expected_state: Optional[str] = None,
    dry_run: bool = False, cwd: Optional[Path] = None,
) -> Tuple[int, PreservingMergeReport]:
    """Preview or fast-forward with disjoint changes, pinned to a state token.

    Exit 2 means native Git ran but its outcome needs inspection. No automatic
    rollback touches another session's work. The ordinary clean-tree mode stays strict.
    """
    root, error = resolve_repo_root(cwd)
    report: PreservingMergeReport = {
        "schema_version": 1, "operation": "merge.preserve_unrelated", "outcome": "rejected",
        "repository_root": str(root) if root else "", "starting_head": "", "target_head": "",
        "incoming_paths": [], "preserved_paths": [], "expected_state": "", "blockers": [],
        "cleanup_complete": False, "message": "", "exit_code": 1,
    }
    attempted = False
    index = None
    try:
        if error or root is None:
            raise ValueError(error or "Not a Git repository")
        ref = ref.strip()
        if not ref or ref.startswith("-") or "\0" in ref:
            raise ValueError("Provide a non-option merge ref")
        if dry_run and expected_state is not None:
            raise ValueError("--expect-state is only valid during execution")
        if not dry_run and (expected_state is None or not re.fullmatch(r"[0-9a-f]{64}", expected_state)):
            raise ValueError("Execution requires --expect-state with the preview's 64-character token")
        index, error = resolve_active_index(root)
        if error or index is None:
            raise ValueError(error or "Cannot resolve active index")
        with transaction_signal_guard():
            with mutation_guard(root) as blocker:
                if blocker:
                    raise ValueError(blocker)
                before = _snapshot(root, ref, index)
                report.update(starting_head=before["head"], target_head=before["target"],
                              incoming_paths=before["incoming"], preserved_paths=sorted(before["files"]))
                report["expected_state"] = hashlib.sha256(json.dumps(
                    before, sort_keys=True, ensure_ascii=True,
                ).encode("ascii")).hexdigest()
                if not dry_run and expected_state != report["expected_state"]:
                    raise ValueError("Repository state changed after preview; preview again")
                code, _output, error = run_git(
                    ["merge-base", "--is-ancestor", before["head"], before["target"]], root,
                )
                if code:
                    raise ValueError(error.strip() or "Merge would not be a fast-forward")
                if _snapshot(root, ref, index) != before:
                    raise ValueError("Repository state changed during inspection; preview again")
                if dry_run:
                    report.update(outcome="ready", message="Fast-forward ready; unrelated changes will be preserved", exit_code=0)
                else:
                    attempted = True
                    code, output, error = run_git([
                        "-c", "merge.autoStash=false", "-c", "submodule.recurse=false",
                        "-c", "core.fsmonitor=false",
                        "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore",
                        "--", before["target"],
                    ], root)
                    _verify(root, before, before["target"] if code == 0 else before["head"], merged=code == 0)
                    if code:
                        attempted = False
                        raise ValueError("Native fast-forward failed: " + (error or output).strip())
                    report.update(outcome="fast_forwarded", message="Fast-forwarded; unrelated changes preserved", exit_code=0)
    except (OSError, ValueError, TransactionInterrupted) as exc:
        report["message"] = str(exc)
        report["blockers"].append(str(exc))
        if attempted:
            report.update(outcome="attention_required", exit_code=2,
                          message=str(exc) + "; inspect git status and git reflog; no rollback attempted")
    finally:
        if index is not None:
            markers = [transaction_lock_path(index), transaction_journal_path(index),
                       index.with_name(index.name + ".lock")]
            report["cleanup_complete"] = not any(p.exists() or p.is_symlink() for p in markers)
            if not report["cleanup_complete"] and report["exit_code"] == 0:
                message = "Lock or recovery artifacts remain; inspect git status and git-fence status"
                report["blockers"].append(message)
                report.update(
                    outcome="attention_required" if attempted else "rejected",
                    exit_code=2 if attempted else 1, message=message,
                )
    return report["exit_code"], report
