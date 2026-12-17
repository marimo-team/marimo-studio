# Releasing Marimo Studio

An annotated `vX.Y.Z` tag on `main` starts the trusted PyPI publication
workflow, `release.yml`. The tag version must match
`packages/marimo-studio/pyproject.toml`. Between releases, every validated
`main` commit publishes a [preview build](#preview-builds), and each pull
request from this repository publishes a
[pull request preview](#pull-request-previews) of its head.

## Release unit

A release contains one coordinated compatibility unit:

- `marimo-studio` Python package and CLI, with the gateway that `open`,
  `serve`, and `view export` run
- `marimo_studio.view_provider` entry points
- Vanilla, React, Svelte, Notebook Kit, Quarto, Typst, and LaTeX provider
  implementations
- Provider analyzers and project starters
- Provider guides and the Marimo Studio
  [Agent Plugin](https://github.com/peter-gy/agent-plugins)
- Optional Deno dependency metadata
- Generated browser assets: the page runtime, the shell, marimo's output
  renderer, and the browser host's marimo wheel, all built from the pinned
  marimo commit
- Wheel and source distribution metadata needed to rebuild the same wheel
- Distribution checksums and GitHub build provenance

Provider info, packaged starters, module help, CLI catalogs, browser
assets, and public docs should describe the same release.

## Dependency identity

Define release-affecting version policy in its owning manifest or lockfile:

- uv range from `[tool.uv].required-version` in the root `pyproject.toml`
- The marimo commit in `marimo.revision` of the root `package.json`
- The marimo-export range in `packages/marimo-studio/pyproject.toml` and the
  catalog in `pnpm-workspace.yaml`
- Deno Python distribution and executable
- Quarto minimum version, `QUARTO_MIN_VERSION` in the Quarto provider and the
  `quarto` requirement in `pixi.toml`
- Tectonic minimum version, `TECTONIC_MIN_VERSION` in the LaTeX provider and
  the `tectonic` requirement in `pixi.toml`
- React and React DOM starter imports
- `@revealjs/react` and Reveal.js starter imports
- Svelte compiler
- Official Svelte Vite plugin
- Vite, TypeScript, and source analyzers
- Starter lockfiles

Review dependency and lockfile changes before adding them. Respect the machine
package-age policy and stop when an age gate rejects a release.

## Prepare the release

[RELEASING.md](../RELEASING.md) requests a release PR. `gh release-control`
prepares fresh `main` in a container and runs the `prepare` command that
`.release.json` names, `node scripts/version.ts set`, which sets the version in
`packages/marimo-studio/pyproject.toml` and `uv.lock` with `uv version`.
`scripts/version.ts` imports Node.js builtins alone, because the release
tooling runs it in a checkout without `node_modules`. Commit
`pnpm-lock.yaml` and view-project lockfiles with the changes that need them,
before the release.

Review the public communication surfaces as one change:

- Root `README.md`
- `packages/marimo-studio/README.md`
- Installation and compatibility commands under `docs/`
- Provider examples under `docs/`
- `skills/marimo-studio/SKILL.md`
- `.github/release-notes/vX.Y.Z.md`

Installation examples use `marimo-studio` or `marimo-studio[deno]` so they
resolve the current release. Keep compatibility claims, the marimo host
requirement, provider extras, and example commands aligned.

Run the release gates from the repository root:

```console
pnpm bootstrap
pnpm check
pnpm e2e
pnpm docs:build
pnpm package
```

The gates provide different evidence:

| Gate              | Release contract                                                                                                               |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `pnpm check`      | Formatting, static analysis, package tests, frontend tests, and provider checks pass                                           |
| `pnpm e2e`        | Cells, values, outputs, controls, renders, the shell, exports, recorded states, the browser host, and `serve` work in Chromium |
| `pnpm docs:build` | Public navigation, examples, and reference pages build                                                                         |
| `pnpm package`    | Browser assets, distributions, provider entry points, starters, optional extras, and installed commands verify                 |

The `live` job in `ci.yml` runs the live profile on Linux when Python
contracts change. Run `node scripts/test-python.ts --profile live` locally
before tagging a release or moving the marimo pin.

The `main` ruleset requires `CI gate`, `Platform gate`, and
`Documentation gate` for pull requests. A pull request can
merge while behind `main`, and `main` then validates the merged tree. Routine
merge actors follow the same required checks.

## Validate packaged providers

`pnpm package` builds the browser assets, then runs
`node scripts/package.ts build`, which builds the wheel and source
distribution with the locked, hashed build backend, rebuilds the wheel from
the source distribution, and requires the two wheels to be byte-identical.
It then runs `twine check` on all three and the archive tests in
`packages/marimo-studio/tests/distribution/test_archives.py`, which check both
distributions for:

- Metadata that matches `packages/marimo-studio/pyproject.toml`, including
  every dependency marker over the supported Pythons, platforms, and extras
- License files and Agent Plugin files identical to the checkout
- Unique archive paths
- Built-in starter files, analyzer sources, and render support files
  identical to the checkout
- Every browser file that the Vite manifests name, and `runtime.d.ts`

The command then runs `node scripts/package.ts verify dist`, which installs
the wheel into fresh isolated environments on the current platform and runs
one module of `packages/marimo-studio/tests/distribution` in each:

| Phase              | Environment                              | Module                       |
| ------------------ | ---------------------------------------- | ---------------------------- |
| Base installation  | The wheel                                | `test_installed.py`          |
| External provider  | The wheel and the fixture provider       | `test_external_provider.py`  |
| Deno installation  | The wheel with the `deno` extra          | `test_deno.py`               |
| Provider bootstrap | The wheel, with views saved under `deno` | `test_provider_bootstrap.py` |

CI builds an archive-validated `package-candidate` once, and its Linux consumer
validates every distribution change. Platform acceptance builds its own
candidate for the macOS and Windows consumers after merge. Each gate requires
its producer and every selected consumer to pass.

The installed environments verify:

- Package version, and the provider entry points and CLI script
- Agent Plugin files identical to the checkout, and discovery through
  `agent_plugins.locate()`
- Starter discovery and the default vanilla starter
- Vanilla view creation, publication, and static validation
- Separately packaged provider creation, build, and type checking
- Absence of the optional Deno runtime from the base installation
- React, Reveal.js, Svelte, and Observable Notebook Kit builds with the `deno`
  extra
- Saved React and external-provider views bootstrap their exact requirements
  from a base installation for view creation, status, source inspection,
  reading and writing, static validation, and production build

The standard Python suite owns the public import allowlist, `py.typed`, the
provider record field order, and the check that importing Studio starts no
runtime, because they hold for an editable install too.

Installed-wheel verification resolves `marimo-export` from PyPI within the
range `packages/marimo-studio/pyproject.toml` names. Provider bootstrap also
installs the wheel that `uv.lock` pins from its URL, to check that provider
environments keep a direct-URL marimo-export.

`pnpm build` ends with `node scripts/package.ts assets`, which checks the
browser build against the budgets in
[Frontend workflow](frontend.md#asset-budgets).

`pnpm package` writes `dist/SHA256SUMS` for the release wheel and source
distribution. The publish workflow attests those files against the tag commit
and attaches the distributions and checksum manifest to the GitHub release.

`node scripts/package.ts verify-published X.Y.Z` polls PyPI for the exact
package version with a minimal probe for up to three minutes. After the
version appears, it runs the base installation and Deno installation phases
against the published package.

Installed-wheel acceptance uses fresh isolated environments with cached
dependency downloads, and prints the elapsed time of each phase. Public PyPI
verification uses fresh environments and cold downloads to check registry
availability. Both retain the repository dependency-age policy.

## Validate the pinned marimo commit

The browser assets, the protocol models, and the live tests all come from
the commit in `marimo.revision`. Move it as an integration change before a
version bump, following
[Upstream relationship](upstream.md#move-to-another-release), and run the live profile,
`pnpm e2e`, and `pnpm package` on the new commit.

## Publishing configuration

Configure the [PyPI Trusted Publisher](https://docs.pypi.org/trusted-publishers/)
for owner `marimo-team`, repository `marimo-studio`, workflow `release.yml`,
and GitHub environment `pypi`. GitHub Pages uses GitHub Actions to deploy the
documentation at `https://marimo-team.github.io/marimo-studio/`.

Each publication job deploys to a repository environment whose deployment
policy limits the refs it accepts:

| Environment    | Job                     | Accepted refs |
| -------------- | ----------------------- | ------------- |
| `pypi`         | `release.yml` `pypi`    | `v*` tags     |
| `preview`      | `preview.yml` `preview` | `main`        |
| `github-pages` | `pages.yml` `deploy`    | `main`        |

PyPI matches the workflow file and environment name. The `pypi` tag policy
keeps a branch that edits `release.yml` from obtaining a PyPI token.

Repository visibility and security settings are managed independently of package
publication. Release jobs build from the locked sources alone, so they restore
no pnpm, uv, or marimo caches. `release-tag.yml` holds the release App key, so
it sets up Node.js and uv and installs nothing.

## Request and approve a release

Use the [release PR workflow](../RELEASING.md).
Add authored notes at `.github/release-notes/vX.Y.Z.md` to the generated PR.
The tagging workflow requires those notes and waits for CI, Platform acceptance, and GitHub Pages
on the exact merge commit. The App then creates the annotated tag that starts `release.yml`.

```mermaid
flowchart LR
    Tag[Annotated version tag] --> Validate[Validate tag and version]
    Validate --> Build[Build and inspect distributions]
    Build --> Attest[Attest wheel and source distribution]
    Attest --> Publish[Trusted publish to PyPI]
    Publish --> Verify[Fresh base and Deno-extra installs]
    Verify --> Release[GitHub release]
```

| Job                 | Responsibility                                                                                              | Evidence                                                 |
| ------------------- | ----------------------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `validate`          | Validate the tag form, the package version, and ancestry on `main` with the org's `validate-release` action | Release tag and version                                  |
| `build`             | Build the tagged commit and verify its distribution contents                                                | Wheel and source distribution artifact                   |
| `attest`            | Bind distribution digests to the release workflow and commit                                                | GitHub build provenance                                  |
| `pypi`              | Publish both artifacts through PyPI Trusted Publishing                                                      | Immutable public package version                         |
| `installed-release` | Install the exact base package and Deno extra                                                               | Imports, providers, starters, builds, and assets succeed |
| `github-release`    | Publish the authored notes and the distributions with their checksums                                       | Release page tied to the published tag                   |

## Verify the public package

Public verification should use the real PyPI index and a fresh isolated
environment. Check the base package first, then the Deno extra.

Representative commands:

```sh
uvx marimo-studio --version         # Confirm the published version
uvx marimo-studio doctor --json     # Check provider availability
uvx marimo-studio starters --json   # List the installed starters
```

Use an isolated `uv run --with "marimo-studio[deno]==X.Y.Z"` environment for
React, Svelte, and Notebook Kit availability and build checks. Replace `X.Y.Z` with the
release version being verified.

The public workflow should create a temporary notebook and views, build their
artifacts, inspect the provider catalog, and confirm packaged runtime assets.

## Recover a failed publication

Inspect the first failed job and preserve evidence from that boundary.

| First failed job                        | Response                                                                                                                           |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `resolve`                               | Wait for the required workflow results, then rerun the workflow. Fix a tag, version, or notes mismatch with a new release version  |
| `build`                                 | Correct source or packaging inputs, bump the version when needed, and publish from a new validated commit                          |
| `attest`                                | Rerun failed jobs once [Sigstore](https://status.sigstore.dev/) is healthy. Rerun all jobs after `dist` expires in a day           |
| `pypi` before PyPI accepted the version | Resolve the trusted-publishing or service problem, then rerun the workflow                                                         |
| `installed-release`                     | Inspect the installed provider, starter, extra, or asset failure and prepare a patch release when the public artifact is defective |
| `release-notes`                         | Rerun after public package verification succeeds                                                                                   |

PyPI versions are immutable. After publication, preserve that artifact and
prepare a new patch version for a code or package-content correction.

## Preview builds

Every `main` commit whose CI, Platform acceptance, and GitHub Pages
workflows pass publishes a wheel to the
[`preview` release](https://github.com/marimo-team/marimo-studio/releases/tag/preview).
Its notes show the install command for the newest wheel. Each wheel installs
by its URL:

```sh
repo=marimo-team/marimo-studio                    # Repository hosting the preview
wheel=marimo_studio-0.2.4.dev14-py3-none-any.whl  # Name from the release

uv tool install "marimo-studio @ https://github.com/$repo/releases/download/preview/$wheel"
```

`preview.yml` starts each time one of the three workflows completes for a
`main` push. The completion that finds all three successful for the commit
builds the wheel. Earlier completions report which workflow is still pending
and stop. A `workflow_run` job runs for the commit `main` points at when it
starts, and the attestation names that commit, so a commit that `main` has
already moved past leaves the preview to its successor.

| Job       | Responsibility                                                                                                                                         |
| --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `resolve` | Derive the version with `node scripts/release.ts preview-version` and confirm the workflow results                                                     |
| `build`   | Stamp the version, then run `pnpm package` with the release gates                                                                                      |
| `attest`  | Attest the wheel with the same build provenance as a release                                                                                           |
| `preview` | Run `node scripts/release.ts publish-preview` in the `preview` environment to upload the wheel, refresh the notes, announce it, and prune older wheels |

A preview version bumps the patch of the previous `vX.Y.Z` tag and appends
`.devN`, where `N` counts commits since that tag. Commits after `v0.2.3`,
including the commit later tagged `v0.2.4`, publish `0.2.4.devN`, which sorts
below `0.2.4`.

`node scripts/release.ts publish-preview` rewrites the release notes when its wheel is the
newest, so a commit whose checks finish late leaves the notes on the newest
build. It writes the install command into the merged pull request's preview
comment and keeps the newest 30 wheels from `main`.

### Pull request previews

A pull request from this repository publishes its head to the same `preview`
release once its `CI gate` and `Browser acceptance gate` pass, so reviewers
install the change before it merges:

| Job (`ci.yml`) | Responsibility                                                                                                          |
| -------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `package`      | Stamp `X.Y.Za<pull>.dev<run>` from `node scripts/release.ts preview-version --pull-request --run`, then build the wheel |
| `pr-preview`   | Run `node scripts/release.ts publish-preview --pull-request` to upload the wheel and write the pull request's comment   |

`<pull>` is the pull request number and `<run>` the CI run number, so
`0.2.4a243.dev17` sorts below `0.2.4` and apart from the `0.2.4.devN` builds
of `main`. One comment on the pull request carries the install command. Each
push replaces the wheel and edits that comment. A run for a head the pull
request has moved past, or one older than a published run of the same pull
request, publishes nothing. Pull request wheels leave the release notes and
the 30 wheels kept from `main` alone.

`pr-preview` publishes with the workflow's `GITHUB_TOKEN` and no environment,
because the `preview` environment accepts `main` alone. Pull requests from
forks build and test without publishing.

`pr-preview.yml` expires the preview when the pull request closes:
`node scripts/release.ts expire-preview` deletes its wheels and marks the
comment expired. It runs on `pull_request_target`, so the base branch defines
the workflow, and it runs the default branch's copy of the script, so the pull
request cannot keep its preview alive. A pull request merged into
`main` keeps its comment, and the `main` build of its merge commit rewrites
the comment to that build and removes the pull request's wheels.

The `preview` tag stays on the commit that created the release because the
tag ruleset blocks tag updates. Download URLs depend on the tag name, and each
wheel's attestation records its source commit:

```sh
wheel=marimo_studio-0.2.4.dev14-py3-none-any.whl  # Downloaded wheel
repo=marimo-team/marimo-studio                    # Expected publisher

gh attestation verify "$wheel" \
  -R "$repo"
```
