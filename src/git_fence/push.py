"""Guarded Git push with exact-state and protected-branch enforcement."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from .results import PushPreview
from .run import (
    get_current_branch,
    is_protected_branch,
    protected_branch_patterns,
    resolve_repo_root,
    run_git,
)
from .safety import mutation_guard, mutation_preflight, signal_safe_operation
from .transaction import TransactionInterrupted, transaction_signal_guard

_OBJECT_ID = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")


@dataclass(frozen=True)
class _PushTarget:
    remote: str
    refspec: str
    source: str
    destination: str
    destination_ref: str
    source_oid: str


def _config_values(key: str, repo_root: Path) -> List[str]:
    code, output, _error = run_git(["config", "--get-all", key], repo_root)
    if code != 0:
        return []
    return [value.strip() for value in output.splitlines() if value.strip()]


def _tracking_target(
    branch: str, repo_root: Path
) -> Tuple[Optional[str], Optional[str]]:
    remotes = _config_values(f"branch.{branch}.remote", repo_root)
    merges = _config_values(f"branch.{branch}.merge", repo_root)
    remote = remotes[-1] if remotes else None
    merge = merges[-1] if merges else None
    if remote == ".":
        remote = None
    if merge and merge.startswith("refs/heads/"):
        merge = merge[len("refs/heads/") :]
    return remote, merge


_SAME_NAME_PUSH_MODES = {"simple", "upstream", "tracking"}


def _implicit_refspec(
    current: str,
    remote: str,
    tracking_remote: Optional[str],
    tracking_branch: Optional[str],
    repo_root: Path,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve a refspec-less push the way native Git would, failing closed.

    A refspec-less push never publishes to a branch whose name differs from the
    current branch. Native ``simple`` refuses that case and ``current`` ignores
    the upstream name; ``upstream`` would follow it, which is how a task branch
    cut with ``--base origin/develop`` ends up on ``develop``.
    """
    modes = _config_values("push.default", repo_root)
    mode = modes[-1].lower() if modes else "simple"
    if mode == "current":
        return current, None
    if mode not in _SAME_NAME_PUSH_MODES:
        return None, (
            f"push.default={mode} is not supported for a push without a refspec; "
            f"name the branch explicitly: git fence push {remote} {current}"
        )
    if (
        tracking_branch
        and tracking_branch != current
        and tracking_remote == remote
    ):
        return None, (
            f"Branch '{current}' tracks '{remote}/{tracking_branch}', which has a "
            "different name; refusing to push without an explicit refspec. To "
            f"publish '{current}': git fence push --set-upstream {remote} {current}. "
            "To update the upstream: git fence push "
            f"{remote} {current}:refs/heads/{tracking_branch}"
        )
    return current, None


def _refspec_parts(refspec: str) -> Tuple[str, str]:
    value = refspec[1:] if refspec.startswith("+") else refspec
    if ":" in value:
        source, destination = value.rsplit(":", 1)
        return source, destination
    return value, value


def _destination_branch(refspec: str) -> str:
    _source, destination = _refspec_parts(refspec)
    if destination.startswith("refs/heads/"):
        destination = destination[len("refs/heads/") :]
    return destination


def _destination_ref(refspec: str, current: str) -> str:
    source, destination = _refspec_parts(refspec)
    if destination.startswith("refs/"):
        return destination
    if ":" not in refspec and source.startswith("refs/tags/"):
        return source
    if destination in {"HEAD", "@"}:
        destination = current
    return f"refs/heads/{destination}"


def _resolve_source_oid(source: str, repo_root: Path) -> Tuple[Optional[str], Optional[str]]:
    if not source or source.startswith("-"):
        return None, "Push source is not a valid ref or object name"
    code, output, error = run_git(
        ["rev-parse", "--verify", "--end-of-options", source], repo_root
    )
    oid = output.strip().lower()
    if code != 0 or not _OBJECT_ID.fullmatch(oid):
        detail = (error or output).strip()
        return None, f"Cannot resolve push source '{source}': {detail}"
    return oid, None


def _source_branch(source: str, repo_root: Path) -> Optional[str]:
    if source in {"HEAD", "@"}:
        return get_current_branch(repo_root)
    branch = source[len("refs/heads/") :] if source.startswith("refs/heads/") else source
    code, _output, _error = run_git(
        ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], repo_root
    )
    return branch if code == 0 else None


