# Changelog

All notable changes to this project are documented here. Versions follow
[Semantic Versioning](https://semver.org/) and are derived automatically from
Conventional Commits by the release pipeline. Do not edit released sections by
hand.

<!-- version list -->

## v0.12.1 (2026-11-19)

### Bug Fixes

- **push**: Refuse refspec-less pushes to differently named upstreams
  ([`33c0797`](https://github.com/NickCrew/git-fence/-/commit/33c0797dd6ea74cb6fff882051108f4fc56f771a))

### Documentation

- **readme**: Add project status badges
  ([`57573c4`](https://github.com/NickCrew/git-fence/-/commit/57573c44f249a2a3ad962806d8822e388a037c9d))


## v0.12.0 (2026-10-20)

### Features

- **merge**: Preview and pin merge continuation
  ([`382f1d6`](https://github.com/NickCrew/git-fence/-/commit/382f1d6de55dc995a65a639ae7fb199d2a7c965f))


## v0.11.0 (2026-10-15)

### Continuous Integration

- Migrate PyPI authentication to JFrog identity tokens
  ([`4069f12`](https://github.com/NickCrew/git-fence/-/commit/4069f124c4e26882d055a8bb53790cb16f647b27))

### Features

- **merge**: Preserve unrelated changes during guarded fast-forwards
  ([`4420595`](https://github.com/NickCrew/git-fence/-/commit/44205954419613ee85d3d21264e65d66f506e202))


## v0.10.0 (2026-10-13)

### Features

- **resolve**: Stage explicit conflict resolutions with a pinned preview
  ([`a10a938`](https://github.com/NickCrew/git-fence/-/commit/a10a9384a1fdbb439455f2c75bf26a3224ee4a7f))


## v0.9.1 (2026-10-09)

### Bug Fixes

- **build**: Verify shipped artifacts and shell completions
  ([`d4b5654`](https://github.com/NickCrew/git-fence/-/commit/d4b565493db19a4d6ea4626ffb9bbea2789e83fa))


## v0.9.0 (2026-10-09)

### Features

- **skill**: Bundle and install agent guidance
  ([`46c9d42`](https://github.com/NickCrew/git-fence/-/commit/46c9d4263111f05ce66e21f32739cc7f04a015d0))


## v0.8.0 (2026-09-28)

### Bug Fixes

- Publish Git Fence through Artifactory
  ([`2329834`](https://github.com/NickCrew/git-fence/-/commit/232983437eef8d5d0632828a2cd3edc6933595c3))

### Chores

- Track default branch rename to master
  ([`98f8588`](https://github.com/NickCrew/git-fence/-/commit/98f858890908ba7f6ea6622e22bb856e838b7cac))

### Documentation

- Clarify Git Fence positioning
  ([`d65fa86`](https://github.com/NickCrew/git-fence/-/commit/d65fa867d00f4eb81756e831f500a809b90b5044))

- Correct a stale main reference in CONTRIBUTING
  ([`46a9683`](https://github.com/NickCrew/git-fence/-/commit/46a968366f426c80131af12e0dcf3d604e7c11d1))

- Diagram guarded mutation flow
  ([`e6b0c81`](https://github.com/NickCrew/git-fence/-/commit/e6b0c81aea6caf49c5aa714c31024cf37ef409f4))

- Drop the pre-rename migration boundary
  ([`5c60667`](https://github.com/NickCrew/git-fence/-/commit/5c606675b5d6698e92ad77bf126c226b5a61cea5))

- Fix registry install commands and cover every install path
  ([`8e34b1c`](https://github.com/NickCrew/git-fence/-/commit/8e34b1ce1881d18609abf8f262f4af19030c9bb9))

### Features

- Pin pushes and select hunks safely
  ([`c9b2582`](https://github.com/NickCrew/git-fence/-/commit/c9b2582f6839ca60b092151700ab36aa0585c60a))

### Testing

- Make release paths portable
  ([`4c7d29b`](https://github.com/NickCrew/git-fence/-/commit/4c7d29b928b4307ef20aaa1fc5c8631f7f7bf15d))

- **self-test**: Use installed package version
  ([`2bac64a`](https://github.com/NickCrew/git-fence/-/commit/2bac64a8069c6352b301860ac78476bcb729d084))


## v0.7.0 (2026-09-17)

### Bug Fixes

- **self-test**: Remove read-only Windows objects
  ([`2e76725`](https://github.com/NickCrew/git-fence/-/commit/2e76725d3e16721f775926d48a09d89c5d63461d))

### Documentation

- **brand**: Rename artwork to Git Fence
  ([`773f13e`](https://github.com/NickCrew/git-fence/-/commit/773f13e341993a4ea3e63e8c3c27787cbd9c7947))

- **readme**: Explain agent workflow
  ([`4a2e3af`](https://github.com/NickCrew/git-fence/-/commit/4a2e3affaebfee39d2fb417e1d20a4f70a8e25ab))

- **roadmap**: Record v0.6.0 release qualification
  ([`92ec461`](https://github.com/NickCrew/git-fence/-/commit/92ec461af66f8a695a624404e097fa96911ec33c))

### Features

- Rename app to Git Fence
  ([`1f35b6c`](https://github.com/NickCrew/git-fence/-/commit/1f35b6c47e0542824119d75d16c71a0a5abdc04d))

- **cli**: Add installed behavioral self-test
  ([`33ef821`](https://github.com/NickCrew/git-fence/-/commit/33ef8217eb3532afc22fd6325535031d7e6f1ef5))

- **merge**: Add guarded merge commits
  ([`2050ed1`](https://github.com/NickCrew/git-fence/-/commit/2050ed162fbd0c49c4c9d000c6e10945669afad0))

### Refactoring

- Remove retired package paths
  ([`2e41c64`](https://github.com/NickCrew/git-fence/-/commit/2e41c64fa22ad82f3df8ba6a897d933151baa8cb))


## v0.6.0 (2026-09-16)

### Continuous Integration

- Expose installed entry points in platform jobs
  ([`3fdd37a`](https://github.com/NickCrew/git-fence/-/commit/3fdd37ad64353fe3bfccaec920f9e18452b4d4fe))

### Documentation

- **roadmap**: Record candidate platform evidence
  ([`d7455e5`](https://github.com/NickCrew/git-fence/-/commit/d7455e52c0b4119ea2c628bb0f93f3f735b0e6fa))

- **roadmap**: Record exact macOS candidate evidence
  ([`4b7b009`](https://github.com/NickCrew/git-fence/-/commit/4b7b009b366f3cf881f7d19a5225724e4067d105))

- **roadmap**: Record WSL candidate validation
  ([`e0f768e`](https://github.com/NickCrew/git-fence/-/commit/e0f768ed9b4584d5192559cf20ad4f3b60534780))

### Features

- **cli**: Add diagnostics and shell completions
  ([`b6abbfa`](https://github.com/NickCrew/git-fence/-/commit/b6abbfacbf8aa160de00c74d5893e4e59fbec7b3))

- **preview**: Show exact isolated commit diff
  ([`6c42e06`](https://github.com/NickCrew/git-fence/-/commit/6c42e063639bd519a1fe96e0538a1373963852d3))

### Testing

- **cli**: Make generated checks portable on Windows
  ([`ac7f265`](https://github.com/NickCrew/git-fence/-/commit/ac7f2657b6213eb8ead5efd49dedfdf2662b9251))

- **preview**: Stabilize line endings on Windows
  ([`05d1a73`](https://github.com/NickCrew/git-fence/-/commit/05d1a73881ae9abb19980218e135f88e234b3d7f))


## v0.5.0 (2026-09-13)

### Bug Fixes

- **transaction**: Bound working-tree fingerprint
  ([`78f4e61`](https://github.com/NickCrew/git-fence/-/commit/78f4e612527e8125c8dc62188f3afdc197ac0527))

### Documentation

- **macos**: Record launch qualification
  ([`e9e0df4`](https://github.com/NickCrew/git-fence/-/commit/e9e0df4c574f9244945504be481b5a2d331f6628))

- **roadmap**: Prioritize guarded sync
  ([`5beb133`](https://github.com/NickCrew/git-fence/-/commit/5beb133de975fccb9c55e9ed1147fb1ed7e95cff))

- **windows**: Record native qualification
  ([`70a0e8d`](https://github.com/NickCrew/git-fence/-/commit/70a0e8dd2fa0460a32c686ef3b010e00d475f0a1))

- **wsl**: Record WSL1 qualification
  ([`869b987`](https://github.com/NickCrew/git-fence/-/commit/869b987e0e7329d2cda4a38038812b62ac31757d))

### Features

- **sync**: Add guarded fast-forward
  ([`c33793b`](https://github.com/NickCrew/git-fence/-/commit/c33793b3cdd2c19b80159232fb730569382db8ea))


## v0.4.1 (2026-09-13)

### Bug Fixes

- **release**: Skip non-release commits
  ([`e193090`](https://github.com/NickCrew/git-fence/-/commit/e1930900a619e06c44c91796c904cccfab5d7fbf))

### Documentation

- **brand**: Position guarded git
  ([`492b388`](https://github.com/NickCrew/git-fence/-/commit/492b3885a7a194e2f72cdee3e27e0b924d7c0b7e))

### Testing

- **release**: Pin positioning sentence
  ([`1334c63`](https://github.com/NickCrew/git-fence/-/commit/1334c63369e5ab6607183620550a1891e9d6ca56))


## v0.4.0 (2026-09-13)

### Bug Fixes

- **rebase**: Avoid update-refs cli flag
  ([`733c2af`](https://github.com/NickCrew/git-fence/-/commit/733c2afa1156c87b404f8e8157808b6863aca543))

- **release**: Publish usable install steps
  ([`fde1bfc`](https://github.com/NickCrew/git-fence/-/commit/fde1bfc862fe47873b12d82dc6b33188e09a2fef))

### Continuous Integration

- **release**: Gate target platforms
  ([`626ee1e`](https://github.com/NickCrew/git-fence/-/commit/626ee1e85ef1a47ee2f452244ad4f6e73cc650f3))

### Features

- **rebase**: Add guarded lifecycle
  ([`9253b41`](https://github.com/NickCrew/git-fence/-/commit/9253b419c705018fab09547e3e9ada2b2b6c4cb9))

### Testing

- **rebase**: Cover guarded lifecycle
  ([`f8baa5d`](https://github.com/NickCrew/git-fence/-/commit/f8baa5d1e6b31487119a56d6311003f77f5e1ef1))

- **release**: Guard launch contracts
  ([`5d779a0`](https://github.com/NickCrew/git-fence/-/commit/5d779a02844bfebeaa52f7b788a529fad515550a))


## v0.3.0 (2026-09-11)

### Documentation

- **changelog**: Add version-list insertion marker for semantic-release
  ([`19f5b0e`](https://github.com/NickCrew/git-fence/-/commit/19f5b0e99cba4d52dbb112f24530a6c25dfe27e5))

- **install**: Add standard pip method
  ([`2920305`](https://github.com/NickCrew/git-fence/-/commit/29203053f4c827cf618b8537ef4d76a443a5d82d))

### Features

- **release**: Attach built wheel and sdist as downloadable release assets
  ([`a76c46a`](https://github.com/NickCrew/git-fence/-/commit/a76c46ac51be9853f935dfc06703e9e3f23ffc50))


## Unreleased

- Add guarded, non-interactive rebase preview, start, continue, and confirmed abort
  operations with protected-branch and published-history checks.
- Harden push with destination-aware protected branch patterns and lease-only
  force behavior.
- Add guarded fetch and clean-tree, fast-forward-only merge commands.
- Add shared mutation preflight, consistent JSON and dry-run output, repository
  selection with `-C`, richer status diagnostics, and safer worktree removal.
- Replace mocked command coverage with real Git repository and bare-remote tests.
- Document the supported Python API and check its exported-symbol coverage.
- Generate the command reference from richer terminal-help metadata.
- Return structured stash and worktree collections in JSON output.
- Add public result typing contracts and Python 3.9 and Windows CI coverage.
- Document installation on macOS, WSL, and native Windows without placing registry
  credentials in commands or repository files.
- Verify installed Git dispatch, validate repository Markdown links, and pin the
  release engine used by CI.
- Keep generated usage stable across supported Python versions and fix native
  Windows patch transport and stale-lock recovery.
