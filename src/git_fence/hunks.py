"""Read-only, content-bound discovery and selection of unstaged text hunks."""

from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from .results import HunkInventory, HunkRecord
from .run import resolve_repo_root, run_git
from .transaction import canonicalize_repo_paths, literal_pathspec

_HUNK_HEADER = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)(?:\n)?$"
)
_MIN_SELECTOR_LENGTH = 8
_SHORT_ID_LENGTH = 12


@dataclass(frozen=True)
class _Hunk:
    record: HunkRecord
    header: str
    body: str


def _decode_git_path(raw: str) -> str:
    value = raw.strip()
    if value == "/dev/null":
        return value
    if value.startswith('"') and value.endswith('"'):
        try:
            decoded = ast.literal_eval(value)
            if isinstance(decoded, str):
                value = decoded
        except (SyntaxError, ValueError):
            pass
    if value.startswith(("a/", "b/")):
        value = value[2:]
    return value


def _section_path(header: Sequence[str]) -> Optional[str]:
    old_path: Optional[str] = None
    new_path: Optional[str] = None
    for line in header:
        if line.startswith("--- "):
            old_path = _decode_git_path(line[4:].split("\t", 1)[0])
        elif line.startswith("+++ "):
            new_path = _decode_git_path(line[4:].split("\t", 1)[0])
    if new_path and new_path != "/dev/null":
        return new_path
    if old_path and old_path != "/dev/null":
        return old_path
    return None


def _diff_sections(diff: str) -> List[List[str]]:
    sections: List[List[str]] = []
    current: List[str] = []
    for line in diff.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if current:
                sections.append(current)
            current = [line]
        elif current:
            current.append(line)
    if current:
        sections.append(current)
    return sections


def _parse_hunks(diff: str, starting_head: str) -> Tuple[List[_Hunk], int]:
    parsed: List[_Hunk] = []
    binary_files = 0
    for section in _diff_sections(diff):
        starts = [index for index, line in enumerate(section) if line.startswith("@@ ")]
        if not starts:
            if any(
                line.startswith("GIT binary patch") or line.startswith("Binary files ")
                for line in section
            ):
                binary_files += 1
            continue
        header = section[: starts[0]]
        path = _section_path(header)
        if path is None:
            continue
        header_text = "".join(header)
        for position, start in enumerate(starts):
            end = starts[position + 1] if position + 1 < len(starts) else len(section)
            body = "".join(section[start:end])
            match = _HUNK_HEADER.match(section[start])
            if match is None:
                continue
            old_start = int(match.group(1))
            old_count = int(match.group(2) or "1")
            new_start = int(match.group(3))
            new_count = int(match.group(4) or "1")
            context = match.group(5).strip()
            body_lines = section[start + 1 : end]
            additions = sum(
                1 for line in body_lines if line.startswith("+") and not line.startswith("+++")
            )
            deletions = sum(
                1 for line in body_lines if line.startswith("-") and not line.startswith("---")
            )
            digest = hashlib.sha256()
            digest.update(b"git-fence-hunk-v1\0")
            digest.update(starting_head.encode("ascii"))
            digest.update(b"\0")
            digest.update(header_text.encode("utf-8", errors="surrogateescape"))
            digest.update(body.encode("utf-8", errors="surrogateescape"))
            hunk_id = digest.hexdigest()
            record: HunkRecord = {
                "id": hunk_id,
                "short_id": hunk_id[:_SHORT_ID_LENGTH],
                "path": path,
                "old_start": old_start,
                "old_count": old_count,
                "new_start": new_start,
                "new_count": new_count,
                "context": context,
                "additions": additions,
                "deletions": deletions,
            }
            parsed.append(_Hunk(record=record, header=header_text, body=body))
    return parsed, binary_files


