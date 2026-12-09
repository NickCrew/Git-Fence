# Roadmap

`git-fence` already covers its initial set of guarded Git operations:
isolated-index commits and patches, push, fetch, guarded merge,
rebase, stash, branch, worktree, status, and transaction recovery. The next work
should close common workflow gaps without turning the CLI into a second Git.

This roadmap is ordered. Each item must preserve the current safety boundaries:
explicit intent, fail-closed validation, native Git recovery, stable JSON, and no
third-party runtime dependencies.

## Guarded mutation coverage

Implementation plans are available for [cherry-pick, revert, scoped restore,
unstage, and branch deletion](plans/README.md). These contracts are implemented
locally, with release status determined separately. The plans record scope, state binding,
recovery, code changes, and acceptance tests for each operation.

## 1. Qualify installation on target environments

Status: complete for the current launch environments.

Current status:

- Native Windows 11 ARM64 with Git Bash: released version 0.4.1 passed on
  2026-09-13. The smoke run covered private-registry installation, PATH
  discovery, both command entry points, repository status, and a commit dry run.
- macOS 26.6.2 ARM64 with Zsh: released version 0.4.1 passed on 2026-09-13.
  The smoke run used an isolated private-registry installation and covered PATH,
  both command entry points, repository status, and a commit dry run.
- WSL1 on Ubuntu 26.04 ARM64: released version 0.4.1 passed on 2026-09-13 using
  the Linux home filesystem. The smoke run covered the same installation, PATH,
  dispatch, status, and dry-run checks. WSL2 is not available on the qualification
  host and is outside the current launch claim.

Run the published package through the documented private-registry installation
path on the environments most users will have:

- macOS with the default Zsh shell
- Windows Subsystem for Linux with Ubuntu 24.04 or newer
- Native Windows with Git Bash

For each environment, verify installation, PATH discovery, `git fence` dispatch,
`--version`, repository status, and one non-mutating command preview. Keep tokens
out of commands, logs, shell history, and saved package-index configuration.

Done means the released wheel, not an editable checkout, passes the same short
smoke procedure on all three environments and any platform-specific correction
is captured in [Getting started](getting-started.md).

## 2. Add guarded sync

Status: released in v0.5.0 and verified on the qualified launch environments.

Add a narrow command for the most common missing daily workflow:

```bash
git fence sync origin main
```

The first version should fetch and fast-forward the current branch while holding
one shared transaction lock. It must:

- require a clean working tree and index;
- reject unfinished Git operations and unresolved conflicts;
- resolve an explicit remote and branch, or an unambiguous configured upstream;
- permit fast-forward updates only;
- reject remote movement or local state changes detected during the operation;
- support `--dry-run` and the existing versioned JSON result contract; and
- report clearly that a dry run may contact the remote.

Implicit rebase, merge commits, conflict resolution, and force behavior are out
of scope for `sync`. Users can choose guarded rebase when they intend to rewrite
history, or explicit `merge --no-ff` when they intend to preserve both parents.

## 3. Show the exact commit preview

Status: released in v0.6.0; published wheel verified on all three launch environments.

Release evidence from 2026-09-15:

