#!/usr/bin/env python3
"""Remove generated repository outputs on every supported platform."""

from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path
from typing import Iterable, List


ROOT = Path(__file__).resolve().parents[1]
PRUNED_DIRECTORIES = {".git", ".venv", "venv"}


def _is_pruned(name: str) -> bool:
    return name in PRUNED_DIRECTORIES or name.startswith(".venv-")


def _generated_directories(root: Path, *, build_only: bool) -> Iterable[Path]:
    yield root / "dist"
    yield root / "build"
    if build_only:
        return

    yield root / ".pytest_cache"
    for current, directories, _files in os.walk(root, topdown=True, followlinks=False):
        directories[:] = [name for name in directories if not _is_pruned(name)]
        current_path = Path(current)
        for name in directories:
            if name == "__pycache__" or name.endswith(".egg-info"):
                yield current_path / name


def clean_repository(root: Path, *, build_only: bool = False) -> List[Path]:
    """Remove generated directories below ``root`` and return those removed."""
    removed = []
    targets = sorted(
        set(_generated_directories(root, build_only=build_only)),
        key=lambda path: len(path.parts),
        reverse=True,
    )
    for target in targets:
        if target.is_symlink():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        else:
            continue
        removed.append(target)
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--build-only",
        action="store_true",
        help="remove only wheel and source-distribution build outputs",
    )
    args = parser.parse_args()

    removed = clean_repository(ROOT, build_only=args.build_only)
    noun = "directory" if len(removed) == 1 else "directories"
    print(f"removed {len(removed)} generated {noun}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
