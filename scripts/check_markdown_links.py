#!/usr/bin/env python3
"""Check repository Markdown links without making network requests."""

from __future__ import annotations

import argparse
import html
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.+?)\s*$")
_REFERENCE = re.compile(r"^[ \t]{0,3}\[([^]]+)\]:[ \t]*(.*)$")
_HTML_ANCHOR = re.compile(
    r"<(?:a|[^>]+?)[^>]*?\s(?:id|name)\s*=\s*(['\"])(.*?)\1",
    re.IGNORECASE,
)
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_BAD_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")
_TITLE = re.compile(r'^(?:"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|\([^)]*\))$')
_SKIP_DIRS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    ".worktrees",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
}


@dataclass(frozen=True)
class Link:
    source: Path
    line: int
    destination: str
    is_image: bool


@dataclass(frozen=True)
class Problem:
    source: Path
    line: int
    message: str


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _blank(text: str) -> str:
    return "".join("\n" if char == "\n" else " " for char in text)


def _mask_nonprose(text: str, *, mask_inline_code: bool = True) -> str:
    """Hide code and HTML comments while preserving offsets."""
    lines = text.splitlines(keepends=True)
    masked: List[str] = []
    fence_char = ""
    fence_size = 0
    for line in lines:
        match = _FENCE.match(line)
        if not fence_char:
            if match:
                marker = match.group(1)
                fence_char = marker[0]
                fence_size = len(marker)
                masked.append(_blank(line))
            elif line.startswith(("    ", "\t")):
                masked.append(_blank(line))
            else:
                masked.append(line)
            continue
        masked.append(_blank(line))
        if (
            match
            and match.group(1)[0] == fence_char
            and len(match.group(1)) >= fence_size
        ):
            fence_char = ""
            fence_size = 0

    result = "".join(masked)
    result = re.sub(r"<!--[\s\S]*?-->", lambda match: _blank(match.group(0)), result)

    if not mask_inline_code:
        return result

    characters = list(result)
    index = 0
    while index < len(characters):
        if characters[index] != "`":
            index += 1
            continue
        run_end = index
        while run_end < len(characters) and characters[run_end] == "`":
            run_end += 1
        marker = "`" * (run_end - index)
        closing = result.find(marker, run_end)
        if closing == -1:
            index = run_end
            continue
        for position in range(index, closing + len(marker)):
            if characters[position] != "\n":
                characters[position] = " "
        index = closing + len(marker)
    return "".join(characters)


def _find_closing_square(text: str, start: int) -> Optional[int]:
    depth = 1
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _is_escaped(text: str, offset: int) -> bool:
    backslashes = 0
    offset -= 1
    while offset >= 0 and text[offset] == "\\":
        backslashes += 1
        offset -= 1
    return backslashes % 2 == 1


def _find_closing_parenthesis(text: str, start: int) -> Optional[int]:
    depth = 1
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _split_destination(raw: str) -> Tuple[Optional[str], Optional[str]]:
    value = raw.strip()
    if not value:
        return None, "empty link destination"

    if value.startswith("<"):
        closing = value.find(">", 1)
        if closing == -1:
            return None, "unterminated angle-bracket link destination"
        destination = value[1:closing]
        remainder = value[closing + 1 :].strip()
    else:
        index = 0
        while index < len(value):
            if value[index] == "\\" and index + 1 < len(value):
                index += 2
                continue
            if value[index].isspace():
                break
            index += 1
        destination = value[:index]
        remainder = value[index:].strip()

    if not destination:
        return None, "empty link destination"
    if remainder and not _TITLE.fullmatch(remainder):
        return None, "invalid link title or unescaped whitespace in destination"
    destination = re.sub(r"\\([\\()`<>\[\]{} ])", r"\1", destination)
    return destination, None


