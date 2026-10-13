# Getting started

Use `git-fence` when a commit must contain an explicit set of files or patch
hunks without disturbing unrelated staged work. The CLI requires Python 3.9 or
newer and the `git` executable on `PATH`.

## Choose an installation method

| Situation | Method |
| --- | --- |
| Everyday use on a workstation | [Package registry with uv](#install-from-the-private-registry-with-uv) |
| An existing Python environment | [Package registry with pip](#install-from-the-private-registry-with-pip) |
| A pinned artifact, or a machine that should not hold a registry credential | [A downloaded wheel](#install-from-a-downloaded-wheel) |
| Changing Git Fence itself | [A clone](#install-from-a-clone) |
| A GitLab pipeline | [A CI job](#install-in-a-gitlab-ci-job) |

Registry installs use `JFROG_CI_RO_USERNAME` and `JFROG_CI_RO_IDENTITY_TOKEN`, covered in
[Configure Artifactory credentials](#configure-artifactory-credentials). A
downloaded wheel still uses GitLab access because release assets remain attached
to GitLab Releases. A clone needs repository access only.

## Install by platform

Install Git and `uv` for your operating environment first. `uv` creates an isolated
tool environment and downloads a compatible Python when the machine does not already
have one.

| Environment | Run commands in | Package managers used |
| --- | --- | --- |
| macOS | Terminal | Homebrew and uv |
| Windows Subsystem for Linux (WSL) | PowerShell once, then the WSL shell | WSL installer, APT, and uv standalone installer |
| Native Windows | PowerShell once, then PowerShell or Git Bash | WinGet and uv |

### macOS

Install [Homebrew](https://docs.brew.sh/Installation) if it is not already present,
then install Git and `uv`:

```bash
brew install git uv
git --version
uv --version
```

Continue with
[Configure Artifactory credentials](#configure-artifactory-credentials).

### Windows Subsystem for Linux

If WSL is not installed, open PowerShell as Administrator, install it, and restart
Windows:

```powershell
wsl --install
```

Open the installed Ubuntu 24.04 or newer distribution. Run the remaining commands
inside that WSL shell, not in PowerShell:

```bash
sudo apt-get update
sudo apt-get install -y git curl
curl -LsSf https://astral.sh/uv/install.sh | sh
```

WSL does not inherit trusted certificate authorities from Windows. On a managed
network, verify `curl -I https://astral.sh` before running the installer. If curl
reports `unable to get local issuer certificate`, import your organization's
approved root certificate into `/usr/local/share/ca-certificates`, then run:

```bash
sudo update-ca-certificates
```

Retry the verified download after the trust store is updated. Do not use `curl -k`
or another option that disables certificate verification.

Close and reopen the WSL shell so it receives the updated PATH, then verify both
prerequisites:

```bash
git --version
uv --version
```

Continue with
[Configure Artifactory credentials](#configure-artifactory-credentials).

### Native Windows

Open PowerShell and install Git for Windows and `uv`:

```powershell
winget install --id Git.Git -e --source winget
winget install --id astral-sh.uv -e
```

Close and reopen the terminal so it receives the updated `PATH`. Verify both
prerequisites in PowerShell:

```powershell
git --version
uv --version
```

If Git Bash is your normal shell, open it and verify the same executables there:

```bash
git --version
uv --version
```

Configure the variables described in
[Configure Artifactory credentials](#configure-artifactory-credentials), then
choose a shell. PowerShell users can continue with
[Install with uv on Windows](#install-from-the-private-registry-with-uv-on-windows).
Git Bash users can follow
[Install with uv](#install-from-the-private-registry-with-uv) using the Bash
commands. Either shell can use
[pip](#install-from-the-private-registry-with-pip) from an activated Python
environment.

On managed Windows systems, outbound TLS may be signed by a certificate authority
that is present in the Windows trust store but absent from uv's bundled roots. If
uv reports `invalid peer certificate: UnknownIssuer`, add `--system-certs`
immediately after `uv`. The Windows PowerShell example below enables this by
default. In Git Bash, change its install line to:

```bash
export UV_INDEX_GIT_FENCE_USERNAME="$JFROG_CI_RO_USERNAME"
export UV_INDEX_GIT_FENCE_PASSWORD="$JFROG_CI_RO_IDENTITY_TOKEN"
uv --system-certs tool install git-fence \
  --default-index "git-fence=https://example.invalid"
unset UV_INDEX_GIT_FENCE_USERNAME UV_INDEX_GIT_FENCE_PASSWORD
```

## Configure Artifactory credentials

Git Fence installs through the `pypi` virtual repository on
`example.jfrog.io`. It is configured to include the private `pypi-local`
repository and `pypi-remote`, so the installer uses only the Artifactory index.

CI installs use the inherited read-only JFrog pair. For a workstation install,
set the same variable names with your own Artifactory identity:

- `JFROG_CI_RO_USERNAME` is your Artifactory username, usually your full email address.
- `JFROG_CI_RO_IDENTITY_TOKEN` is the corresponding JFrog identity token.

Verify their presence without printing their values:

```bash
test -n "${JFROG_CI_RO_USERNAME:-}" && test -n "${JFROG_CI_RO_IDENTITY_TOKEN:-}"
```

In PowerShell:

```powershell
if (-not $env:JFROG_CI_RO_USERNAME -or -not $env:JFROG_CI_RO_IDENTITY_TOKEN) {
    throw "JFROG_CI_RO_USERNAME and JFROG_CI_RO_IDENTITY_TOKEN are required"
}
```

Use your own credential rather than sharing one with another developer. Do not
place either value in a repository file, saved pip configuration, issue report,
or terminal transcript.

## Install from the private registry with uv

On macOS, WSL, or Git Bash, map the existing JFrog variables to uv's named-index
variables for the install, then remove the temporary copies:

```bash
export UV_INDEX_GIT_FENCE_USERNAME="$JFROG_CI_RO_USERNAME"
export UV_INDEX_GIT_FENCE_PASSWORD="$JFROG_CI_RO_IDENTITY_TOKEN"
uv tool install git-fence \
  --default-index "git-fence=https://example.invalid"
unset UV_INDEX_GIT_FENCE_USERNAME UV_INDEX_GIT_FENCE_PASSWORD
```

The named index lets `uv` match the temporary `UV_INDEX_GIT_FENCE_*` credentials.
The identity token does not appear in the command, shell history, repository, or uv
configuration.

## Install from the private registry with uv on Windows

PowerShell can map the existing JFrog variables and clear the temporary copies
after installation:

```powershell
$env:UV_INDEX_GIT_FENCE_USERNAME = $env:JFROG_CI_RO_USERNAME
$env:UV_INDEX_GIT_FENCE_PASSWORD = $env:JFROG_CI_RO_IDENTITY_TOKEN
try {
    uv --system-certs tool install git-fence `
        --default-index "git-fence=https://example.invalid"
}
finally {
    Remove-Item Env:\UV_INDEX_GIT_FENCE_USERNAME -ErrorAction SilentlyContinue
    Remove-Item Env:\UV_INDEX_GIT_FENCE_PASSWORD -ErrorAction SilentlyContinue
}
```

The temporary uv variables exist only for the current PowerShell process and are
removed after the install attempt.

## Install from the private registry with pip

Use `pip` when `git-fence` belongs in an existing Python environment. Create and
activate a virtual environment first if you do not already have one. This avoids
changing the Python installation managed by your operating system.

On macOS, WSL, or Git Bash, run this from the activated environment. The helper
URL-encodes the existing JFrog variables and gives the index URL only to the child
`pip` process:

```bash
python - <<'PY'
import os
import subprocess
import sys
from urllib.parse import quote

username = os.environ["JFROG_CI_RO_USERNAME"]
token = os.environ["JFROG_CI_RO_IDENTITY_TOKEN"]
environment = os.environ.copy()
environment["PIP_INDEX_URL"] = (
    "https://"
    f"{quote(username, safe='')}:{quote(token, safe='')}@"
    "example.jfrog.io/artifactory/api/pypi/pypi/simple"
)
subprocess.run(
    [sys.executable, "-m", "pip", "install", "git-fence"],
    env=environment,
    check=True,
)
PY
```

On native Windows, run this from an activated virtual environment in PowerShell:

```powershell
$username = [uri]::EscapeDataString($env:JFROG_CI_RO_USERNAME)
$token = [uri]::EscapeDataString($env:JFROG_CI_RO_IDENTITY_TOKEN)
$env:PIP_INDEX_URL = "https://${username}:${token}@example.jfrog.io/artifactory/api/pypi/pypi/simple"
try {
    python -m pip install git-fence
}
finally {
    Remove-Item Env:\PIP_INDEX_URL -ErrorAction SilentlyContinue
    Remove-Variable username, token -ErrorAction SilentlyContinue
}
```

These procedures keep the identity token out of the command, shell history, repository,
and pip configuration. The credential-bearing `PIP_INDEX_URL` exists only in the
install subprocess on macOS, WSL, and Git Bash, and only for the install attempt
on Windows.

## Install from a downloaded wheel

Download a wheel when the installing machine should not hold a registry
credential, or when you want the exact artifact a release published rather than
whatever the registry resolves today.

Wheels are attached to GitLab releases.

### Download in your browser (recommended)

1. Open the [latest Git Fence release](https://github.com/NickCrew/git-fence/-/releases/permalink/latest)
   in your browser and sign in to GitLab if prompted.
2. Under the release assets, click the file ending in `.whl` to download it.
3. Save the wheel in `~/tmp` for the installation examples below, or use the
   file's actual location when installing.

### Download with the API (optional)

For a scripted download, create your own personal access token with the
`read_api` scope in [GitLab token settings](https://example.invalid).
Use it as `GITLAB_TOKEN` only for this optional method.

The following commands resolve the latest release's versioned wheel URL and
save the wheel in `~/tmp`:

```bash
mkdir -p "$HOME/tmp"
read -r -s -p "GitLab token: " GITLAB_TOKEN
printf '\n'

wheel_url=$(
  curl -fsSL --header "PRIVATE-TOKEN: $GITLAB_TOKEN" \
    "https://example.invalid" |
  python3 -c 'import json,sys; print(next(link["url"] for link in json.load(sys.stdin)["assets"]["links"] if link["name"].endswith(".whl")))'
)

curl -fsSL --header "PRIVATE-TOKEN: $GITLAB_TOKEN" \
  -o "$HOME/tmp/$(basename "$wheel_url")" "$wheel_url"
unset GITLAB_TOKEN
echo "$wheel_url"
```

### Install the downloaded file

Install the downloaded file by path. Neither command contacts the package
registry, so no index credential is involved:

```bash
uv tool install "$HOME/tmp/git_fence-0.7.0-py3-none-any.whl"
```

Into an activated virtual environment instead:

```bash
python -m pip install "$HOME/tmp/git_fence-0.7.0-py3-none-any.whl"
```

Substitute the filename you downloaded. A wheel installed this way
does not upgrade itself; repeat the download to move to a later release.

## Install from a clone

Clone when you are changing Git Fence, or when building from source is preferable
to downloading a built artifact:

```bash
git clone git@github.com:NickCrew/git-fence.git
cd git-fence
uv tool install .
```

To install a specific release rather than the tip of the default branch, check out
its tag before installing:

```bash
git switch --detach v0.7.0
uv tool install .
```

`uv tool install .` builds and installs a normal tool copy, so later edits in the
clone do not change the installed command. Both `git fence` and `git-fence` invoke
that same program.

To have the command on `PATH` load edits directly from this checkout, use an
editable pipx install. If `uv` already manages `git-fence`, uninstall that tool
first so the two managers do not compete for the same executable:

```bash
uv tool uninstall git-fence  # only when listed by uv tool list
pipx install --editable .
git-fence --version
git-fence doctor --json
git-fence self-test --json
```

Both `git-fence` and `git fence` then load the checkout's source. Keep the checkout
at that path; reinstall after moving it or changing package metadata or entry
points. Source edits are picked up on the next invocation. Use one tool manager
for this executable.

For work on Git Fence itself, also install the pinned tools and locked development
dependencies:

```bash
mise trust
mise run install
```

[CONTRIBUTING](../CONTRIBUTING.md) covers the branch, review, and release workflow
from there.

## Install in a GitLab CI job

A pipeline installs from the same Artifactory virtual repository. Supply
the inherited `JFROG_CI_RO_USERNAME` and masked
`JFROG_CI_RO_IDENTITY_TOKEN` variables:

```yaml
install-git-fence:
  image: python:3.13-slim
  before_script:
    - pip install --quiet uv
  script:
    - export UV_INDEX_GIT_FENCE_USERNAME="$JFROG_CI_RO_USERNAME"
    - export UV_INDEX_GIT_FENCE_PASSWORD="$JFROG_CI_RO_IDENTITY_TOKEN"
    - uv tool install git-fence --default-index "git-fence=https://example.invalid"
    - export PATH="$(uv tool dir --bin):$PATH"
    - git-fence --version
```

For `pip`, use the URL-encoding helper from
[Install with pip](#install-from-the-private-registry-with-pip) inside the job.
Do not interpolate an unencoded credential into `PIP_INDEX_URL`. Keep
`JFROG_CI_RO_IDENTITY_TOKEN` masked, and never echo a credential-bearing index
URL. The read-only pair is available on ordinary branches; the read-write pair
used by publication jobs is restricted to protected refs.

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

For a uv tool installation, set the same temporary registry credential variables
used during installation, then run:

```bash
uv tool upgrade git-fence \
  --default-index "git-fence=https://example.invalid"
```

On managed Windows, add `--system-certs` immediately after `uv`. Clear the temporary
credential variables after the command. Remove a uv tool installation with:

```bash
uv tool uninstall git-fence
```

For an activated pip environment, supply `PIP_INDEX_URL` only to the child process
as shown in [Install with pip](#install-from-the-private-registry-with-pip), and
change the install arguments to:

```text
python -m pip install --upgrade git-fence
```

Remove it from that same environment with:

```text
python -m pip uninstall git-fence
```

Uninstalling the package does not remove completion files that you copied into a
shell configuration directory. Remove those files and their `source` or dot-source
line separately.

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

### Authentication

- `401 Unauthorized` usually means `JFROG_CI_RO_USERNAME` or `JFROG_CI_RO_IDENTITY_TOKEN` is wrong.
- `403 Forbidden` usually means the JFrog identity cannot read the `pypi` virtual
  repository.
- Reauthenticate with Artifactory. Do not place the identity token in the command line,
  saved pip configuration, issue report, or terminal transcript.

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

WSL is a separate Linux environment. Install Git, uv, credentials, and `git-fence`
inside the distribution instead of relying on Windows executables. Keep active
repositories under the Linux home directory when possible. If TLS trust fails,
follow the certificate procedure above rather than disabling verification. WSL1
Ubuntu 24.04 or newer is supported; WSL2 is not part of the current qualification
claim.

### Package index and certificates

The install endpoint is
`https://example.invalid`, and the package name is
`git-fence`. A `404` can mean the endpoint is wrong or the requested version has
not been published. On managed Windows, retry uv with `--system-certs` when the
error is `UnknownIssuer`. Never use a flag that disables TLS verification.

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
