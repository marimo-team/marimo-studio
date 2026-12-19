# Contributor workflow

[Set up the workspace](#install-the-workspace), [open an example](#run-an-example-notebook),
then [run the checks for your change](#check-a-change).

| Page                                       | Use it to                                                           |
| ------------------------------------------ | ------------------------------------------------------------------- |
| [Architecture](architecture.md)            | Find the package responsible for a feature and the state it manages |
| [Upstream relationship](upstream.md)       | Check which operations Studio implements and how to update marimo   |
| [Tests](testing.md)                        | Choose a test profile and the suite that protects a boundary        |
| [Frontend workflow](frontend.md)           | Change a TypeScript package, the build, or asset budgets            |
| [Documentation workflow](documentation.md) | Change the public documentation site                                |
| [Releasing](releasing.md)                  | Version, publish, and recover a release                             |

## External foundations

| Foundation                                                                                                                | Role in Studio                                                              |
| ------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| [marimo](https://docs.marimo.io/) and its [host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host) | Kernel execution, cell outputs, sessions, and the HTTP and event-stream API |
| [marimo-export](https://github.com/marimo-team/marimo-export)                                                             | Host client, recording format, and read program for values and exports      |
| [Effect](https://effect.website/)                                                                                         | Schemas, the HTTP API contract, streams, and services in TypeScript         |
| [uv](https://docs.astral.sh/uv/) and [PEP 723](https://peps.python.org/pep-0723/)                                         | Python environments and inline script dependencies stored in a notebook     |
| [pixi](https://pixi.prefix.dev/) and [conda-forge](https://conda-forge.org/)                                              | System tools such as [Quarto](https://quarto.org/), Tectonic, and Bun       |
| [Deno](https://docs.deno.com/)                                                                                            | The JavaScript toolchain of the React, Svelte, and Notebook Kit providers   |
| [ASGI](https://asgi.readthedocs.io/en/latest/)                                                                            | The interface between the gateway and the server that runs it               |
| [Pyodide](https://pyodide.org/)                                                                                           | Python compiled to WebAssembly, for the browser host                        |
| [Arrow IPC](https://arrow.apache.org/docs/format/Columnar.html#serialization-and-interprocess-communication-ipc)          | Columnar dataframe transfer from the kernel to page code                    |
| [Agent Plugins](https://github.com/peter-gy/agent-plugins)                                                                | Packages `skills/marimo-studio` for coding agents                           |

## Install the workspace

Install [uv](https://docs.astral.sh/uv/getting-started/installation/),
[Node.js](https://nodejs.org/) 26, and
[pixi](https://pixi.prefix.dev/latest/installation/). `engines` in
`package.json` names the Node.js major, and CI reads it from there. Node.js 26
ships without [Corepack](https://github.com/nodejs/corepack), which provides
the pnpm version pinned in `package.json`, so install it and enable pnpm:

```sh
npm install --global corepack  # Install the package manager launcher
corepack enable pnpm           # Use the pnpm version pinned by this repo
pnpm bootstrap                 # Prepare the workspace and browser assets
```

`pnpm bootstrap` installs the scripts package, which holds the repository's
[Effect](https://effect.website/) commands, then runs `node scripts/setup.ts`:

1. `pixi install --locked` for Quarto, Tectonic, and Bun from `pixi.lock`.
2. `node scripts/setup.ts upstream`, which fetches the pinned marimo commit
   into `.cache/marimo`, builds `@marimo-team/host-protocol` into `vendor/`,
   and installs marimo's frontend for the output renderer.
3. `uv sync --locked` to install the Python workspace.
4. `pnpm install --frozen-lockfile`, `pnpm build`, and Playwright Chromium
   installation.

Re-run `pnpm bootstrap` after `marimo` changes in `package.json`. Root
scripts warn when `node_modules` no longer matches `pnpm-lock.yaml`. Run
`pnpm install` then, or `pnpm bootstrap` when `marimo` changed. See
[Upstream relationship](upstream.md) for what reads the checkout and where
[marimo-export](https://github.com/marimo-team/marimo-export) comes from.

uv verifies TLS against its bundled root certificates. On a network whose proxy re-signs TLS, `uv lock`
and `uv sync` fail with `UnknownIssuer` until uv trusts the operating
system's certificate store:

```toml
# ~/.config/uv/uv.toml
system-certs = true
```

The `all` and `pixi` test profiles and `pnpm test:tear` run through
`pixi run`, and `pixi shell` opens a shell with Quarto, Tectonic, and Bun on
`PATH`.
`node scripts/tex-packages.ts` compiles the LaTeX starter and examples once
so Tectonic caches their TeX packages. Deno-backed providers use the
executable from the `deno` Python extra.

## Run an example notebook

```sh
notebook=examples/quadratic_program.py  # Notebook to open
requirements="$PWD/$notebook"           # Read packages from its script metadata

uv run marimo-studio open "$notebook" \
  --marimo "uv run --no-project --with-requirements '$requirements' marimo"
```

`uv` reads the notebook’s dependencies, including `marimo>=0.26.0`.
Studio connects to the host already serving the notebook or starts marimo.
It prints a Studio link and a link for each view. Let the operating system
choose free ports so several sessions can run at once. Press Ctrl+C to stop
Studio.

For scripts, `--json` returns the links and the discovery record path in a
single object.

## Check a change

| Change                                                      | Run                                                       |
| ----------------------------------------------------------- | --------------------------------------------------------- |
| Any source                                                  | Focused tests, then `pnpm check`                          |
| `packages/protocol`                                         | `pnpm protocol:generate`, then `pnpm check`               |
| Gateway, upstream, capabilities, renders, CLI host commands | `node scripts/test-python.ts --profile live`              |
| Page runtime, hosts, outputs, shell, served pages           | `pnpm e2e`                                                |
| Packaging, entry points, packaged assets                    | `pnpm package`                                            |
| Public docs                                                 | `pnpm docs:build`, then inspect desktop and narrow widths |

`pnpm run` lists the root scripts. `pnpm check` runs `lint` (formatting,
oxlint with the
[`@cloudflare/oxlint-config`](https://github.com/cloudflare/oxlint-config)
preset, ruff, Deno's formatter and linter for the provider sources, the
Python architecture check, actionlint, and `node scripts/protocol.ts check`),
`typecheck` (ty, pyrefly, basedpyright, `vp check`, the `typecheck` script of
each package, and marimo's `tsgo` for the renderer bundle), and `test`. The
TypeScript checks run through `effect-tsgo`, which adds the Effect diagnostics
that [Frontend workflow](frontend.md#effect-language-service) describes.
`scripts/check.ts` holds the lint and typecheck steps. `pnpm build`,
`pnpm e2e`, `pnpm docs:build`, and `pnpm package` build the browser assets
first, from the marimo checkout that `pnpm bootstrap` prepared.

## Continuous integration

| Workflow                              | Runs                                                                                                                                     |
| ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| CI (`ci.yml`)                         | Quality, Python profiles on Linux and Windows, live contracts, frontend tests, the browser suite in Chromium, package, installed package |
| Platform acceptance (`platforms.yml`) | Native, Deno, and pixi contracts and installed packages on macOS and Windows                                                             |
| GitHub Pages (`pages.yml`)            | Documentation contracts, the site build, and deployment from `main`                                                                      |

Each workflow starts with a `changes` job. `.github/actions/pr-validation`
selects the contracts a run validates from the paths `.github/filters.yml`
classifies, and a `main` push whose Git tree its pull request already
validated skips the CI jobs. Gate jobs fail when a job they cover fails:
`CI gate`, `Browser acceptance gate`, `Platform gate`, and
`Documentation gate` are the required checks. `Browser acceptance gate`
covers the browser suite in `ci.yml`.

`.github/actions/setup` installs Node.js and pnpm from `package.json`, the
scripts package, and uv. Jobs that build or test
the workspace also run `node scripts/setup.ts upstream`, with the marimo
checkout and vendored packages cached per revision and per the script that
prepares them, install every package, and sync the Python environment. The
browser suite skips that cache and prepares marimo from scratch. Jobs run the
root scripts contributors run, such as `pnpm lint`, `pnpm e2e`, and
`pnpm package`.

The browser suite keeps `playwright-results` for seven days when it fails.

## Authored and generated files

Edit source under `packages/`, `apps/`, `protocols/`, `docs/`,
`development_docs/`, `examples/`, `skills/`, and `scripts/`. These paths are
generated:

| Path                                                  | Written by                       | Tracked                     |
| ----------------------------------------------------- | -------------------------------- | --------------------------- |
| `packages/marimo-studio/src/marimo_studio/_protocol/` | `pnpm protocol:generate`         | Yes, checked by `pnpm lint` |
| `packages/marimo-studio/src/marimo_studio/_static/`   | `pnpm build`                     | No                          |
| `.cache/marimo`, `vendor/*` except `vendor/README.md` | `node scripts/setup.ts upstream` | No                          |
| `**/__marimo__/studio/*/*/.artifacts/`                | View builds                      | No                          |
| `**/studio/*/.owners/`                                | Loading a view catalog           | No, its own `.gitignore`    |

A view keeps its build state apart from its authored view project, by default
in marimo's output folder beside the notebook:

```text
examples/studio/quadratic_program/explainer/                         authored
examples/__marimo__/studio/quadratic_program/explainer/.artifacts/   generated
```

## Dependency updates

`renovate.json` extends the shared `marimo-team/.github` policy: grouped
non-major updates on Mondays, at most two open pull requests, no automerge.
Release-age gates are 14 days for npm and seven days otherwise, with
`@marimo-team/*`, `agent-plugins`, `marimo`, `marimo-export`, and
`marimo-studio` exempt. Major updates and minor updates of pre-1.0
dependencies wait for approval in the Dependency Dashboard. Move the marimo
pin by hand following
[Upstream relationship](upstream.md#move-to-another-release).

## Keep documentation paired with behavior

| Reader                                     | Source                           |
| ------------------------------------------ | -------------------------------- |
| Product user completing a task             | `docs/guide/`                    |
| User looking up an exact contract          | `docs/reference/`                |
| Contributor changing an owner or lifecycle | `development_docs/architecture/` |
| Contributor running a workflow             | `development_docs/`              |
| Coding agent authoring views               | `skills/marimo-studio/`          |
| Coding agent changing this repository      | `AGENTS.md`                      |
