"""Generated shell completion and package-resource contracts."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

from git_atomic.completion import completion_script
from git_atomic.standalone_cli import build_parser, main

ROOT = Path(__file__).resolve().parents[1]
COMPLETIONS = ROOT / "src" / "git_atomic" / "completions"


def _bash_executable() -> str | None:
    if os.name == "nt":
        git = shutil.which("git")
        if git is not None:
            git_bash = Path(git).parent.parent / "bin" / "bash.exe"
            if git_bash.is_file():
                return str(git_bash)
    return shutil.which("bash")


def _parser_tree() -> Dict[str, Any]:
    commands: Dict[str, Any] = {}

    def kind(action: argparse.Action) -> str:
        if action.dest in {"repo", "path"}:
            return "directory"
        if action.dest in {"files", "diff_files"}:
            return "path"
        if action.choices:
            return "choice"
        return "free-text"

    def visit(parser: argparse.ArgumentParser, context: str) -> None:
        subparser = next(
            (
                action
                for action in parser._actions
                if isinstance(action, argparse._SubParsersAction)
            ),
            None,
        )
        children = []
        if subparser is not None:
            children = [
                {"name": name, "help": child.description or ""}
                for name, child in subparser.choices.items()
            ]
        options = []
        positionals = []
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                continue
            if action.dest == "help":
                options.append(
                    {
                        "flags": ["-h", "--help"],
                        "takes_value": False,
                        "repeatable": False,
                        "kind": "free-text",
                    }
                )
            elif action.option_strings:
                options.append(
                    {
                        "flags": list(action.option_strings),
                        "takes_value": action.nargs != 0,
                        "repeatable": isinstance(action, argparse._AppendAction),
                        "kind": kind(action),
                    }
                )
            else:
                positionals.append(
                    {
                        "name": action.dest,
                        "nargs": action.nargs,
                        "kind": kind(action),
                        "choices": list(action.choices or []),
                    }
                )
        commands[context] = {
            "children": children,
            "options": options,
            "positionals": positionals,
        }
        if subparser is not None:
            for name, child in subparser.choices.items():
                visit(child, f"{context} {name}".strip())

    visit(build_parser(), "")
    return {"schema_version": 1, "commands": commands}


@pytest.mark.unit
def test_completion_manifest_exactly_matches_parser() -> None:
    manifest = json.loads((COMPLETIONS / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == _parser_tree()


@pytest.mark.unit
def test_generated_completion_assets_are_current() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "generate_shell_completions.py"),
            "--check",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("shell", "filename"),
    [
        ("bash", "git-atomic.bash"),
        ("zsh", "git-atomic.zsh"),
        ("powershell", "git-atomic.ps1"),
    ],
)
def test_cli_prints_exact_packaged_completion(
    shell: str,
    filename: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["completion", shell]) == 0
    assert capsys.readouterr().out == completion_script(shell)
    assert completion_script(shell) == (COMPLETIONS / filename).read_text(
        encoding="utf-8"
    )


@pytest.mark.unit
def test_bash_completion_syntax_and_context() -> None:
    bash = _bash_executable()
    if bash is None:
        pytest.skip("bash is unavailable")
    script = COMPLETIONS / "git-atomic.bash"
    shell_path = script.as_posix() if os.name == "nt" else str(script)
    subprocess.run([bash, "-n", shell_path], check=True)
    probe = subprocess.run(
        [
            bash,
            "-c",
            'source "$1"; COMP_WORDS=(git-atomic stash a); COMP_CWORD=2; '
            '_git_atomic; printf "%s\\n" "${COMPREPLY[@]}"',
            "bash",
            shell_path,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert probe.stdout.splitlines() == ["apply"]
    choice_probe = subprocess.run(
        [
            bash,
            "-c",
            'source "$1"; COMP_WORDS=(git-atomic completion z); COMP_CWORD=2; '
            '_git_atomic; printf "%s\\n" "${COMPREPLY[@]}"',
            "bash",
            shell_path,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert choice_probe.stdout.splitlines() == ["zsh"]


@pytest.mark.unit
def test_zsh_completion_syntax_and_registration() -> None:
    zsh = shutil.which("zsh")
    if zsh is None:
        pytest.skip("zsh is unavailable")
    script = COMPLETIONS / "git-atomic.zsh"
    subprocess.run([zsh, "-n", str(script)], check=True)
    subprocess.run(
        [
            zsh,
            "-f",
            "-c",
            "autoload -Uz compinit; compinit -D; source $1; "
            "(( $+functions[_git-atomic] )); [[ ${_comps[git-atomic]} == _git-atomic ]]",
            "zsh",
            str(script),
        ],
        check=True,
    )


@pytest.mark.unit
def test_powershell_completion_parses_and_registers() -> None:
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        pytest.skip("PowerShell is unavailable")
    script = COMPLETIONS / "git-atomic.ps1"
    command = (
        "$tokens=$null; $errors=$null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{script}', "
        "[ref]$tokens, [ref]$errors) | Out-Null; "
        "if ($errors.Count) { throw ($errors -join [Environment]::NewLine) }; "
        f". '{script}'; "
        "$result=[System.Management.Automation.CommandCompletion]::CompleteInput("
        "'git-atomic reb', 14, $null); "
        "if ($result.CompletionMatches.CompletionText -notcontains 'rebase') { exit 1 }"
    )
    subprocess.run(
        [pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
        check=True,
    )
