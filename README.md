![Git Fence: Guarded Git operations for developers, scripts, and coding agents.](docs/assets/readme-banner.webp)

# Git Fence

Git Fence is a guarded mutation layer for ordinary Git. It lets developers,
scripts, and coding agents preview and execute narrowly scoped commits, patches,
pushes, merges, and rebases without replacing Git or taking over the repository
workflow.

Changes remain ordinary Git commits and refs, so existing command-line and GUI
clients can continue to inspect and manage the repository. Git Fence adds
explicit intent, preflight checks, state pinning, and recovery evidence around
the mutations that are easiest for automation to get wrong.

The binary is `git-fence`. Git also dispatches it as `git fence`, so these are the
same command:

```bash
git-fence status
git fence status
```

Use the direct `git-fence` spelling when an agent harness blocks raw `git`
processes before Git can dispatch a subcommand.

## Why use Git Fence

Git assumes the operator understands the whole checkout. That assumption becomes
fragile when developers, scripts, or agents share a repository. One process can
commit another process's staged work, a ref can move between preview and
execution, or an interruption can leave locks and partially reconciled state
behind.

Git Fence turns those ambient assumptions into explicit checks:

| Risk | Git Fence behavior | Benefit |
| --- | --- | --- |
| Shared staging area | `commit` and `patch` prepare an isolated index from an explicit file allowlist. | Unrelated staged files cannot leak into the commit. |
| Branch movement | Commit publication uses an exact compare-and-swap against the starting ref. | A concurrent commit is rejected instead of silently overwritten. |
| Preview drift | Commit, patch, and no-fast-forward merge previews return a tree ID that execution can require with `--expect-tree`. | The executed tree can be pinned to the state that was reviewed. |
| Push drift | A push preview returns the exact local and remote object IDs that execution can require. | Publication stops if either side changes after review. |
| Unsafe repository state | Mutations reject active locks, recovery journals, unresolved conflicts, and incompatible Git operations. | Automation stops instead of guessing how to repair shared state. |
| Interruption | Commit and patch maintain a durable recovery journal around publication. | A later process can inspect and verify recovery rather than deleting artifacts blindly. |
| Machine parsing | Automation-facing commands emit versioned JSON with outcomes, blockers, and cleanup state. | Agents can branch on structured evidence instead of scraping prose. |

Git Fence uses two safety models:

- `commit` and `patch` are isolated-index transactions with durable recovery.
- Push, fetch, sync, merge, rebase, stash, branch, and worktree commands run
  native Git behind a shared preflight and transaction lock. Native conflict
  state remains the recovery path for merge and rebase.

### Guarded mutation flow

```mermaid
%% Git Fence executes only the repository state that was reviewed.
flowchart TB
    Intent["Declare the exact operation and scope"] --> Preview["Preview current repository state"]
    Preview --> Review["Review the change and capture tree or ref IDs"]
    Review --> Execute["Execute with the captured expectations"]
    Execute --> Check{"Does repository state still match?"}
    Check -->|"Yes"| Mutate["Run the mutation under the transaction lock"]
    Check -->|"No"| Reject["Reject without changing repository state"]
    Reject --> Preview
    Mutate --> Verify["Verify the result and cleanup state"]
```

The mutation proceeds only when the current state matches the reviewed state.
Otherwise Git Fence stops and requires a new preview.

## Preview, pin, and execute

Git Fence separates review from mutation. Preview the exact files first, then
pass the returned tree ID back during execution:

```bash
git-fence commit \
  "fix(auth): reject expired device codes" \
  src/auth.py tests/test_auth.py \
  --dry-run --json

git-fence commit \
  "fix(auth): reject expired device codes" \
  src/auth.py tests/test_auth.py \
  --expect-tree "$prepared_tree" --json
```

Push uses the same pattern. Pass the `source_oid` and `remote_oid` from the
preview back as expectations. Use `missing` when the preview reports that the
remote ref does not exist:

```bash
git-fence push origin feature/auth-expiry --dry-run --json

git-fence push origin feature/auth-expiry \
  --expect-source "$source_oid" --expect-remote "$remote_oid"
```

