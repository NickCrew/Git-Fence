# Getting started

Use `git-atomic` when a commit must contain an explicit set of files or patch
hunks without disturbing unrelated staged work. The CLI requires Python 3.9 or
newer and the `git` executable on `PATH`.

## Install

Install the published package:

```bash
uv tool install git-atomic \
  --index "https://example.invalid"
```

For repository development, install the pinned tools and development dependency:

```bash
mise trust
mise run install
```

Confirm that Git can dispatch the executable as a subcommand:

```bash
git atomic --help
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
