"""Install the bundled agent skill without touching repository state."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


class _LinkRecoveryError(OSError):
    def __init__(self, backup: Path, published: bool):
        super().__init__(
            f"Link replacement needs cleanup; previous link preserved at {backup}"
        )
        self.published = published


def _replace_link(temporary: Path, destination: Path, *, windows: bool) -> None:
    if not windows:
        os.replace(str(temporary), str(destination))
        return
    # Windows cannot replace directory symlinks with MoveFileEx. Keep the old
    # link in a unique directory until the new link has been published.
    backup_dir = Path(
        tempfile.mkdtemp(prefix=".git-fence-skill-backup-", dir=destination.parent)
    )
    previous = backup_dir / "previous"
    published = False
    try:
        os.rename(str(destination), str(previous))
        try:
            os.rename(str(temporary), str(destination))
            published = True
        except BaseException:
            os.rename(str(previous), str(destination))
            raise
        previous.unlink()
    finally:
        try:
            backup_dir.rmdir()
        except OSError as exc:
            raise _LinkRecoveryError(previous, published) from exc


def install_skill(
    *,
    target: str = "claude",
    path: Optional[Path] = None,
    link: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> Tuple[int, Dict[str, Any]]:
    """Copy or link the packaged skill to an explicitly selected skills directory."""
    source = Path(__file__).resolve().parent / "skills" / "git-fence"
    if path is None:
        if target == "claude":
            parent = (
                Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
                / "skills"
            )
        elif target == "codex":
            parent = (
                Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "skills"
            )
        else:
            raise ValueError("Unknown skill target")
    else:
        parent = path.expanduser()
    # Resolve parents, but never follow an existing destination symlink for writes.
    destination = parent.resolve() / "git-fence"
    record: Dict[str, Any] = {
        "schema_version": 1,
        "operation": "skill.install",
        "target": target if path is None else "custom",
        "mode": "link" if link else "copy",
        "source": str(source),
        "destination": str(destination),
        "dry_run": dry_run,
        "outcome": "rejected",
        "exit_code": 1,
        "changed": False,
        "message": "",
        "cleanup_complete": True,
    }
    temporary: Optional[Path] = None
    created = False
    try:
        content = (source / "SKILL.md").read_bytes()
        exists = destination.exists() or destination.is_symlink()
        if destination == source or source in destination.parents:
            raise ValueError("Destination overlaps the bundled skill")
        if exists:
            if link:
                if destination.is_symlink() and destination.resolve() == source:
                    record.update(
                        outcome="unchanged",
                        exit_code=0,
                        message="Skill link is already installed",
                    )
                    return 0, record
                if not force or not destination.is_symlink():
                    raise ValueError(
                        "Destination exists; --force can replace a skill symlink only in link mode"
                    )
            else:
                if destination.is_symlink() or not destination.is_dir():
                    raise ValueError(
                        "Copy destination must be a real directory; move the existing destination aside"
                    )
                entries = list(destination.iterdir())
                skill_file = destination / "SKILL.md"
                if (
                    any(entry.name != "SKILL.md" for entry in entries)
                    or skill_file.is_symlink()
                ):
                    raise ValueError(
                        "Destination contains other files or a symlink; move it aside before installing"
                    )
                if skill_file.exists() and not skill_file.is_file():
                    raise ValueError("Existing SKILL.md is not a regular file")
                if skill_file.is_file() and skill_file.read_bytes() == content:
                    record.update(
                        outcome="unchanged",
                        exit_code=0,
                        message="Skill copy is already installed",
                    )
                    return 0, record
                if not force:
                    raise ValueError(
                        "Destination differs from the bundled skill; use --force to replace SKILL.md"
                    )
        if dry_run:
            record.update(
                outcome="ready", exit_code=0, message="Skill installation preview ready"
            )
            return 0, record
        destination.parent.mkdir(parents=True, exist_ok=True)
        if link:
            if exists:
                # Prepare a unique sibling link before replacing the existing link.
                fd, raw = tempfile.mkstemp(
                    prefix=".git-fence-skill-", dir=destination.parent
                )
                os.close(fd)
                temporary = Path(raw)
                temporary.unlink()
                temporary.symlink_to(source, target_is_directory=True)
                _replace_link(temporary, destination, windows=os.name == "nt")
            else:
                destination.symlink_to(source, target_is_directory=True)
        else:
            if not exists:
                destination.mkdir()  # Exclusive creation rejects a concurrent installer.
                created = True
            fd, raw = tempfile.mkstemp(prefix=".SKILL-", dir=destination)
            temporary = Path(raw)
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
            os.replace(str(temporary), str(destination / "SKILL.md"))
        record.update(
            outcome="succeeded", exit_code=0, changed=True, message="Skill installed"
        )
    except (OSError, ValueError) as exc:
        record["message"] = str(exc)
        if isinstance(exc, _LinkRecoveryError):
            record["cleanup_complete"] = False
            record["changed"] = exc.published
    finally:
        try:
            if temporary is not None and (temporary.exists() or temporary.is_symlink()):
                temporary.unlink()
            if created and record["exit_code"] != 0:
                destination.rmdir()
        except OSError:
            record["cleanup_complete"] = False
    return record["exit_code"], record
