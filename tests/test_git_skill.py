"""Exercise skill installation against real filesystem destinations."""

import json
import os
from pathlib import Path

import pytest

from git_fence.skill import install_skill
from git_fence.standalone_cli import main


@pytest.mark.unit
def test_default_claude_preview_and_install(tmp_path, monkeypatch, capsys):
    config = tmp_path / "claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    assert main(["skill", "install", "--dry-run", "--json"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["destination"] == str(config / "skills" / "git-fence")
    assert preview["schema_version"] == 1
    assert preview["outcome"] == "ready"
    assert not config.exists()
    assert main(["skill", "install", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    installed = Path(result["destination"]) / "SKILL.md"
    assert installed.read_bytes() == (Path(result["source"]) / "SKILL.md").read_bytes()
    assert result["changed"]
    before = installed.stat().st_mtime_ns
    code, repeat = install_skill()
    assert code == 0 and repeat["outcome"] == "unchanged"
    assert installed.stat().st_mtime_ns == before


@pytest.mark.unit
def test_codex_destination(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    code, result = install_skill(target="codex")
    assert code == 0
    assert Path(result["destination"]) == tmp_path / "codex" / "skills" / "git-fence"


@pytest.mark.unit
@pytest.mark.parametrize(
    "target,env_name,folder",
    [
        ("claude", "CLAUDE_CONFIG_DIR", ".claude"),
        ("codex", "CODEX_HOME", ".codex"),
    ],
)
def test_default_home_destination(tmp_path, monkeypatch, target, env_name, folder):
    monkeypatch.delenv(env_name, raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    code, result = install_skill(target=target, dry_run=True)
    assert code == 0
    assert Path(result["destination"]) == tmp_path / folder / "skills" / "git-fence"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.unit
def test_copy_preserves_local_edits_and_force_replaces_only_skill(tmp_path):
    code, result = install_skill(path=tmp_path)
    assert code == 0
    destination = Path(result["destination"])
    installed = destination / "SKILL.md"
    installed.write_text("local edits", encoding="utf-8")
    assert install_skill(path=tmp_path)[0] == 1
    assert installed.read_text() == "local edits"
    assert install_skill(path=tmp_path, force=True, dry_run=True)[0] == 0
    assert installed.read_text() == "local edits"
    assert install_skill(path=tmp_path, force=True)[0] == 0
    assert installed.read_bytes() == (Path(result["source"]) / "SKILL.md").read_bytes()
    (destination / "extra.md").write_text("keep")
    assert install_skill(path=tmp_path, force=True)[0] == 1
    assert (destination / "extra.md").read_text() == "keep"


def _symlink_or_skip(destination, source):
    try:
        destination.symlink_to(source, target_is_directory=True)
    except OSError as exc:
        if os.name == "nt":
            pytest.skip(f"Windows symlink support unavailable: {exc}")
        raise


@pytest.mark.unit
def test_link_install_and_repeat(tmp_path):
    # Probe OS permissions before testing the installer; Windows may require Developer Mode.
    probe = tmp_path / "probe"
    _symlink_or_skip(probe, tmp_path)
    probe.unlink()
    code, result = install_skill(path=tmp_path, link=True)
    assert code == 0
    destination = Path(result["destination"])
    assert destination.is_symlink()
    assert destination.resolve() == Path(result["source"])
    assert install_skill(path=tmp_path, link=True)[1]["outcome"] == "unchanged"
    assert install_skill(path=tmp_path, force=True)[0] == 1
    assert destination.is_symlink()


@pytest.mark.unit
def test_dangling_link_is_preserved_unless_force_link(tmp_path):
    destination = tmp_path / "git-fence"
    missing = tmp_path / "missing"
    _symlink_or_skip(destination, missing)
    assert install_skill(path=tmp_path, link=True)[0] == 1
    assert install_skill(path=tmp_path, force=True)[0] == 1
    assert destination.is_symlink() and not destination.exists()
    code, result = install_skill(path=tmp_path, link=True, force=True)
    assert code == 0, result
    assert (destination / "SKILL.md").is_file()
    assert not missing.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["git-fence"]


@pytest.mark.unit
def test_copy_rejects_symlink_skill_file(tmp_path):
    destination = tmp_path / "git-fence"
    destination.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("preserve")
    _symlink_or_skip(destination / "SKILL.md", outside)
    assert install_skill(path=tmp_path, force=True)[0] == 1
    assert outside.read_text() == "preserve"


@pytest.mark.unit
def test_link_failure_has_no_copy_fallback(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("symlink privilege unavailable")

    monkeypatch.setattr(Path, "symlink_to", fail)
    code, result = install_skill(path=tmp_path, link=True)
    assert code == 1
    assert "symlink privilege" in result["message"]
    assert not (tmp_path / "git-fence").exists()


@pytest.mark.unit
def test_failed_copy_cleans_new_destination(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("rename failed")

    monkeypatch.setattr(os, "replace", fail)
    code, result = install_skill(path=tmp_path)
    assert code == 1 and result["cleanup_complete"]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.unit
def test_failed_replace_preserves_existing_content(tmp_path, monkeypatch):
    install_skill(path=tmp_path)
    installed = tmp_path / "git-fence" / "SKILL.md"
    installed.write_text("keep")

    def fail(*args, **kwargs):
        raise OSError("rename failed")

    monkeypatch.setattr(os, "replace", fail)
    code, result = install_skill(path=tmp_path, force=True)
    assert code == 1 and result["cleanup_complete"]
    assert installed.read_text() == "keep"
    assert list(installed.parent.iterdir()) == [installed]


@pytest.mark.unit
def test_target_and_path_are_mutually_exclusive(tmp_path):
    with pytest.raises(SystemExit) as exc:
        main(["skill", "install", "--target", "codex", "--path", str(tmp_path)])
    assert exc.value.code == 2


@pytest.mark.unit
def test_destination_cannot_be_source():
    _, preview = install_skill(dry_run=True)
    assert install_skill(path=Path(preview["source"]).parent, force=True)[0] == 1


@pytest.mark.unit
def test_link_follows_source_edits_and_copy_stays_independent(tmp_path, monkeypatch):
    import git_fence.skill as module

    package = tmp_path / "package"
    source = package / "skills" / "git-fence"
    source.mkdir(parents=True)
    source_file = source / "SKILL.md"
    source_file.write_text("version one")
    monkeypatch.setattr(module, "__file__", str(package / "skill.py"))
    probe = tmp_path / "probe"
    _symlink_or_skip(probe, source)
    probe.unlink()
    assert install_skill(path=tmp_path / "linked", link=True)[0] == 0
    assert install_skill(path=tmp_path / "copied")[0] == 0
    source_file.write_text("version two")
    assert (tmp_path / "linked/git-fence/SKILL.md").read_text() == "version two"
    assert (tmp_path / "copied/git-fence/SKILL.md").read_text() == "version one"
    assert install_skill(path=tmp_path / "copied", link=True, force=True)[0] == 1
    assert (tmp_path / "copied/git-fence/SKILL.md").read_text() == "version one"


@pytest.mark.unit
def test_windows_link_replace_preserves_previous_link_on_failure(tmp_path, monkeypatch):
    import git_fence.skill as module

    previous_target = tmp_path / "missing"
    destination = tmp_path / "git-fence"
    replacement = tmp_path / "replacement"
    new_target = tmp_path / "new"
    new_target.mkdir()
    _symlink_or_skip(destination, previous_target)
    _symlink_or_skip(replacement, new_target)
    rename = os.rename

    def fail_publication(source, target):
        if Path(source) == replacement:
            raise OSError("replacement failed")
        return rename(source, target)

    monkeypatch.setattr(os, "rename", fail_publication)
    with pytest.raises(OSError, match="replacement failed"):
        module._replace_link(replacement, destination, windows=True)
    assert destination.is_symlink() and destination.resolve() == previous_target
    assert replacement.is_symlink()
    assert not list(tmp_path.glob(".git-fence-skill-backup-*"))


@pytest.mark.unit
def test_windows_link_replace_uses_non_replacing_renames(tmp_path, monkeypatch):
    import git_fence.skill as module

    destination = tmp_path / "git-fence"
    replacement = tmp_path / "replacement"
    new_target = tmp_path / "new"
    new_target.mkdir()
    _symlink_or_skip(destination, tmp_path / "missing")
    _symlink_or_skip(replacement, new_target)

    def reject_replace(*args, **kwargs):
        raise PermissionError("Windows cannot replace a directory symlink")

    monkeypatch.setattr(os, "replace", reject_replace)
    module._replace_link(replacement, destination, windows=True)
    assert destination.is_symlink() and destination.resolve() == new_target
    assert not replacement.is_symlink()
    assert not list(tmp_path.glob(".git-fence-skill-backup-*"))


@pytest.mark.unit
def test_windows_restore_failure_retains_backup_and_reports_cleanup(
    tmp_path, monkeypatch
):
    import git_fence.skill as module

    destination = tmp_path / "git-fence"
    missing = tmp_path / "missing"
    _symlink_or_skip(destination, missing)
    replace_link = module._replace_link
    rename = os.rename

    def fail_after_backup(source, target):
        if Path(source) == destination:
            return rename(source, target)
        raise OSError("rename unavailable")

    monkeypatch.setattr(os, "rename", fail_after_backup)
    monkeypatch.setattr(
        module,
        "_replace_link",
        lambda temp, dest, **kw: replace_link(temp, dest, windows=True),
    )
    code, result = install_skill(path=tmp_path, link=True, force=True)
    assert code == 1 and not result["cleanup_complete"] and not result["changed"]
    backups = [folder / "previous" for folder in tmp_path.glob(".git-fence-skill-backup-*")]
    assert len(backups) == 1 and backups[0].is_symlink()
    assert backups[0].resolve() == missing
    assert str(backups[0]) in result["message"]


@pytest.mark.unit
def test_windows_backup_cleanup_failure_reports_published_link(tmp_path, monkeypatch):
    import git_fence.skill as module

    destination = tmp_path / "git-fence"
    missing = tmp_path / "missing"
    _symlink_or_skip(destination, missing)
    replace_link = module._replace_link
    unlink = Path.unlink

    def keep_previous(path, *args, **kwargs):
        if path.name == "previous":
            raise OSError("backup cleanup unavailable")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", keep_previous)
    monkeypatch.setattr(
        module,
        "_replace_link",
        lambda temp, dest, **kw: replace_link(temp, dest, windows=True),
    )
    code, result = install_skill(path=tmp_path, link=True, force=True)
    assert code == 1 and not result["cleanup_complete"] and result["changed"]
    assert destination.is_symlink() and destination.resolve() == Path(result["source"])
    backups = [folder / "previous" for folder in tmp_path.glob(".git-fence-skill-backup-*")]
    assert len(backups) == 1 and backups[0].resolve() == missing
    assert str(backups[0]) in result["message"]