def _remote_ref_oid(
    remote: str, destination_ref: str, repo_root: Path
) -> Tuple[Optional[str], bool, Optional[str]]:
    code, output, error = run_git(
        ["ls-remote", "--refs", "--exit-code", "--", remote, destination_ref],
        repo_root,
    )
    if code == 2 and not output.strip():
        return None, False, None
    if code != 0:
        detail = (error or output or "remote query failed").strip()
        return None, False, f"Failed to inspect remote destination: {detail}"
    rows = [line.split() for line in output.splitlines() if line.strip()]
    if len(rows) != 1 or len(rows[0]) < 2 or rows[0][1] != destination_ref:
        return None, False, "Remote destination did not resolve to one exact ref"
    oid = rows[0][0].lower()
    if not _OBJECT_ID.fullmatch(oid):
        return None, False, "Remote destination returned an invalid object ID"
    return oid, True, None


def _resolve_push_target(
    remote: Optional[str], branch: Optional[str], repo_root: Path
) -> Tuple[Optional[_PushTarget], Optional[str]]:
    current = get_current_branch(repo_root)
    if not current:
        return None, "Cannot determine current branch (detached HEAD?)"
    tracking_remote, tracking_branch = _tracking_target(current, repo_root)
    push_remote = remote or tracking_remote
    if not push_remote:
        return None, (
            f"No tracking remote for branch '{current}'. "
            f"Try: git fence push --set-upstream origin {current}"
        )

    if branch:
        refspec = branch
    else:
        implicit, implicit_error = _implicit_refspec(
            current, push_remote, tracking_remote, tracking_branch, repo_root
        )
        if implicit_error or implicit is None:
            return None, implicit_error or "Cannot resolve push refspec"
        refspec = implicit
    if refspec.startswith("+"):
        return None, "Unconditional force refspecs are not supported; use --force-with-lease"

    source, raw_destination = _refspec_parts(refspec)
    if not source:
        return None, "Deleting remote refs is not supported"
    if not raw_destination:
        return None, "Push destination cannot be empty"
    if any(character in refspec for character in "*?["):
        return None, "Wildcard push refspecs are not supported"

    destination = _destination_branch(refspec)
    if ":" not in refspec:
        if source in {"HEAD", "@"}:
            destination = current
        elif source.startswith("refs/tags/"):
            destination = source
        else:
            local_branch = source
            if local_branch.startswith("refs/heads/"):
                local_branch = local_branch[len("refs/heads/") :]
            code, _output, _error = run_git(
                ["show-ref", "--verify", "--quiet", f"refs/heads/{local_branch}"],
                repo_root,
            )
            if code != 0:
                return None, (
                    "A one-sided push refspec must name a local branch, HEAD, "
                    "or a fully qualified tag"
                )
            destination = local_branch

    source_oid, source_error = _resolve_source_oid(source, repo_root)
    if source_error or source_oid is None:
        return None, source_error or "Cannot resolve push source"
    return (
        _PushTarget(
            remote=push_remote,
            refspec=refspec,
            source=source,
            destination=destination,
            destination_ref=_destination_ref(refspec, current),
            source_oid=source_oid,
        ),
        None,
    )


def _preview_record(
    repo_root: Path,
    target: Optional[_PushTarget],
    *,
    force_with_lease: bool,
    blockers: List[str],
    remote_oid: Optional[str] = None,
    remote_exists: bool = False,
) -> PushPreview:
    return {
        "schema_version": 1,
        "operation": "push",
        "outcome": "rejected" if blockers else "ready",
        "repository_root": str(repo_root),
        "remote": target.remote if target else "",
        "refspec": target.refspec if target else "",
        "source": target.source if target else "",
        "source_oid": target.source_oid if target else "",
        "destination_ref": target.destination_ref if target else "",
        "remote_oid": remote_oid or "",
        "remote_exists": remote_exists,
        "force_with_lease": force_with_lease,
        "blockers": blockers,
        "cleanup_complete": True,
    }


