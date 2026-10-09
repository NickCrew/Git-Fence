# Developer workflows

Use the repository's pinned tools and locked development dependencies:

```bash
mise trust
mise run check
```

The gate runs tests, builds and installs the wheel, checks the source archive,
and verifies generated docs, completions, Markdown links, and whitespace.
Git Fence keeps real Git repositories in its behavioral tests.

## Completion verification

Local tests skip shell-specific checks when that interpreter is unavailable.
To require all supported shells locally, install Bash, Zsh, and PowerShell, then
run:

```bash
GIT_FENCE_REQUIRED_COMPLETION_SHELLS=bash,zsh,powershell uv run --locked python -m pytest tests/test_shell_completions.py -q
```

The dedicated CI `completions` job installs all three shells and requires their
checks to pass. Its PowerShell package is pinned by version and SHA-256 digest.

## Build and release verification

`mise run package-smoke` builds the wheel and source archive, then installs the
wheel in a disposable environment. The CLI and distribution metadata must both
match the version in `pyproject.toml`. The source archive must contain the
changelog, and both archives must contain the bundled skill. Installed skill
setup, completions, diagnostics, Git dispatch, rebase and merge previews, and the
behavioral self-test run before the check succeeds.

The release job runs this same smoke suite against the versioned artifacts
before publication. After upload, `scripts/verify_published_package.py` installs
the exact version from the documented Artifactory consumer index with a fresh
cache and refreshed index metadata on each attempt. Artifactory credentials are passed only to the install subprocess. CLI and metadata
must match the requested version exactly. The helper retries visibility failures
up to five times, then fails the release if the version cannot be verified.

## Persistent checks with Stagehand

[Stagehand](https://github.com/NickCrew/stagehand) is an optional companion
for checks that should survive an agent tool call or terminal interruption.
Git Fence runs without Stagehand or tmux. Install Stagehand using its documented
private index and verify `stagehand --version` and `tmux -V` first.

Run from the intended Git Fence worktree. Replace `your-token` with a fresh
identifier and reuse that exact session name in every invocation. Choose another
name if it already exists; `session-new` can reuse an existing session.

```bash
export TMUX_SESSION=git-fence-checks-your-token
stagehand sessions
stagehand session-new --cwd "$PWD"
stagehand new checks --cwd "$PWD"
stagehand read checks 10
```

Once the pane is confirmed to be an idle shell, send the check command with an
exit marker. This example assumes a POSIX-compatible target shell:

```bash
export TMUX_SESSION=git-fence-checks-your-token
stagehand send checks 'mise run check; check_rc=$?; printf "\nGIT_FENCE_CHECK_%s_RC=%s\n" "your-token" "$check_rc"'
stagehand watch checks 'GIT_FENCE_CHECK_your-token_RC=' --timeout 30
stagehand read checks 80
```

Use a fresh marker token for each run. The printf format keeps the complete
marker out of the echoed command. `watch` succeeds for any matching exit status;
inspect the marker and output to distinguish `RC=0` from a failed check. A
successful `send` proves input dispatch, and `wait` detects a prompt, neither
returns the check command's exit status. If the watch times out, the command
continues running. Read its output before waiting again or interrupting it.

After retaining the result, inspect and remove only the temporary window or
session created for this task:

```bash
export TMUX_SESSION=git-fence-checks-your-token
stagehand list
stagehand kill checks
```

Use `session-kill` only when the session was created for this task and contains
no unrelated work. Keep services running when the user requested persistence.
