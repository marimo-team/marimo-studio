# Page runtime

Every view page loads `runtime.js`, the page runtime. It connects to the
view's Studio API, defines the result hosts that place notebook results in
the page, and exports the `marimo-studio` module that view code imports. The
code is Effect TypeScript in four packages, and no Effect type crosses the
page API.

| Package                 | Owns                                                                                                                                  |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `packages/notebook`     | Ports and state: `Notebook`, `Widgets`, `OutputRenderer`, the `State` reducer, `Freshness`, and `Client`, the resumable stream engine |
| `packages/hosts`        | Transport layers that provide `HttpClient`: `Session`, `Browser`, `Snapshot`, `testing/Fake`                                          |
| `packages/outputs`      | `OutputRenderer` adapters: `Marimo`, `Static`, and `Routed`, which picks one per media type                                           |
| `packages/presentation` | Result hosts, the page API, readiness, and the page's composition root                                                                |

## Boot

The gateway inserts into each entry document an import map that resolves
`marimo-studio` to `runtime.js`, a module script for it, and on `<html>` the
`data-marimo-studio-revision` and `data-marimo-studio-root` attributes
(`_delivery/pages/html.py`). A view whose `view.toml` declares values also
carries `data-marimo-studio-values`, the variable each declared value reads,
such as `{"order-counts":"orders"}`. `packages/presentation/src/runtime.ts` adopts the
runtime stylesheet, defines `marimo-cell` and `marimo-output`, starts the
`mo-value` hosts, and follows revisions.

`packages/presentation/src/composition.ts` chooses the transport from the
attributes that `packages/protocol/src/Entry.ts` names:

| Attribute on `<html>`         | Layer                                      |
| ----------------------------- | ------------------------------------------ |
| `data-marimo-studio-snapshot` | `Snapshot.layer`, loaded on demand         |
| `data-marimo-studio-browser`  | `Browser.layer`, loaded on demand          |
| Neither                       | `Session.layer` on `<root>/api/marimo/v1/` |

`Session` uses same-origin credentials and refuses redirects. `Notebook`
learns its notebook id from the one `notebook` record on the catalog stream,
then follows that notebook's stream. `Connection.ts` opens the connection on
the first hold and closes it after the last release. While it is open, the
connection reports the notebook's state to `Readiness`, runs the Lens dock,
and shares value reads: hosts and page code that read the same value at the
same record share one request through `src/values/Reads.ts`, and the last
holder's release interrupts a read still on its way.

## Result hosts

| Host                             | Module                | Shows                                                      |
| -------------------------------- | --------------------- | ---------------------------------------------------------- |
| `<marimo-cell name>`             | `src/cells/Host.ts`   | One cell's output, console, and error                      |
| `<marimo-output value [accept]>` | `src/outputs/Host.ts` | One value, rendered by marimo's renderer or as plain media |
| `<marimo-output render>`         | `src/renders/Host.ts` | The files a render published                               |
| `mo-value` on any element        | `src/values/Host.ts`  | One value as text and as the `marimoValue` property        |

Each host's lifecycle is a pure `transition` over tagged states. A custom
element runs its work on a lease of the connection, and its disconnect
releases the lease, which interrupts that work. Every host reports through
`Readiness.report`, which writes `data-state`, `aria-busy`, `data-freshness`,
`data-freshness-reason`, `data-marimo-diagnostic-code`, and the host's Lens
marks. `Freshness.forState` in `packages/notebook` computes freshness once per
notebook state. A cell host reports its execution's. A value or output host
compares the revision it shows with the variable's record: a gone or rebound
variable is `replaced`, a later update is `updated`, and otherwise the value is
as fresh as the execution that bound it.
`Readiness.ts` sets `data-marimo-studio-state` on `<html>` to `connecting`,
`loading`, `ready`, or `error`, and fires `marimo-studio:runtime-ready`.
A value or output host names a value: one the view's `view.toml` declares,
such as `order-counts`, or a selector, such as `summary.total`. It reads that
value through `studio.value.read` under the name `hostName` in
`@marimo-studio/protocol/experimental/ValueNames` gives it for its media
types:

| Host                                   | Request                                                               |
| -------------------------------------- | --------------------------------------------------------------------- |
| `mo-value="summary"`                   | `summary?accept=application/vnd.apache.arrow.stream,application/json` |
| `<marimo-output value="summary">`      | `summary@display?accept=*/*`                                          |
| `<marimo-output value="chart" accept>` | `chart@image/svg+xml,image/png?accept=image/svg+xml,image/png`        |

The request carries the name and the media types, never a variable id, a
pointer, or code. A host follows the `variable` record of the variable its
value reads, and reads again when that record's revision changes: the
declared value's variable, which `data-marimo-studio-values` names, or the
selector's root. `notebook.value(name)` reads the same names in the one type
its `codec` asks for. `protocols/studio/values/conformance/cases/` holds the
selector, host name, and host accept-list cases the gateway's tests read too.

