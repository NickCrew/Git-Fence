"""Narrow helpers shared by copied-index operations."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional

from .run import run_git


def _git(args: List[str], root: Path, env: Optional[Dict[str, str]] = None) -> str:
    code, output, error = run_git(
        ["-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false", *args],
        root, env=env,
    )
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


def _entries(root: Path, env: Optional[Dict[str, str]] = None) -> Dict[str, List[str]]:
    entries: Dict[str, List[str]] = {}
    for record in _git(["ls-files", "--stage", "-z"], root, env).split("\0"):
        if record:
            info, path = record.split("\t", 1)
            entries.setdefault(path, []).append(info)
    return entries


