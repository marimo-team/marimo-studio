# Contributor guide

Marimo Studio lets one Marimo notebook back several custom web views.
The authoring workspace keeps the notebook, provider-discovered source, build
state, and live preview together. Start a change with the behavior users rely
on, update its semantic owner, and test that behavior through the working
product.

## Understand the product boundary

Marimo owns notebook execution, the reactive graph, sessions, authentication,
WebSockets, virtual files, native routes, output renderers, controls, and
widgets. Studio owns named view projects, provider discovery, artifact
publication, notebook projections, the authoring workspace, runtime selection,
agent evidence, and static packaging.

Read [Architecture](architecture.md) before a change crosses an ownership
boundary. The detailed maps connect each subsystem to the feature that pays
for its complexity.

Use the [canonical ownership map](architecture.md#ownership) to select the
package that owns a policy or mutable resource.

| Change area                                                                 | Architecture map                                                               |
| --------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Workspace configuration, `view.toml`, or project transactions               | [Product and workspace](architecture/product-and-workspace.md)                 |
| Revisions, generations, sessions, readiness, or mutation admission          | [Identities and state](architecture/identities-and-state.md)                   |
| View creation, source documents, inspection, builds, removal, or revisions  | [Product and workspace](architecture/product-and-workspace.md)                 |
| Provider descriptors, starters, inspection, builds, or artifact storage     | [View providers and artifacts](architecture/view-providers-and-artifacts.md)   |
| Target Python selection, provider dependencies, or CLI environment re-entry | [Provider environments](architecture/provider-environments.md)                 |
| Notebook symbols, artifact sites, mounted instances, or ownership           | [Symbolic projections](architecture/symbolic-projections.md)                   |
| Marimo routes, sessions, saves, kernels, private APIs, or upgrades          | [Marimo integration](architecture/marimo-integration.md)                       |
| Server routing, authentication, capabilities, or browser isolation          | [Server routing and security](architecture/server-routing-and-security.md)     |
| Browser protocol, runtimes, Source, layout, or presentation lifecycle       | [Browser runtime and authoring](architecture/browser-runtime-and-authoring.md) |
| Error codes, HTTP translation, CLI diagnostics, or validation issues        | [Errors and diagnostics](architecture/errors-and-diagnostics.md)               |
| Agents, CLI validation, export, E2E, or packaging                           | [Agents and delivery](architecture/agents-and-delivery.md)                     |

Use [Frontend workspace](frontend.md) for package commands and browser source
workflow. Use [Documentation delivery](documentation.md) for VitePress, public
examples, and rendered validation. Use [Releasing](releasing.md) for
versioning, publication, and recovery.

## External foundations

These upstream systems define contracts that Studio integrates:

| Foundation                                                                                                                                                            | Role in Studio                                                                               |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| [Marimo](https://docs.marimo.io/)                                                                                                                                     | Reactive notebook execution, sessions, native rendering, authentication, and the editor host |
| [Marimo code mode](https://docs.marimo.io/guides/editor_features/tools/#code-mode)                                                                                    | Coding-agent execution inside the live notebook kernel                                       |
| [Agent Skills](https://agentskills.io/) and [Agent Plugins](https://github.com/peter-gy/agent-plugins)                                                                | Portable agent instructions and their packaged resources                                     |
| [uv](https://docs.astral.sh/uv/) and [PEP 723](https://peps.python.org/pep-0723/)                                                                                     | Python environment selection and dependencies stored in a script                             |
| [pixi](https://pixi.prefix.dev/) and [conda-forge](https://conda-forge.org/)                                                                                          | System tools such as Quarto, and pixi workspaces that own a notebook's environment           |
| [Deno](https://docs.deno.com/)                                                                                                                                        | Pinned JavaScript and TypeScript toolchain for built-in framework providers                  |
| [ASGI](https://asgi.readthedocs.io/en/latest/)                                                                                                                        | Interface between Studio's asynchronous Python application and a server                      |
| [WebAssembly](https://webassembly.org/) and [Pyodide](https://pyodide.org/)                                                                                           | Browser-side notebook execution                                                              |
| [Arrow IPC](https://arrow.apache.org/docs/format/Columnar.html#serialization-and-interprocess-communication-ipc) and [Flechette](https://github.com/uwdata/flechette) | Columnar dataframe transfer from Python to browser code                                      |
| [VitePress](https://vitepress.dev/)                                                                                                                                   | Public documentation site generator                                                          |

The architecture pages name the exact adapter, owner, and lifecycle boundary
for each integration.

## Install the workspace

Install [uv](https://docs.astral.sh/uv/getting-started/installation/),
[Node.js](https://nodejs.org/) 24.15 or newer, and
[pixi](https://pixi.prefix.dev/latest/installation/), then the locked
environments. Node.js 25 and newer ship without Corepack, so install it there
first with `npm install --global corepack`:

```console
corepack enable pnpm
make setup
```

`corepack enable pnpm` lets Node.js provide the pnpm version that
`package.json` pins.

`make setup` installs the pixi environment of system tools, the Python and
[pnpm](https://pnpm.io/) JavaScript workspaces, prepares the pinned Marimo
frontend source, builds Studio's browser assets, and installs Chromium and
WebKit for browser acceptance tests. It also prepares the pinned Pyodide test payload in
`apps/e2e/.cache/pyodide`. Python tooling runs through `uv`. Browser and
documentation tooling runs through the pnpm workspace, where
[Vite Plus](https://viteplus.dev/guide) owns formatting, linting, TypeScript
checks, tests, builds, and task execution.

pixi installs the system tools from conda-forge that neither uv nor pnpm
provide, locked in `pixi.lock`. It provides Quarto for the Quarto provider and
Tectonic for the LaTeX provider. Commands that need them run through
`pixi run`, which activates the environment. `make e2e` does this for the
provider browser suite, and `./scripts/python-test.sh` does it for the `all`
and `pixi` profiles. Run `pixi shell` to use the tools in an interactive shell.

Tectonic downloads the TeX packages a document uses on its first compile and
keeps them in its cache. `./scripts/fetch-tex-packages.sh` compiles the LaTeX
starter and example views once without a time limit. The `all` and `pixi`
test profiles, `make docs-examples`, and the CI jobs that compile LaTeX run it
first.

Deno-backed providers use the exact executable supplied by the Python package
extra. Their frontend dependency versions and lockfiles belong to the view
project or packaged starter that consumes them.

### Update marimo-export

The Python dependency range lives in `packages/marimo-studio/pyproject.toml`.
Its upper bound stops below the next marimo-export minor release, because a
pre-1.0 minor release can change the prepared-export contracts Studio reads.
The `@marimo-team/marimo-export` npm pin lives in the `pnpm-workspace.yaml`
catalog. Coordinated releases select the same published version for both.
The root uv configuration and pnpm workspace exempt those packages from the
release-age delay so a coordinated release can be tested immediately.

For a release update, update the Python range and npm pin, then
refresh `uv.lock` and `pnpm-lock.yaml` together. Review the selected sources,
hashes, and integrity values before running
`make check`, `make package`, and `make e2e`.

The lockfiles resolve the packages from PyPI and npm. `uv sync --locked` and
`pnpm install --frozen-lockfile` install those registry artifacts. Verify the
coordinated release before updating the requirements so both runtimes consume the same
published contracts.

### Dependency automation

`renovate.json` extends the shared `marimo-team/.github` policy. Routine
non-major updates remain grouped and run on Mondays from 00:00 to 05:00 UTC.
Digest pins and lockfile maintenance retain the shared monthly schedule.
Renovate may open at most two ordinary dependency PRs at once, create one per
hour, and update existing branches only within their schedules. Updates need
maintainer review; automerge is disabled. Security vulnerability PRs can bypass
Renovate's normal schedules and PR limits.

The release-age gates match the installers: 14 days for npm and seven days for
other dependencies, including Python and pixi. The existing `@marimo-team/*`
npm and named uv exemptions remain exempt. Releases still inside the age gate
wait in the Dependency Dashboard instead of opening PRs.

Major upgrades, minor upgrades of pre-1.0 dependencies, and Marimo compatibility
updates require approval in the Dependency Dashboard before Renovate creates
a branch. Review Marimo updates against the pinned frontend source and private
adapters. Keep the Python and browser marimo-export versions coordinated as
described above. The development `.python-version` stays manually maintained
within the supported Python range.

## Work in one owning slice

Use the smallest loop that proves the changed contract:

| Owner                                            | Focused loop                                                |
| ------------------------------------------------ | ----------------------------------------------------------- |
| Python workspace, provider, artifact, or service | `uv run pytest packages/marimo-studio/tests/<test-file>.py` |
| Complete Python profile for the current platform | `make python-test`                                          |
| Frontend workspace                               | `make frontend-test`                                        |
| Protocol                                         | `pnpm --filter @marimo-studio/protocol test`                |
| Runtime SPI                                      | `pnpm --filter @marimo-studio/runtime test`                 |
| Presentation document                            | `pnpm --filter @marimo-studio/presentation test`            |
| Studio workspace                                 | `pnpm --filter @marimo-studio/studio test`                  |
| Marimo frontend facade                           | `pnpm --filter @marimo-studio/marimo-frontend test`         |
| Documentation                                    | `make docs-build`                                           |

Keep tests with the owner of the contract. Add a browser acceptance case under
`apps/e2e` when the result crosses a provider build, native editor, kernel,
filesystem, session, worker, artifact document, or preview.

## Change a boundary deliberately

1. State the user-visible result and the identity or state that must survive.
2. Find the semantic owner in the architecture maps.
3. Add local behavior to that owner.
4. Cross packages with a protocol record, runtime interface, feature port, or
   closeable handle.
5. Cross framework syntax through `ViewProvider.inspect()` and
   `ViewProvider.build()`.
6. Cross private Marimo behavior through the owning feature port,
   `_composition.py`, and one `_compat` or `packages/marimo-frontend` adapter.
7. Update producer, consumer, diagnostic, and contract tests together when a
   boundary shape changes.
8. Add live acceptance when the promise depends on lifecycle ordering or
   several files, documents, processes, or runtime instances.

Studio source follows these dependency directions:

```text
Python policy -> Studio ports -> _compat adapters -> Marimo
              -> ViewProvider -> view_providers._builtin
              -> artifact store

Studio prepared state space -> public marimo-export Python SDK

apps/browser -> presentation -> runtime -> protocol
             -> studio -----------------> protocol
             -> marimo-export prepared browser API
presentation -> marimo-frontend --------> Marimo frontend

Studio app -> features -> shared
```

## Trace view work

A view change crosses these contracts:

```text
view.toml
  -> ViewProject
  -> ViewProvider.inspect()
  -> ProjectInspection
  -> immutable input snapshot
  -> project revision
  -> ViewProvider.build()
  -> staging candidate
  -> Studio artifact validation
  -> immutable ViewArtifact
  -> ArtifactLease
  -> PresentationSnapshot
```

Provider inspection returns Source documents, build inputs, projection sites,
diagnostics, and the renders a view declares with the results each reads. Core
enumerates the build inputs for revisions, snapshots, and watching. A document
can be visible in Source while remaining read-only. A binary asset can affect a
build while staying outside the text editor.

## Trace symbolic projection work

Projection changes cross a second path:

```text
provider source
  -> ProjectionSite
  -> ArtifactSite and snapshot instrumentation
  -> mounted ProjectionRequest
  -> NotebookSymbolGraph resolution
  -> runtime cell binding
  -> mounted result
```

Keep source declarations separate from mounted instances. One JSX `map` or
Svelte `each` declaration can mount several hosts, change targets, and release them
independently.

## Finish at the consumer boundary

Run the repository gate:

```console
make check
```

Add the matching boundary checks:

| Change                                                                            | Additional check                                             |
| --------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| Browser package, protocol, runtime, or Marimo frontend adapter                    | `make build`                                                 |
| Provider entry point, starter resource, or Deno build                             | Provider contract tests and `make package`                   |
| Session, frame, source, projection, control, query, view, or responsive lifecycle | `make e2e`                                                   |
| Generated browser assets or distribution contents                                 | `make package`                                               |
| Public documentation                                                              | `make docs-build` and rendered desktop and narrow inspection |

`make test` runs the complete Python profile for the current platform and the
frontend package tests. `make check` adds formatting, linting, architecture,
provider-source, and type checks. Its shell-script lint runs
[ShellCheck](https://www.shellcheck.net/) from `PATH`, for example after
`pixi global install shellcheck`. `make docs-build` owns public example exports
and VitePress verification. Live browser acceptance remains the evidence for
cross-document behavior.

Documentation exports reuse prepared states in
`apps/docs/.vitepress/cache/export-repository`. Each browser worker owns a
temporary export repository for its full fixture lifetime.

`make typecheck` runs ty, Pyrefly, basedpyright, and the TypeScript checks.
Basedpyright analyzes the distributed package against Python 3.10 and analyzes
tests and contributor scripts against Python 3.11. Error diagnostics fail the
type-check gate.

### Serve a notebook for live acceptance

Serve a notebook in the Studio editor with the checkout's Studio and system
tools:

```console
make serve NOTEBOOK=examples/athletes.py ARGS=--sandbox
```

The target builds the browser assets, then runs `marimo edit` through
[Portless](https://portless.sh/), which assigns the server an available port
and routes `https://athletes.marimo-studio.localhost/` to it. The notebook's
stem names the URL, and a linked Git worktree adds its branch as a prefix, so
servers for different notebooks and worktrees run side by side. `ARGS` passes
options to `marimo edit`, such as `--sandbox` for a notebook whose PEP 723
dependencies the workspace environment lacks. Open the URL that the target
prints, or list running servers with `pnpm exec portless list`.

Start every manual or agent-driven server this way, and leave `--port` to
Portless. A fixed port collides with the end-to-end suite, other worktrees, and
other agents on the same machine. The end-to-end suite allocates its own
ephemeral ports per worker. Without a terminal, such as from a coding agent,
the target reuses a proxy already listening on port 443 or starts one on port
1355, and the printed URL includes `:1355`, as for
[`make docs-serve`](documentation.md).

### Validation stages

Pull requests run the Linux contracts that cover most regressions. The macOS and
Windows contracts and the complete documentation site run after merge, on
`main`:

| Stage        | Workflow            | Contracts                                                                                                                           |
| ------------ | ------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Pull request | CI                  | Quality, Python on Linux, supported Python on Linux and Windows, Linux native, Deno, Quarto, and LaTeX contracts, frontend, package |
| Pull request | Browser acceptance  | Linux browser shards, provider and installed-package browser contracts, Windows process unit contracts                              |
| Pull request | GitHub Pages        | Documentation contracts, and an export of three example views when product code changes                                             |
| After merge  | Platform acceptance | macOS and Windows native and Deno contracts, Windows Quarto and LaTeX contracts, installed package, and Windows browser suites      |
| After merge  | GitHub Pages        | Every example family in parallel, then the assembled site and its deployment                                                        |

A pull request runs the after-merge stage itself in three cases:

- It changes a path in the `platform_sensitive` filter, such as process,
  filesystem, provider-host, or Deno runtime code, a lockfile, or a workflow.
  Platform acceptance then runs the contracts that its changes select. A change
  to Platform acceptance itself selects every platform contract.
- Platform acceptance last failed on the pull request's base. The pull request
  then runs every platform contract, so a fix proves itself on every platform.
- It changes the documentation site or its examples. GitHub Pages then builds
  the complete site.

`.github/filters.yml` owns the path selection. Required checks for merging are
`CI gate`, `Browser acceptance gate`, `Platform gate`, and `Documentation gate`.
A red after-merge run on `main` is fixed forward with a pull request.

### Inspect CI evidence

The CI, Browser acceptance, Platform acceptance, and GitHub Pages workflows
retain results for seven days:

| Artifact                          | Evidence                                                                   |
| --------------------------------- | -------------------------------------------------------------------------- |
| `python-<profile>-<version>-<os>` | JUnit test results, with the longest cases also printed in the job log     |
| `frontend-test-timings`           | Package test output, including Vitest phase timings                        |
| `installed-verification-<os>`     | Elapsed time and exit status for each installed-package phase              |
| `browser-report`                  | Merged Playwright results across the selected Linux suites                 |
| `windows-browser-report`          | Merged Playwright results across the selected Windows suites               |
| `documentation-example-timings-*` | Export command arguments, duration, and exit status for one example family |

Browser acceptance builds one browser artifact and package candidate, then
passes them and the pinned Pyodide test payload to the selected source and
installed-package consumers. Each
consumer owns its notebook workspaces and processes. The aggregate gate checks
artifact production, consumers, and report merging.

`make e2e` refreshes the Pyodide payload from the prepared Marimo dependency.
For focused Playwright commands after a dependency update, run
`make _prepare-browser-tests` first. The consumer validates the payload version
and integrity before routing browser requests to its runtime files.

Compare setup time, test time, queue time, and total runner time separately when
tuning workers or shards. Use the same selected contracts and record the source
commit and cache state. The release guide defines
[validation selection and reuse](releasing.md#verify-the-exact-release-commit).

## Keep authored and generated files distinct

Edit repository source under `packages/`, `apps/`, `docs/`,
`development_docs/`, `examples/`, and `skills/`.

`make build` validates the prepared Marimo frontend and writes packaged browser
assets to:

```text
packages/marimo-studio/src/marimo_studio/_static/browser/
```

The prepared Marimo checkout lives under
`packages/marimo-frontend/.cache/`. Both paths are generated and remain
untracked.

`make lint`, `make typecheck`, `make frontend-test`, and `make build` validate
the prepared checkout without changing it. Run `make setup` when readiness
validation reports stale metadata, missing dependencies, or a mismatched
checkout.

By default, a user view keeps its build and publication state in marimo's
output directory, apart from its authored project:

```text
examples/studio/<notebook>/<view>/                    authored
examples/__marimo__/studio/<notebook>/<view>/.artifacts/   generated
```

Studio writes staging candidates, immutable revisions, and profile receipts
there, and each `.artifacts/` ignores itself in Git.
Source-controlled examples keep the manifest, authored files, provider
configuration, and dependency locks. The E2E `lazy` fixture keeps the Studio 0.3.0
layout under `__marimo__/studio/` so the browser suite also opens an existing
catalog.

Browser acceptance fixtures begin with `view.toml` and provider source. The E2E
fixture setup builds their artifacts in an isolated workspace so the browser
suite proves a cold publication path.

## Keep documentation paired with behavior

Update the surface that owns the reader's question:

| Reader                                      | Source                                                                             |
| ------------------------------------------- | ---------------------------------------------------------------------------------- |
| Product user completing a task              | `docs/guide/`                                                                      |
| User looking up an exact contract           | `docs/reference/`                                                                  |
| Contributor changing ownership or lifecycle | `development_docs/architecture/`                                                   |
| Contributor running a package workflow      | `development_docs/README.md`, `frontend.md`, `documentation.md`, or `releasing.md` |
| Coding agent following the authoring loop   | `skills/marimo-studio/` and the public agent guide                                 |

Public docs explain the capability and user consequence. Development docs
explain owners, invariants, lifecycle, and validation.
