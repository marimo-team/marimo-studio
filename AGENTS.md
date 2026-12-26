# AGENTS.md

Marimo Studio is a standalone host for custom notebook views. It stands in
front of a marimo host, serves marimo's
[host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host)
to each view under that view's grant, adds the overlay operations marimo
lacks, and keeps each view's source in a view project folder beside the
notebook. Studio imports nothing from marimo. It reaches marimo over HTTP
and server-sent events at `/api/marimo/v1`.

marimo owns the notebook, its document, the runtime, sessions, reactivity,
results, native output rendering, and the host protocol. Studio owns view
projects, builds, artifacts, the gateway with its grants, capabilities, and
overlays, renders, the page runtime, the Studio shell, export, and reader
serving.

## How Studio runs

- `marimo-studio open notebook.py` attaches to a running marimo host through
  its discovery record or starts `marimo edit --headless` with `--marimo`. It
  serves loopback origins picked by the operating system: the Studio origin
  (shell and workspace API), one origin per view (pages and narrowed host
  API, opened and closed as views come and go), and the host surface.
- Installed beside marimo, Studio also loads into `marimo edit` through
  marimo's ASGI server entry points (`_marimo_server`) and adds a dock beside
  the editor. When browsers reach marimo elsewhere than at a loopback root,
  such as through a proxy or below `--base-url`, Studio serves the shell and
  every view below `_studio/` on the editor's origin, under path tokens,
  behind marimo's own authentication (`_gateway/mounted.py`).
- `marimo-studio serve` starts one marimo host per reader on a private folder
  copy and serves every view on one public origin.
- Any workspace configuration can name a host by API URL and bearer token under
  `hosts.NAME`, and a source reads a notebook there with `attach`. Past
  `_upstream/discovery.py`, nothing asks where a host was found.
- `marimo-studio export` records a view from a private notebook run, or
  from a running notebook with `--attach`, under the view's grant into static
  files, or emits a Pyodide browser-host bundle when the notebook sets
  `runtime = "browser"`.

