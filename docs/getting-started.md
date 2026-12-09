# Getting started

## Install

Requires Git, Python 3.9 or newer, and [uv](https://docs.astral.sh/uv/).

```bash
uv tool install git+https://github.com/NickCrew/Git-Fence.git
git-fence --version
```

## Native Windows

Install Git and uv in PowerShell. Reopen the terminal to refresh PATH, then
install Git Fence from GitHub.

```powershell
winget install --id Git.Git -e --source winget
winget install --id astral-sh.uv -e
uv tool install git+https://github.com/NickCrew/Git-Fence.git
git-fence --version
```

From a repository, preview a commit for the named files before applying it.

```powershell
git-fence commit "docs: update usage" README.md --dry-run --json
```

Inspect the preview and pass its `prepared_tree` as `--expect-tree` when
committing the same files. See [Preview, pin, and execute](../README.md#preview-pin-and-execute)
for the complete flow.

## Install from a clone

```bash
git clone https://github.com/NickCrew/Git-Fence.git git-fence
cd git-fence
uv tool install .
```

To install a specific version, list the tags with `git tag --sort=-v:refname`,
switch to the desired tag, and run `uv tool install .` again. To develop in the
checkout, run `uv sync --locked --extra dev` and call the CLI with
`uv run git fence`. See [CONTRIBUTING.md](../CONTRIBUTING.md) for validation.

## Install from a downloaded wheel

Run `uv build` in the checkout to make a wheel under `dist/`. Install the
wheel with `uv tool install /path/to/package.whl`, or run
`python -m pip install /path/to/package.whl` in an activated environment.

## Verify the installation

Run these commands in Terminal, the WSL shell, PowerShell, or Git Bash:

```text
git-fence --version
git fence -h
```

Both commands must succeed. If `uv` reports that its executable directory is not on
PATH, run `uv tool update-shell`, restart the shell, and verify again.

Run the read-only environment checks before the first repository mutation:

```text
git fence doctor
git fence doctor --json
```

The command checks the installed version, Python, Git, command dispatch, and, when
run inside a repository, index placement, protected branch patterns, worktree
placement, unfinished operations, locks, and recovery state. It reports a next
command but never repairs or rewrites anything.

After installation or upgrade, run the behavioral self-test:

```text
git fence self-test
git fence self-test --json
```

The command creates and removes a disposable repository in the operating system's
temporary directory. It exercises installed command dispatch, isolated commit
preview and execution, transaction locking, fast-forward merge, explicit merge
commit, and cleanup. It ignores inherited Git configuration, does not run network
commands, and does not inspect or modify the repository where it was started.

A passing self-test verifies the local installation and those bounded workflows.
It does not qualify remotes, authentication, hooks, signing, conflict recovery, or
the current repository's policy and state. Use `doctor` and `status` for those
environment and repository checks.

## Upgrade or uninstall

Pull the latest changes in the clone and reinstall with `uv tool install --force .`.
For a Git URL install, run `uv tool upgrade git-fence`. Use `uv tool uninstall git-fence`
to remove a uv-managed installation.

## Enable shell completion

The package contains static completion scripts. Generating or using them does not
run Git, contact the network, or add a runtime dependency.

For Bash on WSL or Git Bash, save the script:

```bash
mkdir -p "$HOME/.config/git-fence"
git fence completion bash > "$HOME/.config/git-fence/git-fence.bash"
```

Then add this line to `~/.bashrc` and start a new shell:

```bash
source "$HOME/.config/git-fence/git-fence.bash"
```

The function completes direct `git-fence` commands. When Git's standard Bash
completion is loaded, it also supplies the function used by `git fence`.

For Zsh on macOS, save the script:

```zsh
mkdir -p "$HOME/.config/git-fence"
git fence completion zsh > "$HOME/.config/git-fence/git-fence.zsh"
```

Add these lines to `~/.zshrc` after any existing `compinit` setup:

```zsh
autoload -Uz compinit
compinit
source "$HOME/.config/git-fence/git-fence.zsh"
```

For PowerShell, save the script under your profile directory and dot-source it from
the profile:

```powershell
$completionDirectory = Join-Path (Split-Path -Parent $PROFILE) "git-fence"
New-Item -ItemType Directory -Path $completionDirectory -Force | Out-Null
$completionPath = Join-Path $completionDirectory "git-fence.ps1"
git-fence completion powershell | Out-File -FilePath $completionPath -Encoding utf8
# Add the following profile line once.
Add-Content -Path $PROFILE -Value ". `"$completionPath`""
. $completionPath
```

The PowerShell script registers `git-fence` and `git-fence.exe`. It does not
replace an existing completer for `git`, so use the direct `git-fence` spelling
when you want completion in PowerShell.

## Troubleshooting installation

Start with `git fence doctor --json` when command dispatch works. Its stable check
identifiers separate runtime, dispatch, and repository problems. If doctor passes
but a workflow still fails, run `git fence self-test --json` to separate an
installation problem from repository-specific state.

### PATH and command dispatch

Run `uv tool dir --bin` to locate uv-installed executables, then run
`uv tool update-shell` and reopen every terminal that was already running. In Bash
or Zsh, use `command -v git-fence`. In PowerShell, use
`Get-Command git-fence -All`. If `git-fence --version` works but
`git fence --version` does not, confirm that the same executable directory is on
the PATH inherited by Git.

### Git Bash

Install and upgrade from Git Bash when that is the shell that will run the tool.
After a WinGet or uv installation, close every Git Bash window so the next process
receives the updated Windows PATH. Use `type -a git-fence` to find duplicate or
older installations. Paths printed by diagnostics use native Windows separators;
Git Bash may display an equivalent `/c/...` path.

### WSL

WSL is a separate Linux environment. Install Git, uv, and `git-fence`
inside the distribution instead of relying on Windows executables. Keep active
repositories under the Linux home directory when possible. If TLS trust fails,
check the system certificate store. WSL1
Ubuntu 24.04 or newer is supported; WSL2 is not part of the current qualification
claim.

## Commit complete files

Create or edit a file, then name every file that belongs in the commit:

```bash
git fence commit "docs(cli): explain recovery" docs/safety-and-recovery.md
```

Expected output begins with `Committed`. Existing staged changes outside the
named paths remain staged.

Preview the transaction before committing:

```bash
git fence commit "docs(cli): explain recovery" \
  docs/safety-and-recovery.md --dry-run --json
```

A successful preview returns exit code `0` and an `outcome` of `ready`. A preview
does not create a commit or acquire the transaction lock.

## Commit selected hunks

List the current unstaged text hunks, inspect the intended content explicitly,
then pass its content-bound ID with the file allowlist:

```bash
git fence hunks src/git_fence/push.py --json
git fence hunks src/git_fence/push.py --hunk <hunk-id> --show-diff
git fence patch "fix(push): validate destination refs" \
  src/git_fence/push.py --hunk <hunk-id>
```

The command rejects stale or unknown hunk IDs and any patch that touches a path
outside the allowlist. `--diff <file>` remains available for external or binary
patches. See [Workflows](workflows.md) for staged-change and deletion cases.

## Check repository state

```bash
git fence status
git fence lock status --json
```

If either command reports a recovery journal, stop mutating the repository and
follow [Safety and recovery](safety-and-recovery.md).