def _git_push_preview_impl(
    remote: Optional[str] = None,
    branch: Optional[str] = None,
    *,
    force: bool = False,
    force_with_lease: bool = False,
    set_upstream: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, PushPreview]:
    """Resolve and validate the exact local and remote state for a push."""
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        fallback = Path(cwd or Path.cwd())
        return 1, _preview_record(
            fallback,
            None,
            force_with_lease=force_with_lease,
            blockers=[error or "Not a git repository"],
        )
    if force:
        return 1, _preview_record(
            repo_root,
            None,
            force_with_lease=force_with_lease,
            blockers=["Unconditional --force is not supported; use --force-with-lease"],
        )
    target, target_error = _resolve_push_target(remote, branch, repo_root)
    if target_error or target is None:
        return 1, _preview_record(
            repo_root,
            target,
            force_with_lease=force_with_lease,
            blockers=[target_error or "Cannot resolve push target"],
        )
    if force_with_lease and is_protected_branch(
        target.destination, protected_branch_patterns(repo_root)
    ):
        return 1, _preview_record(
            repo_root,
            target,
            force_with_lease=True,
            blockers=[f"Refusing to force-push to protected branch: {target.destination}"],
        )

    with mutation_guard(repo_root) as guard_error:
        if guard_error:
            return 1, _preview_record(
                repo_root,
                target,
                force_with_lease=force_with_lease,
                blockers=[guard_error],
            )
        locked_target, locked_error = _resolve_push_target(remote, branch, repo_root)
        if locked_error or locked_target is None:
            return 1, _preview_record(
                repo_root,
                target,
                force_with_lease=force_with_lease,
                blockers=[locked_error or "Cannot resolve locked push target"],
            )
        remote_oid, remote_exists, remote_error = _remote_ref_oid(
            locked_target.remote, locked_target.destination_ref, repo_root
        )
        if remote_error:
            return 1, _preview_record(
                repo_root,
                locked_target,
                force_with_lease=force_with_lease,
                blockers=[remote_error],
            )
        if not force_with_lease and remote_oid is not None:
            ancestor_code, ancestor_output, ancestor_error = run_git(
                ["merge-base", "--is-ancestor", remote_oid, locked_target.source_oid],
                repo_root,
            )
            if ancestor_code == 1:
                return 1, _preview_record(
                    repo_root,
                    locked_target,
                    force_with_lease=False,
                    blockers=["Push would not be a fast-forward"],
                    remote_oid=remote_oid,
                    remote_exists=True,
                )
            if ancestor_code != 0:
                detail = (ancestor_error or ancestor_output).strip()
                return 1, _preview_record(
                    repo_root,
                    locked_target,
                    force_with_lease=False,
                    blockers=[
                        "Cannot prove the push is a fast-forward; fetch the "
                        f"destination first: {detail}"
                    ],
                    remote_oid=remote_oid,
                    remote_exists=True,
                )
        args: List[str] = ["push", "--dry-run"]
        if force_with_lease:
            args.append(
                f"--force-with-lease={locked_target.destination_ref}:{remote_oid or ''}"
            )
        if set_upstream:
            args.append("--set-upstream")
        args.extend(["--", locked_target.remote, locked_target.refspec])
        code, output, push_error = run_git(args, repo_root)
        if code != 0:
            detail = (push_error or output or "native push dry run failed").strip()
            return 1, _preview_record(
                repo_root,
                locked_target,
                force_with_lease=force_with_lease,
                blockers=[f"Push dry run failed: {detail}"],
                remote_oid=remote_oid,
                remote_exists=remote_exists,
            )
        return 0, _preview_record(
            repo_root,
            locked_target,
            force_with_lease=force_with_lease,
            blockers=[],
            remote_oid=remote_oid,
            remote_exists=remote_exists,
        )


def git_push_preview(
    remote: Optional[str] = None,
    branch: Optional[str] = None,
    *,
    force: bool = False,
    force_with_lease: bool = False,
    set_upstream: bool = False,
    cwd: Optional[Path] = None,
) -> Tuple[int, PushPreview]:
    """Resolve and validate the exact local and remote state for a push."""
    try:
        with transaction_signal_guard():
            return _git_push_preview_impl(
                remote,
                branch,
                force=force,
                force_with_lease=force_with_lease,
                set_upstream=set_upstream,
                cwd=cwd,
            )
    except TransactionInterrupted as exc:
        fallback = Path(cwd or Path.cwd())
        return 1, _preview_record(
            fallback,
            None,
            force_with_lease=force_with_lease,
            blockers=[str(exc)],
        )


