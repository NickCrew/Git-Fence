"""Standalone ``git-fence`` command-line interface.

This module depends only on the Git Fence package and the Python standard
library. It provides the ``git-fence`` console entry point used by Git dispatch.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .branch import git_branch_create, git_branch_switch, git_branch_delete
from .commit import _git_commit_result, _validate_inputs, _verify_files_exist
from .completion import completion_script
from .diagnostics import (
    break_transaction_lock,
    lock_status,
    recover_transaction,
    repository_status,
    transaction_diff_preview,
    transaction_dry_run,
)
from .doctor import doctor_report
from .fetch import git_fetch
from .hunks import git_hunks, selected_hunk_diff
from .merge import (
    git_merge_abort,
    git_merge_continue_report,
    git_merge_ff_only,
    git_merge_no_ff,
    git_merge_preview,
)
from .merge_preserve import git_merge_preserve_unrelated
from .patch import _git_patch_result
from .push import git_push, git_push_preview
from .rebase import (
    git_rebase_abort,
    git_rebase_continue,
    git_rebase_preview,
    git_rebase_start,
)
from .resolve import git_resolve
from .unstage import git_unstage
from .cherry_pick import git_cherry_pick
from .revert import git_revert
from .restore import git_restore, git_restore_recover
from .results import OperationRecord
from .run import resolve_repo_root
from .self_test import self_test_report
from .skill import install_skill
from .stash import (
    git_stash_apply,
    git_stash_drop,
    git_stash_entries,
    git_stash_list,
    git_stash_save,
)
from .sync import _git_sync_with_details
from .worktree import (
    worktree_add,
    worktree_clear_base_dir,
    worktree_discover,
    worktree_get_base_dir,
    worktree_list,
    worktree_prune,
    worktree_remove,
    worktree_set_base_dir,
)


_COMMON_ARGUMENT_HELP = {
    "dry_run": "Validate and preview without performing the mutation",
    "json": "Emit a versioned JSON record",
    "confirm": "Confirm an operation that can discard or recover state",
    "force": "Permit the command-specific forced behavior",
    "show_diff": "Emit the exact prepared diff; requires --dry-run and may expose secrets",
    "expect_tree": "Commit only if the prepared tree matches this full object ID",
    "hunk_ids": "Content-bound hunk ID or unique prefix; repeatable",
    "expected_source": "Require the exact local object returned by push preview",
    "expected_remote": "Require the exact remote object returned by push preview, or missing",
}

_COMMAND_HELP = {
    "restore": (
        "Restore one working file with a durable backup",
        "Prepare one literal tracked file from the active index or an explicit commit. "
        "Require a state token and confirmation, preserve HEAD and index, and retain "
        "a versioned recovery journal after uncertain replacement.",
        "git-fence restore --worktree --files path/to/file --dry-run --json",
        {
            "worktree": "Replace only the working file; the index is preserved",
            "files": "Exactly one literal tracked file; directories, symlinks, and submodules reject",
            "source": "Explicit source commit; defaults to the pinned stage-zero index entry",
            "expected_state": "Require the 64-character expected_state returned by preview",
        },
    ),
    "cherry-pick": (
        "Replay one explicit non-merge commit",
        "Predict a single-commit native cherry-pick. Require a preview state token "
        "and a complete predicted tree when available. Conflicts remain native Git "
        "state for explicit resolve, pinned continuation, or confirmed abort.",
        "git-fence cherry-pick <commit> --dry-run --json",
        {
            "commit": "One explicit non-root, non-merge commit; ranges and batches are rejected",
            "continue_operation": "Continue only a validated matching single-commit cherry-pick",
            "abort": "Abort only matching native state; execution requires --confirm",
            "expected_state": "Require the full expected_state returned by the matching action preview",
            "expected_tree": "Require the complete prepared_tree when prediction is conflict-free or continuing",
        },
    ),
    "revert": (
        "Undo one explicit ancestor commit through a new commit",
        "Predict a single-commit inverse change. A merge requires explicit mainline "
        "selection. Require a preview state token and the predicted tree when "
        "available. Conflicts retain native state for resolve, continuation, or abort.",
        "git-fence revert <commit> --dry-run --json",
        {
            "commit": "One explicit ancestor commit; root commits and batches are rejected",
            "mainline": "Required parent number for a merge; rejected for ordinary commits",
            "continue_operation": "Continue only a validated matching single-commit revert",
            "abort": "Abort only matching native state; execution requires --confirm",
            "expected_state": "Require the full expected_state returned by the matching action preview",
            "expected_tree": "Require the complete prepared_tree when prediction is conflict-free or continuing",
        },
    ),
    "unstage": (
        "Reset explicit index entries to HEAD",
        "Prepare an index-only correction for literal files. Requires a preview state "
        "token; preserves working files and unrelated staged entries. Staged additions "
        "become untracked. Unborn HEAD removes the selected entries.",
        "git-fence unstage --files path/to/file --dry-run --json",
        {
            "files": "Explicit tracked or staged files; directories and submodules are rejected",
            "expected_state": "Require the 64-character expected_state returned by preview",
        },
    ),
    "resolve": (
        "Mark explicit native operation conflicts resolved",
        "Prepare current file contents or deletions in a copied index. Execution "
        "requires the preview state token and preserves unrelated index entries. "
        "The command does not commit or continue the native operation.",
        "git-fence resolve --files path/to/file --dry-run --json",
        {
            "files": "Explicit currently unmerged files; directories and submodules are rejected",
            "expected_state": "Require the 64-character expected_state returned by preview",
            "show_diff": "Include the prepared resolution diff; requires --dry-run and may expose secrets",
        },
    ),
    "skill": (
        "Install the bundled agent skill",
        "Manage the skill shipped with this Git Fence installation without changing Git state.",
        "git-fence skill install",
        {},
    ),
    "skill install": (
        "Copy or link the bundled skill",
        "Install to Claude by default, Codex, or a custom skills directory. "
        "Existing differing content is rejected unless explicitly replaceable with --force. "
        "Link mode requires OS symlink support; it never falls back to copying.",
        "git-fence skill install --target claude --link --dry-run --json",
        {
            "target": "Agent destination (default: claude)",
            "path": "Custom parent skills directory; mutually exclusive with --target",
            "link": "Link to the bundled skill directory instead of copying",
            "force": "Replace SKILL.md in a copy or an existing symlink in link mode",
        },
    ),
    "completion": (
        "Print a generated shell completion script",
        "Print the bundled static completion script for Bash, Zsh, or PowerShell. "
        "The script performs no Git or network calls while completing input.",
        "git fence completion zsh",
        {"shell": "Shell whose completion script should be printed"},
    ),
    "doctor": (
        "Inspect the installation and repository environment",
        "Run read-only checks for Python, Git, command dispatch, and repository "
        "transaction state. The command reports recommendations but never repairs "
        "or rewrites anything.",
        "git fence doctor --json",
        {"json": "Emit versioned environment diagnostic JSON"},
    ),
    "self-test": (
        "Exercise installed commands in an isolated repository",
        "Create a disposable repository and exercise installed commit, merge, "
        "locking, and cleanup behavior without contacting a remote or touching "
        "the caller's repository.",
        "git fence self-test --json",
        {"json": "Emit versioned behavioral self-test JSON"},
    ),
    "status": (
        "Inspect repository transaction state",
        "Inspect ordinary repository state, transaction artifacts, and recovery needs.",
        "git fence status --json",
        {"json": "Emit versioned repository-state JSON"},
    ),
    "commit": (
        "Commit complete intended files",
        "Commit only complete explicit files through an isolated index. "
        "Directories and . are rejected; deleted tracked files are accepted.",
        'git fence commit "fix(parser): reject empty input" src/parser.py',
        {
            "message": "Commit message",
            "files": "Repository files to commit",
            "show_diff": "Show the prepared native diff; may expose secrets",
            "expect_tree": "Require the tree ID returned by a prior preview",
        },
    ),
    "patch": (
        "Commit intended patch hunks",
        "Apply patch text to an isolated index and restrict it to explicit files. "
        "Empty patches and intended paths with existing staging are rejected.",
        'git fence patch "fix(parser): reject empty input" src/parser.py --diff change.diff',
        {
            "message": "Commit message",
            "files": "Allowed repository files",
            "diff_files": "Patch file, or - for standard input; repeatable",
            "hunk_ids": "Current hunk ID or unique prefix; repeatable",
            "show_diff": "Show the prepared native diff; may expose secrets",
            "expect_tree": "Require the tree ID returned by a prior preview",
        },
    ),
    "hunks": (
        "Inspect content-bound unstaged hunks",
        "List content-free metadata for unstaged text hunks in explicit files. "
        "Use --show-diff only when the output channel may contain source content.",
        "git fence hunks src/parser.py --json",
        {
            "files": "Repository files to inspect",
            "hunk_ids": "Limit output to current hunk IDs or unique prefixes",
            "show_diff": "Show selected native patch content; may expose secrets",
        },
    ),
    "push": (
        "Push with protected-branch checks",
        "Push a branch or refspec under the shared lock. Without a refspec, the "
        "current branch goes to the same-named remote branch, and a differently "
        "named upstream is rejected. Deletion and wildcard refspecs are rejected. Unconditional force is rejected, and lease force is "
        "blocked for protected destinations. Native push is guarded, not an "
        "isolated-index transaction; dry-run may contact the remote.",
        "git fence push --set-upstream origin feature/example",
        {
            "remote": "Remote name; defaults to the tracking remote",
            "branch": "Local branch or explicit non-deleting refspec",
            "force": "Rejected; use --force-with-lease",
            "force_with_lease": "Use Git's stale-lease guard",
            "set_upstream": "Record tracking configuration",
            "expected_source": "Require the source object returned by push preview",
            "expected_remote": "Require the remote object returned by push preview, or missing",
        },
    ),
    "fetch": (
        "Fetch under the shared transaction lock",
        "Fetch remote refs while excluding concurrent git-fence mutations. Native "
        "fetch is guarded, not an isolated-index transaction; dry-run may contact "
        "the remote.",
        "git fence fetch origin --prune",
        {
            "remote": "Remote name; defaults to the tracking remote",
            "refspec": "Optional refspec to fetch",
            "prune": "Prune deleted remote refs",
        },
    ),
    "merge": (
        "Fast-forward or explicitly create a merge commit",
        "Fast-forward by default. With --no-ff, preview and run a guarded merge "
        "commit while leaving conflict resolution in native Git state. "
        "With --preserve-unrelated, allow disjoint local changes using a state-bound preview.",
        "git fence merge origin/main --dry-run",
        {
            "ref": "Commit or ref to merge",
            "ff_only": "Require fast-forward (the default)",
            "preserve_unrelated": "Allow disjoint local changes during a state-bound fast-forward",
            "expect_state": "Require the --continue or --preserve-unrelated preview's state token during execution",
            "no_ff": "Create a merge commit even when fast-forwarding is possible",
            "continue_merge": "Continue an active merge after resolving conflicts",
            "abort_merge": "Abort an active merge and restore its original state",
            "confirm": "Confirm merge --abort",
            "expect_tree": (
                "During --no-ff or --continue execution, require the preview's tree ID; "
                "--continue also requires --expect-state"
            ),
            "show_diff": "Include the exact staged diff; requires --continue --dry-run and may expose secrets",
        },
    ),
    "sync": (
        "Fetch and fast-forward under one lock",
        "Fetch one configured remote branch and fast-forward the current clean "
        "branch to the exact fetched commit under one shared lock. With no "
        "arguments, use the current branch's unambiguous upstream. Dry-run "
        "contacts the remote but cannot prove the final fast-forward.",
        "git fence sync origin main --dry-run --json",
        {
            "remote": "Configured remote name; omit both names to use the upstream",
            "branch": "Remote branch name; omit both names to use the upstream",
        },
    ),
    "rebase": (
        "Rebase a clean topic branch",
        "Replay the current non-protected branch onto an explicit upstream under "
        "the shared lock. The operation is non-interactive and native Git owns "
        "conflict state. Rewriting commits found on local remote-tracking refs "
        "requires explicit confirmation.",
        "git fence rebase origin/main --dry-run --json",
        {
            "upstream": "Commit or ref to rebase onto",
            "continue_rebase": "Continue an active rebase after resolving conflicts",
            "abort_rebase": "Abort an active rebase and restore its original HEAD",
            "confirm_rewrite_published": (
                "Confirm rewriting commits found on local remote-tracking refs"
            ),
        },
    ),
    "stash": (
        "Safe stash operations",
        "Save, list, apply, or explicitly drop stash entries.",
        "git fence stash list --json",
        {},
    ),
    "stash save": (
        "Save local changes",
        "Save current changes as a stash entry.",
        'git fence stash save "wip: parser"',
        {"message": "Optional stash message"},
    ),
    "stash apply": (
        "Apply a stash entry",
        "Apply an entry without dropping it. The default index is 0.",
        "git fence stash apply 0 --dry-run",
        {"index": "Stash index; defaults to 0"},
    ),
    "stash list": (
        "List stash entries",
        "List stash entries without mutation.",
        "git fence stash list --json",
        {"json": "Emit structured stash JSON"},
    ),
    "stash drop": (
        "Drop a stash entry",
        "Drop one entry after explicit confirmation. Dry-run does not require confirmation.",
        "git fence stash drop 0 --confirm",
        {"index": "Stash index; defaults to 0"},
    ),
    "branch": (
        "Safe branch operations",
        "Create, switch, or conditionally delete local branches.",
        "git fence branch create feature/example --from main",
        {},
    ),
    "branch delete": (
        "Delete one integrated local branch conditionally",
        "Require ancestry in an explicit integration target and a preview state token. "
        "Reject protected branches and branches attached to any registered worktree. "
        "Preserve branch configuration and report the old tip for deliberate recreation.",
        "git-fence branch delete topic --merged-into main --dry-run --json",
        {
            "name": "One local branch name, with no force or bulk selection",
            "merged_into": "Explicit integration ref or commit; only local observation is verified",
            "expected_state": "Require the 64-character expected_state from preview",
        },
    ),
    "branch create": (
        "Create a local branch",
        "Create a local branch without switching worktrees.",
        "git fence branch create feature/example --from main",
        {"name": "New branch name", "from_ref": "Starting ref; defaults to HEAD"},
    ),
    "branch switch": (
        "Switch local branches",
        "Switch to an existing branch only from a clean working tree.",
        "git fence branch switch feature/example --dry-run",
        {"name": "Existing local branch"},
    ),
    "worktree": (
        "Ordinary Git worktree operations",
        "List, add, remove, prune, or configure linked worktrees.",
        "git fence worktree list --json",
        {},
    ),
    "worktree list": (
        "List worktrees",
        "List linked worktrees and their state.",
        "git fence worktree list --json",
        {"json": "Emit structured worktree JSON"},
    ),
    "worktree add": (
        "Add a linked worktree",
        "Check out an existing branch or create a branch in a linked worktree. The "
        "configured base directory supplies the default path.",
        "git fence worktree add feature/example --base main",
        {
            "branch": "Branch to check out or create",
            "path": "Explicit worktree path",
            "base": "Base ref for a new branch",
            "force": "Pass --force to Git",
        },
    ),
    "worktree remove": (
        "Remove a linked worktree",
        "Remove a linked worktree by path or branch while protecting the main "
        "worktree. Forced removal requires confirmation because it can discard "
        "changes.",
        "git fence worktree remove feature/example --dry-run",
        {
            "target": "Worktree path or branch",
            "force": "Permit removal with local changes",
            "confirm": "Confirm forced removal",
        },
    ),
    "worktree prune": (
        "Prune stale worktree records",
        "Ask Git to remove stale linked-worktree administrative records.",
        "git fence worktree prune --dry-run --verbose",
        {"verbose": "Show pruned records"},
    ),
    "worktree dir": (
        "Manage the worktree base directory",
        "Show, set, or clear the local worktree base-directory configuration.",
        "git fence worktree dir .worktrees",
        {"path": "New base directory", "clear": "Clear the configured base directory"},
    ),
    "lock": (
        "Inspect and recover transaction locks",
        "Inspect transaction artifacts, break stale locks, or recover durable journals.",
        "git fence lock status --json",
        {},
    ),
    "lock status": (
        "Inspect lock and recovery state",
        "Inspect the active index, transaction lock, Git index lock, and recovery journal.",
        "git fence lock status --json",
        {"json": "Emit versioned lock-state JSON"},
    ),
    "lock break": (
        "Break a stale transaction lock",
        "Remove only a confirmed, provably stale transaction lock without a recovery "
        "journal. Live and indeterminate owners are refused.",
        "git fence lock break --dry-run",
        {},
    ),
    "lock recover": (
        "Recover an interrupted transaction",
        "Verify and reconcile a durable transaction journal after interruption. "
        "Recovery validates repository, index, HEAD, and prepared state before "
        "mutation.",
        "git fence lock recover --action rollback --dry-run --json",
        {"action": "Explicit finish or rollback for a restore journal",
         "expected_state": "Require the matching restore recovery preview token"},
    ),
}


def _enrich_parser(parser: argparse.ArgumentParser, prefix: str = "") -> None:
    """Apply shared help and documentation metadata to an argparse tree."""
    if prefix:
        _summary, description, example, argument_help = _COMMAND_HELP[prefix]
        parser.description = description
        parser.epilog = f"Example:\n  {example}"
        parser.formatter_class = argparse.RawDescriptionHelpFormatter
    else:
        argument_help = {}

    for action in parser._actions:
        choices = getattr(action, "choices", None)
        if isinstance(action, argparse._SubParsersAction):
            for choice_action in action._choices_actions:
                command = f"{prefix} {choice_action.dest}".strip()
                choice_action.help = _COMMAND_HELP[command][0]
            for name, child in choices.items():
                _enrich_parser(child, f"{prefix} {name}".strip())
            continue
        if action.dest == "help":
            continue
        help_text = argument_help.get(action.dest) or _COMMON_ARGUMENT_HELP.get(
            action.dest
        )
        if help_text:
            action.help = help_text


def build_parser() -> argparse.ArgumentParser:
    """Build the dependency-free standalone parser."""
    parser = argparse.ArgumentParser(prog="git-fence")
    try:
        version = importlib.metadata.version("git-fence")
    except importlib.metadata.PackageNotFoundError:
        version = "unknown"
    parser.add_argument("-C", "--repo", type=Path, help="Run as if started in PATH")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version}")
    sub = parser.add_subparsers(dest="command", required=True)

    skill = sub.add_parser("skill", help="Install the bundled agent skill")
    skill_sub = skill.add_subparsers(dest="skill_command", required=True)
    skill_install = skill_sub.add_parser("install", help="Copy or link the bundled skill")
    destination = skill_install.add_mutually_exclusive_group()
    destination.add_argument("--target", choices=("claude", "codex"), default="claude")
    destination.add_argument("--path", type=Path)
    skill_install.add_argument("--link", action="store_true")
    skill_install.add_argument("--force", action="store_true")
    skill_install.add_argument("--dry-run", action="store_true")
    skill_install.add_argument("--json", action="store_true")

    doctor = sub.add_parser(
        "doctor", help="Inspect the installation and repository environment"
    )
    doctor.add_argument("--json", action="store_true")

    self_test = sub.add_parser(
        "self-test", help="Exercise installed commands in an isolated repository"
    )
    self_test.add_argument("--json", action="store_true")

    completion = sub.add_parser(
        "completion", help="Print a generated shell completion script"
    )
    completion.add_argument("shell", choices=("bash", "zsh", "powershell"))

    status = sub.add_parser("status", help="Inspect repository transaction state")
    status.add_argument("--json", action="store_true")

    hunks = sub.add_parser("hunks", help="Inspect content-bound unstaged hunks")
    hunks.add_argument("files", nargs="+")
    hunks.add_argument("--hunk", action="append", dest="hunk_ids", default=[])
    hunks_output = hunks.add_mutually_exclusive_group()
    hunks_output.add_argument("--json", action="store_true")
    hunks_output.add_argument("--show-diff", action="store_true")

    commit = sub.add_parser("commit", help="Commit complete intended files")
    commit.add_argument("message")
    commit.add_argument("files", nargs="+")
    commit.add_argument("--dry-run", action="store_true")
    commit_preview = commit.add_mutually_exclusive_group()
    commit_preview.add_argument("--json", action="store_true")
    commit_preview.add_argument("--show-diff", action="store_true")
    commit.add_argument("--expect-tree")

    patch = sub.add_parser("patch", help="Commit intended patch hunks")
    patch.add_argument("message")
    patch.add_argument("files", nargs="+")
    patch_input = patch.add_mutually_exclusive_group(required=True)
    patch_input.add_argument("--diff", action="append", dest="diff_files")
    patch_input.add_argument("--hunk", action="append", dest="hunk_ids")
    patch.add_argument("--dry-run", action="store_true")
    patch_preview = patch.add_mutually_exclusive_group()
    patch_preview.add_argument("--json", action="store_true")
    patch_preview.add_argument("--show-diff", action="store_true")
    patch.add_argument("--expect-tree")

    push = sub.add_parser("push", help="Push with protected-branch checks")
    push.add_argument("remote", nargs="?")
    push.add_argument("branch", nargs="?")
    push.add_argument(
        "--force",
        action="store_true",
        help="Rejected; use --force-with-lease",
    )
    push.add_argument("--force-with-lease", action="store_true")
    push.add_argument("-u", "--set-upstream", action="store_true")
    push.add_argument("--expect-source", dest="expected_source")
    push.add_argument("--expect-remote", dest="expected_remote")
    push.add_argument("--dry-run", action="store_true")
    push.add_argument("--json", action="store_true")

    fetch = sub.add_parser("fetch", help="Fetch under the shared transaction lock")
    fetch.add_argument("remote", nargs="?")
    fetch.add_argument("refspec", nargs="?")
    fetch.add_argument("--prune", action="store_true")
    fetch.add_argument("--dry-run", action="store_true")
    fetch.add_argument("--json", action="store_true")

    restore = sub.add_parser("restore")
    restore.add_argument("--worktree", action="store_true", required=True)
    restore.add_argument("--files", nargs="+", required=True)
    restore.add_argument("--source")
    restore.add_argument("--expect-state", dest="expected_state")
    restore.add_argument("--confirm", action="store_true")
    restore.add_argument("--dry-run", action="store_true")
    restore.add_argument("--show-diff", action="store_true")
    restore.add_argument("--json", action="store_true")

    for command_name in ("cherry-pick", "revert"):
        replay_parser = sub.add_parser(command_name)
        replay_parser.add_argument("commit", nargs="?")
        replay_mode = replay_parser.add_mutually_exclusive_group()
        replay_mode.add_argument("--continue", dest="continue_operation", action="store_true")
        replay_mode.add_argument("--abort", action="store_true")
        if command_name == "revert":
            replay_parser.add_argument("--mainline", type=int)
        replay_parser.add_argument("--expect-state", dest="expected_state")
        replay_parser.add_argument("--expect-tree", dest="expected_tree")
        replay_parser.add_argument("--confirm", action="store_true")
        replay_parser.add_argument("--dry-run", action="store_true")
        replay_parser.add_argument("--show-diff", action="store_true")
        replay_parser.add_argument("--json", action="store_true")

    unstage = sub.add_parser("unstage", help="Reset explicit index entries to HEAD")
    unstage.add_argument("--files", nargs="+", required=True)
    unstage.add_argument("--expect-state", dest="expected_state")
    unstage.add_argument("--dry-run", action="store_true")
    unstage.add_argument("--show-diff", action="store_true")
    unstage.add_argument("--json", action="store_true")

    resolve = sub.add_parser("resolve", help="Mark explicit conflict paths resolved")
    resolve.add_argument("--files", nargs="+", required=True)
    resolve.add_argument("--expect-state", dest="expected_state")
    resolve.add_argument("--dry-run", action="store_true")
    resolve.add_argument("--show-diff", action="store_true")
    resolve.add_argument("--json", action="store_true")

    merge = sub.add_parser(
        "merge", help="Fast-forward or explicitly create a merge commit"
    )
    merge.add_argument("ref", nargs="?")
    merge_mode = merge.add_mutually_exclusive_group()
    merge_mode.add_argument("--ff-only", action="store_true")
    merge_mode.add_argument("--no-ff", action="store_true")
    merge_action = merge.add_mutually_exclusive_group()
    merge_action.add_argument(
        "--continue", action="store_true", dest="continue_merge"
    )
    merge_action.add_argument("--abort", action="store_true", dest="abort_merge")
    merge.add_argument("--confirm", action="store_true")
    merge.add_argument("--expect-tree")
    merge.add_argument("--preserve-unrelated", action="store_true")
    merge.add_argument("--expect-state")
    merge.add_argument("--dry-run", action="store_true")
    merge.add_argument("--show-diff", action="store_true")
    merge.add_argument("--json", action="store_true")

    sync = sub.add_parser("sync", help="Fetch and fast-forward under one lock")
    sync.add_argument("remote", nargs="?")
    sync.add_argument("branch", nargs="?")
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--json", action="store_true")

    rebase = sub.add_parser("rebase", help="Rebase a clean topic branch")
    rebase.add_argument("upstream", nargs="?")
    rebase_action = rebase.add_mutually_exclusive_group()
    rebase_action.add_argument(
        "--continue", action="store_true", dest="continue_rebase"
    )
    rebase_action.add_argument("--abort", action="store_true", dest="abort_rebase")
    rebase.add_argument("--confirm-rewrite-published", action="store_true")
    rebase.add_argument("--confirm", action="store_true")
    rebase.add_argument("--dry-run", action="store_true")
    rebase.add_argument("--json", action="store_true")

    stash = sub.add_parser("stash", help="Safe stash operations")
    stash_sub = stash.add_subparsers(dest="stash_command", required=True)
    stash_save = stash_sub.add_parser("save")
    stash_save.add_argument("message", nargs="?")
    stash_save.add_argument("--dry-run", action="store_true")
    stash_save.add_argument("--json", action="store_true")
    stash_apply = stash_sub.add_parser("apply")
    stash_apply.add_argument("index", nargs="?", type=int, default=0)
    stash_apply.add_argument("--dry-run", action="store_true")
    stash_apply.add_argument("--json", action="store_true")
    stash_list = stash_sub.add_parser("list")
    stash_list.add_argument("--json", action="store_true")
    stash_drop = stash_sub.add_parser("drop")
    stash_drop.add_argument("index", nargs="?", type=int, default=0)
    stash_drop.add_argument("--confirm", action="store_true")
    stash_drop.add_argument("--dry-run", action="store_true")
    stash_drop.add_argument("--json", action="store_true")

    branch = sub.add_parser("branch", help="Safe branch operations")
    branch_sub = branch.add_subparsers(dest="branch_command", required=True)
    branch_create = branch_sub.add_parser("create")
    branch_create.add_argument("name")
    branch_create.add_argument("--from", dest="from_ref")
    branch_create.add_argument("--dry-run", action="store_true")
    branch_create.add_argument("--json", action="store_true")
    branch_delete = branch_sub.add_parser("delete")
    branch_delete.add_argument("name")
    branch_delete.add_argument("--merged-into", required=True)
    branch_delete.add_argument("--expect-state", dest="expected_state")
    branch_delete.add_argument("--confirm", action="store_true")
    branch_delete.add_argument("--dry-run", action="store_true")
    branch_delete.add_argument("--json", action="store_true")
    branch_switch = branch_sub.add_parser("switch")
    branch_switch.add_argument("name")
    branch_switch.add_argument("--dry-run", action="store_true")
    branch_switch.add_argument("--json", action="store_true")

    worktree = sub.add_parser("worktree", help="Ordinary Git worktree operations")
    worktree_sub = worktree.add_subparsers(dest="worktree_command", required=True)
    worktree_list_parser = worktree_sub.add_parser("list")
    worktree_list_parser.add_argument("--json", action="store_true")
    worktree_add_parser = worktree_sub.add_parser("add")
    worktree_add_parser.add_argument("branch")
    worktree_add_parser.add_argument("--path")
    worktree_add_parser.add_argument("--base")
    worktree_add_parser.add_argument("--force", action="store_true")
    worktree_add_parser.add_argument("--dry-run", action="store_true")
    worktree_add_parser.add_argument("--json", action="store_true")
    worktree_remove_parser = worktree_sub.add_parser("remove")
    worktree_remove_parser.add_argument("target")
    worktree_remove_parser.add_argument("--force", action="store_true")
    worktree_remove_parser.add_argument("--confirm", action="store_true")
    worktree_remove_parser.add_argument("--dry-run", action="store_true")
    worktree_remove_parser.add_argument("--json", action="store_true")
    worktree_prune_parser = worktree_sub.add_parser("prune")
    worktree_prune_parser.add_argument("--dry-run", action="store_true")
    worktree_prune_parser.add_argument("--verbose", action="store_true")
    worktree_prune_parser.add_argument("--json", action="store_true")
    # Python 3.14 renders an optional positional/flag exclusive group differently
    # from 3.9 through 3.13. Pin the public usage string across supported runtimes.
    worktree_dir_parser = worktree_sub.add_parser(
        "dir",
        usage="%(prog)s [-h] [--clear] [--dry-run] [--json] [path]",
    )
    worktree_dir_target = worktree_dir_parser.add_mutually_exclusive_group()
    worktree_dir_target.add_argument("path", nargs="?")
    worktree_dir_target.add_argument("--clear", action="store_true")
    worktree_dir_parser.add_argument("--dry-run", action="store_true")
    worktree_dir_parser.add_argument("--json", action="store_true")

    lock = sub.add_parser("lock", help="Inspect and recover transaction locks")
    lock_sub = lock.add_subparsers(dest="lock_command", required=True)
    lock_status_parser = lock_sub.add_parser("status")
    lock_status_parser.add_argument("--json", action="store_true")
    lock_break = lock_sub.add_parser("break")
    lock_break.add_argument("--confirm", action="store_true")
    lock_break.add_argument("--dry-run", action="store_true")
    lock_break.add_argument("--json", action="store_true")
    lock_recover = lock_sub.add_parser("recover")
    lock_recover.add_argument("--action", choices=("finish", "rollback"))
    lock_recover.add_argument("--expect-state", dest="expected_state")
    lock_recover.add_argument("--confirm", action="store_true")
    lock_recover.add_argument("--dry-run", action="store_true")
    lock_recover.add_argument("--json", action="store_true")
    _enrich_parser(parser)
    return parser


def _emit(code: int, message: str) -> int:
    stream = sys.stdout if code == 0 else sys.stderr
    stream.write(message + "\n")
    return code


def _emit_json(code: int, value: Any) -> int:
    sys.stdout.write(json.dumps(value, indent=2, sort_keys=True) + "\n")
    return code


def _emit_diff_preview(code: int, result: Dict[str, Any], diff: bytes) -> int:
    if code != 0:
        return _emit(code, "; ".join(result.get("blockers", [])))
    sys.stderr.write(
        "Warning: preview diff includes file content and may expose secrets.\n"
    )
    sys.stdout.flush()
    sys.stdout.buffer.write(diff)
    sys.stdout.buffer.flush()
    return 0


def _read_diffs(paths: List[str]) -> tuple[Optional[str], Optional[str]]:
    parts: List[str] = []
    for raw in paths:
        if raw == "-":
            if sys.stdin.isatty():
                return None, "--diff - requires piped input"
            parts.append(sys.stdin.read())
            continue
        try:
            parts.append(Path(raw).read_text(encoding="utf-8"))
        except OSError as exc:
            return None, f"Cannot read diff file: {exc}"
    return "\n".join(parts), None


def _patch_content(
    args: argparse.Namespace, *, cwd: Path
) -> tuple[Optional[str], Optional[str]]:
    if args.diff_files:
        return _read_diffs(args.diff_files)
    return selected_hunk_diff(args.files, args.hunk_ids or (), cwd=cwd)


def _emit_hunk_diff(diff: str) -> int:
    sys.stderr.write(
        "Warning: hunk diff includes file content and may expose secrets.\n"
    )
    sys.stdout.flush()
    sys.stdout.buffer.write(diff.encode("utf-8", errors="surrogateescape"))
    sys.stdout.buffer.flush()
    return 0


def _repository(cwd: Path) -> tuple[Optional[Path], Optional[str]]:
    return resolve_repo_root(cwd)


def _operation_json(
    operation: str,
    code: int,
    message: str,
    *,
    cwd: Path,
    dry_run: bool = False,
    starting_head: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> OperationRecord:
    repo_root, _error = _repository(cwd)
    status: Dict[str, Any] = {}
    if repo_root is not None:
        _status_code, status = repository_status(repo_root)
    if code == 0:
        outcome = "ready" if dry_run else "succeeded"
    elif code == 2:
        outcome = "attention_required"
    else:
        outcome = "rejected"
    record: OperationRecord = {
        "schema_version": 1,
        "operation": operation,
        "repository_root": str(repo_root) if repo_root is not None else "",
        "outcome": outcome,
        "exit_code": code,
        "message": message,
        "starting_head": starting_head,
        "ending_head": str(status.get("head", "")),
        "cleanup_complete": bool(status.get("cleanup_complete", False)),
    }
    if extra:
        record.update(extra)
    return record


def _emit_operation(
    operation: str,
    result: tuple[int, str],
    *,
    cwd: Path,
    as_json: bool,
    dry_run: bool = False,
    starting_head: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> int:
    code, message = result
    if as_json:
        return _emit_json(
            code,
            _operation_json(
                operation,
                code,
                message,
                cwd=cwd,
                dry_run=dry_run,
                starting_head=starting_head,
                extra=extra,
            ),
        )
    return _emit(code, message)


def _emit_rebase_operation(
    operation: str,
    result: tuple[int, str],
    *,
    cwd: Path,
    as_json: bool,
    dry_run: bool = False,
    starting_head: str = "",
) -> int:
    if not as_json:
        return _emit(result[0], result[1])
    code, message = result
    record = _operation_json(
        operation,
        code,
        message,
        cwd=cwd,
        dry_run=dry_run,
        starting_head=starting_head,
    )
    repo_root, _error = _repository(cwd)
    if repo_root is not None:
        _status_code, status = repository_status(repo_root)
        unfinished = str(status.get("unfinished_operation", ""))
        record["unfinished_operation"] = unfinished
        if code != 0 and unfinished.startswith("rebase"):
            record["outcome"] = "attention_required"
            record["recovery_action"] = "resolve and continue, or abort"
    return _emit_json(code, record)


def _emit_merge_operation(
    operation: str,
    result: tuple[int, str],
    *,
    cwd: Path,
    as_json: bool,
    dry_run: bool = False,
    starting_head: str = "",
) -> int:
    if not as_json:
        return _emit(result[0], result[1])
    code, message = result
    record = _operation_json(
        operation,
        code,
        message,
        cwd=cwd,
        dry_run=dry_run,
        starting_head=starting_head,
    )
    repo_root, _error = _repository(cwd)
    if repo_root is not None:
        _status_code, status = repository_status(repo_root)
        unfinished = str(status.get("unfinished_operation", ""))
        record["unfinished_operation"] = unfinished
        if code != 0 and unfinished == "merge":
            record["outcome"] = "attention_required"
            record["recovery_action"] = "resolve and continue, or abort"
    return _emit_json(code, record)


def _emit_stash_list(*, cwd: Path, as_json: bool) -> int:
    if not as_json:
        return _emit_operation(
            "stash.list", git_stash_list(cwd=cwd), cwd=cwd, as_json=False
        )
    code, entries, error = git_stash_entries(cwd=cwd)
    message = error or (f"Found {len(entries)} stash entry(s)")
    record = _operation_json("stash.list", code, message, cwd=cwd)
    record["stashes"] = entries
    return _emit_json(code, record)


def _emit_worktree_list(*, cwd: Path, as_json: bool) -> int:
    if not as_json:
        return _emit_operation(
            "worktree.list", worktree_list(cwd=cwd), cwd=cwd, as_json=False
        )
    repo_root, worktrees, error = worktree_discover(cwd)
    code = 1 if error or repo_root is None else 0
    message = error or f"Found {len(worktrees)} worktree(s)"
    record = _operation_json("worktree.list", code, message, cwd=cwd)
    record["worktrees"] = [
        {
            "path": str(entry.path),
            "head": entry.head,
            "branch": entry.branch,
            "locked": entry.locked,
            "prunable": entry.prunable,
            "detached": entry.detached,
            "is_main": entry.is_main,
            "lock_reason": entry.lock_reason,
            "prune_reason": entry.prune_reason,
        }
        for entry in worktrees
    ]
    base_dir, source, base_error = worktree_get_base_dir(cwd=cwd)
    if base_error is None and base_dir is not None:
        record["base_directory"] = str(base_dir)
        record["base_directory_source"] = source or ""
    return _emit_json(code, record)


def _mutation_json(
    operation: str,
    files: List[str],
    code: int,
    message: str,
    *,
    starting_head: str,
    repo_root: Path,
    committed_tree: str = "",
) -> Any:
    _status_code, status = repository_status(repo_root)
    recovery = status.get("recovery", {})
    artifacts = []
    if recovery.get("present"):
        artifacts = [
            item
            for item in (
                recovery.get("path"),
                recovery.get("prepared_index"),
                recovery.get("reconcile_index"),
            )
            if item
        ]
    record = {
        "schema_version": 1,
        "operation": operation,
        "repository_root": str(repo_root),
        "active_index": status.get("active_index", ""),
        "starting_head": starting_head,
        "ending_head": status.get("head", ""),
        "intended_paths": files,
        "outcome": (
            "committed"
            if code == 0
            else "recovery_required" if code == 2 else "rolled_back"
        ),
        "exit_code": code,
        "message": message,
        "cleanup_complete": status.get("cleanup_complete", False),
        "recovery_artifacts": artifacts,
    }
    if committed_tree:
        record["committed_tree"] = committed_tree
    return record


def _preview_input_error(
    message: str,
    files: List[str],
    *,
    cwd: Path,
    repo_root: Path,
) -> Optional[str]:
    error = _validate_inputs(message, files, cwd)
    if error:
        return f"Error: {error}"
    error = _verify_files_exist(files, cwd, repo_root)
    return f"Error: {error}" if error else None


def main(argv: Optional[List[str]] = None) -> int:
    """Run the standalone CLI."""
    args = build_parser().parse_args(argv)
    command = args.command
    cwd = args.repo.resolve() if args.repo else Path.cwd()
    if command == "restore":
        code, report = git_restore(args.files, worktree=args.worktree, source=args.source,
                                   expected_state=args.expected_state, confirm=args.confirm,
                                   dry_run=args.dry_run, show_diff=args.show_diff, cwd=cwd)
        if args.json:
            return _emit_json(code, report)
        _emit(code, report["message"])
        if code == 0 and args.dry_run:
            sys.stdout.write(f"Expected state: {report['expected_state']}\n")
            if args.show_diff:
                sys.stdout.write(report.get("diff", ""))
        return code
    if command in {"cherry-pick", "revert"}:
        operation = git_cherry_pick if command == "cherry-pick" else git_revert
        parameters = dict(continue_operation=args.continue_operation, abort=args.abort,
                          expected_state=args.expected_state, expected_tree=args.expected_tree,
                          confirm=args.confirm, dry_run=args.dry_run,
                          show_diff=args.show_diff, cwd=cwd)
        if command == "revert":
            parameters["mainline"] = args.mainline
        code, report = operation(args.commit, **parameters)
        if args.json:
            return _emit_json(code, report)
        _emit(code, report["message"])
        if code == 0 and args.dry_run:
            sys.stdout.write(f"Expected state: {report['expected_state']}\n")
            if report['prepared_tree']:
                sys.stdout.write(f"Expected tree: {report['prepared_tree']}\n")
            if args.show_diff:
                sys.stdout.write(report.get("diff", ""))
        return code
    if command in {"resolve", "unstage"}:
        operation = git_resolve if command == "resolve" else git_unstage
        code, report = operation(
            args.files, expected_state=args.expected_state, dry_run=args.dry_run,
            show_diff=args.show_diff, cwd=cwd,
        )
        if args.json:
            return _emit_json(code, report)
        _emit(code, report["message"])
        if code == 0 and args.dry_run:
            sys.stdout.write(f"Expected state: {report['expected_state']}\n")
            if args.show_diff:
                sys.stdout.write(report.get("diff", ""))
        return code
    if command == "skill":
        code, report = install_skill(
            target=args.target, path=args.path, link=args.link,
            force=args.force, dry_run=args.dry_run,
        )
        return (
            _emit_json(code, report) if args.json
            else _emit(code, f"{report['message']}: {report['destination']}")
        )
    if command == "completion":
        sys.stdout.write(completion_script(args.shell))
        return 0
    if command == "doctor":
        try:
            version = importlib.metadata.version("git-fence")
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        code, report = doctor_report(cwd=cwd, version=version)
        if args.json:
            return _emit_json(code, report)
        for check in report["checks"]:
            label = str(check["status"]).upper()
            sys.stdout.write(f"{label:<7} {check['id']}: {check['summary']}\n")
            if check["detail"]:
                sys.stdout.write(f"        {check['detail']}\n")
        sys.stdout.write(f"Next command: {report['recommended_action']}\n")
        return code
    if command == "self-test":
        try:
            version = importlib.metadata.version("git-fence")
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        code, report = self_test_report(version=version)
        if args.json:
            return _emit_json(code, report)
        for check in report["checks"]:
            label = str(check["status"]).upper()
            sys.stdout.write(f"{label:<7} {check['id']}: {check['summary']}\n")
            if check["detail"]:
                sys.stdout.write(f"        {check['detail']}\n")
        sys.stdout.write(
            "Self-test passed\n" if code == 0 else "Self-test failed\n"
        )
        return code
    if command == "hunks":
        code, inventory = git_hunks(
            args.files, selectors=args.hunk_ids, cwd=cwd
        )
        if args.json:
            return _emit_json(code, inventory)
        if code != 0:
            return _emit(code, "; ".join(inventory["blockers"]))
        if args.show_diff:
            selectors = args.hunk_ids or [
                record["id"] for record in inventory["hunks"]
            ]
            if not selectors:
                return _emit(0, "No unstaged text hunks found")
            diff, diff_error = selected_hunk_diff(
                args.files, selectors, cwd=cwd
            )
            if diff_error or diff is None:
                return _emit(1, diff_error or "Hunk diff is unavailable")
            return _emit_hunk_diff(diff)
        if not inventory["hunks"]:
            return _emit(0, "No unstaged text hunks found")
        for record in inventory["hunks"]:
            context = f" {record['context']}" if record["context"] else ""
            sys.stdout.write(
                f"{record['short_id']} {record['path']} "
                f"(+{record['additions']} -{record['deletions']}){context}\n"
            )
        if inventory["binary_file_count"]:
            sys.stdout.write(
                f"Skipped {inventory['binary_file_count']} binary file(s)\n"
            )
        return 0
    if command == "commit":
        if args.show_diff and not args.dry_run:
            return _emit(1, "--show-diff requires --dry-run")
        if args.expect_tree and args.dry_run:
            return _emit(1, "--expect-tree is only valid during execution")
        if args.dry_run:
            repo, err = _repository(cwd)
            if err or repo is None:
                return _emit_operation(
                    "commit",
                    (1, err or "Not a git repository"),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=True,
                )
            input_err = _preview_input_error(
                args.message, args.files, cwd=cwd, repo_root=repo
            )
            if input_err:
                return _emit_operation(
                    "commit",
                    (1, input_err),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=True,
                )
            if args.show_diff:
                code, result, diff = transaction_diff_preview(
                    "commit", args.files, repo_root=repo, cwd=cwd
                )
                return _emit_diff_preview(code, result, diff)
            code, result = transaction_dry_run(
                "commit", args.files, repo_root=repo, cwd=cwd
            )
            return (
                _emit_json(code, result)
                if args.json
                else _emit(
                    code,
                    (
                        "Dry run ready: "
                        f"{result.get('changed_file_count', 0)} file(s), tree "
                        f"{result.get('prepared_tree', '')}. Content hidden; use "
                        "--show-diff to inspect it."
                        if code == 0
                        else "; ".join(result["blockers"])
                    ),
                )
            )
        repo, err = _repository(cwd)
        if err or repo is None:
            return _emit_operation(
                "commit",
                (1, err or "Not a git repository"),
                cwd=cwd,
                as_json=args.json,
            )
        _status_code, before = repository_status(repo)
        transaction = _git_commit_result(
            args.message,
            args.files,
            cwd=cwd,
            expected_tree=args.expect_tree,
        )
        code, message = transaction.exit_code, transaction.message
        if args.json:
            return _emit_json(
                code,
                _mutation_json(
                    "commit",
                    args.files,
                    code,
                    message,
                    starting_head=str(before.get("head", "")),
                    repo_root=repo,
                    committed_tree=transaction.tree_oid,
                ),
            )
        return _emit(code, message)
    if command == "patch":
        if args.show_diff and not args.dry_run:
            return _emit(1, "--show-diff requires --dry-run")
        if args.expect_tree and args.dry_run:
            return _emit(1, "--expect-tree is only valid during execution")
        if args.dry_run:
            repo, err = _repository(cwd)
            if err or repo is None:
                return _emit_operation(
                    "patch",
                    (1, err or "Not a git repository"),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=True,
                )
            input_err = _preview_input_error(
                args.message, args.files, cwd=cwd, repo_root=repo
            )
            if input_err:
                return _emit_operation(
                    "patch",
                    (1, input_err),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=True,
                )
            content, diff_err = _patch_content(args, cwd=cwd)
            if diff_err or content is None:
                return _emit_operation(
                    "patch",
                    (1, diff_err or "Patch input is unavailable"),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=True,
                )
            if args.show_diff:
                code, result, diff = transaction_diff_preview(
                    "patch",
                    args.files,
                    repo_root=repo,
                    cwd=cwd,
                    diff_content=content,
                )
                return _emit_diff_preview(code, result, diff)
            code, result = transaction_dry_run(
                "patch",
                args.files,
                repo_root=repo,
                cwd=cwd,
                diff_content=content,
            )
            return (
                _emit_json(code, result)
                if args.json
                else _emit(
                    code,
                    (
                        "Dry run ready: "
                        f"{result.get('changed_file_count', 0)} file(s), tree "
                        f"{result.get('prepared_tree', '')}. Content hidden; use "
                        "--show-diff to inspect it."
                        if code == 0
                        else "; ".join(result["blockers"])
                    ),
                )
            )
        content, err = _patch_content(args, cwd=cwd)
        if err or content is None:
            return _emit_operation(
                "patch",
                (1, err or "Patch input is unavailable"),
                cwd=cwd,
                as_json=args.json,
            )
        repo, repo_err = _repository(cwd)
        if repo_err or repo is None:
            return _emit_operation(
                "patch",
                (1, repo_err or "Not a git repository"),
                cwd=cwd,
                as_json=args.json,
            )
        _status_code, before = repository_status(repo)
        transaction = _git_patch_result(
            args.message,
            args.files,
            content,
            cwd=cwd,
            expected_tree=args.expect_tree,
        )
        code, message = transaction.exit_code, transaction.message
        if args.json:
            return _emit_json(
                code,
                _mutation_json(
                    "patch",
                    args.files,
                    code,
                    message,
                    starting_head=str(before.get("head", "")),
                    repo_root=repo,
                    committed_tree=transaction.tree_oid,
                ),
            )
        return _emit(code, message)
    if command == "push":
        if args.dry_run and (args.expected_source or args.expected_remote):
            return _emit(1, "push expectations are only valid during execution")
        if args.dry_run:
            code, preview = git_push_preview(
                args.remote,
                args.branch,
                force=args.force,
                force_with_lease=args.force_with_lease,
                set_upstream=args.set_upstream,
                cwd=cwd,
            )
            if args.json:
                return _emit_json(code, preview)
            if code != 0:
                return _emit(code, "; ".join(preview["blockers"]))
            remote_value = preview["remote_oid"] or "missing"
            return _emit(
                0,
                f"Push dry run ready: {preview['refspec']} to {preview['remote']}; "
                f"source {preview['source_oid']}; remote {remote_value}",
            )
        return _emit_operation(
            "push",
            git_push(
                args.remote,
                args.branch,
                force=args.force,
                force_with_lease=args.force_with_lease,
                set_upstream=args.set_upstream,
                expected_source=args.expected_source,
                expected_remote=args.expected_remote,
                cwd=cwd,
            ),
            cwd=cwd,
            as_json=args.json,
        )
    if command == "fetch":
        return _emit_operation(
            "fetch",
            git_fetch(
                args.remote,
                args.refspec,
                prune=args.prune,
                dry_run=args.dry_run,
                cwd=cwd,
            ),
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    if command == "merge":
        if args.continue_merge:
            if (args.ref or args.ff_only or args.no_ff or args.abort_merge
                    or args.confirm or args.preserve_unrelated):
                return _emit_operation(
                    "merge.continue", (1, "Merge --continue does not accept start or abort options"),
                    cwd=cwd, as_json=args.json, extra={"schema_version": 2},
                )
            code, report = git_merge_continue_report(
                expected_tree=args.expect_tree, expected_state=args.expect_state,
                dry_run=args.dry_run, show_diff=args.show_diff, cwd=cwd,
            )
            if args.json:
                return _emit_json(code, report)
            message = report["message"]
            if code == 0 and args.dry_run:
                message += "\nExpected state: " + report["expected_state"]
                if args.show_diff:
                    message += "\n" + report.get("diff", "")
            return _emit(code, message)
        if args.show_diff:
            return _emit_merge_operation(
                "merge", (1, "--show-diff requires --continue --dry-run"), cwd=cwd, as_json=args.json,
            )
        if args.preserve_unrelated or args.expect_state is not None:
            invalid = None
            if not args.preserve_unrelated:
                invalid = "--expect-state requires --preserve-unrelated"
            elif (args.no_ff or args.continue_merge or args.abort_merge
                  or args.confirm or args.expect_tree):
                invalid = "--preserve-unrelated only supports starting a fast-forward merge"
            if invalid:
                return _emit_merge_operation("merge", (1, invalid), cwd=cwd, as_json=args.json)
            code, report = git_merge_preserve_unrelated(
                args.ref or "", expected_state=args.expect_state, dry_run=args.dry_run, cwd=cwd,
            )
            if args.json:
                return _emit_json(code, report)
            message = report["message"]
            if code == 0 and args.dry_run:
                message += "\nIncoming: " + ", ".join(report["incoming_paths"])
                message += "\nPreserved: " + ", ".join(report["preserved_paths"])
                message += "\nExpected state: " + report["expected_state"]
            return _emit(code, message)
        repo, _error = _repository(cwd)
        starting_head = ""
        if repo is not None:
            _status_code, before = repository_status(repo)
            starting_head = str(before.get("head", ""))
        if args.abort_merge:
            if args.ref or args.ff_only or args.no_ff or args.expect_tree:
                return _emit_merge_operation(
                    "merge.abort",
                    (1, "Merge --abort does not accept start options"),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=args.dry_run,
                    starting_head=starting_head,
                )
            return _emit_merge_operation(
                "merge.abort",
                git_merge_abort(
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                    cwd=cwd,
                ),
                cwd=cwd,
                as_json=args.json,
                dry_run=args.dry_run,
                starting_head=starting_head,
            )
        if args.confirm:
            return _emit_merge_operation(
                "merge",
                (1, "--confirm is only valid with merge --abort"),
                cwd=cwd,
                as_json=args.json,
                dry_run=args.dry_run,
                starting_head=starting_head,
            )
        if not args.ref:
            return _emit_merge_operation(
                "merge",
                (1, "Merge ref is required"),
                cwd=cwd,
                as_json=args.json,
                dry_run=args.dry_run,
                starting_head=starting_head,
            )
        if args.expect_tree and not args.no_ff:
            return _emit_merge_operation(
                "merge",
                (1, "--expect-tree requires --no-ff"),
                cwd=cwd,
                as_json=args.json,
                dry_run=args.dry_run,
                starting_head=starting_head,
            )
        if args.expect_tree and args.dry_run:
            return _emit_merge_operation(
                "merge",
                (1, "--expect-tree is only valid during execution"),
                cwd=cwd,
                as_json=args.json,
                dry_run=True,
                starting_head=starting_head,
            )
        if args.no_ff:
            if args.dry_run and args.json:
                code, preview = git_merge_preview(args.ref, cwd=cwd)
                return _emit_json(code, preview)
            return _emit_merge_operation(
                "merge",
                git_merge_no_ff(
                    args.ref,
                    expected_tree=args.expect_tree,
                    dry_run=args.dry_run,
                    cwd=cwd,
                ),
                cwd=cwd,
                as_json=args.json,
                dry_run=args.dry_run,
                starting_head=starting_head,
            )
        return _emit_operation(
            "merge",
            git_merge_ff_only(args.ref, dry_run=args.dry_run, cwd=cwd),
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
            starting_head=starting_head,
        )
    if command == "sync":
        repo, _error = _repository(cwd)
        starting_head = ""
        if repo is not None:
            _status_code, before = repository_status(repo)
            starting_head = str(before.get("head", ""))
        result, details = _git_sync_with_details(
            args.remote,
            args.branch,
            dry_run=args.dry_run,
            cwd=cwd,
        )
        if result[0] == 2:
            details["recovery_action"] = "inspect git status and git reflog"
        return _emit_operation(
            "sync",
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
            starting_head=starting_head,
            extra=details,
        )
    if command == "rebase":
        if args.continue_rebase:
            if args.upstream:
                return _emit_rebase_operation(
                    "rebase.continue",
                    (1, "Rebase --continue does not accept an upstream"),
                    cwd=cwd,
                    as_json=args.json,
                )
            if args.dry_run or args.confirm_rewrite_published or args.confirm:
                return _emit_rebase_operation(
                    "rebase.continue",
                    (1, "Rebase --continue does not accept start or abort options"),
                    cwd=cwd,
                    as_json=args.json,
                )
            return _emit_rebase_operation(
                "rebase.continue",
                git_rebase_continue(cwd=cwd),
                cwd=cwd,
                as_json=args.json,
            )
        if args.abort_rebase:
            if args.upstream or args.confirm_rewrite_published:
                return _emit_rebase_operation(
                    "rebase.abort",
                    (1, "Rebase --abort does not accept start options"),
                    cwd=cwd,
                    as_json=args.json,
                    dry_run=args.dry_run,
                )
            return _emit_rebase_operation(
                "rebase.abort",
                git_rebase_abort(
                    confirm=args.confirm,
                    dry_run=args.dry_run,
                    cwd=cwd,
                ),
                cwd=cwd,
                as_json=args.json,
                dry_run=args.dry_run,
            )
        if args.confirm:
            return _emit_rebase_operation(
                "rebase",
                (1, "--confirm is only valid with rebase --abort"),
                cwd=cwd,
                as_json=args.json,
                dry_run=args.dry_run,
            )
        if not args.upstream:
            return _emit_rebase_operation(
                "rebase",
                (1, "Rebase upstream is required"),
                cwd=cwd,
                as_json=args.json,
                dry_run=args.dry_run,
            )
        if args.dry_run and args.json:
            code, preview = git_rebase_preview(args.upstream, cwd=cwd)
            if (
                code == 0
                and preview["published_commits"]
                and not args.confirm_rewrite_published
            ):
                code = 1
                preview["outcome"] = "rejected"
                preview["blockers"].append(
                    "Rebase would rewrite commits reachable from local "
                    "remote-tracking refs; "
                    "use --confirm-rewrite-published after inspecting the preview"
                )
            return _emit_json(code, preview)
        repo, _error = _repository(cwd)
        starting_head = ""
        if repo is not None:
            _status_code, before = repository_status(repo)
            starting_head = str(before.get("head", ""))
        return _emit_rebase_operation(
            "rebase",
            git_rebase_start(
                args.upstream,
                allow_rewrite_published=args.confirm_rewrite_published,
                dry_run=args.dry_run,
                cwd=cwd,
            ),
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
            starting_head=starting_head,
        )
    if command == "stash":
        if args.stash_command == "save":
            result = git_stash_save(args.message, dry_run=args.dry_run, cwd=cwd)
            operation = "stash.save"
        if args.stash_command == "apply":
            result = git_stash_apply(args.index, dry_run=args.dry_run, cwd=cwd)
            operation = "stash.apply"
        if args.stash_command == "list":
            return _emit_stash_list(cwd=cwd, as_json=args.json)
        if args.stash_command == "drop":
            result = git_stash_drop(
                args.index,
                confirm=args.confirm,
                dry_run=args.dry_run,
                cwd=cwd,
            )
            operation = "stash.drop"
        return _emit_operation(
            operation,
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    if command == "branch":
        if args.branch_command == "delete":
            code, report = git_branch_delete(
                args.name, merged_into=args.merged_into, expected_state=args.expected_state,
                confirm=args.confirm, dry_run=args.dry_run, cwd=cwd,
            )
            if args.json:
                return _emit_json(code, report)
            _emit(code, report["message"])
            if code == 0 and args.dry_run:
                sys.stdout.write(f"Expected state: {report['expected_state']}\n")
            return code
        if args.branch_command == "create":
            result = git_branch_create(
                args.name,
                from_ref=args.from_ref,
                dry_run=args.dry_run,
                cwd=cwd,
            )
            operation = "branch.create"
        else:
            result = git_branch_switch(args.name, dry_run=args.dry_run, cwd=cwd)
            operation = "branch.switch"
        return _emit_operation(
            operation,
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    if command == "worktree":
        if args.worktree_command == "list":
            return _emit_worktree_list(cwd=cwd, as_json=args.json)
        if args.worktree_command == "add":
            result = worktree_add(
                args.branch,
                path=args.path,
                base=args.base,
                force=args.force,
                dry_run=args.dry_run,
                cwd=cwd,
            )
            operation = "worktree.add"
        elif args.worktree_command == "remove":
            result = worktree_remove(
                args.target,
                force=args.force,
                confirm=args.confirm,
                dry_run=args.dry_run,
                cwd=cwd,
            )
            operation = "worktree.remove"
        elif args.worktree_command == "prune":
            result = worktree_prune(dry_run=args.dry_run, verbose=args.verbose, cwd=cwd)
            operation = "worktree.prune"
        elif args.clear:
            result = worktree_clear_base_dir(dry_run=args.dry_run, cwd=cwd)
            operation = "worktree.dir.clear"
        elif args.path:
            result = worktree_set_base_dir(args.path, dry_run=args.dry_run, cwd=cwd)
            operation = "worktree.dir.set"
        else:
            base_dir, source, dir_err = worktree_get_base_dir(cwd=cwd)
            result = (1, dir_err) if dir_err else (0, f"{base_dir} ({source})")
            operation = "worktree.dir.get"
        return _emit_operation(
            operation,
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )

    repo, err = _repository(cwd)
    if err or repo is None:
        if getattr(args, "json", False):
            return _emit_json(
                1,
                _operation_json(
                    command,
                    1,
                    err or "Not a git repository",
                    cwd=cwd,
                ),
            )
        return _emit(1, err or "Not a git repository")
    if command == "status":
        code, result = repository_status(repo)
        if args.json:
            return _emit_json(code, result)
        ahead = result.get("ahead")
        behind = result.get("behind")
        divergence = (
            f"ahead {ahead}, behind {behind}"
            if ahead is not None and behind is not None
            else "unavailable"
        )
        return _emit(
            code,
            "\n".join(
                [
                    f"HEAD: {result.get('head') or '(unborn)'}",
                    f"Branch: {result.get('head_ref') or '(detached)'}",
                    f"Upstream: {result.get('upstream') or '(none)'}",
                    f"Divergence: {divergence}",
                    "Working tree changes: "
                    f"{result.get('working_tree_change_count', 0)}",
                    f"Staged changes: {result.get('staged_change_count', 0)}",
                    f"Transaction lock: {'present' if result['lock']['present'] else 'absent'}",
                    "Recovery journal: "
                    f"{'present' if result['recovery']['present'] else 'absent'}",
                    f"Cleanup: {'complete' if result.get('cleanup_complete') else 'required'}",
                    f"Next action: {result.get('recommended_action', 'none')}",
                ]
            ),
        )
    if args.lock_command == "status":
        code, result = lock_status(repo)
        return (
            _emit_json(code, result)
            if args.json
            else _emit(
                code,
                f"transaction lock {'present' if result['lock']['present'] else 'absent'}; "
                f"Git index lock "
                f"{'present' if result['git_index_lock']['present'] else 'absent'}",
            )
        )
    if args.lock_command == "break":
        if args.dry_run:
            code, status = lock_status(repo)
            if code == 0 and status["recovery"]["present"]:
                result = (1, "Recovery journal is present; use lock recover")
            elif code == 0 and status["lock"]["present"]:
                lock = status["lock"]
                if not lock.get("valid"):
                    result = (1, "Transaction lock metadata is invalid")
                elif lock.get("owner_liveness") != "dead":
                    result = (
                        1,
                        "Transaction lock owner is not confirmed dead",
                    )
                else:
                    result = (0, "Lock break dry run ready")
            else:
                result = (code, "No transaction lock is present")
        else:
            result = break_transaction_lock(repo, confirm=args.confirm)
        return _emit_operation(
            "lock.break",
            result,
            cwd=cwd,
            as_json=args.json,
            dry_run=args.dry_run,
        )
    status_code, recovery_status = lock_status(repo)
    is_restore = recovery_status.get("recovery", {}).get("operation") == "restore" if status_code == 0 else False
    if is_restore or args.action is not None or args.expected_state is not None:
        code, report = git_restore_recover(action=args.action or "", expected_state=args.expected_state,
                                           confirm=args.confirm, dry_run=args.dry_run, cwd=repo)
        if args.json:
            return _emit_json(code, report)
        _emit(code, report["message"])
        if code == 0 and args.dry_run:
            sys.stdout.write(f"Expected state: {report['expected_state']}\n")
        return code
    if args.dry_run:
        code, message = recover_transaction(repo, confirm=False)
        if code == 2 and "confirmation required" in message.lower():
            result = (
                0,
                message.replace(
                    "Recovery confirmation required", "Recovery dry run ready"
                ),
            )
        elif code == 0:
            result = (0, message)
        else:
            result = (1, message)
    else:
        result = recover_transaction(repo, confirm=args.confirm)
    return _emit_operation(
        "lock.recover",
        result,
        cwd=cwd,
        as_json=args.json,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    raise SystemExit(main())
