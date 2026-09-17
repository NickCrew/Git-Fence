"""Tests for the cross-platform repository cleanup helper."""

from pathlib import Path

import pytest

from scripts.clean import clean_repository


def _directory(root: Path, relative_path: str) -> Path:
    path = root / relative_path
    path.mkdir(parents=True)
    (path / "generated.txt").write_text("generated", encoding="utf-8")
    return path


@pytest.mark.unit
def test_build_only_removes_only_distribution_outputs(tmp_path: Path) -> None:
    distribution_outputs = [
        _directory(tmp_path, "dist"),
        _directory(tmp_path, "build"),
    ]
    preserved = [
        _directory(tmp_path, ".pytest_cache"),
        _directory(tmp_path, "src/package/__pycache__"),
        _directory(tmp_path, "src/package.egg-info"),
    ]

    removed = clean_repository(tmp_path, build_only=True)

    assert set(removed) == set(distribution_outputs)
    assert all(not path.exists() for path in distribution_outputs)
    assert all(path.is_dir() for path in preserved)


@pytest.mark.unit
def test_full_cleanup_removes_generated_directories_but_preserves_environments(
    tmp_path: Path,
) -> None:
    generated = [
        _directory(tmp_path, "dist"),
        _directory(tmp_path, "build"),
        _directory(tmp_path, ".pytest_cache"),
        _directory(tmp_path, "src/package/__pycache__"),
        _directory(tmp_path, "src/package.egg-info"),
    ]
    environment_cache = _directory(tmp_path, ".venv-windows/lib/__pycache__")
    source = tmp_path / "src" / "package" / "module.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")

    removed = clean_repository(tmp_path)

    assert set(removed) == set(generated)
    assert all(not path.exists() for path in generated)
    assert environment_cache.is_dir()
    assert source.read_text(encoding="utf-8") == "VALUE = 1\n"
