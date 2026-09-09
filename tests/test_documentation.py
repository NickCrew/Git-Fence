"""Keep the shipped CLI and its documentation reference synchronized."""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Iterator, Tuple

import pytest

import git_atomic
from git_atomic.standalone_cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
COMMAND_REFERENCE = ROOT / "docs" / "command-reference.md"
README = ROOT / "README.md"
PYTHON_API_REFERENCE = ROOT / "docs" / "python-api.md"


def _command_parsers() -> Iterator[Tuple[str, object]]:
    pending = [("", build_parser())]
    while pending:
        prefix, parser = pending.pop()
        for action in parser._actions:
            choices = getattr(action, "choices", None)
            if not choices:
                continue
            for name, child in choices.items():
                command = f"{prefix} {name}".strip()
                yield command, child
                pending.append((command, child))


def _section(text: str, command: str) -> str:
    marker = f"<!-- cli:{command} -->"
    start = text.index(marker)
    match = re.search(r"\n## (?!=)", text[start + len(marker) :])
    if match is None:
        return text[start:]
    return text[start : start + len(marker) + match.start()]


@pytest.mark.unit
def test_command_reference_covers_every_parser_and_option() -> None:
    reference = COMMAND_REFERENCE.read_text(encoding="utf-8")

    root_parser = build_parser()
    global_section = _section(reference, "global")
    for action in root_parser._actions:
        for option in action.option_strings:
            if option not in {"-h", "--help"}:
                assert option in global_section, (
                    f"global option {option} is missing from the reference"
                )

    for command, parser in _command_parsers():
        section = _section(reference, command)
        for action in parser._actions:
            for option in action.option_strings:
                if option not in {"-h", "--help"}:
                    assert option in section, (
                        f"{command} option {option} is missing from its reference section"
                    )


@pytest.mark.unit
def test_readme_cli_examples_parse() -> None:
    readme = README.read_text(encoding="utf-8")
    block = readme.split("<!-- cli-examples:start -->", 1)[1].split(
        "<!-- cli-examples:end -->", 1
    )[0]
    commands = [
        line.strip()
        for line in block.splitlines()
        if line.strip().startswith("git atomic ")
    ]

    parser = build_parser()
    for command in commands:
        parser.parse_args(shlex.split(command)[2:])


@pytest.mark.unit
def test_python_api_reference_covers_exactly_the_public_exports() -> None:
    reference = PYTHON_API_REFERENCE.read_text(encoding="utf-8")
    documented = re.findall(r"<!-- api:([A-Za-z_][A-Za-z0-9_]*) -->", reference)

    assert len(documented) == len(set(documented)), "duplicate Python API markers"
    assert set(documented) == set(git_atomic.__all__)
