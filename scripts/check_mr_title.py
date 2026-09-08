#!/usr/bin/env python3
"""Reject a merge request title that is not a Conventional Commit.

The squash title becomes the canonical commit on the default branch and drives
the version the release job computes, so a malformed title silently produces a
wrong release rather than an obvious error.
"""

from __future__ import annotations

import os
import re
import sys

PATTERN = re.compile(
    r"^(feat|fix|perf|revert|docs|test|ci|build|chore|refactor|style)"
    r"(\([\w.\-/ ]+\))?!?: .+"
)


def main() -> int:
    title = os.environ.get("CI_MERGE_REQUEST_TITLE", "")
    if not title:
        print("CI_MERGE_REQUEST_TITLE is unset; nothing to check.")
        return 0
    if not PATTERN.match(title):
        print(f"Merge request title is not a Conventional Commit: {title!r}")
        print("Expected '<type>(<scope>): <summary>', for example:")
        print("  fix(transaction): release the lock when the ref compare fails")
        return 1
    print(f"ok: {title}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
