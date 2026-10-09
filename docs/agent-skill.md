# Agent skill

Git Fence bundles one [portable skill](../src/git_fence/skills/git-fence/SKILL.md)
for agents using its CLI. It covers choosing whole files or hunks, reviewing and
pinning prepared changes, preserving unrelated staging, and inspecting blockers
or recovery. The skill follows the consuming repository's authorization.

## Install or link the skill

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

## Discovery and troubleshooting

Start a fresh agent session after installation if the skill is absent from its
inventory. Check the installer's reported destination and, for a link, its source
path. An explicit `$git-fence` invocation can confirm that the agent finds the
skill; filesystem installation alone does not prove discovery or correct use.

If a copy conflicts after an upgrade, inspect local edits before choosing
`--force` or moving the old copy aside. A different installation mode requires
moving the existing destination aside. If `cleanup_complete` is false, inspect
the reported temporary or backup path before retrying.

The [command reference](command-reference.md#git-fence-skill-install) describes
installer options. [Automation](automation.md#agent-skill-installation) describes
the JSON contract. For optional persistent checks in tmux, see
[developer workflows](developer-workflows.md#persistent-checks-with-stagehand).
