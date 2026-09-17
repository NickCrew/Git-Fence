"""Access to generated, dependency-free shell completion scripts."""

from __future__ import annotations

from importlib import resources

_SHELL_FILES = {
    "bash": "git-fence.bash",
    "zsh": "git-fence.zsh",
    "powershell": "git-fence.ps1",
}


def completion_script(shell: str) -> str:
    """Return the bundled completion script for *shell*."""
    filename = _SHELL_FILES[shell]
    package = resources.files("git_fence.completions")
    return package.joinpath(filename).read_text(encoding="utf-8")