def _normalize_reference(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _reference_definitions(
    source: Path, text: str
) -> Tuple[Dict[str, Tuple[str, int]], str, List[Problem]]:
    definitions: Dict[str, Tuple[str, int]] = {}
    problems: List[Problem] = []
    output: List[str] = []
    for line_number, line in enumerate(text.splitlines(keepends=True), 1):
        match = _REFERENCE.match(line)
        if not match:
            output.append(line)
            continue
        destination, error = _split_destination(match.group(2))
        if error:
            problems.append(Problem(source, line_number, error))
        elif destination is not None:
            definitions[_normalize_reference(match.group(1))] = (
                destination,
                line_number,
            )
        output.append(_blank(line))
    return definitions, "".join(output), problems


def extract_links(source: Path, original: str) -> Tuple[List[Link], List[Problem]]:
    """Return links and syntax problems found in one Markdown document."""
    masked = _mask_nonprose(original)
    definitions, text, problems = _reference_definitions(source, masked)
    links: List[Link] = []
    index = 0
    while index < len(text):
        if text[index] != "[" or _is_escaped(text, index):
            index += 1
            continue
        is_image = (
            index > 0
            and text[index - 1] == "!"
            and not _is_escaped(text, index - 1)
        )
        closing = _find_closing_square(text, index + 1)
        if closing is None:
            index += 1
            continue
        label = text[index + 1 : closing]
        following = closing + 1
        line = _line_number(text, index)

        if following < len(text) and text[following] == "(":
            end = _find_closing_parenthesis(text, following + 1)
            if end is None:
                problems.append(Problem(source, line, "unterminated link destination"))
                index = following + 1
                continue
            destination, error = _split_destination(text[following + 1 : end])
            if error:
                problems.append(Problem(source, line, error))
            elif destination is not None:
                links.append(Link(source, line, destination, is_image))
            index = end + 1
            continue

        if following < len(text) and text[following] == "[":
            reference_end = _find_closing_square(text, following + 1)
            if reference_end is None:
                problems.append(Problem(source, line, "unterminated link reference"))
                index = following + 1
                continue
            reference = text[following + 1 : reference_end] or label
            definition = definitions.get(_normalize_reference(reference))
            if definition is None:
                problems.append(
                    Problem(source, line, f"undefined link reference: {reference!r}")
                )
            else:
                links.append(Link(source, line, definition[0], is_image))
            index = reference_end + 1
            continue

        definition = definitions.get(_normalize_reference(label))
        if definition is not None:
            links.append(Link(source, line, definition[0], is_image))
        index = closing + 1
    return links, problems


def _heading_text(value: str) -> str:
    value = re.sub(r"[ \t]+#+[ \t]*$", "", value)
    value = re.sub(r"!\[([^]]*)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"<[^>]+>", "", value)
    value = html.unescape(value)
    return value.replace("`", "").replace("*", "").replace("~", "")


def _slug(value: str) -> str:
    output: List[str] = []
    for char in _heading_text(value).strip().lower():
        category = unicodedata.category(char)
        if category.startswith("P") and char not in {"-", "_"}:
            continue
        if category.startswith("S"):
            continue
        output.append(char)
    return re.sub(r"\s", "-", "".join(output))


def heading_fragments(text: str) -> Set[str]:
    """Return GitHub-style heading fragments and explicit HTML anchors."""
    masked = _mask_nonprose(text, mask_inline_code=False)
    fragments: Set[str] = set()
    counts: Dict[str, int] = {}
    for line in masked.splitlines():
        match = _HEADING.match(line)
        if match:
            base = _slug(match.group(2))
            count = counts.get(base, 0)
            fragment = base if count == 0 else f"{base}-{count}"
            counts[base] = count + 1
            fragments.add(fragment)
        for anchor in _HTML_ANCHOR.finditer(line):
            fragments.add(anchor.group(2))
    return fragments


def _valid_percent_encoding(value: str) -> bool:
    return _BAD_PERCENT.search(value) is None


def _external_problem(destination: str) -> Optional[str]:
    if not _valid_percent_encoding(destination):
        return "invalid percent escape in link destination"
    if any(char.isspace() or ord(char) < 32 for char in destination):
        return "whitespace or control character in link destination"

    try:
        parsed = urlsplit(destination)
    except ValueError as error:
        return f"invalid external link: {error}"
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        if not parsed.netloc:
            return f"invalid {scheme} link: missing host"
        return None
    if scheme == "mailto":
        if not parsed.path or "@" not in parsed.path:
            return "invalid mailto link: missing address"
        return None
    if scheme == "data":
        if "," not in destination[5:] or not destination.rsplit(",", 1)[1]:
            return "invalid data link: missing payload"
        return None
    return f"unsupported link scheme: {scheme}"


def _inside_root(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath((str(path), str(root))) == str(root)
    except ValueError:
        return False


def _has_exact_case(path: Path, root: Path) -> bool:
    """Return whether every path component uses its on-disk spelling."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    current = root
    for part in relative.parts:
        try:
            names = {child.name for child in current.iterdir()}
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            return False
        if part not in names:
            return False
        current = current / part
    return True


def _absolute_lexical(path: Path) -> Path:
    """Make a path absolute without resolving symlinks or normalizing case."""
    return Path(os.path.abspath(str(path)))


def check_links(root: Path, markdown_files: Iterable[Path]) -> List[Problem]:
    """Validate links in Markdown files rooted at *root*."""
    resolved_root = root.resolve()
    files = sorted((Path(path) for path in markdown_files), key=lambda path: str(path))
    documents: Dict[Path, str] = {}
    problems: List[Problem] = []
    links: List[Link] = []
    for discovered_source in files:
        source = _absolute_lexical(
            discovered_source
            if discovered_source.is_absolute()
            else resolved_root / discovered_source
        )
        resolved_source = source.resolve()
        if not _inside_root(resolved_source, resolved_root):
            problems.append(
                Problem(source, 1, "Markdown source leaves repository")
            )
            continue
        if not source.exists():
            problems.append(Problem(source, 1, "missing Markdown source"))
            continue
        text = source.read_text(encoding="utf-8")
        documents[resolved_source] = text
        found, syntax_problems = extract_links(source, text)
        links.extend(found)
        problems.extend(syntax_problems)

    fragment_cache: Dict[Path, Set[str]] = {}
    for link in links:
        destination = link.destination
        if link.is_image:
            if _SCHEME.match(destination):
                external_error = _external_problem(destination)
                if external_error:
                    problems.append(Problem(link.source, link.line, external_error))
                continue
            elif not _valid_percent_encoding(destination):
                external_error = "invalid percent escape in link destination"
            else:
                external_error = None
            if external_error:
                problems.append(Problem(link.source, link.line, external_error))
                continue
        if _SCHEME.match(destination):
            external_error = _external_problem(destination)
            if external_error:
                problems.append(Problem(link.source, link.line, external_error))
            continue
        if not _valid_percent_encoding(destination):
            problems.append(
                Problem(
                    link.source,
                    link.line,
                    "invalid percent escape in link destination",
                )
            )
            continue

        try:
            parsed = urlsplit(destination)
        except ValueError as error:
            problems.append(
                Problem(link.source, link.line, f"invalid local link: {error}")
            )
            continue
        raw_path = unquote(parsed.path)
        fragment = unquote(parsed.fragment)
        has_fragment = "#" in destination
        if not raw_path and not fragment:
            problems.append(
                Problem(link.source, link.line, "empty local link destination")
            )
            continue
        if has_fragment and not fragment:
            problems.append(Problem(link.source, link.line, "empty heading fragment"))
            continue
        if not raw_path:
            lexical_target = link.source
        elif raw_path.startswith("/"):
            lexical_target = resolved_root / raw_path.lstrip("/")
        else:
            lexical_target = link.source.parent / raw_path
        lexical_target = _absolute_lexical(lexical_target)
        resolved_target = lexical_target.resolve()
        if not _inside_root(resolved_target, resolved_root):
            problems.append(
                Problem(
                    link.source,
                    link.line,
                    f"local link leaves repository: {destination}",
                )
            )
            continue
        if not lexical_target.exists() or not _has_exact_case(
            lexical_target, resolved_root
        ):
            problems.append(
                Problem(link.source, link.line, f"missing local target: {destination}")
            )
            continue
        if not fragment:
            continue
        if link.is_image:
            continue
        if resolved_target.suffix.lower() not in {".md", ".markdown"}:
            problems.append(
                Problem(
                    link.source,
                    link.line,
                    f"heading fragment targets a non-Markdown file: {destination}",
                )
            )
            continue
        if resolved_target not in fragment_cache:
            target_text = documents.get(resolved_target)
            if target_text is None:
                target_text = resolved_target.read_text(encoding="utf-8")
            fragment_cache[resolved_target] = heading_fragments(target_text)
        if fragment not in fragment_cache[resolved_target]:
            problems.append(
                Problem(
                    link.source,
                    link.line,
                    f"missing heading fragment: {destination}",
                )
            )
    return sorted(
        problems, key=lambda item: (str(item.source), item.line, item.message)
    )


def discover_markdown(root: Path) -> List[Path]:
    """Find repository Markdown, preferring Git's tracked and unignored view."""
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        return [
            root / item
            for item in sorted(result.stdout.split("\0"))
            if item and Path(item).suffix.lower() in {".md", ".markdown"}
        ]

    files: List[Path] = []
    for directory, names, filenames in os.walk(root):
        names[:] = sorted(name for name in names if name not in _SKIP_DIRS)
        for filename in sorted(filenames):
            if filename.lower().endswith((".md", ".markdown")):
                files.append(Path(directory) / filename)
    return files


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="repository root to inspect (defaults to this script's repository)",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    problems = check_links(root, discover_markdown(root))
    for problem in problems:
        try:
            source = problem.source.relative_to(root)
        except ValueError:
            source = problem.source
        print(f"{source}:{problem.line}: {problem.message}")
    if problems:
        print(f"Markdown link check failed with {len(problems)} problem(s).")
        return 1
    print("Markdown link check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
