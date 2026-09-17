"""Keep the shipped CLI and its documentation reference synchronized."""

from __future__ import annotations

import argparse
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Iterator, Tuple

import pytest

import git_fence
from git_fence.standalone_cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
COMMAND_REFERENCE = ROOT / "docs" / "command-reference.md"
README = ROOT / "README.md"
PYTHON_API_REFERENCE = ROOT / "docs" / "python-api.md"
REQUIRED_REPOSITORY_ENTRYPOINTS = (
    ".editorconfig",
    ".gitattributes",
    ".gitignore",
    ".gitlab-ci.yml",
    ".gitlab/issue_templates/Bug.md",
    ".gitlab/issue_templates/Feature.md",
    ".gitlab/merge_request_templates/Default.md",
    "CODEOWNERS",
    "CONTRIBUTING.md",
    "README.md",
    "docs/NAVIGATOR.md",
    "logo.png",
    "mise.toml",
)
TEXT_SUFFIXES = {
    ".bash",
    ".json",
    ".md",
    ".py",
    ".ps1",
    ".toml",
    ".txt",
    ".yaml",
    ".yml",
    ".zsh",
}


def _command_parsers() -> Iterator[Tuple[str, object]]:
    pending = [("", build_parser())]
    while pending:
        prefix, parser = pending.pop()
        for action in parser._actions:
            if not isinstance(action, argparse._SubParsersAction):
                continue
            for name, child in action.choices.items():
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
def test_required_repository_entrypoints_exist() -> None:
    missing = [
        path for path in REQUIRED_REPOSITORY_ENTRYPOINTS if not (ROOT / path).is_file()
    ]

    assert missing == []


@pytest.mark.unit
def test_command_reference_covers_every_parser_and_option() -> None:
    reference = COMMAND_REFERENCE.read_text(encoding="utf-8")

    root_parser = build_parser()
    global_section = _section(reference, "global")
    for action in root_parser._actions:
        for option in action.option_strings:
            if option not in {"-h", "--help"}:
                assert (
                    option in global_section
                ), f"global option {option} is missing from the reference"

    for command, parser in _command_parsers():
        section = _section(reference, command)
        for action in parser._actions:
            for option in action.option_strings:
                if option not in {"-h", "--help"}:
                    assert (
                        option in section
                    ), f"{command} option {option} is missing from its reference section"


@pytest.mark.unit
def test_every_command_argument_has_terminal_help() -> None:
    for command, parser in _command_parsers():
        assert parser.description, f"{command} has no help description"
        assert parser.epilog, f"{command} has no help example"
        for action in parser._actions:
            if action.dest == "help" or getattr(action, "choices", None):
                continue
            assert action.help, f"{command} argument {action.dest} has no help text"


@pytest.mark.unit
def test_readme_cli_examples_parse() -> None:
    readme = README.read_text(encoding="utf-8")
    block = readme.split("<!-- cli-examples:start -->", 1)[1].split(
        "<!-- cli-examples:end -->", 1
    )[0]
    commands = []
    for line in block.splitlines():
        command = line.strip()
        if command.startswith("git fence "):
            commands.append(shlex.split(command)[2:])
        elif command.startswith("git-fence "):
            commands.append(shlex.split(command)[1:])

    assert commands
    parser = build_parser()
    for command in commands:
        parser.parse_args(command)


@pytest.mark.unit
def test_python_api_reference_covers_exactly_the_public_exports() -> None:
    reference = PYTHON_API_REFERENCE.read_text(encoding="utf-8")
    documented = re.findall(r"<!-- api:([A-Za-z_][A-Za-z0-9_]*) -->", reference)

    assert len(documented) == len(set(documented)), "duplicate Python API markers"
    assert set(documented) == set(git_fence.__all__)


@pytest.mark.unit
def test_generated_command_reference_is_current() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "generate_cli_reference.py"),
            "--check",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.unit
def test_generated_command_usage_is_normalized_to_single_lines() -> None:
    reference = COMMAND_REFERENCE.read_text(encoding="utf-8")
    usage_blocks = re.findall(r"```text\n(.+?)\n```", reference, flags=re.DOTALL)

    assert usage_blocks
    assert all("\n" not in usage for usage in usage_blocks)


@pytest.mark.unit
def test_repository_contains_only_git_fence_identity() -> None:
    forbidden = (
        "cor" + "tex",
        "git" + "-atomic",
        "git" + "_atomic",
        "git" + " atomic",
        "git" + "atomic",
    )
    checked_paths = []

    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    for raw_path in result.stdout.split(b"\0"):
        if not raw_path:
            continue
        relative = Path(raw_path.decode("utf-8"))
        path = ROOT / relative
        lowered_path = relative.as_posix().lower()
        assert not any(token in lowered_path for token in forbidden), relative
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name != "CODEOWNERS":
            continue
        checked_paths.append(relative)
        text = path.read_text(encoding="utf-8").lower()
        assert not any(token in text for token in forbidden), relative

    assert checked_paths
