"""Access to generated, dependency-free shell completion scripts."""

from __future__ import annotations

from importlib import resources

_SHELL_FILES = {
    "bash": "git-atomic.bash",
    "zsh": "git-atomic.zsh",
    "powershell": "git-atomic.ps1",
}


def completion_script(shell: str) -> str:
    """Return the bundled completion script for *shell*."""
    filename = _SHELL_FILES[shell]
    package = resources.files("git_atomic.completions")
    return package.joinpath(filename).read_text(encoding="utf-8")