Studio reaches marimo through
[marimo-export](https://github.com/marimo-team/marimo-export)'s host client
(`marimo_export.host`). `StudioAdapter` in `_host/adapter.py` binds Studio's
overlay operations ahead of marimo-export's `MarimoAdapter`, and the browser
host runs marimo-export's read program. `packages/marimo-studio/pyproject.toml`
pins marimo-export 0.4, and the catalog in `pnpm-workspace.yaml` pins it with
the marimo release whose frontend and protocol packages the browser build uses.
Product code names no marimo version. See
[Architecture](development_docs/architecture.md) and
[Upstream relationship](development_docs/upstream.md).

## Durable boundaries

- **Forward, rewrite one for one, or drop.** The gateway never inserts or
  reorders events on a relayed stream, so upstream cursors stay valid and the
  gateway keeps no event log. State a client recovers after `reset` comes
  from a read operation.
- **Grants.** A view reaches only the operations its `view.toml`
  `capabilities` grant. The gateway rewrites every `operations` list to the
  grant, answers `501` for an operation it does not serve, then `403` for one
  the grant leaves out.
- **Emulation does not leak.** Runs the gateway starts for its own emulation
  carry request keys with a private per-process prefix, and the relay drops
  their events.
- **Opaque identities.** Compare ids, etags, cursors, revisions, and media
  ids for equality. Never parse them. Widget notification bodies pass through
  unchanged. The relay reads the ids in one to decide which pages receive it.
- **One owner per piece of state.** Upstream state belongs to the marimo
  host. View projects, builds, artifacts, manifests, and grants belong to
  Studio. Every connection, stream, process, lease, and task has an owner
  that releases it on every exit path and refuses acquisitions after close
  begins.
- **Explicit lifecycles.** Give an owner whose phase crosses an await, a
  timer, or a retry one state field with its transitions in one place, as
  `_Runtime.state` in `_upstream/process_per_reader.py` and the tagged
  lifecycles in `packages/presentation/src/cells/Lifecycle.ts` do. Do not
  encode a phase in extra flags. Verify such an owner with a state-machine
  test that drives several callers, as
  [Tests](development_docs/testing.md#property-and-state-machine-tests)
  describes.
- **Dependencies point inward.** Contracts and the host domain import
  nothing outward. Ports sit beside their consumer. Adapters implement
  ports. One composition root per runtime names adapters.
- **Probe, forward, emulate, omit.** Each capability forwards when the
  upstream host offers the operation, emulates when it can, and otherwise
  stays out of `operations`.
- **Zero legacy.** Replace a contract directly. Keep no aliases, shims,
  fallbacks, old config shapes, or old routes.

## Package map

| Package                                 | Owns                                                                           |
| --------------------------------------- | ------------------------------------------------------------------------------ |
| `packages/protocol`                     | The Studio contract in Effect: stable host API, overlays, workspace            |
| `protocols/`                            | Overlay specs, fixtures, and conformance tests                                 |
| `packages/marimo-studio`                | The Python package: gateway, upstream, capabilities, builds, CLI               |
| `packages/notebook`                     | Page ports (`Notebook`, `Widgets`, `OutputRenderer`), state, the stream client |
| `packages/hosts`                        | Transport layers: `Session`, `Browser` (Pyodide), `Snapshot`, `testing/Fake`   |
| `packages/outputs`                      | Output renderers: marimo's renderer, built unpatched, and a static one         |
| `packages/presentation`                 | The page runtime: result hosts, page API, the page's composition root          |
| `packages/studio`                       | The Studio shell on React and `@effect/atom-react`, plus the editor dock       |
| `packages/brand`                        | The logo, its colors, the tab icon, and the social image                       |
| `apps/browser`, `apps/e2e`, `apps/docs` | Browser build, Playwright suite, documentation site                            |
| `scripts`                               | Repository commands in Effect: setup, Python test profiles, packaging, release |

Inside `marimo_studio`, `_protocol` holds generated bindings and `_host`
depends on those bindings. Host consumers use ports. `_attach.py` finds or
starts a marimo host and composes its capabilities and renders, and
`_composition.py` (with `_marimo_server` for the editor extension) assembles
the gateway in front of it. Capabilities operate independently. `authoring.py`
holds the public Python workspace and view handles, sharing view operations
with the CLI and workspace API through `_views`. `_views.projections` works
over notebook and project records, and `_artifacts` owns publication and
retention. `view_providers` exposes the provider SDK, `_providers.host` runs
providers, and `_providers.builtin` contains the built-in implementations.
`packages/marimo-studio/scripts/check_architecture.py` enforces these boundaries in
`pnpm lint`, and Ruff bans imports from `marimo`. For TypeScript,
`eslint/no-restricted-imports` overrides in `vite.config.ts` confine adapters
to `packages/presentation/src/composition.ts` and
`packages/studio/src/main.tsx`.

## marimo releases

Studio works with any marimo that serves the host protocol, 0.26 or newer.
pnpm installs what the browser build takes from marimo: its published frontend,
and the protocol packages from the same release's Git tag. The catalog in
`pnpm-workspace.yaml` names that release, and nothing else does.
`packages/outputs/bundle/marimo.d.ts` lists every internal of marimo's frontend
that the output renderer uses. Add nothing there that a published API offers.

Live tests, `pnpm e2e`, and the documentation's example exports run marimo from
PyPI, at the release the build used or the one `MARIMO_VERSION` names. See
[Upstream relationship](development_docs/upstream.md).

## Commands

- Root `package.json` scripts are the entry points, and `pnpm run` lists
  them. `pnpm bootstrap` prepares pixi, uv, pnpm, the browser build, and
  Chromium.
- Run focused tests while working: `node scripts/test-python.ts -- <path>` or
  `pnpm --filter @marimo-studio/<package> test`. Run `pnpm check` after
  source changes.
- Run `node scripts/test-python.ts --profile live` for gateway, upstream,
  capability, render, `open`, `serve`, or export changes. CI runs it on Linux
  when a change touches Python contracts.
- Run `pnpm e2e` for browser, runtime, page, or shell changes,
  `pnpm package` for distribution changes, and `pnpm docs:build` with desktop
  and narrow inspection for public docs. Each builds the browser assets
  first.
- Run `pnpm protocol:generate` after changing `packages/protocol`.
  `pnpm lint` fails when `_protocol` is stale.
- `scripts/` holds one Effect command per file, with tests beside them:
  `check.ts`, `test-python.ts`, `tex-packages.ts`,
  `package.ts`, and `release.ts`. `node scripts/<command>.ts --help` lists
  each command's flags and subcommands. `version.ts` reads and sets the
  release version with Node.js builtins alone, because the release tooling
  runs it in a checkout without `node_modules`. Scripts that belong to one
  package live in that package's `scripts/` folder.

## Live acceptance

Run `marimo-studio open` against a marimo with `--marimo`, adding the packages
the notebook imports:

```console
uv run marimo-studio open examples/quadratic_program.py --headless --marimo \
  "uv run --no-project --with marimo --with clarabel --with cvxpy-base --with matplotlib --with numpy marimo"
```

`--headless` prints the Studio link instead of opening the browser, and `--json`
prints a link for each view as well. The operating system picks every port. Never pass a fixed port, because agents, worktrees, and the end-to-end
suite share this machine. Stop it with Ctrl+C. Test through the API, command,
file, stream, browser state, or package boundary that consumers use, and wait
on observable readiness instead of elapsed time.

## Canonical guidance

- [Contributor workflow](development_docs/README.md)
- [Architecture](development_docs/architecture.md)
- [Upstream relationship](development_docs/upstream.md)
- [Tests](development_docs/testing.md)
- [Frontend workflow](development_docs/frontend.md)
- [Documentation workflow](development_docs/documentation.md)
- [Release workflow](development_docs/releasing.md)
- [Agent view workflow](skills/marimo-studio/SKILL.md)
