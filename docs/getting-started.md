# Getting started

Use `git-fence` when a commit must contain an explicit set of files or patch
hunks without disturbing unrelated staged work. The CLI requires Python 3.9 or
newer and the `git` executable on `PATH`.

## Rename upgrade boundary

Git Fence is a complete pre-launch rename. It does not provide aliases for the
earlier package, executable, Python import, Git configuration, or transaction
artifact names. Before installing Git Fence on a machine that ran an earlier
build:

1. Finish or recover every active transaction with the earlier executable.
2. Stop scripts and agents that may still invoke that executable.
3. Uninstall the earlier package.
4. Install Git Fence and update scripts to use `git fence` or `git-fence`.

Do not run both versions against the same repository. Their transaction artifact
names differ, so they cannot exclude each other from the active index.

## Choose an installation method

| Situation | Method |
| --- | --- |
| Everyday use on a workstation | [Package registry with uv](#install-from-the-private-registry-with-uv) |
| An existing Python environment | [Package registry with pip](#install-from-the-private-registry-with-pip) |
| A pinned artifact, or a machine that should not hold a registry credential | [A downloaded wheel](#install-from-a-downloaded-wheel) |
| Changing Git Fence itself | [A clone](#install-from-a-clone) |
| A GitLab pipeline | [A CI job](#install-in-a-gitlab-ci-job) |

The registry installs and the wheel download each need a GitLab token, covered in
[Create a GitLab token](#create-a-gitlab-token). A clone needs repository access
only, and a CI job uses the token GitLab issues to the job.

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

Continue with [Create a GitLab token](#create-a-gitlab-token).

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

Continue with [Create a GitLab token](#create-a-gitlab-token).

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

Create a token as described in [Create a GitLab token](#create-a-gitlab-token),
then choose a shell. PowerShell users can continue with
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
uv --system-certs tool install git-fence \
  --index "git-fence=https://example.invalid"
```

## Create a GitLab token

Project 4172 is an internal project, so every signed-in `example.invalid` account
can already read it and its package registry. A token grants no new access. It
lets a command line present the access the account already has.

Create your own rather than accepting one from a colleague. A token passed around
a team has no attribution, keeps working after its creator leaves, and has to be
replaced everywhere at once when it leaks.

1. In the upper-right corner, select your avatar.
2. Select **Edit profile**.
3. In the left sidebar, select **Access** > **Personal access tokens**. The direct
   URL is `https://example.invalid`.
4. Enter a token name and an expiration date.
5. Select the `read_api` scope.
6. Generate the token and copy it once. GitLab does not show the value again.

`read_api` is the narrowest personal access token scope that can read a package
registry. It also grants read access to everything else the account can read
across GitLab, so set a short expiry and do not reuse this token for anything
else.

The token **name** is the username in every command below. The token **value** is
the password.

Two situations call for a different credential:

- An unattended machine that is not a GitLab pipeline. Create a project deploy
  token under **Settings > Repository > Deploy tokens** with the
  `read_package_registry` scope, and keep it in a secrets manager rather than a
  shell profile.
- A GitLab pipeline. Use neither token type. See
  [Install in a GitLab CI job](#install-in-a-gitlab-ci-job).

## Install from the private registry with uv

The GitLab package registry accepts a personal access token with `read_api` scope or
a deploy token with `read_package_registry` scope. Use the token name or deploy-token
username as the registry username, and use the token value as the password.

On macOS with the default Zsh shell, prompt for both values, install the tool, and
remove the temporary environment variables:

```zsh
read "UV_INDEX_GIT_FENCE_USERNAME?GitLab token name: "
read -s "UV_INDEX_GIT_FENCE_PASSWORD?GitLab token: "
echo
export UV_INDEX_GIT_FENCE_USERNAME UV_INDEX_GIT_FENCE_PASSWORD
uv tool install git-fence \
  --index "git-fence=https://example.invalid"
unset UV_INDEX_GIT_FENCE_USERNAME UV_INDEX_GIT_FENCE_PASSWORD
```

In WSL or Git Bash, use the equivalent Bash prompts:

```bash
read -r -p "GitLab token name: " UV_INDEX_GIT_FENCE_USERNAME
read -r -s -p "GitLab token: " UV_INDEX_GIT_FENCE_PASSWORD
printf '\n'
export UV_INDEX_GIT_FENCE_USERNAME UV_INDEX_GIT_FENCE_PASSWORD
uv tool install git-fence \
  --index "git-fence=https://example.invalid"
unset UV_INDEX_GIT_FENCE_USERNAME UV_INDEX_GIT_FENCE_PASSWORD
```

The named index lets `uv` match the temporary `UV_INDEX_GIT_FENCE_*` credentials.
The token does not appear in the command, shell history, repository, or uv
configuration.

## Install from the private registry with uv on Windows

PowerShell can keep the token out of the command and clear it after installation:

```powershell
$credential = Get-Credential -Message "Enter the GitLab token name and token"
$env:UV_INDEX_GIT_FENCE_USERNAME = $credential.UserName
$env:UV_INDEX_GIT_FENCE_PASSWORD = $credential.GetNetworkCredential().Password
try {
    uv --system-certs tool install git-fence `
        --index "git-fence=https://example.invalid"
}
finally {
    Remove-Item Env:\UV_INDEX_GIT_FENCE_USERNAME -ErrorAction SilentlyContinue
    Remove-Item Env:\UV_INDEX_GIT_FENCE_PASSWORD -ErrorAction SilentlyContinue
    Remove-Variable credential -ErrorAction SilentlyContinue
}
```

The credential exists only for the current PowerShell process and is removed after
the install attempt.

## Install from the private registry with pip

Use `pip` when `git-fence` belongs in an existing Python environment. Create and
activate a virtual environment first if you do not already have one. This avoids
changing the Python installation managed by your operating system.

On macOS, WSL, or Git Bash, run this from the activated environment. The helper
prompts for the credentials, URL-encodes them, and gives the index URL only to the
child `pip` process:

```bash
python - <<'PY'
import getpass
import os
import subprocess
import sys
from urllib.parse import quote

username = input("GitLab token name: ")
token = getpass.getpass("GitLab token: ")
environment = os.environ.copy()
environment["PIP_INDEX_URL"] = (
    "https://"
    f"{quote(username, safe='')}:{quote(token, safe='')}@"
    "example.invalid/api/v4/projects/4172/packages/pypi/simple"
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
$credential = Get-Credential -Message "Enter the GitLab token name and token"
$username = [uri]::EscapeDataString($credential.UserName)
$token = [uri]::EscapeDataString($credential.GetNetworkCredential().Password)
$env:PIP_INDEX_URL = "https://${username}:${token}@example.invalid/api/v4/projects/4172/packages/pypi/simple"
try {
    python -m pip install git-fence
}
finally {
    Remove-Item Env:\PIP_INDEX_URL -ErrorAction SilentlyContinue
    Remove-Variable credential, username, token -ErrorAction SilentlyContinue
}
```

These procedures keep the token out of the command, shell history, repository, and
pip configuration. On macOS and WSL, the credential is passed only to the install
subprocess. On Windows, it is removed from the current PowerShell process
immediately after the install attempt.

## Install from a downloaded wheel

Download a wheel when the installing machine should not hold a registry
credential, or when you want the exact artifact a release published rather than
whatever the registry resolves today.

Every release attaches a wheel and a source distribution. Open the latest release
at `https://github.com/NickCrew/git-fence/-/releases/permalink/latest` and
download the `.whl` asset from the browser, or resolve the current asset URL from
the API. Asset URLs carry their version, so the permalink resolves the release
first and the wheel URL second:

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

Install the downloaded file by path. Neither command contacts the package
registry, so no index credential is involved:

```bash
uv tool install "$HOME/tmp/git_fence-0.7.0-py3-none-any.whl"
```

Into an activated virtual environment instead:

```bash
python -m pip install "$HOME/tmp/git_fence-0.7.0-py3-none-any.whl"
```

Substitute the filename the download step reported. A wheel installed this way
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

For work on Git Fence itself, install the pinned tools and locked development
dependencies instead of installing the tool:

```bash
mise trust
mise run install
```

[CONTRIBUTING](../CONTRIBUTING.md) covers the branch, review, and release workflow
from there.

## Install in a GitLab CI job

A pipeline needs no personal access token and no deploy token. GitLab issues every
job a `CI_JOB_TOKEN`, which the package registry accepts with the fixed username
`gitlab-ci-token`:

```yaml
install-git-fence:
  image: python:3.13-slim
  before_script:
    - pip install --quiet uv
  script:
    - export UV_INDEX_GIT_FENCE_USERNAME="gitlab-ci-token"
    - export UV_INDEX_GIT_FENCE_PASSWORD="$CI_JOB_TOKEN"
    - uv tool install git-fence --index "git-fence=https://example.invalid"
    - git-fence --version
```

The equivalent for `pip` puts the same two values in `PIP_INDEX_URL`:

```yaml
install-git-fence-pip:
  image: python:3.13-slim
  script:
    - export PIP_INDEX_URL="https://gitlab-ci-token:${CI_JOB_TOKEN}@example.invalid/api/v4/projects/4172/packages/pypi/simple"
    - python -m pip install git-fence
    - git-fence --version
```

A job token is scoped to the job and expires when the job finishes. Project 4172
does not currently restrict which projects may authenticate with a job token, so
no allowlist entry is needed. If that restriction is enabled later, the consuming
project must be added to the allowlist under
**Settings > CI/CD > Job token permissions**.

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
  --index "git-fence=https://example.invalid"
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

- `401 Unauthorized` usually means the token name or token value is wrong.
- `403 Forbidden` usually means the account cannot read project 4172 or the token
  lacks `read_api` (personal access token) or `read_package_registry` (deploy token).
- Prompt for credentials again. Do not place the token in the URL, command line,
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

The simple-index endpoint must end in `/packages/pypi/simple`, and the package name
is `git-fence`. A `404` can mean the endpoint is wrong or the authenticated account
cannot see the project. An empty version list can mean the requested version has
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

Write the intended patch to a file and pass both the patch and its file allowlist:

```bash
git diff -- src/git_fence/push.py > "$HOME/tmp/push.diff"
git fence patch "fix(push): validate destination refs" \
  src/git_fence/push.py --diff "$HOME/tmp/push.diff"
```

The command rejects a patch that touches a path outside the allowlist. See
[Workflows](workflows.md) for staged-change and deletion cases.

## Check repository state

```bash
git fence status
git fence lock status --json
```

If either command reports a recovery journal, stop mutating the repository and
follow [Safety and recovery](safety-and-recovery.md).
