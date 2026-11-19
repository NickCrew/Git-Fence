"""Real-Git integration tests for guarded push behavior."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from git_fence.push import git_push, git_push_preview
from git_fence.transaction import resolve_active_index, transaction_journal_path
from git_fence.transaction import transaction_lock_path
from git_fence.worktree import worktree_add


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _repo(path: Path, remote: Path) -> Path:
    path.mkdir()
    _git("init", "-q", "-b", "main", cwd=path)
    _git("config", "user.name", "Test User", cwd=path)
    _git("config", "user.email", "test@example.com", cwd=path)
    _git("config", "commit.gpgsign", "false", cwd=path)
    (path / "file.txt").write_text("one\n", encoding="utf-8")
    _git("add", "file.txt", cwd=path)
    _git("commit", "-qm", "initial", cwd=path)
    _git("remote", "add", "origin", str(remote), cwd=path)
    return path


@pytest.fixture
def repository(tmp_path: Path) -> tuple[Path, Path]:
    remote = tmp_path / "remote.git"
    _git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    repo = _repo(tmp_path / "work", remote)
    return repo, remote


@pytest.mark.integration
class TestGitPush:
    def test_preview_reports_exact_source_and_missing_destination(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, _remote = repository

        code, preview = git_push_preview("origin", "main", cwd=repo)

        assert code == 0
        assert preview["outcome"] == "ready"
        assert preview["source_oid"] == _git("rev-parse", "main", cwd=repo)
        assert preview["destination_ref"] == "refs/heads/main"
        assert preview["remote_oid"] == ""
        assert preview["remote_exists"] is False

    def test_exact_push_uses_previewed_source_and_missing_destination(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        code, preview = git_push_preview("origin", "main", cwd=repo)
        assert code == 0

        code, message = git_push(
            "origin",
            "main",
            expected_source=preview["source_oid"],
            expected_remote="missing",
            cwd=repo,
        )

        assert code == 0, message
        assert _git("rev-parse", "main", cwd=remote) == preview["source_oid"]

    def test_exact_push_can_set_upstream_for_new_branch(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        _git("switch", "-c", "feature", cwd=repo)
        code, preview = git_push_preview(
            "origin", "feature", set_upstream=True, cwd=repo
        )
        assert code == 0

        code, message = git_push(
            "origin",
            "feature",
            set_upstream=True,
            expected_source=preview["source_oid"],
            expected_remote="missing",
            cwd=repo,
        )

        assert code == 0, message
        assert _git("rev-parse", "feature", cwd=remote) == preview["source_oid"]
        assert _git("config", "--get", "branch.feature.remote", cwd=repo) == "origin"
        assert (
            _git("config", "--get", "branch.feature.merge", cwd=repo)
            == "refs/heads/feature"
        )
        assert _git("rev-parse", "refs/remotes/origin/feature", cwd=repo) == preview[
            "source_oid"
        ]

    def test_exact_push_rejects_local_source_drift(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        code, preview = git_push_preview("origin", "main", cwd=repo)
        assert code == 0
        (repo / "later.txt").write_text("later\n", encoding="utf-8")
        _git("add", "later.txt", cwd=repo)
        _git("commit", "-qm", "later", cwd=repo)

        code, message = git_push(
            "origin",
            "main",
            expected_source=preview["source_oid"],
            expected_remote="missing",
            cwd=repo,
        )

        assert code == 1
        assert "source changed after preview" in message
        assert subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", "refs/heads/main"],
            cwd=remote,
        ).returncode != 0

    def test_force_with_lease_requires_preview_expectations(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        _git("switch", "-c", "feature", cwd=repo)

        code, message = git_push(
            "origin", "feature", force_with_lease=True, cwd=repo
        )

        assert code == 1
        assert "requires --expect-source and --expect-remote" in message

    def test_exact_force_with_lease_publishes_previewed_rewrite(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        _git("switch", "-c", "feature", cwd=repo)
        assert git_push("origin", "feature", set_upstream=True, cwd=repo)[0] == 0
        (repo / "published.txt").write_text("published\n", encoding="utf-8")
        _git("add", "published.txt", cwd=repo)
        _git("commit", "-qm", "published", cwd=repo)
        assert git_push(cwd=repo)[0] == 0
        published = _git("rev-parse", "feature", cwd=remote)
        _git("reset", "--hard", "HEAD~1", cwd=repo)
        (repo / "replacement.txt").write_text("replacement\n", encoding="utf-8")
        _git("add", "replacement.txt", cwd=repo)
        _git("commit", "-qm", "replacement", cwd=repo)

        code, preview = git_push_preview(force_with_lease=True, cwd=repo)
        assert code == 0
        assert preview["remote_oid"] == published
        code, message = git_push(
            force_with_lease=True,
            expected_source=preview["source_oid"],
            expected_remote=preview["remote_oid"],
            cwd=repo,
        )

        assert code == 0, message
        assert _git("rev-parse", "feature", cwd=remote) == preview["source_oid"]

    def test_exact_force_with_lease_rejects_remote_drift(
        self, repository: tuple[Path, Path], tmp_path: Path
    ) -> None:
        repo, remote = repository
        _git("switch", "-c", "feature", cwd=repo)
        assert git_push("origin", "feature", set_upstream=True, cwd=repo)[0] == 0
        _git("reset", "--hard", "HEAD~0", cwd=repo)
        (repo / "replacement.txt").write_text("replacement\n", encoding="utf-8")
        _git("add", "replacement.txt", cwd=repo)
        _git("commit", "-qm", "replacement", cwd=repo)
        code, preview = git_push_preview(force_with_lease=True, cwd=repo)
        assert code == 0

        peer = tmp_path / "peer-drift"
        _git("clone", "-q", str(remote), str(peer), cwd=tmp_path)
        _git("config", "user.name", "Peer", cwd=peer)
        _git("config", "user.email", "peer@example.com", cwd=peer)
        _git("switch", "feature", cwd=peer)
        (peer / "peer.txt").write_text("peer\n", encoding="utf-8")
        _git("add", "peer.txt", cwd=peer)
        _git("commit", "-qm", "peer", cwd=peer)
        _git("push", "-q", "origin", "feature", cwd=peer)
        remote_after_peer = _git("rev-parse", "feature", cwd=remote)

        code, message = git_push(
            force_with_lease=True,
            expected_source=preview["source_oid"],
            expected_remote=preview["remote_oid"],
            cwd=repo,
        )

        assert code == 1
        assert "destination changed after preview" in message
        assert _git("rev-parse", "feature", cwd=remote) == remote_after_peer

    def test_pushes_to_real_bare_remote(self, repository: tuple[Path, Path]) -> None:
        repo, remote = repository
        code, message = git_push("origin", "main", cwd=repo)
        assert code == 0
        assert "Pushed" in message
        assert _git("rev-parse", "main", cwd=remote) == _git(
            "rev-parse", "HEAD", cwd=repo
        )

    def test_dry_run_does_not_create_remote_ref(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        code, message = git_push("origin", "main", dry_run=True, cwd=repo)
        assert code == 0
        assert "dry run" in message.lower()
        result = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", "refs/heads/main"],
            cwd=remote,
        )
        assert result.returncode != 0

    @pytest.mark.parametrize(
        "refspec",
        ["feature:main", "feature:refs/heads/main", "refs/heads/main"],
    )
    def test_force_with_lease_checks_destination_ref(
        self, repository: tuple[Path, Path], refspec: str
    ) -> None:
        repo, _remote = repository
        _git("branch", "feature", cwd=repo)
        code, message = git_push(
            "origin", refspec, force_with_lease=True, cwd=repo
        )
        assert code == 1
        assert "protected branch: main" in message

    def test_force_with_lease_head_resolves_to_current_destination(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        code, message = git_push(
            "origin", "HEAD", force_with_lease=True, cwd=repo
        )
        assert code == 1
        assert "protected branch: main" in message

    def test_custom_protected_pattern_is_enforced(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        _git("config", "fence.protectedBranches", "release/*", cwd=repo)
        code, message = git_push(
            "origin", "main:release/next", force_with_lease=True, cwd=repo
        )
        assert code == 1
        assert "release/next" in message

    def test_unconditional_force_is_rejected(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        code, message = git_push("origin", "main", force=True, cwd=repo)
        assert code == 1
        assert "Unconditional" in message

    @pytest.mark.parametrize("refspec", ["+main", "+main:feature"])
    def test_unconditional_force_refspec_is_rejected(
        self, repository: tuple[Path, Path], refspec: str
    ) -> None:
        repo, _remote = repository
        code, message = git_push("origin", refspec, cwd=repo)
        assert code == 1
        assert "force refspecs" in message

    @pytest.mark.parametrize(
        ("refspec", "expected"),
        [
            (":feature", "Deleting remote refs"),
            ("main:", "destination cannot be empty"),
            ("refs/heads/*:refs/heads/*", "Wildcard"),
        ],
    )
    def test_ambiguous_or_destructive_refspec_is_rejected(
        self,
        repository: tuple[Path, Path],
        refspec: str,
        expected: str,
    ) -> None:
        repo, _remote = repository
        code, message = git_push("origin", refspec, cwd=repo)
        assert code == 1
        assert expected in message

    def test_missing_tracking_remote_is_rejected(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        code, message = git_push(cwd=repo)
        assert code == 1
        assert "No tracking remote" in message

    @pytest.mark.parametrize("mode", ["simple", "upstream", "tracking"])
    def test_bare_push_refuses_differently_named_upstream(
        self, repository: tuple[Path, Path], mode: str
    ) -> None:
        repo, remote = repository
        _git("push", "-q", "origin", "main:remote-name", cwd=repo)
        _git("switch", "-c", "local-name", cwd=repo)
        _git("config", "branch.local-name.remote", "origin", cwd=repo)
        _git(
            "config",
            "branch.local-name.merge",
            "refs/heads/remote-name",
            cwd=repo,
        )
        _git("config", "push.default", mode, cwd=repo)
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        _git("commit", "-qam", "task", cwd=repo)
        before = _git("rev-parse", "remote-name", cwd=remote)

        preview_code, preview = git_push_preview(cwd=repo)
        code, message = git_push(cwd=repo)

        assert preview_code == 1
        assert preview["outcome"] == "rejected"
        assert "different name" in preview["blockers"][0]
        assert code == 1
        assert "--set-upstream origin local-name" in message
        assert _git("rev-parse", "remote-name", cwd=remote) == before
        assert _git("for-each-ref", "refs/heads/local-name", cwd=remote) == ""

    def test_bare_push_with_current_mode_uses_branch_name(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        _git("push", "-q", "origin", "main:remote-name", cwd=repo)
        _git("switch", "-c", "local-name", cwd=repo)
        _git("config", "branch.local-name.remote", "origin", cwd=repo)
        _git("config", "branch.local-name.merge", "refs/heads/remote-name", cwd=repo)
        _git("config", "push.default", "current", cwd=repo)
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        _git("commit", "-qam", "task", cwd=repo)
        before = _git("rev-parse", "remote-name", cwd=remote)

        code, preview = git_push_preview(cwd=repo)
        assert code == 0
        assert preview["destination_ref"] == "refs/heads/local-name"
        assert git_push(cwd=repo)[0] == 0
        assert _git("rev-parse", "local-name", cwd=remote) == _git(
            "rev-parse", "HEAD", cwd=repo
        )
        assert _git("rev-parse", "remote-name", cwd=remote) == before

    @pytest.mark.parametrize("mode", ["nothing", "matching"])
    def test_bare_push_rejects_unsupported_push_default(
        self, repository: tuple[Path, Path], mode: str
    ) -> None:
        repo, remote = repository
        _git("push", "-q", "--set-upstream", "origin", "main", cwd=repo)
        _git("config", "push.default", mode, cwd=repo)
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        _git("commit", "-qam", "next", cwd=repo)
        before = _git("rev-parse", "main", cwd=remote)

        code, message = git_push(cwd=repo)

        assert code == 1
        assert f"push.default={mode} is not supported" in message
        assert _git("rev-parse", "main", cwd=remote) == before

    def test_bare_push_to_same_named_upstream_succeeds(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        _git("push", "-q", "--set-upstream", "origin", "main", cwd=repo)
        _git("config", "push.default", "simple", cwd=repo)
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        _git("commit", "-qam", "next", cwd=repo)

        assert git_push(cwd=repo)[0] == 0
        assert _git("rev-parse", "main", cwd=remote) == _git(
            "rev-parse", "HEAD", cwd=repo
        )

    def test_explicit_refspec_still_updates_differently_named_branch(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        _git("push", "-q", "origin", "main:remote-name", cwd=repo)
        _git("switch", "-c", "local-name", cwd=repo)
        (repo / "file.txt").write_text("two\n", encoding="utf-8")
        _git("commit", "-qam", "task", cwd=repo)

        code, _message = git_push(
            "origin", "local-name:refs/heads/remote-name", cwd=repo
        )

        assert code == 0
        assert _git("rev-parse", "remote-name", cwd=remote) == _git(
            "rev-parse", "HEAD", cwd=repo
        )

    def test_worktree_from_remote_base_does_not_push_to_base(
        self, repository: tuple[Path, Path], tmp_path: Path
    ) -> None:
        repo, remote = repository
        _git("switch", "-qc", "develop", cwd=repo)
        _git("push", "-q", "origin", "develop", cwd=repo)
        _git("fetch", "-q", "origin", cwd=repo)
        _git("config", "push.default", "simple", cwd=repo)
        code, message = worktree_add(
            "ticket/X-1",
            base="origin/develop",
            path=str(tmp_path / "x1"),
            ensure_gitignore=False,
            cwd=repo,
        )
        assert code == 0, message
        task = tmp_path / "x1"
        (task / "b.txt").write_text("b\n", encoding="utf-8")
        _git("add", "b.txt", cwd=task)
        _git("commit", "-qm", "feat: b", cwd=task)
        before = _git("rev-parse", "develop", cwd=remote)

        code, preview = git_push_preview(cwd=task)
        assert code == 1
        assert preview["destination_ref"] == ""
        assert git_push(cwd=task)[0] == 1
        assert _git("rev-parse", "develop", cwd=remote) == before

        assert git_push("origin", "ticket/X-1", set_upstream=True, cwd=task)[0] == 0
        assert _git("config", "branch.ticket/X-1.merge", cwd=repo) == (
            "refs/heads/ticket/X-1"
        )
        assert _git("rev-parse", "ticket/X-1", cwd=remote) == _git(
            "rev-parse", "HEAD", cwd=task
        )
        assert _git("rev-parse", "develop", cwd=remote) == before

    def test_stale_force_with_lease_is_rejected(
        self, repository: tuple[Path, Path], tmp_path: Path
    ) -> None:
        repo, remote = repository
        _git("switch", "-c", "feature", cwd=repo)
        assert git_push("origin", "feature", set_upstream=True, cwd=repo)[0] == 0

        peer = tmp_path / "peer"
        _git("clone", "-q", str(remote), str(peer), cwd=tmp_path)
        _git("config", "user.name", "Peer", cwd=peer)
        _git("config", "user.email", "peer@example.com", cwd=peer)
        _git("switch", "feature", cwd=peer)
        (peer / "peer.txt").write_text("peer\n", encoding="utf-8")
        _git("add", "peer.txt", cwd=peer)
        _git("commit", "-qm", "peer", cwd=peer)
        _git("push", "-q", "origin", "feature", cwd=peer)

        (repo / "local.txt").write_text("local\n", encoding="utf-8")
        _git("add", "local.txt", cwd=repo)
        _git("commit", "-qm", "local", cwd=repo)
        remote_before = _git("rev-parse", "feature", cwd=remote)
        code, message = git_push(cwd=repo)
        assert code == 1
        assert "non-fast-forward" in message or "fetch first" in message
        assert _git("rev-parse", "feature", cwd=remote) == remote_before

        code, message = git_push(force_with_lease=True, cwd=repo)
        assert code == 1
        assert "stale info" in message or "rejected" in message

    def test_recovery_journal_blocks_push(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, _remote = repository
        active_index, error = resolve_active_index(repo)
        assert error is None and active_index is not None
        transaction_journal_path(active_index).write_text("{}\n", encoding="utf-8")
        code, message = git_push("origin", "main", cwd=repo)
        assert code == 1
        assert "recovery journal" in message

    @pytest.mark.skipif(os.name == "nt", reason="POSIX process-group signal test")
    def test_sigterm_stops_push_hook_and_releases_lock(
        self, repository: tuple[Path, Path]
    ) -> None:
        repo, remote = repository
        started = repo / ".git" / "push-hook-started"
        late_effect = repo / "late-push-hook-effect"
        hook = repo / ".git" / "hooks" / "pre-push"
        hook.write_text(
            "#!/bin/sh\n"
            f'touch "{started}"\n'
            "sleep 2\n"
            f'touch "{late_effect}"\n',
            encoding="utf-8",
        )
        hook.chmod(0o755)
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "git_fence.standalone_cli",
                "push",
                "origin",
                "main",
            ],
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _attempt in range(200):
            if started.exists():
                break
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                pytest.fail(f"push exited before hook pause: {stdout} {stderr}")
            time.sleep(0.025)
        else:
            process.kill()
            process.wait()
            pytest.fail("push hook did not start")

        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=5)
        time.sleep(2.2)

        active_index, error = resolve_active_index(repo)
        assert error is None and active_index is not None
        assert process.returncode == 1
        assert not late_effect.exists()
        assert not transaction_lock_path(active_index).exists()
        assert subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", "refs/heads/main"],
            cwd=remote,
        ).returncode != 0
