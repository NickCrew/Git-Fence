"""Integration coverage for the deterministic Markdown link checker."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Dict

import pytest


ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts" / "check_markdown_links.py"


def _load_checker() -> ModuleType:
    module_name = "git_atomic_markdown_link_checker_tests"
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(module_name, CHECKER)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _run_checker(tmp_path: Path, files: Dict[str, str]) -> subprocess.CompletedProcess:
    for relative, contents in files.items():
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(contents, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.unit
def test_accepts_local_targets_and_github_style_fragments(tmp_path: Path) -> None:
    result = _run_checker(
        tmp_path,
        {
            "README.md": (
                "[guide](docs/guide.md#install--run)\n"
                "[again](docs/guide.md#repeat-1)\n"
                "[code](docs/guide.md#git-atomic-status)\n"
                "[same](#overview)\n"
                "[reference][details]\n"
                "[details]: docs/guide.md#named-anchor\n"
                "# Overview\n"
            ),
            "docs/guide.md": (
                "# Install & Run!\n"
                "## Repeat\n"
                "## Repeat\n"
                "## `git atomic status`\n"
                '<a id="named-anchor"></a>\n'
            ),
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == "Markdown link check passed.\n"


@pytest.mark.unit
def test_reports_missing_local_targets_and_heading_fragments(tmp_path: Path) -> None:
    result = _run_checker(
        tmp_path,
        {
            "README.md": (
                "[missing](docs/missing.md)\n"
                "[bad heading](docs/guide.md#not-here)\n"
                "[wrong case](docs/case.md)\n"
            ),
            "docs/guide.md": "# Present\n",
            "docs/Case.md": "# Case-sensitive target\n",
        },
    )

    assert result.returncode == 1
    assert "README.md:1: missing local target: docs/missing.md" in result.stdout
    assert (
        "README.md:2: missing heading fragment: docs/guide.md#not-here"
        in result.stdout
    )
    assert "README.md:3: missing local target: docs/case.md" in result.stdout
    assert result.stdout.endswith("Markdown link check failed with 3 problem(s).\n")


@pytest.mark.unit
def test_exact_case_validation_uses_the_lexical_path(tmp_path: Path) -> None:
    checker = _load_checker()
    docs = tmp_path / "docs"
    docs.mkdir()
    exact = docs / "CaseSensitive.md"
    exact.write_text("# Exact case\n", encoding="utf-8")

    assert checker._has_exact_case(exact, tmp_path)
    assert not checker._has_exact_case(docs / "casesensitive.md", tmp_path)


@pytest.mark.unit
def test_ignores_network_and_image_targets_without_network_access(
    tmp_path: Path,
) -> None:
    result = _run_checker(
        tmp_path,
        {
            "README.md": (
                "[web](https://example.invalid/path#heading)\n"
                "[email](mailto:docs@example.invalid)\n"
                "![remote](https://example.invalid/image.png)\n"
                "![local](assets/image.png)\n"
                "![inline](data:image/png;base64,AAAA)\n"
                "[root relative](/docs/guide.md#guide)\n"
            ),
            "assets/image.png": "image fixture\n",
            "docs/guide.md": "# Guide\n",
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.unit
def test_reports_missing_and_mis_cased_local_image_targets(tmp_path: Path) -> None:
    result = _run_checker(
        tmp_path,
        {
            "README.md": (
                "![missing](assets/missing.png)\n"
                "![wrong case](assets/logo.png)\n"
            ),
            "assets/Logo.png": "image fixture\n",
        },
    )

    assert result.returncode == 1
    assert "README.md:1: missing local target: assets/missing.png" in result.stdout
    assert "README.md:2: missing local target: assets/logo.png" in result.stdout
    assert result.stdout.endswith("Markdown link check failed with 2 problem(s).\n")


@pytest.mark.unit
def test_reports_malformed_ignored_destinations_and_link_syntax(tmp_path: Path) -> None:
    result = _run_checker(
        tmp_path,
        {
            "README.md": (
                "[web](https:///missing-host)\n"
                "[email](mailto:not-an-address)\n"
                "[bad escape](https://example.invalid/%ZZ)\n"
                "![bad image escape](missing%ZZ.png)\n"
                "![inline](data:image/png;base64,)\n"
                "[empty heading](docs/guide.md#)\n"
                "[broken](docs/guide.md\n"
            ),
            "docs/guide.md": "# Present\n",
        },
    )

    assert result.returncode == 1
    assert "invalid https link: missing host" in result.stdout
    assert "invalid mailto link: missing address" in result.stdout
    assert result.stdout.count("invalid percent escape in link destination") == 2
    assert "invalid data link: missing payload" in result.stdout
    assert "unterminated link destination" in result.stdout
    assert "empty heading fragment" in result.stdout


@pytest.mark.unit
def test_ignores_links_in_code_and_rejects_undefined_references(tmp_path: Path) -> None:
    result = _run_checker(
        tmp_path,
        {
            "README.md": (
                "`[inline](missing.md)`\n\n"
                "```text\n[fenced](missing.md)\n```\n\n"
                "    [indented](missing.md)\n"
                "\t[tab indented](missing.md)\n"
                "\\[escaped](missing.md)\n"
                "[undefined][reference]\n"
            )
        },
    )

    assert result.returncode == 1
    assert "undefined link reference: 'reference'" in result.stdout
    assert "missing local target" not in result.stdout


@pytest.mark.unit
def test_rejects_discovered_markdown_symlink_outside_root(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_bytes(b"\xff")
    try:
        (repository / "linked.md").symlink_to(outside)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    result = subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(repository)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert "linked.md:1: Markdown source leaves repository" in result.stdout
    assert "UnicodeDecodeError" not in result.stderr


@pytest.mark.unit
def test_current_repository_markdown_links_pass() -> None:
    result = subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(ROOT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