def _discover(
    files: List[str], cwd: Optional[Path]
) -> Tuple[Optional[Path], List[str], str, List[_Hunk], int, Optional[str]]:
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return None, [], "", [], 0, error or "Not a git repository"
    work_cwd = cwd or repo_root
    if not files:
        return repo_root, [], "", [], 0, "At least one file is required"
    for raw in files:
        candidate = Path(raw) if Path(raw).is_absolute() else work_cwd / raw
        if raw == "." or candidate.is_dir():
            return (
                repo_root,
                [],
                "",
                [],
                0,
                f'"{raw}" is a directory; list specific files instead',
            )
    paths, path_error = canonicalize_repo_paths(
        files, cwd=work_cwd, repo_root=repo_root
    )
    if path_error or paths is None:
        return repo_root, [], "", [], 0, path_error or "Failed to resolve paths"
    code, head, head_error = run_git(["rev-parse", "--verify", "HEAD"], repo_root)
    starting_head = head.strip().lower()
    if code != 0 or not starting_head:
        return (
            repo_root,
            paths,
            "",
            [],
            0,
            f"Cannot discover hunks without HEAD: {(head_error or head).strip()}",
        )
    args = [
        "diff",
        "--binary",
        "--full-index",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--",
        *[literal_pathspec(path) for path in paths],
    ]
    code, diff, diff_error = run_git(args, repo_root)
    if code != 0:
        return (
            repo_root,
            paths,
            starting_head,
            [],
            0,
            f"Failed to inspect hunks: {(diff_error or diff).strip()}",
        )
    hunks, binary_files = _parse_hunks(diff, starting_head)
    return repo_root, paths, starting_head, hunks, binary_files, None


def _select(hunks: List[_Hunk], selectors: Sequence[str]) -> Tuple[List[_Hunk], Optional[str]]:
    if not selectors:
        return hunks, None
    selected: List[_Hunk] = []
    seen = set()
    for raw in selectors:
        selector = raw.lower()
        if len(selector) < _MIN_SELECTOR_LENGTH or not re.fullmatch(
            r"[0-9a-f]+", selector
        ):
            return [], (
                f"Hunk selector '{raw}' must be at least {_MIN_SELECTOR_LENGTH} "
                "hexadecimal characters"
            )
        matches = [item for item in hunks if item.record["id"].startswith(selector)]
        if not matches:
            return [], f"Hunk selector '{raw}' does not match the current diff"
        if len(matches) > 1:
            return [], f"Hunk selector '{raw}' is ambiguous"
        hunk_id = matches[0].record["id"]
        if hunk_id in seen:
            return [], f"Hunk selector '{raw}' was supplied more than once"
        seen.add(hunk_id)
        selected.append(matches[0])
    order = {item.record["id"]: index for index, item in enumerate(hunks)}
    selected.sort(key=lambda item: order[item.record["id"]])
    return selected, None


def git_hunks(
    files: List[str],
    *,
    selectors: Sequence[str] = (),
    cwd: Optional[Path] = None,
) -> Tuple[int, HunkInventory]:
    """Return content-free metadata for current unstaged text hunks."""
    repo_root, paths, head, hunks, binary_files, error = _discover(files, cwd)
    selected, select_error = _select(hunks, selectors) if error is None else ([], None)
    blocker = error or select_error
    inventory: HunkInventory = {
        "schema_version": 1,
        "operation": "hunks",
        "outcome": "rejected" if blocker else "ready",
        "repository_root": str(repo_root) if repo_root is not None else "",
        "starting_head": head,
        "intended_paths": paths,
        "hunks": [item.record for item in selected],
        "binary_file_count": binary_files,
        "content_included": False,
        "blockers": [blocker] if blocker else [],
        "cleanup_complete": True,
    }
    return (1 if blocker else 0), inventory


def selected_hunk_diff(
    files: List[str], selectors: Sequence[str], *, cwd: Optional[Path] = None
) -> Tuple[Optional[str], Optional[str]]:
    """Build one patch containing only the selected current hunks."""
    _repo, _paths, _head, hunks, _binary_files, error = _discover(files, cwd)
    if error:
        return None, error
    if not selectors:
        return None, "At least one --hunk selector is required"
    selected, select_error = _select(hunks, selectors)
    if select_error:
        return None, select_error
    grouped: dict[str, List[str]] = {}
    for item in selected:
        grouped.setdefault(item.header, []).append(item.body)
    return "".join(header + "".join(bodies) for header, bodies in grouped.items()), None
