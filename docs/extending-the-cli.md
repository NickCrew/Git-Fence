# Extending the CLI

New commands need a specific safety invariant. `git-fence` should not become a
second spelling for every Git command.

## Choose the command boundary

Before writing code, state:

- What unsafe or ambiguous native Git behavior the command prevents.
- Which repository state it reads and writes.
- Whether interruption can leave durable partial state.
- What the user can inspect before execution.
- What recovery means after each mutation point.

Commands that touch the index, worktree, refs, or remote refs need failure-path
tests against real temporary repositories. Mocked subprocess tests can cover
argument construction, but they cannot prove Git behavior.

## Add a command

1. Put Git behavior in a focused module under `src/git_fence/`.
2. Reuse `run_git` and `resolve_repo_root`; do not create a second subprocess
   contract.
3. Add the parser surface, output adapter, and `_COMMAND_HELP` metadata in
   `standalone_cli.py`.
4. Export the public function from `git_fence.__init__` when it belongs to the
   package API.
5. Add unit tests for validation branches and integration tests using real Git.
6. Run `uv run python scripts/generate_cli_reference.py` to regenerate the
   [Command reference](command-reference.md). Do not edit that file by hand.
7. Add a complete workflow when the command has more than one operational step.
8. Run the focused tests, full suite, package build, and documentation checks.

## Preserve transaction contracts

Do not rename `.git-fence.lock`, `.git-fence-transaction.json`, or the
`{index}.git-fence-*` temporary-index prefix. Do not delete an unknown Git
`index.lock`. Do not weaken compare-and-swap publication or the unrelated-staging
checks to accommodate a new command.

A command that joins the transaction engine must define its journal phases and
recovery behavior before it writes durable state. A guarded native command should
say plainly that it is not journaled.

## Tests that count

For local-ref or worktree commands, create temporary repositories and assert the
resulting refs, HEAD, index, and working files. For push and fetch behavior, create
a local bare remote and verify its refs directly. Cover at least:

- Success from the supported starting state.
- Rejection before mutation.
- Native Git failure with the original state preserved.
- Interruption at each durable mutation boundary.
- Concurrent or stale-state behavior when the command makes an atomicity claim.

Avoid assertions that only prove a mocked `run_git` received the expected list.
The list can be correct while the actual Git contract is wrong.

## Local verification

```bash
mise run install
mise run docs-check
mise run test
mise run build
git diff --check
```

`mise run check` runs documentation drift, test, and build gates after dependencies
are installed. Inspect the built wheel to confirm package modules are present and
the source distribution to confirm repository documentation is included.
