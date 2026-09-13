# Getting started

Use `git-atomic` when a commit must contain an explicit set of files or patch
hunks without disturbing unrelated staged work. The CLI requires Python 3.9 or
newer and the `git` executable on `PATH`.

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

Continue with [Install with uv](#install-from-the-private-registry-with-uv) or
[Install with pip](#install-from-the-private-registry-with-pip).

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

Continue with [Install with uv](#install-from-the-private-registry-with-uv) or
[Install with pip](#install-from-the-private-registry-with-pip).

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

PowerShell users can continue with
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
uv --system-certs tool install git-atomic \
  --index "git-atomic=https://example.invalid"
```

## Install from the private registry with uv

The GitLab package registry accepts a personal access token with `read_api` scope or
a deploy token with `read_package_registry` scope. Use the token name or deploy-token
username as the registry username, and use the token value as the password.

On macOS with the default Zsh shell, prompt for both values, install the tool, and
remove the temporary environment variables:

```zsh
read "UV_INDEX_GIT_ATOMIC_USERNAME?GitLab token name: "
read -s "UV_INDEX_GIT_ATOMIC_PASSWORD?GitLab token: "
echo
export UV_INDEX_GIT_ATOMIC_USERNAME UV_INDEX_GIT_ATOMIC_PASSWORD
uv tool install git-atomic \
  --index "git-atomic=https://example.invalid"
unset UV_INDEX_GIT_ATOMIC_USERNAME UV_INDEX_GIT_ATOMIC_PASSWORD
```

In WSL or Git Bash, use the equivalent Bash prompts:

```bash
read -r -p "GitLab token name: " UV_INDEX_GIT_ATOMIC_USERNAME
read -r -s -p "GitLab token: " UV_INDEX_GIT_ATOMIC_PASSWORD
printf '\n'
export UV_INDEX_GIT_ATOMIC_USERNAME UV_INDEX_GIT_ATOMIC_PASSWORD
uv tool install git-atomic \
  --index "git-atomic=https://example.invalid"
unset UV_INDEX_GIT_ATOMIC_USERNAME UV_INDEX_GIT_ATOMIC_PASSWORD
```

The named index lets `uv` match the temporary `UV_INDEX_GIT_ATOMIC_*` credentials.
The token does not appear in the command, shell history, repository, or uv
configuration.

## Install from the private registry with uv on Windows

PowerShell can keep the token out of the command and clear it after installation:

```powershell
$credential = Get-Credential -Message "Enter the GitLab token name and token"
$env:UV_INDEX_GIT_ATOMIC_USERNAME = $credential.UserName
$env:UV_INDEX_GIT_ATOMIC_PASSWORD = $credential.GetNetworkCredential().Password
try {
    uv --system-certs tool install git-atomic `
        --index "git-atomic=https://example.invalid"
}
finally {
    Remove-Item Env:\UV_INDEX_GIT_ATOMIC_USERNAME -ErrorAction SilentlyContinue
    Remove-Item Env:\UV_INDEX_GIT_ATOMIC_PASSWORD -ErrorAction SilentlyContinue
    Remove-Variable credential -ErrorAction SilentlyContinue
}
```

The credential exists only for the current PowerShell process and is removed after
the install attempt.

## Install from the private registry with pip

Use `pip` when `git-atomic` belongs in an existing Python environment. Create and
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
    [sys.executable, "-m", "pip", "install", "git-atomic"],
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
    python -m pip install git-atomic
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

## Verify the installation

Run these commands in Terminal, the WSL shell, PowerShell, or Git Bash:

```text
git-atomic --version
git atomic -h
```

Both commands must succeed. If `uv` reports that its executable directory is not on
PATH, run `uv tool update-shell`, restart the shell, and verify again.

## Install from source

From a repository checkout:

```bash
uv tool install .
```

For repository development, install the pinned tools and development dependency:

```bash
mise trust
mise run install
```

`git atomic` and `git-atomic` invoke the same program.

## Commit complete files

Create or edit a file, then name every file that belongs in the commit:

```bash
git atomic commit "docs(cli): explain recovery" docs/safety-and-recovery.md
```

Expected output begins with `Committed`. Existing staged changes outside the
named paths remain staged.

Preview the transaction before committing:

```bash
git atomic commit "docs(cli): explain recovery" \
  docs/safety-and-recovery.md --dry-run --json
```

A successful preview returns exit code `0` and an `outcome` of `ready`. A preview
does not create a commit or acquire the transaction lock.

## Commit selected hunks

Write the intended patch to a file and pass both the patch and its file allowlist:

```bash
git diff -- src/git_atomic/push.py > "$HOME/tmp/push.diff"
git atomic patch "fix(push): validate destination refs" \
  src/git_atomic/push.py --diff "$HOME/tmp/push.diff"
```

The command rejects a patch that touches a path outside the allowlist. See
[Workflows](workflows.md) for staged-change and deletion cases.

## Check repository state

```bash
git atomic status
git atomic lock status --json
```

If either command reports a recovery journal, stop mutating the repository and
follow [Safety and recovery](safety-and-recovery.md).
