#!/usr/bin/env python3
"""Verify the built Git Fence distribution in a disposable environment."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Dict, List, Optional


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
FORBIDDEN = (
    "cor" + "tex",
    "git" + "-atomic",
    "git" + "_atomic",
    "git" + " atomic",
    "git" + "atomic",
)


def _run(
    command: List[str],
    *,
    env: Optional[Dict[str, str]] = None,
    cwd: Path = ROOT,
) -> str:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(command)}\n"
            f"{result.stdout}{result.stderr}"
        )
    return result.stdout.strip()


def _assert_clean_member_names(paths: List[str]) -> None:
    for name in paths:
        lowered = name.lower()
        if any(token in lowered for token in FORBIDDEN):
            raise RuntimeError(f"built archive contains retired identity: {name}")


def _assert_clean_text(name: str, content: bytes) -> None:
    try:
        text = content.decode("utf-8").lower()
    except UnicodeDecodeError:
        return
    if any(token in text for token in FORBIDDEN):
        raise RuntimeError(f"built archive contains retired identity in {name}")


def _inspect_archives(wheel: Path, sdist: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        wheel_names = archive.namelist()
        for name in wheel_names:
            if not name.endswith("/"):
                _assert_clean_text(name, archive.read(name))
    with tarfile.open(sdist, "r:gz") as archive:
        sdist_names = archive.getnames()
        for member in archive.getmembers():
            if not member.isfile():
                continue
            stream = archive.extractfile(member)
            if stream is not None:
                _assert_clean_text(member.name, stream.read())

    _assert_clean_member_names(wheel_names)
    _assert_clean_member_names(sdist_names)
    skill_member = "git_fence/skills/git-fence/SKILL.md"
    if skill_member not in wheel_names:
        raise RuntimeError("wheel does not contain the bundled agent skill")
    if not any(name.endswith("/src/" + skill_member) for name in sdist_names):
        raise RuntimeError("sdist does not contain the bundled agent skill")
    if not any(name.startswith("git_fence/") for name in wheel_names):
        raise RuntimeError("wheel does not contain the git_fence package")


def main() -> int:
    wheels = sorted(DIST.glob("*.whl"))
    sdists = sorted(DIST.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise RuntimeError("expected exactly one wheel and one source distribution")

    wheel = wheels[0]
    sdist = sdists[0]
    _inspect_archives(wheel, sdist)

    with tempfile.TemporaryDirectory(prefix="git-fence-smoke-") as raw_temp:
        smoke_root = Path(raw_temp)
        venv = smoke_root / "venv"
        _run([sys.executable, "-m", "venv", str(venv)])
        if os.name == "nt":
            python = venv / "Scripts" / "python.exe"
        else:
            python = venv / "bin" / "python"
        _run([str(python), "-m", "pip", "install", "--quiet", "--no-deps", str(wheel)])

        scripts = Path(
            _run(
                [
                    str(python),
                    "-c",
                    "import sysconfig; print(sysconfig.get_path('scripts'))",
                ]
            )
        )
        executable = scripts / ("git-fence.exe" if os.name == "nt" else "git-fence")
        retired = scripts / (("git-" + "atomic") + (".exe" if os.name == "nt" else ""))
        if not executable.is_file() or retired.exists():
            raise RuntimeError("installed console-script identity is incorrect")

        environment = os.environ.copy()
        environment["PATH"] = str(scripts) + os.pathsep + environment.get("PATH", "")
        version = _run([str(executable), "--version"], env=environment, cwd=smoke_root)
        if not version.startswith("git-fence "):
            raise RuntimeError(f"unexpected version output: {version}")
        if _run(["git", "fence", "--version"], env=environment, cwd=smoke_root) != version:
            raise RuntimeError("Git subcommand dispatch does not match the executable")

        metadata = _run(
            [
                str(python),
                "-c",
                "import importlib.metadata as m; import git_fence; "
                "print(m.metadata('git-fence')['Name'])",
            ],
            env=environment,
            cwd=smoke_root,
        )
        if metadata != "git-fence":
            raise RuntimeError(f"unexpected distribution metadata: {metadata}")

        retired_module = "git" + "_atomic"
        absent = _run(
            [
                str(python),
                "-c",
                "import importlib.util, sys; "
                "sys.exit(0 if importlib.util.find_spec(sys.argv[1]) is None else 1)",
                retired_module,
            ],
            env=environment,
            cwd=smoke_root,
        )
        if absent:
            raise RuntimeError("retired module probe returned unexpected output")

        for shell in ("bash", "zsh", "powershell"):
            if not _run([str(executable), "completion", shell], env=environment, cwd=smoke_root):
                raise RuntimeError(f"empty {shell} completion output")

        install = json.loads(
            _run(
                [str(executable), "skill", "install", "--path",
                 str(smoke_root / "skills"), "--json"],
                env=environment, cwd=smoke_root,
            )
        )
        installed_skill = Path(install["destination"]) / "SKILL.md"
        if install["outcome"] != "succeeded" or not installed_skill.is_file():
            raise RuntimeError("installed wheel could not install its bundled skill")
        if installed_skill.read_bytes() != (Path(install["source"]) / "SKILL.md").read_bytes():
            raise RuntimeError("installed skill differs from the wheel resource")

        report = json.loads(
            _run([str(executable), "self-test", "--json"], env=environment, cwd=smoke_root)
        )
        if report.get("outcome") != "passed" or report.get("schema_version") != 2:
            raise RuntimeError("installed behavioral self-test did not pass")

    print(f"verified {wheel.name} and {sdist.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
