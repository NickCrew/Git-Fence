# Contributing

## Repository profile

**Published package.** A releasable squash on the default branch derives the next
version from Conventional Commits, updates the version and changelog, tags, and
publishes automatically once validation passes.

## Package destinations

The release pipeline is configured to publish Python distributions to the
`pypi-local` repository in JFrog Artifactory. Installers resolve `git-fence`
through the `pypi` virtual repository, which is configured to include
`pypi-local` and `pypi-remote`.

The same pipeline uploads the wheel and source distribution to GitLab's generic
package registry and attaches them to the GitLab Release. Those copies provide
stable browser-download assets; Artifactory remains the package installation
source.

Publication uses the inherited `JFROG_CI_RW_USERNAME` and protected, masked
`JFROG_CI_RW_IDENTITY_TOKEN`. Published-package verification uses
`JFROG_CI_RO_USERNAME` and masked `JFROG_CI_RO_IDENTITY_TOKEN`. The release
job checks both pairs before creating a release. GitLab API and release-asset
writes continue to use `CI_JOB_TOKEN`.

## Local workflow

Create a short-lived branch for each change and open a merge request. Keep the
merge request in Draft while evidence is incomplete, require a green pipeline
and resolved discussions, then squash merge with a Conventional Commit title.
The squash commit is the canonical change on `master`.

```bash
mise trust && mise run test        # installs dependencies, then runs the suite
mise run check                     # the full local pre-merge gate
```

Without mise:

```bash
pip install --editable ".[dev]"
python -m pytest
```

### Default-branch push identity

The protected `master` branch permits direct pushes only from the project owner.
That owner is the approved release identity because GitLab job tokens inherit
the permissions of the user who triggered the pipeline. Human-authored changes
still go through merge requests; the direct-push allowance exists for the
automatic semantic-release commit and tag.

If the project gains another Maintainer, replace this owner-specific allowance
with a dedicated release-bot identity before that Maintainer can trigger a
release. The release job must continue using a short-lived protected credential,
and ordinary Maintainers must remain unable to push directly to `master`.

## Validation

Every change runs the test suite on Linux with the standard Python 3.13 runtime and
the minimum supported Python 3.9 runtime. A shared Windows runner exercises the
platform-specific process, path, cleanup, and signal branches. Tests have no network
dependency: they create throwaway repositories and shell out to the real `git`
binary.

## Boundaries

**Do not rename the on-disk lock and journal files after launch.**
`.git-fence.lock`, `.git-fence-transaction.json`, and the
`{index}.git-fence-` temp prefix form Git Fence's mutual-exclusion and recovery
protocol. A later rename would let different releases mutate the same active
index without seeing each other.

Internal implementation symbols are not part of that protocol. Keep them neutral
and descriptive so the product name does not leak into transaction mechanics.

**Keep the standard library as the only runtime dependency.** The tool runs during
Git operations, including recovery from a broken state. Every added dependency is
another thing that can fail when the repository is already in trouble.

**Never weaken a transaction boundary to make a test pass.** A test that needs the
lock relaxed is describing a design problem.
