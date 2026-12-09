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

## Build and package verification

Run `mise run package-smoke` to build the wheel and source distribution,
install the wheel outside the source checkout, and exercise the CLI and bundled skill.

## Persistent checks with Stagehand

[Stagehand](https://github.com/NickCrew/stagehand) is an optional companion
for checks that should survive an agent tool call or terminal interruption.
Git Fence runs without Stagehand or tmux. Follow Stagehand's installation guide
and verify `stagehand --version` and `tmux -V` first.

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