- [Pipeline 410619](https://github.com/NickCrew/git-fence/-/pipelines/410619)
  passed at `3fdd37a`, including standard Python, Python 3.9, Ubuntu 24.04,
  native Windows, and release jobs.
- Registry package `5013` contains v0.6.0. Release tag `v0.6.0` points to
  `1e7a1f6`. The published wheel SHA-256 is
  `f15cf1cba6f214b1a52515cdb72846339ec3b365373b0e8cb14d7fbaec9d1229`.
- That wheel passed isolated uv installation and doctor, exact-preview, and
  completion checks: macOS ARM64, 29 passed; native Windows 11 ARM64, 28 passed
  and one Zsh skip; WSL1 Ubuntu 26.04 ARM64, 27 passed and two unavailable-shell
  skips. Native Windows Git Bash also passed command dispatch and doctor.

The wheel was downloaded through the authenticated registry API, with its hash
verified before installation. A fresh credential-based index installation was
not completed: the unauthenticated index probe returned 401, and no registry
credentials were supplied. These results verify the published artifact, not a
new run of the prompted index-authentication procedure. The earlier v0.4.1
installation qualification remains recorded above; WSL2 remains outside scope.

Earlier candidate evidence:

Pipeline 409370 tested commit `6c42e06` on 2026-09-13. Python 3.13, Python
3.9, and Ubuntu 24.04 passed. Native Windows reached 321 passing tests but failed
two preview tests because their text fixture used platform newline translation.
Local commit `05d1a73` writes exact fixture bytes and passes the focused preview
suite. A candidate wheel built from the local commits passed exact-preview,
dispatch, and doctor smoke checks on macOS, WSL1 Ubuntu 26.04, and native Windows
11 Git Bash. On macOS 26.6.2 ARM64, the complete source suite at `e0f768e` passed
with 349 tests, and an exact-head wheel passed isolated doctor, completion, and
exact-preview smoke checks. The complete native Windows source suite passed at
`ac7f265` with 339 tests passing and 10 platform skips. On WSL1 Ubuntu 26.04
ARM64, the complete source suite at `d7455e5` passed against the candidate wheel
with 348 tests passing and one platform skip. These are candidate results, not
release evidence. The pipeline and published-wheel checks above close the
remaining preview release verification.

Extend commit and patch previews so users can inspect the isolated-index change
that would become the commit. The preview should make file and hunk boundaries
obvious without touching the real index, worktree, or refs.

Before implementation, settle how patch text interacts with `--json`. Automation
needs bounded structured metadata, while terminal users need a readable native
diff. Large output and accidental secret disclosure need explicit handling rather
than an undocumented mixture of both formats.

Done means the preview and the eventual commit are derived from the same prepared
index state, with tests proving unrelated staged and unstaged changes remain out.

## 4. Add environment diagnostics

Status: released in v0.6.0; pipeline and published-wheel checks passed.

Add a read-only command:

```bash
git fence doctor
```

Outside a repository, it should report the git-fence version, Python runtime,
Git executable and version, and whether `git fence` dispatch resolves correctly.
Inside a repository, it should also summarize repository discovery, active index,
configured protected-branch patterns, worktree placement, unfinished operations,
locks, and recovery state.

Human output should recommend the next command. JSON output should use an explicit
schema version and stable check identifiers. The command must never repair or
rewrite anything.

## 5. Reduce adoption friction

Status: released in v0.6.0; pipeline and packaged completion checks passed.

The current source includes lifecycle and platform troubleshooting, an expanded
bug-report template, generated static Bash, Zsh, and PowerShell completion assets,
and parser-drift and native-shell checks. The release and published-wheel evidence
is recorded under the exact-preview item above, separately from source tests.

Finish the smaller pieces that matter once more people install the tool:

- Document upgrade and uninstall procedures for `uv` and `pip`.
- Add troubleshooting for authentication, PATH, Git Bash, WSL, and package-index
  failures.
- Add a GitLab bug-report template that asks for platform versions, the failed
  command, sanitized output, and `git fence status --json` when available.
- Provide checked Bash, Zsh, and PowerShell completion scripts without adding a
  runtime dependency.

These can ship independently. Documentation and the bug-report template should
land before completions if user feedback starts arriving first.

## 6. Add guarded merge commits

Status: implemented for the next release; cross-platform release qualification is
pending.

Keep fast-forward-only behavior as the default, then add an explicit `--no-ff`
path for histories where the merge commit is intentional. The implementation:

- previews the resolved parents, merge base, predicted conflicts, and exact
  conflict-free result tree without changing repository state;
- rechecks both parents and the preview under the shared lock;
- accepts `--expect-tree` only when the preview is conflict-free;
- disables autostash, automatic rerere staging, signing, and editor prompts; and
- leaves conflicts in native Git state for manual resolution, guarded continue,
  or confirmed abort.

Automatic conflict resolution and implicit merge commits remain outside the
contract. Release completion requires the standard Python, Python 3.9, Ubuntu
24.04, native Windows, generated-documentation, packaged-wheel, and published
artifact checks.

## 7. Add an installed behavioral self-test

Status: implemented for the next release; cross-platform release qualification is
pending.

Add a bounded post-installation harness:

```bash
git fence self-test --json
```

The command creates a disposable repository and exercises real installed command
dispatch, exact commit preview and execution, transaction lock exclusion,
fast-forward merge, explicit merge commit, and cleanup. It seals inherited Git
configuration, never runs network commands, and leaves the caller's repository
untouched.

Stable check identifiers and versioned JSON let installation scripts distinguish
failed prerequisites, skipped dependent checks, behavioral failures, and cleanup
failures. This is an installation confidence check, not a replacement for
platform qualification, remote authentication checks, or the complete test suite.

## 8. Pin guarded push execution to previewed state

Status: implemented for the next release; cross-platform release qualification is
pending.

Push preview now resolves the exact local source object, destination ref, and
remote object under the shared lock. Execution can require those values with
`--expect-source` and `--expect-remote`, names the source object directly in the
refspec, and uses an explicit server-side lease. `--force-with-lease` requires
both expectations and remains blocked for protected destinations.

Remote hooks, network failure, and server policy remain outside the local
transaction. Release completion requires real bare-remote coverage on every
supported platform and the standard published-artifact checks.

## 9. Add content-bound hunk discovery and selection

Status: implemented for the next release; cross-platform release qualification is
pending.

`git fence hunks` reports content-free metadata and SHA-256 identities for
unstaged text hunks in explicit files. `patch --hunk` resolves one or more IDs,
restores original diff order, and sends the resulting patch through the existing
isolated-index preview and transaction. Content output remains opt-in through
`--show-diff`; binary changes continue to use `patch --diff`.

Release completion requires stale-ID, mixed-hunk, unusual-path, binary-file,
generated-documentation, completion, package, and cross-platform checks.

## Deferred

Do not add `reset`, `clean`, branch deletion, automatic conflict resolution, or
unconditional force operations without concrete user evidence and a separate
safety design. They expand the destructive surface and do not strengthen the
current guarded-workflow model.

Repository-controlled policy, telemetry, and GitLab-specific protection lookups
also remain deferred. Local Git configuration and server-side branch rules stay
authoritative until a portable design provides a clear benefit.

## Delivery contract

Every roadmap item follows the same release boundary:

1. Define failure modes and recovery behavior before implementation.
2. Test with real temporary repositories and native Git.
3. Cover Python 3.9, the standard Python runtime, Ubuntu 24.04, and native Windows
   when platform behavior is involved.
4. Verify generated documentation, package contents, and installation behavior.
5. Treat a green release pipeline and published artifact as separate evidence.
