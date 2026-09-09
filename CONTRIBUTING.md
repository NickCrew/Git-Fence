# Contributing

## Repository profile

**Published package.** A releasable squash on the default branch derives the next
version from Conventional Commits, updates the version and changelog, tags, and
publishes automatically once validation passes.

## Destination, and a documented exception to the dev-tools standard

**Affected rule:** the dev-tools baseline routes published packages to JFrog
(`example.jfrog.io`).

**Exception:** this package publishes to the GitLab project PyPI package registry
and attaches the built wheel to a GitLab Release.

**Why:** Artifactory has no PyPI repository. A query of the repository list
returned 40 repositories across Generic, NuGet, Docker, Go, Ivy, Npm, Terraform,
Composer, Debian, and YUM, and no Python package type. This is the first Python
deliverable under the standard, so there is no destination row to follow.

**Owner:** Nick Ferguson.

**Convergence:** when a PyPI repository exists on `example.jfrog.io`, move
publication there and add a Python row to the standard's destinations table. Until
then the GitLab registry is the only index that supports `pip install` semantics
without new infrastructure.

Enabling the project package registry is not part of this exception. The standard
bars the registry only for repositories that do not publish, and this one does.

## Local workflow

```bash
mise trust && mise run test        # installs dependencies, then runs the suite
mise run check                     # the full local pre-merge gate
```

Without mise:

```bash
pip install --editable ".[dev]"
python -m pytest
```

## Validation

Every change runs the test suite on Linux with the standard Python 3.13 runtime and
the minimum supported Python 3.9 runtime. A shared Windows runner exercises the
platform-specific process, path, cleanup, and signal branches. Tests have no network
dependency: they create throwaway repositories and shell out to the real `git`
binary.

## Boundaries

**Do not rename the on-disk lock and journal files.** `.cortex.lock`,
`.cortex-transaction.json`, and the `{index}.cortex-` temp prefix are how a
concurrent transaction is detected. This tool was extracted from Cortex, which
still ships the same implementation, so a machine running both against one
repository depends on those names matching. Renaming them disables mutual
exclusion silently, with no error and no failing test.

Internal symbols still carrying the old name (`CortexLockPayload`,
`acquire_cortex_lock`) are cosmetic and safe to rename. The on-disk names are not.

**Keep the standard library as the only runtime dependency.** The tool runs during
Git operations, including recovery from a broken state. Every added dependency is
another thing that can fail when the repository is already in trouble.

**Never weaken a transaction boundary to make a test pass.** A test that needs the
lock relaxed is describing a design problem.
