#!/usr/bin/env python3
"""Verify the built Git Fence distribution in a disposable environment."""

from __future__ import annotations

import json
import os
import re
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


def _project_version() -> str:
    # The project uses a literal version in its [project] table. Keep this
    # build helper usable on Python 3.9 without adding a TOML dependency.
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    section = re.search(r"(?ms)^\[project\]\s*\n(.*?)(?=^\[|\Z)", text)
    version = (
        re.search(r'^version\s*=\s*"([^"\n]+)"\s*$', section.group(1), re.M)
        if section
        else None
    )
    if version is None:
        raise RuntimeError("pyproject.toml has no literal project version")
    return version.group(1)


def _verify_version(
    executable: Path, python: Path, expected: str, *, env: Dict[str, str], cwd: Path
) -> str:
    reported = _run([str(executable), "--version"], env=env, cwd=cwd)
    installed = _run(
        [
            str(python),
            "-c",
            "import importlib.metadata as m; print(m.version('git-fence'))",
        ],
        env=env,
        cwd=cwd,
    )
    if reported != f"git-fence {expected}" or installed != expected:
        raise RuntimeError(
            f"Built package version mismatch: CLI {reported!r}, metadata {installed!r}, expected {expected!r}"
        )
    return reported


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
    if not any(name.endswith("/CHANGELOG.md") for name in sdist_names):
        raise RuntimeError("sdist does not contain CHANGELOG.md")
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

    expected_version = _project_version()
    wheel = wheels[0]
    sdist = sdists[0]
    _inspect_archives(wheel, sdist)

    temporary_root = Path.home() / "tmp"
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="git-fence-smoke-", dir=temporary_root
    ) as raw_temp:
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
        version = _verify_version(
            executable, python, expected_version, env=environment, cwd=smoke_root
        )
        if (
            _run(["git", "fence", "--version"], env=environment, cwd=smoke_root)
            != version
        ):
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
            if not _run(
                [str(executable), "completion", shell], env=environment, cwd=smoke_root
            ):
                raise RuntimeError(f"empty {shell} completion output")

        install = json.loads(
            _run(
                [
                    str(executable),
                    "skill",
                    "install",
                    "--path",
                    str(smoke_root / "skills"),
                    "--json",
                ],
                env=environment,
                cwd=smoke_root,
            )
        )
        installed_skill = Path(install["destination"]) / "SKILL.md"
        if install["outcome"] != "succeeded" or not installed_skill.is_file():
            raise RuntimeError("installed wheel could not install its bundled skill")
        if (
            installed_skill.read_bytes()
            != (Path(install["source"]) / "SKILL.md").read_bytes()
        ):
            raise RuntimeError("installed skill differs from the wheel resource")

        # Preserve the release job's installed doctor and rebase probes in the
        # shared smoke suite, alongside commit/merge behavior in self-test.
        doctor = json.loads(
            _run(
                [str(executable), "-C", str(smoke_root), "doctor", "--json"],
                env=environment,
                cwd=smoke_root,
            )
        )
        if doctor.get("operation") != "doctor":
            raise RuntimeError("installed doctor returned an unexpected report")
        repo = smoke_root / "repo"
        _run(["git", "init", "-q", "-b", "main", str(repo)])
        for key, value in (
            ("user.name", "Package smoke"),
            ("user.email", "smoke@example.invalid"),
            ("commit.gpgsign", "false"),
            ("core.hooksPath", str(smoke_root / "no-hooks")),
        ):
            _run(["git", "config", key, value], cwd=repo)
        _run(["git", "commit", "--allow-empty", "-qm", "base"], cwd=repo)
        _run(["git", "switch", "-qc", "feature"], cwd=repo)
        (repo / "feature.txt").write_text("feature\n", encoding="utf-8")
        preview = json.loads(
            _run(
                [
                    str(executable),
                    "commit",
                    "feat: smoke",
                    "feature.txt",
                    "--dry-run",
                    "--json",
                ],
                env=environment,
                cwd=repo,
            )
        )
        _run(
            [
                str(executable),
                "commit",
                "feat: smoke",
                "feature.txt",
                "--expect-tree",
                preview["prepared_tree"],
            ],
            env=environment,
            cwd=repo,
        )
        rebase = json.loads(
            _run(
                [str(executable), "rebase", "main", "--dry-run", "--json"],
                env=environment,
                cwd=repo,
            )
        )
        if rebase.get("outcome") != "ready":
            raise RuntimeError("installed rebase preview was not ready")
        _run(["git", "switch", "-q", "main"], cwd=repo)
        merge = json.loads(
            _run(
                [str(executable), "merge", "feature", "--no-ff", "--dry-run", "--json"],
                env=environment,
                cwd=repo,
            )
        )
        if (
            merge.get("outcome") != "ready"
            or merge.get("action") != "merge_commit"
            or not merge.get("merge_tree")
            or merge.get("conflicts")
        ):
            raise RuntimeError("installed merge preview was not ready")

        # Exercise the new index-only operation through the installed wheel.
        (repo / "feature.txt").write_text("unstage smoke\n", encoding="utf-8")
        _run(["git", "add", "--", "feature.txt"], cwd=repo)
        index_path = Path(_run(["git", "rev-parse", "--path-format=absolute", "--git-path", "index"], cwd=repo))
        index_before = index_path.read_bytes()
        unstage = json.loads(_run(
            [str(executable), "unstage", "--files", "feature.txt", "--dry-run", "--show-diff", "--json"],
            env=environment, cwd=repo,
        ))
        if unstage.get("outcome") != "ready" or index_path.read_bytes() != index_before:
            raise RuntimeError("installed unstage preview changed the index")
        unstaged = json.loads(_run(
            [str(executable), "unstage", "--files", "feature.txt", "--expect-state", unstage["expected_state"], "--json"],
            env=environment, cwd=repo,
        ))
        if (unstaged.get("outcome") != "unstaged" or not unstaged.get("cleanup_complete")
                or _run(["git", "diff", "--cached", "--name-only"], cwd=repo)
                or (repo / "feature.txt").read_text(encoding="utf-8") != "unstage smoke\n"):
            raise RuntimeError("installed unstage failed to preserve working content")

        # Exercise conflict staging from the installed wheel, outside the checkout.
        (repo / "feature.txt").write_text("main\n", encoding="utf-8")
        _run(["git", "add", "--", "feature.txt"], cwd=repo)
        _run(["git", "commit", "-qm", "main conflict"], cwd=repo)
        starting_head = _run(["git", "rev-parse", "HEAD"], cwd=repo)
        target_head = _run(["git", "rev-parse", "feature"], cwd=repo)
        stopped = subprocess.run(
            [str(executable), "merge", "feature", "--no-ff", "--json"],
            env=environment, cwd=repo, capture_output=True, text=True,
        )
        if stopped.returncode != 1 or json.loads(stopped.stdout).get("unfinished_operation") != "merge":
            raise RuntimeError("installed merge did not retain native conflict state")
        (repo / "feature.txt").write_text("resolved\n", encoding="utf-8")
        resolution = json.loads(_run(
            [str(executable), "resolve", "--files", "feature.txt",
             "--dry-run", "--show-diff", "--json"], env=environment, cwd=repo,
        ))
        if resolution.get("outcome") != "ready" or "+resolved" not in resolution.get("diff", ""):
            raise RuntimeError("installed resolution preview did not describe staged content")
        resolved = json.loads(_run(
            [str(executable), "resolve", "--files", "feature.txt",
             "--expect-state", resolution["expected_state"], "--json"],
            env=environment, cwd=repo,
        ))
        if resolved.get("outcome") != "resolved" or not resolved.get("cleanup_complete"):
            raise RuntimeError("installed conflict staging failed or left artifacts")
        continuation = json.loads(_run(
            [str(executable), "merge", "--continue", "--dry-run", "--show-diff", "--json"],
            env=environment, cwd=repo,
        ))
        if (continuation.get("schema_version") != 2 or continuation.get("outcome") != "ready"
                or "+resolved" not in continuation.get("diff", "")):
            raise RuntimeError("installed continuation preview did not describe the resolved tree")
        continued = json.loads(_run(
            [str(executable), "merge", "--continue", "--expect-tree", continuation["prepared_tree"],
             "--expect-state", continuation["expected_state"], "--json"], env=environment, cwd=repo,
        ))
        if continued.get("outcome") != "succeeded" or not continued.get("cleanup_complete"):
            raise RuntimeError("installed pinned continuation failed verification")
        if (_run(["git", "show", "HEAD:feature.txt"], cwd=repo) != "resolved"
                or _run(["git", "show", "-s", "--format=%P", "HEAD"], cwd=repo).split()
                != [starting_head, target_head]):
            raise RuntimeError("installed resolution changed merge content or parents")

        # Verify conditional local branch deletion from the installed wheel.
        _run(["git", "branch", "delete-smoke"], cwd=repo)
        deletion = json.loads(_run(
            [str(executable), "branch", "delete", "delete-smoke", "--merged-into", "HEAD", "--dry-run", "--json"],
            env=environment, cwd=repo,
        ))
        if deletion.get("outcome") != "ready" or not deletion.get("ancestry_verified"):
            raise RuntimeError("installed branch deletion preview was not ready")
        deleted = json.loads(_run(
            [str(executable), "branch", "delete", "delete-smoke", "--merged-into", "HEAD",
             "--expect-state", deletion["expected_state"], "--confirm", "--json"],
            env=environment, cwd=repo,
        ))
        remaining = subprocess.run(["git", "show-ref", "--verify", "--quiet", "refs/heads/delete-smoke"], cwd=repo)
        if deleted.get("outcome") != "deleted" or not deleted.get("cleanup_complete") or remaining.returncode != 1:
            raise RuntimeError("installed conditional branch deletion failed verification")

        # Exercise both native replay commands from the installed wheel.
        _run(["git", "switch", "-qc", "replay-source"], cwd=repo)
        (repo / "replay.txt").write_text("replayed\n", encoding="utf-8")
        _run(["git", "add", "replay.txt"], cwd=repo)
        _run(["git", "commit", "-qm", "replay source"], cwd=repo)
        replay_oid = _run(["git", "rev-parse", "HEAD"], cwd=repo)
        _run(["git", "switch", "-q", "main"], cwd=repo)
        for replay_command in ("cherry-pick", "revert"):
            if replay_command == "revert":
                replay_oid = _run(["git", "rev-parse", "HEAD"], cwd=repo)
            before_replay = _run(["git", "rev-parse", "HEAD"], cwd=repo)
            replay_plan = json.loads(_run(
                [str(executable), replay_command, replay_oid, "--dry-run", "--json"],
                env=environment, cwd=repo,
            ))
            replay_result = json.loads(_run(
                [str(executable), replay_command, replay_oid, "--expect-state", replay_plan["expected_state"],
                 "--expect-tree", replay_plan["prepared_tree"], "--json"], env=environment, cwd=repo,
            ))
            if (replay_result.get("outcome") != "completed" or not replay_result.get("cleanup_complete")
                    or _run(["git", "show", "-s", "--format=%P", "HEAD"], cwd=repo) != before_replay):
                raise RuntimeError("installed " + replay_command + " failed verification")
        if (repo / "replay.txt").exists():
            raise RuntimeError("installed revert did not undo the replayed file")

        # Restore and crash recovery must work from the installed distribution.
        restore_file = repo / "feature.txt"
        restore_original = restore_file.read_bytes()
        restore_file.write_bytes(b"discarded smoke contents\n")
        restore_args = [str(executable), "restore", "--worktree", "--files", "feature.txt"]
        restore_plan = json.loads(_run([*restore_args, "--dry-run", "--json"], env=environment, cwd=repo))
        restore_result = json.loads(_run(
            [*restore_args, "--expect-state", restore_plan["expected_state"], "--confirm", "--json"],
            env=environment, cwd=repo,
        ))
        if restore_result.get("outcome") != "restored" or restore_file.read_bytes() != restore_original:
            raise RuntimeError("installed restore did not reproduce the index source")
        restore_file.write_bytes(b"captured before process crash\n")
        restore_plan = json.loads(_run([*restore_args, "--dry-run", "--json"], env=environment, cwd=repo))
        crash_script = (
            "import os,sys; from pathlib import Path; import git_fence.restore as m; "
            "saved=m._save\n"
            "def crash(path,journal,**kwargs):\n"
            " saved(path,journal,**kwargs)\n"
            " if kwargs.get('exclusive'): os._exit(77)\n"
            "m._save=crash\n"
            "m.git_restore(['feature.txt'],expected_state=sys.argv[1],confirm=True,cwd=Path.cwd())\n"
        )
        crash = subprocess.run([str(python), "-c", crash_script, restore_plan["expected_state"]], env=environment, cwd=repo, capture_output=True)
        if crash.returncode != 77:
            raise RuntimeError("installed restore crash probe did not reach the durable journal")
        recovery_args = [str(executable), "lock", "recover", "--action", "rollback"]
        recovery_plan = json.loads(_run([*recovery_args, "--dry-run", "--json"], env=environment, cwd=repo))
        recovery_result = json.loads(_run(
            [*recovery_args, "--expect-state", recovery_plan["expected_state"], "--confirm", "--json"],
            env=environment, cwd=repo,
        ))
        if (recovery_result.get("outcome") != "rolled_back" or not recovery_result.get("cleanup_complete")
                or restore_file.read_bytes() != b"captured before process crash\n"):
            raise RuntimeError("installed restore rollback failed verification")
        restore_plan = json.loads(_run([*restore_args, "--dry-run", "--json"], env=environment, cwd=repo))
        _run([*restore_args, "--expect-state", restore_plan["expected_state"], "--confirm", "--json"], env=environment, cwd=repo)

        # Run the preserving fast-forward from the installed distribution.
        _run(["git", "switch", "-qc", "preserve-target"], cwd=repo)
        (repo / "next.txt").write_text("next\n", encoding="utf-8")
        _run(["git", "add", "next.txt"], cwd=repo)
        _run(["git", "commit", "-qm", "next"], cwd=repo)
        preserving_target = _run(["git", "rev-parse", "HEAD"], cwd=repo)
        _run(["git", "switch", "-q", "main"], cwd=repo)
        (repo / "feature.txt").write_text("session\n", encoding="utf-8")
        (repo / "local.txt").write_text("staged session\n", encoding="utf-8")
        _run(["git", "add", "local.txt"], cwd=repo)
        staged = _run(["git", "ls-files", "--stage", "--", "local.txt"], cwd=repo)
        preserving_args = [str(executable), "merge", "preserve-target", "--preserve-unrelated", "--json"]
        preserving_preview = json.loads(_run(
            [*preserving_args, "--dry-run"], env=environment, cwd=repo,
        ))
        preserving_result = json.loads(_run(
            [*preserving_args, "--expect-state", preserving_preview["expected_state"]],
            env=environment, cwd=repo,
        ))
        if (preserving_result.get("outcome") != "fast_forwarded"
                or not preserving_result.get("cleanup_complete")
                or _run(["git", "rev-parse", "HEAD"], cwd=repo) != preserving_target
                or (repo / "feature.txt").read_text(encoding="utf-8") != "session\n"
                or _run(["git", "ls-files", "--stage", "--", "local.txt"], cwd=repo) != staged):
            raise RuntimeError("installed fast-forward did not preserve unrelated work")

        report = json.loads(
            _run(
                [str(executable), "self-test", "--json"],
                env=environment,
                cwd=smoke_root,
            )
        )
        if report.get("outcome") != "passed" or report.get("schema_version") != 2:
            raise RuntimeError("installed behavioral self-test did not pass")

    print(f"verified {wheel.name} and {sdist.name} at version {expected_version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
