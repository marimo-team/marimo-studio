# Upstream relationship

marimo does not serve value reads, media
handles, widget operations, or Lens reads yet. Studio serves them as experimental features
specified in [`protocols/studio/`](../protocols/studio/README.md), using a
probe, forward, emulate, omit rule: each capability forwards when the upstream
host offers the operation, emulates through
[marimo-export](https://github.com/marimo-team/marimo-export)'s host client
when it can, and stays out of `operations` otherwise. This page explains how
`StudioAdapter` and `MarimoAdapter` split the work, how to delete emulation
once marimo ships an operation, and how to move or retire the upstream pins.

## Which drivers serve the experimental features

`marimo_export.host.HostClient` binds one driver per capability slot for each
notebook, from the adapters it holds and its built-in `MarimoAdapter`. Studio
constructs every client with `StudioAdapter` from `_host/adapter.py`, at
priority 10, ahead of `MarimoAdapter`:

| Slot     | `StudioAdapter`, when the notebook permits Studio's operation                                                                    | `MarimoAdapter`, over a plain marimo host                                                                                                                                                                                    |
| -------- | -------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `values` | `StudioValueReader` reads by value name through `studio.value.read` and fetches handles from the media route                     | `PythonScratchValueReader` runs marimo-export's read program through `runtime.execute`, in base64 slices that each recheck the variable's revision and the value's digest                                                    |
| `inputs` | `MarimoWidgetDriver` over `StudioWidgetChannel`, which reads through `studio.widget.read` and sends through `studio.widget.send` | `MarimoWidgetDriver` over `MarimoWidgetChannel`, which drives marimo's editor routes through a kiosk session, with the access token of a host `open_host` started, and keeps a receipt per `Idempotency-Key` for 300 seconds |

`read_backend` in `_host/adapter.py` selects the operation for value and
Lens reads. A native operation takes precedence. If the notebook denies
it, Studio refuses the read. Python emulation requires permission for
`runtime.execute` and a marimo host: one whose discovery record names it
`marimo`, or a configured host, which has no record, while its runtime reports
a `marimo_version`. A record with another name rules emulation out, because its
runtime's version can describe another engine. `MarimoAdapter` applies the same
rule. The notebook's operations and the view's grant authorize each request.

`StudioValueReader` sends no code: `studio.value.read` takes a value name.
It declares no transform languages and the `pointer` feature, and reads by the
selector its variable and pointer spell. `ClientWidgets` chooses between the
two widget channels by the same grants. An export resolves the same drivers
and narrows them to the view's grant in `_delivery/view_host.py`. The scratch
runs carry request keys from Studio's `new_key`, so the relay drops their
events. When marimo serves one of these features, a driver over its
operation replaces the native one and Studio changes nothing below its
routes.

## What Studio adds in front of the client

| Layer                                                                                                                                                                                                                                                                                                 | Where                                                                                                                | Then                                                                                                                                                                         |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Value reads under a view's grant, held behind view-scoped media                                                                                                                                                                                                                                       | `_capabilities/values/{client,routes}.py`, `_capabilities/media/{held,routes}.py`, `_host/media.py`                  | Stays. A handle answers only on the surface and notebook that read it                                                                                                        |
| Widget routes under a view's grant                                                                                                                                                                                                                                                                    | `_capabilities/widgets/{client,routes}.py`                                                                           | Stays                                                                                                                                                                        |
| The notebook's Lens dock, read by running `marimo_lens.notebook_lens()` as scratch code                                                                                                                                                                                                               | `_capabilities/lens/{client,routes}.py`                                                                              | A host route that answers the runtime's Lens display. The `lens` capability forwards it                                                                                      |
| Studio's emulated reads, marimo-export's value reads and the Lens read, run as scratch code. marimo's editor files an execution without a cell under its scratchpad (`useNotebookSession.tsx`, `onExecution`), so the scratchpad panel of an editor open on the same notebook can show Studio's reads | `marimo_export.host` (`read_value`), `_capabilities/lens/client.py`                                                  | Value, widget, and Lens reads served by marimo's host protocol, or an editor that leaves out executions other clients start. Studio's reads then stay out of the scratchpad  |
| Files that outputs reference, read through marimo's `/@file/`                                                                                                                                                                                                                                         | `_capabilities/media/client.py` (`ClientFiles`)                                                                      | A host protocol route for those files. The view's `/@file/` path forwards it, and the path needs only the bearer token                                                       |
| Widget messages rewritten from marimo's internal `marimo` events                                                                                                                                                                                                                                      | `_gateway/protocol/frames.py`, `packages/hosts/src/internal/browser/access.ts`                                       | Widget message events on marimo's notebook stream. The relay forwards them unchanged. Delete the rewrite and the `marimo` kind handling in `_gateway/protocol/forwarding.py` |
| The access token for editor routes                                                                                                                                                                                                                                                                    | `HostClient.editor_access` in `_composition.py`                                                                      | The widget and output file features above. A managed host needs only the bearer token. The gateway serves output files with bearer credentials                               |
| The access token of marimo's editor when Studio runs inside marimo's server, read from marimo's internal `app.state.session_manager.auth_token`. `marimo edit --no-token` keeps no token, so views in that editor show their controls read-only                                                       | `_marimo_server/server.py` (`editor_access_token`)                                                                   | Widget and output file operations on marimo's host. Delete `editor_access_token`, and the extension connects with the record's bearer token                                  |
| Whether marimo's server serves its editor, read from marimo's internal `app.state.session_manager.mode`, since marimo loads the extension under `marimo run` too                                                                                                                                      | `_marimo_server/server.py` (`editor`)                                                                                | Extension entry points that marimo loads only for its editor, or a public session mode. Delete the mode read in `editor`                                                     |
| One managed host per reader on a private copy of the folder                                                                                                                                                                                                                                           | `_upstream/process_per_reader.py`                                                                                    | Per-client notebooks in marimo. `ReaderNotebooks` gets an adapter over that feature                                                                                          |
| Value reads in the browser host                                                                                                                                                                                                                                                                       | `packages/hosts/src/internal/browser/values.ts`, with marimo-export's read program from `@marimo-team/marimo-export` | marimo's in-browser host serving value reads. Delete `values.ts`                                                                                                             |
| The browser host's worker driving marimo's private in-browser modules `marimo._pyodide.bootstrap` and `marimo._server.host.events`                                                                                                                                                                    | `packages/hosts/src/internal/browser/worker.py`                                                                      | A public in-browser host entry point in marimo. `worker.py` calls it                                                                                                         |

`_attach.py` installs each widget operation independently. Studio can
emulate a missing operation when the connection has editor access and the
notebook has a file. The media capability owns the editor's file routes.

## Forward a feature marimo ships

Values, Widgets, and Lens use `defineFeature` as
[experimental protocol features](../protocols/studio/README.md#how-studio-extends-the-protocol)
until marimo serves the corresponding operations.

To move a feature into marimo, move its files: its Effect module into
`packages/host-protocol/src/experimental/`, its directory into
`protocols/host/experimental/<feature>/`, and its operation names lose the
`studio.` prefix and route segment in review. After the pin reaches that
commit:

1. Delete the feature from `packages/protocol/src/experimental/` and
   `src/Operations.ts`, and in `src/Studio.ts` replace its `feature` in
   `features` with marimo's, from `@marimo-team/host-protocol/experimental`.
   Update `tests/host/openapi.test.ts`.
2. Delete `protocols/studio/<feature>/` and its entries in
   `protocols/studio/README.md`.
3. Run `pnpm protocol:generate`, then rename the constants in
   `_host/operations.py` and `GRANTED_BY` in `_host/grant.py`.
4. Run the capability's contract kit live against the pinned host. Bind a
   driver over marimo's operation in `_host/adapter.py`.
5. Delete the browser host's emulation of the feature.
6. Run `pnpm check`, the live profile, and `pnpm e2e`.

## What Studio takes from marimo

Studio imports nothing from marimo in Python and names no marimo version there.
It works with any marimo that serves the host protocol, which 0.26 was the
first to do. The browser build takes these packages, at one release that the
catalog in `pnpm-workspace.yaml` names:

| Package                               | From        | Used for                                                                         |
| ------------------------------------- | ----------- | -------------------------------------------------------------------------------- |
| `@marimo-team/host-protocol`          | The Git tag | The protocol's schemas, in `packages/protocol` and the packages that build on it |
| `@marimo-team/frontend`               | npm         | marimo's output renderer, and the version of Pyodide for the browser host        |
| `@marimo-team/islands`                | npm         | The stylesheet of the output renderer                                            |
| `client`, `marimo-api`, `smart-cells` | The Git tag | What the renderer imports from the frontend's repository                         |
| `marimo-base`                         | PyPI        | marimo in the browser host, downloaded by `packages/hosts/scripts/wheel.ts`      |

pnpm fetches, builds, and checks the packages from the Git tag, which
`allowBuilds` permits for marimo's repository. `.pnpmfile.cjs` drops the
`workspace:` dependencies that marimo's packages have on each other.

marimo has no public way to render an output. `packages/outputs/bundle/marimo.d.ts`
declares every module and function that the renderer uses from the frontend's
source, so look there first when a release breaks it. The shell has marimo's
colors and fonts in its own `packages/studio/src/css/theme.css`.

## Test against other releases

Tests and the documentation's examples run marimo from PyPI: the release the
build took its packages from, or the one `MARIMO_VERSION` names.

```sh
MARIMO_VERSION=0.26.0 node scripts/test-python.ts --profile live
MARIMO_VERSION=0.26.0 pnpm e2e
```

CI builds Studio once per job and runs the live profile on the oldest release
Studio supports and on the newest one it knows. The browser tests tagged
`@marimo` cover opening Studio, outputs, controls, the editor's panel, and
export. They run on the oldest release too, and `marimo-release.yml` runs both
suites on the newest release on PyPI every night. When it fails, move Studio to
that release.

## The marimo-export pin

Studio reaches marimo through `marimo_export.host`, the host client of
[marimo-export](https://github.com/marimo-team/marimo-export), and the browser
host runs its read program. `export` records a view with
`marimo_export.recorder.record`, and `Snapshot` in `packages/hosts` reads the recording
with `openRecording` from `@marimo-team/marimo-export`.

Studio depends on the marimo-export release line that
`packages/marimo-studio/pyproject.toml` names, `marimo-export>=0.4.0,<0.5`,
and the catalog in `pnpm-workspace.yaml` pins `@marimo-team/marimo-export` to
the same release. `uv.lock` and `pnpm-lock.yaml` record each file's hash.
`packages/hosts`, `packages/notebook`, and `packages/presentation` take the
npm package from the catalog. `tests/fixtures/recording` holds `cases.json`
and the `report` fixture from marimo-export's `protocols/recording` folder,
which the `Snapshot` tests and `export` tests read. Studio's copy
names the problem types it owns in the `urn:marimo-studio:problem` namespace.

`_attach.py`, `_composition.py`, `_host/adapter.py`, the upstream and
capability adapters, and `_delivery/recording.py` import the host client from
`marimo_export.host`. `StudioAdapter` builds on the adapter API in
`marimo_export.host.experimental` and registers under the
`marimo_export.experimental.adapters` entry point. That module may change in
any marimo-export minor release, which is why the dependency stops below the
next one. The read program's source is available as
`marimo_export.host.program`.
`packages/marimo-studio/scripts/check_architecture.py` enforces it.

To move to another marimo-export release:

1. Set the range in `packages/marimo-studio/pyproject.toml` and the catalog
   entry in `pnpm-workspace.yaml` to the release. Run `uv lock` and
   `pnpm install`.
2. Copy the release's `protocols/recording/cases.json` and `report` fixture
   into `tests/fixtures/recording`, keeping Studio's problem namespace.
3. Move imports that the release renamed, then run `pnpm check` and
   `node scripts/test-python.ts --profile live`.

## Move to another release

1. Set the release in the marimo entries of the catalog in
   `pnpm-workspace.yaml`, then run `pnpm install`.
2. Run `pnpm protocol:generate` and review the diff in `_protocol/`.
3. Run `pnpm build`, which rebuilds the output renderer, downloads the browser
   host's wheel, and checks their budgets. It fails when the frontend no longer
   has a module or function that the renderer imports.
4. Compare `_host/rendered.py` with the plugins in the frontend's `src/plugins/`
   that render HTML or media from an attribute. An attribute it does not name
   keeps the controls inside it from reaching a page.
5. Run `pnpm check`, the live profile, `pnpm e2e`, and `pnpm package`.
6. Run marimo's conformance suite, `protocols/host/conformance` in its
   repository, once with `--record` naming the record of a marimo host and once
   naming the gateway's. The gateway has to pass every test that marimo passes.

## When marimo publishes more packages

Take `@marimo-team/host-protocol` and the frontend's packages from npm in the
catalog, and drop their entries in `allowBuilds` and `.pnpmfile.cjs`.