## Page API

`src/api.ts` is the `marimo-studio` module. `connect()` returns a `Notebook`
with `snapshot()`, `subscribe()`, `cell()`, `run()`, `value()`, `follow()`, and
`close()`, and failures are `StudioError` with a stable `code`.
`src/values/Follow.ts` runs a follower on the lifecycle and shared reads of a
`mo-value` host, on a lease of its own that stopping it releases. A follower does
not count toward the page's readiness. The React and Svelte starters place
`_deno/page-api.d.ts`, the parts of the API their code uses, in a new view. An
example declares its own. `apps/browser/tests/page-types.test.ts` compiles each
file against `api.ts`.

## Streams and reconnects

`Client.ts` in `packages/notebook` resumes a stream from its last cursor
with backoff from 250 ms to 10 seconds, drops the cursor on `reset`, and
stops on a rejection, a schema error, or a defect. A stream that receives
nothing for 45 seconds, heartbeat comments included, fails and reconnects.
Commands draw their `Idempotency-Key` from `SecureRandom` and keep it for a
60 second retry window, so each composition root provides
`SecureRandom.layerWebCrypto`, which also works on a page served over plain
HTTP. `ViewStream.ts` follows
`<root>/_studio/events` for render records and the view's revision, and
`Revisions.ts` reloads a top-level page when its view publishes another
revision.

## Outputs and widgets

`packages/outputs/scripts/build.ts` builds marimo's output renderer,
unpatched, from `@marimo-team/frontend` into
`packages/outputs/dist/renderer/`. The browser build copies it to
`_static/browser/renderer/`, and `Marimo.ts` loads it on the first media that
needs it. `Routed.ts` sends plain text, JSON, and images to `Static.ts`.

`Widgets.layer` in `packages/notebook/src/Widgets.ts` sends values when
the notebook's `operations` include the widget operations and is `unavailable`
otherwise, so controls render read-only. Edits apply optimistically and
revert unless a read or runtime message confirms them within ten seconds
(`packages/outputs/src/internal/WidgetUpdates.ts`).

## Lens dock

`src/dock/Dock.ts` mounts the notebook's Lens dock while the notebook lists
`studio.lens.read`, which only an authoring page under `open` does.
The connection runs `Dock.follow` while it is open. Its
lifecycle in `src/dock/Lifecycle.ts` is `Unavailable`, `Absent`, `Reading`,
or `Mounted`. It reads the dock with `Notebook.readLens` at every `ready`,
when the runtime changes, and, while it shows no dock, after each completed
run. `Absent.recheck` turns the last of these off once a read answers
`installed: false`, so the page reads a runtime that cannot import
marimo-lens only at `ready` and when the runtime changes. It mounts the media with the page's `OutputRenderer` into a fixed,
zero-height element at the end of `<body>`, outside `#app-shell`, and keeps
it across reads that find the same runtime's Lens. A runtime change, a read
that finds no Lens, or a grant without the operation removes it.

`<marimo-cell>` hosts also write `data-marimo-lens-output-cell-id` while they
show output (`src/Lens.ts`), so Lens captures a cell's image from the host.

## Extend

A transport implements `HttpClient` and runs the `Notebook` contract kit,
`contract(name, layer)` in `packages/notebook/src/testing/Contract.ts`. A
renderer implements `OutputRenderer`. Only `composition.ts` imports adapter
modules from `@marimo-studio/hosts` and `@marimo-studio/outputs`, which
`vite.config.ts` enforces.

## Tests

| Invariant                                                 | Test                                                                                                                             |
| --------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| Every transport meets the `Notebook` contract             | `packages/notebook/tests/Notebook.test.ts`, `Browser.test.ts`, `Snapshot.test.ts`                                                |
| The page API, `follow()` included                         | `packages/presentation/tests/page-api.test.ts`                                                                                   |
| State reduction and freshness                             | `packages/notebook/tests/State.test.ts`, `Freshness.test.ts`                                                                     |
| Host lifecycles                                           | `packages/presentation/tests/cell-lifecycle.test.ts`, `value-lifecycle.test.ts`, `render-lifecycle.test.ts`                      |
| Shared value reads and the connection's lifetime          | `packages/presentation/tests/value-reads.test.ts`, `connection.test.ts`                                                          |
| One Lens dock, of the runtime the stream reports          | `packages/presentation/tests/dock-lifecycle.test.ts`, `lens-dock.test.ts`                                                        |
| Selectors, host names, and accept lists match the gateway | `packages/protocol/tests/values/names.test.ts`                                                                                   |
| Revision reloads                                          | `packages/presentation/tests/revisions.test.ts`                                                                                  |
| Cells, values, outputs, controls, reconnects in Chromium  | `apps/e2e/tests/cells.spec.ts`, `values.spec.ts`, `outputs.spec.ts`, `controls.spec.ts`, `reconnect.spec.ts`, `page-api.spec.ts` |