The detailed workflow below shows how to capture these values from the JSON
responses and how to inspect content before execution.

## Where Git Fence fits

Git Fence works within Git's existing branch, ref, index, hook, remote, stash,
and worktree model. It is not an alternate version control system, a
virtual-branch workspace, a replacement Git binary, or a general history editor.

Git Fence narrows permitted Git mutations. It does not:

- infer which changes belong to a task;
- stop an unrestricted process from bypassing it with raw Git;
- coordinate simultaneous edits to working files;
- turn merge or rebase conflict resolution into an isolated transaction;
- make hooks, signing, the network, or a remote server atomic; or
- grant an agent permission to commit, rewrite history, delete work, or push.

Use worktrees to isolate editing, harness policy to restrict commands, branch
protection to constrain the remote, and Git Fence to make each permitted Git
mutation explicit and inspectable.

## Install

Release pipelines publish Git Fence to the company JFrog Artifactory PyPI
repository. Workstations configured for the other company registries may already
provide `JFROG_USERNAME` and `JFROG_API_KEY`, as described in
[Configure Artifactory credentials](docs/getting-started.md#configure-artifactory-credentials).

[Getting started](docs/getting-started.md#install-by-platform) carries the
platform prerequisites and the per-shell procedures that keep credentials out of
your command line, shell history, and configuration files. Read it before
running either install below.

With `uv`, export the credential as `UV_INDEX_GIT_FENCE_USERNAME` and
`UV_INDEX_GIT_FENCE_PASSWORD` first, as shown in
[Install with uv](docs/getting-started.md#install-from-the-private-registry-with-uv):

```bash
export UV_INDEX_GIT_FENCE_USERNAME="$JFROG_USERNAME"
export UV_INDEX_GIT_FENCE_PASSWORD="$JFROG_API_KEY"
uv tool install git-fence \
  --default-index "git-fence=https://example.invalid"
unset UV_INDEX_GIT_FENCE_USERNAME UV_INDEX_GIT_FENCE_PASSWORD
```

The `git-fence=` prefix names the default index, which lets `uv` match those two
variables to it. Keep the name in place or uv cannot associate the credential
variables with the repository.

`pip` has no equivalent named-index lookup, so the credential has to reach the
index URL itself. Follow
[Install with pip](docs/getting-started.md#install-from-the-private-registry-with-pip),
which URL-encodes the JFrog credential and gives `PIP_INDEX_URL` to the install
subprocess only.

Other supported installation contexts are:

| Situation | Use |
| --- | --- |
| A pinned artifact from a release | [A downloaded wheel](docs/getting-started.md#install-from-a-downloaded-wheel) |
| A checkout, including for development | [A clone](docs/getting-started.md#install-from-a-clone) |
| A GitLab pipeline | [Protected JFrog variables](docs/getting-started.md#install-in-a-gitlab-ci-job) |

Git Fence requires Python 3.9 or newer and a `git` binary on `PATH`. It has no
third-party Python runtime dependencies.

Verify the installed tool without touching the current repository:

```bash
git-fence --version
git-fence doctor --json
git-fence self-test --json
```

`self-test` creates and removes a disposable repository. It does not run network
commands or inspect the repository where it was started.

## Use Git Fence in an agent workflow

The safest setup combines repository instructions, harness enforcement, and a
separate worktree for each agent. Each layer solves a different problem.

| Agent intent | Command |
| --- | --- |
| Commit complete files | `git-fence commit` |
| Inspect content-bound hunks | `git-fence hunks` |
| Commit selected hunks | `git-fence patch` |
| Fetch and fast-forward one branch | `git-fence sync` |
| Fetch without integrating | `git-fence fetch` |
| Merge or rebase deliberately | `git-fence merge` or `git-fence rebase` |
| Publish a branch | `git-fence push` |
| Create isolated agent checkouts | `git-fence worktree` |
| Inspect installation and transaction state | `git-fence doctor`, `git-fence self-test`, and `git-fence status` |

### Install the agent skill

The installed package bundles a reusable Git Fence skill. Copy it to Claude's
user skills directory (the default):

```bash
git-fence skill install --dry-run --json
git-fence skill install
```

Select Codex or a custom parent skills directory explicitly:

```bash
git-fence skill install --target codex
git-fence skill install --path ./agent-skills
```

Claude uses `${CLAUDE_CONFIG_DIR:-~/.claude}/skills`; Codex uses
`${CODEX_HOME:-~/.codex}/skills`. A custom path receives a `git-fence` child
folder. Relative custom paths are relative to the current working directory.
The command works outside a Git repository and does not edit repository
instructions or harness configuration. Restart the agent session if needed to
load the installed skill.

Use `--link` to create a directory symlink to the bundled skill instead of a
copy. With an editable installation, source edits appear through that link:

```bash
git-fence skill install --link
```

The source installation must remain at the reported path. On Windows, linking
requires symlink permission (such as Developer Mode); failure is reported without
falling back to copying. Copies remain independent of the source installation.
After an upgrade, preview the installer with `--force --dry-run`, then rerun
with `--force` to refresh a copy.

Identical copies and links succeed without changes. Different content is
preserved unless `--force` is supplied. In copy mode, `--force` replaces only
`SKILL.md` in a real directory containing no other entries. In link mode, it
replaces only an existing symlink and leaves that link's target untouched. Move
an existing destination aside to switch between copy and link modes or preserve
local customizations before replacement. On Windows, forced link replacement
saves the old link in a temporary sibling directory and restores it if publishing
the replacement fails. If interrupted or unable to restore, the old link remains
in the reported backup (or a `.git-fence-skill-backup-*` directory after a hard
interruption). Inspect that backup before retrying. Dry runs create no directories
or files.

### 1. Give each agent its own worktree

Separate worktrees isolate the working tree and active index. Git Fence still
guards each mutation, but agents are no longer editing the same files by default.

```bash
git-fence worktree dir .worktrees
git-fence worktree add feature/auth-expiry --base main
```

When the configured worktree directory is inside the repository, `worktree add`
adds it to `.gitignore` if needed. Review that repository-file change separately.
Run the agent inside the returned worktree path. Worktrees still share repository
objects and refs, so branch movement and publication checks remain necessary.

### 2. Put the Git policy in the repository

Add guidance like this to the repository's AGENTS.md or equivalent agent
instruction file:

```markdown
## Git safety

- Use raw Git only for read-only inspection: `git status`, `git diff`, `git log`,
  `git show`, `git rev-parse`, `git ls-files`, and `git branch --show-current`.
- Never run raw Git commands that mutate the index, worktree, refs, remotes,
  stashes, tags, or worktrees. This includes `git add`, `git commit`, `git reset`,
  `git checkout`, `git switch`, `git merge`, `git rebase`, `git stash`,
  `git push`, `git fetch`, `git pull`, `git branch`, and `git worktree`.
- Use `git-fence` for every supported mutation. Use the direct executable when
  the command harness blocks raw `git` processes.
- If Git Fence does not support the required mutation, stop and ask for approval.
  Never fall back to a raw mutating Git command silently.
- Before committing, run `git-fence commit --dry-run --json` with the exact
  message and explicit file paths. Review `blockers`, `intended_paths`,
  `prepared_tree`, and `diff_sha256`.
- Execute with the same message and paths plus `--expect-tree <prepared_tree>`.
  Never use `.`, a directory, or an unreviewed glob as the file set.
- Use `git-fence hunks --json` and `git-fence patch --hunk` with an explicit
  path allowlist when a file contains changes from more than one task.
- Do not push unless the user explicitly authorizes it. Preview with
  `git-fence push --dry-run --json` before execution. Pass its `source_oid` and
  `remote_oid` back through `--expect-source` and `--expect-remote`; use
  `missing` when `remote_exists` is false.
- If Git Fence reports `recovery_required` or `attention_required`, stop and
  inspect `git-fence status --json` and `git-fence lock status --json`.
```

Instruction files guide cooperative agents. They are not a security boundary.

### 3. Enforce the same rule in the harness

A process with unrestricted shell access can still call `/usr/bin/git` directly.
Git Fence cannot prevent that from inside the repository. To require its use,
enforce the rule in the agent harness, the runner that decides which processes
the agent may launch:

1. Auto-allow the exact read-only Git forms listed above.
2. Auto-allow `git-fence` inspection and `--dry-run` commands.
3. Allow or require approval for `git-fence` mutations according to your policy.
4. Deny raw Git subcommands that can mutate state, even when they follow global
   options such as `git -C <path>` or `git -c <key=value>`.
5. Withhold push credentials from agents that do not need publication authority.

The decision is conceptually simple:

```text
if executable is git-fence:
    apply the policy for that Git Fence operation
else if executable is git and argv is an exact approved read-only form:
    allow it
else if executable is git:
    deny it and direct the agent to git-fence
```

Prefer an exact argument-aware allowlist with default deny over a single shell
regex. A raw Git denylist is defense in depth, not the primary control. It should
cover at least `add`, `am`, `apply`, `branch` mutations,
`checkout`, `cherry-pick`, `clean`, `commit`, `fetch`, `merge`, `mv`, `pull`,
`push`, `rebase`, `reset`, `restore`, `revert`, `rm`, `stash`, `switch`, `tag`,
`update-ref`, and `worktree`.

Do not replace the real `git` executable on `PATH` with a blocking shim. Git Fence
uses the installed Git binary internally. Git aliases and hooks are also
insufficient enforcement: aliases cannot replace built-in commands, and hooks do
not cover every mutation or prevent bypass.

### 4. Preview, pin, and execute a commit

The agent names the complete files that belong in one commit. The preview changes
no refs, index entries, or working files. This example uses Bash on macOS or WSL;
native Windows users can follow the PowerShell flow in
[Getting started](docs/getting-started.md#native-windows).

```bash
mkdir -p "$HOME/tmp"

git-fence commit \
  "fix(auth): reject expired device codes" \
  src/auth.py tests/test_auth.py \
  --dry-run --json > "$HOME/tmp/git-fence-preview.json"

python -m json.tool "$HOME/tmp/git-fence-preview.json"

prepared_tree=$(
  python -c \
    'import json,sys; print(json.load(open(sys.argv[1]))["prepared_tree"])' \
    "$HOME/tmp/git-fence-preview.json"
)

git-fence commit \
  "fix(auth): reject expired device codes" \
  src/auth.py tests/test_auth.py \
  --expect-tree "$prepared_tree" --json
```

The JSON preview excludes file content. Run the separate content preview only
when the output channel is safe for source code and secrets:

```bash
git-fence commit \
  "fix(auth): reject expired device codes" \
  src/auth.py tests/test_auth.py \
  --dry-run --show-diff
```

After execution, verify the repository:

```bash
git status --short
git log -1 --oneline
git-fence status --json
```

### 5. Commit selected hunks without staging the whole file

First list content-free metadata for the current unstaged hunks. IDs are bound to
HEAD, the path, and the exact patch content:

```bash
git-fence hunks src/auth.py --json
git-fence hunks src/auth.py --hunk <hunk-id> --show-diff

git-fence patch \
  "refactor(auth): extract expiry check" \
  src/auth.py \
  --hunk <hunk-id> \
  --dry-run --json > "$HOME/tmp/git-fence-patch-preview.json"

python -m json.tool "$HOME/tmp/git-fence-patch-preview.json"

prepared_tree=$(
  python -c \
    'import json,sys; print(json.load(open(sys.argv[1]))["prepared_tree"])' \
    "$HOME/tmp/git-fence-patch-preview.json"
)

git-fence patch \
  "refactor(auth): extract expiry check" \
  src/auth.py \
  --hunk <hunk-id> \
  --expect-tree "$prepared_tree" --json
```

Repeat `--hunk` to select several current hunks. If the content changes, the ID
no longer resolves. `--diff <file>` remains available for externally prepared
patches and binary changes.

### 6. Preview publication separately

Committing and publishing are separate authority boundaries. A commit does not
imply permission to push.

```bash
git-fence push origin feature/auth-expiry --dry-run --json \
  > "$HOME/tmp/git-fence-push-preview.json"

source_oid=$(python -c \
  'import json,sys; print(json.load(open(sys.argv[1]))["source_oid"])' \
  "$HOME/tmp/git-fence-push-preview.json")
remote_oid=$(python -c \
  'import json,sys; p=json.load(open(sys.argv[1])); print(p["remote_oid"] or "missing")' \
  "$HOME/tmp/git-fence-push-preview.json")

git-fence push origin feature/auth-expiry \
  --expect-source "$source_oid" --expect-remote "$remote_oid"
```

Push dry runs may contact the remote. Git Fence rejects deletion and wildcard
refspecs, rejects unconditional force, and applies local protected-branch checks.
Pinned execution rejects local or remote drift and uses an exact server-side
lease. Leased force requires both expectations. Server-side branch protection
remains authoritative.

## Syntax quick reference

These commands do not mutate the current repository: they are dry-run previews,
diagnostics, or status checks. They show the available command shapes, but they
do not replace the review and `--expect-tree` flow above. In a harness that
blocks raw Git, use the direct `git-fence` executable as shown here.

<!-- cli-examples:start -->
```bash
git-fence commit "fix(auth): reject expired device codes" src/auth.py tests/test_auth.py --dry-run --json
git-fence commit "fix(auth): reject expired device codes" src/auth.py --dry-run --show-diff
git-fence hunks src/auth.py --json
git-fence patch "refactor(auth): extract validator" --diff ~/tmp/hunks.diff src/auth.py --dry-run --json
git-fence doctor --json
git-fence self-test --json
git-fence status --json
git-fence push origin feature/branch --dry-run --json
git-fence sync origin main --dry-run --json
git-fence fetch origin --prune --dry-run --json
git-fence merge origin/main --ff-only --dry-run --json
git-fence merge feature/topic --no-ff --dry-run --json
git-fence rebase origin/main --dry-run --json
git-fence branch create feature/next --dry-run --json
git-fence stash save "wip: parser" --dry-run --json
```
<!-- cli-examples:end -->

The [command reference](docs/command-reference.md) covers every option. The
[workflows guide](docs/workflows.md) covers merge, rebase, stash, branch, and
worktree operations. The [automation contract](docs/automation.md) documents
JSON fields and outcomes.

## Recovery

```bash
git-fence status
git-fence lock status --json
git-fence lock recover --confirm
git-fence lock break --confirm   # only a confirmed stale lock
```

Recovery never removes Git's own `index.lock` unless ownership can be proven. If
a run reports `recovery_required`, stop making commits and inspect the journal
before continuing. See [Safety and recovery](docs/safety-and-recovery.md) for the
full recovery contract.

## Development

This repository uses [mise](https://mise.jdx.dev/getting-started/) to install the
exact Python and `uv` versions from [mise.toml](mise.toml). The tasks use the
committed [uv.lock](uv.lock), so local development and CI resolve the same test
dependencies.

Install mise for your platform:

```bash
# macOS
brew install mise

# Ubuntu or WSL
curl -fsSL https://mise.run | sh
eval "$(~/.local/bin/mise activate bash)"
```

On native Windows, run `winget install jdx.mise`, then activate it in PowerShell:

```powershell
(&mise activate pwsh) | Out-String | Invoke-Expression
```

From the repository root, review and trust the checked-in configuration, then
install the pinned tools and locked dependencies:

```bash
mise trust
mise run install
```

The base task surface is:

| Task | Result |
| --- | --- |
| `mise run default` | List available project tasks. |
| `mise run install` | Install pinned tools and locked development dependencies. |
| `mise run test` | Run the maintained test suite. |
| `mise run build` | Build the wheel and source distribution. |
| `mise run check` | Run the complete local pre-merge gate. |
| `mise run ci` | Run the aggregate contract expected in CI. |
| `mise run clean` | Remove generated output without touching source files. |

`mise run package-smoke` and `mise run docs-check` expose the package and
documentation portions of the gate. `mise tasks` lists the complete task surface.

The full gate runs generated-document checks, Markdown link checks, the test
suite, a clean package build, an installed-wheel smoke test, and
`git diff --check`. Without mise, install the development extra and run pytest
directly:

```bash
python -m pip install --editable ".[dev]"
python -m pytest
```