@signal_safe_operation
def git_push(
    remote: Optional[str] = None,
    branch: Optional[str] = None,
    *,
    force: bool = False,
    force_with_lease: bool = False,
    set_upstream: bool = False,
    dry_run: bool = False,
    expected_source: Optional[str] = None,
    expected_remote: Optional[str] = None,
    cwd: Optional[Path] = None,
) -> Tuple[int, str]:
    """Push a branch or refspec without allowing unconditional force."""
    repo_root, error = resolve_repo_root(cwd)
    if error or repo_root is None:
        return 1, error or "Not a git repository"
    if force:
        return 1, "Unconditional --force is not supported; use --force-with-lease"
    if dry_run:
        code, preview = _git_push_preview_impl(
            remote,
            branch,
            force_with_lease=force_with_lease,
            set_upstream=set_upstream,
            cwd=repo_root,
        )
        if code != 0:
            return 1, "; ".join(preview["blockers"])
        remote_value = preview["remote_oid"] or "missing"
        return 0, (
            f"Push dry run ready: {preview['refspec']} to {preview['remote']}; "
            f"source {preview['source_oid']}; remote {remote_value}"
        )

    if (expected_source is None) != (expected_remote is None):
        return 1, "--expect-source and --expect-remote must be supplied together"
    if expected_source is not None and not _OBJECT_ID.fullmatch(expected_source):
        return 1, "--expect-source requires a full Git object ID"
    if (
        expected_remote is not None
        and expected_remote != "missing"
        and not _OBJECT_ID.fullmatch(expected_remote)
    ):
        return 1, "--expect-remote requires a full Git object ID or 'missing'"
    target, target_error = _resolve_push_target(remote, branch, repo_root)
    if target_error or target is None:
        return 1, target_error or "Cannot resolve push target"
    if force_with_lease and is_protected_branch(
        target.destination, protected_branch_patterns(repo_root)
    ):
        return 1, f"Refusing to force-push to protected branch: {target.destination}"
    if force_with_lease and expected_remote is None:
        return 1, (
            "Push rejected: --force-with-lease requires --expect-source and "
            "--expect-remote from a push preview"
        )
    code, state = mutation_preflight(repo_root)
    if code != 0:
        return 1, "; ".join(str(item) for item in state["blockers"])

    with mutation_guard(repo_root) as guard_error:
        if guard_error:
            return 1, guard_error
        locked_target, locked_error = _resolve_push_target(remote, branch, repo_root)
        if locked_error or locked_target is None:
            return 1, locked_error or "Cannot resolve locked push target"

        args: List[str] = ["push"]
        push_refspec = locked_target.refspec
        configure_upstream = False
        upstream_branch: Optional[str] = None
        if expected_source is not None and expected_remote is not None:
            normalized_source = expected_source.lower()
            if locked_target.source_oid != normalized_source:
                return 1, (
                    "Push source changed after preview: expected "
                    f"{normalized_source}, found {locked_target.source_oid}"
                )
            remote_oid, remote_exists, remote_error = _remote_ref_oid(
                locked_target.remote, locked_target.destination_ref, repo_root
            )
            if remote_error:
                return 1, remote_error
            actual_remote = remote_oid if remote_exists else "missing"
            normalized_remote = expected_remote.lower()
            if actual_remote != normalized_remote:
                return 1, (
                    "Push destination changed after preview: expected "
                    f"{normalized_remote}, found {actual_remote}"
                )
            if (
                not force_with_lease
                and remote_oid is not None
                and not locked_target.destination_ref.startswith("refs/heads/")
            ):
                return 1, (
                    "Pinned updates to an existing non-branch ref require "
                    "--force-with-lease"
                )
            if not force_with_lease and remote_oid is not None:
                ancestor_code, ancestor_output, ancestor_error = run_git(
                    ["merge-base", "--is-ancestor", remote_oid, normalized_source],
                    repo_root,
                )
                if ancestor_code == 1:
                    return 1, "Pinned push would not be a fast-forward"
                if ancestor_code != 0:
                    detail = (ancestor_error or ancestor_output).strip()
                    return 1, (
                        "Cannot prove the pinned push is a fast-forward; fetch the "
                        f"destination first: {detail}"
                    )
            expected_value = "" if normalized_remote == "missing" else normalized_remote
            args.append(
                f"--force-with-lease={locked_target.destination_ref}:{expected_value}"
            )
            push_refspec = f"{normalized_source}:{locked_target.destination_ref}"
            if set_upstream:
                upstream_branch = _source_branch(locked_target.source, repo_root)
                if upstream_branch is None:
                    return 1, "Exact --set-upstream requires a local branch source"
                configure_upstream = True
        if set_upstream and not configure_upstream:
            args.append("--set-upstream")
        args.extend(["--", locked_target.remote, push_refspec])

        code, output, push_error = run_git(args, repo_root)
        if code != 0:
            detail = (push_error or output or "").strip()
            return 1, f"Push failed: {detail}"
        if configure_upstream and upstream_branch is not None:
            remote_code, remote_output, remote_error = run_git(
                [
                    "config",
                    "--local",
                    "--replace-all",
                    f"branch.{upstream_branch}.remote",
                    locked_target.remote,
                ],
                repo_root,
            )
            merge_code, merge_output, merge_error = run_git(
                [
                    "config",
                    "--local",
                    "--replace-all",
                    f"branch.{upstream_branch}.merge",
                    locked_target.destination_ref,
                ],
                repo_root,
            )
            if remote_code != 0 or merge_code != 0:
                detail = (
                    remote_error
                    or remote_output
                    or merge_error
                    or merge_output
                    or "unknown configuration failure"
                ).strip()
                return 2, (
                    "Push succeeded, but setting the local upstream failed: "
                    f"{detail}"
                )

    return 0, f"Pushed: {locked_target.refspec} to {locked_target.remote}"
