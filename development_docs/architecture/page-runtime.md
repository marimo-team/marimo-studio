# Page runtime

Every view loads `runtime.js` to display cell outputs, variable values, and
rendered files. View code can also import `marimo-studio` to read results
and send commands. The page API exposes plain JavaScript even though the
runtime uses [Effect](https://effect.website/) internally.

| Package                                               | Owns                                                             |
| ----------------------------------------------------- | ---------------------------------------------------------------- |
| [hosts](../../packages/hosts/README.md)               | Requests to the Studio gateway, a browser kernel, or a recording |
| [notebook](../../packages/notebook/README.md)         | Notebook state, stream recovery, commands, and widget updates    |
| [outputs](../../packages/outputs/README.md)           | Rendering each output according to its media type                |
| [presentation](../../packages/presentation/README.md) | Page elements, source selection, and the JavaScript API          |

## Boot

The gateway inserts into each entry document an import map that resolves
`marimo-studio` to `runtime.js`, a module script for it, a classic script that
keeps the errors page scripts raise until the module starts, and on `<html>`
the `data-marimo-studio-revision`, `data-marimo-studio-root`, and
`data-marimo-studio-sources` attributes (`_delivery/pages/html.py`).
`packages/presentation/src/runtime.ts` adopts the
runtime stylesheet, defines `marimo-cell` and `marimo-output`, starts the
`mo-value` elements, and follows revisions.

`data-marimo-studio-sources` lists the notebooks the page reads by source name,
with the empty name for the one the view sits beside. Each entry holds the
variable each declared value reads, such as
`{"values":{"order-counts":"orders"}}`, and may name where its results come
from. `packages/presentation/src/composition.ts` gives each notebook its own
connection, renderer, and element claims, over the transport its entry chooses:

| Entry      | Layer                                                                  |
| ---------- | ---------------------------------------------------------------------- |
| `snapshot` | `Snapshot.layer`, loaded on demand                                     |
| `browser`  | `Browser.layer`, loaded on demand                                      |
| Neither    | `Session.layer` on `<root>/api/marimo/v1/`, or below `sources/<name>/` |

Elements and page code pass the reference they were given to `resolve` in
`Sources.ts`, which returns the notebook and the name it knows the result by.
See [References](references.md).

`Session` uses same-origin credentials and refuses redirects. `Notebook`
learns its notebook id from the one `notebook` record on the catalog stream,
then follows that notebook's stream. `Connection.ts` opens the connection on
the first hold and closes it after the last release. While it is open, the
connection reports the notebook's state to `Readiness`, runs the Lens dock,
and shares value reads: elements and page code that read the same value at the
same record share one request through `src/values/Reads.ts`, and the last
holder's release interrupts a read still on its way.

## What a page shows

A view shows the same on a served, recorded, or in-browser page. The entry
document's `data-marimo-studio-sources` says what its grant shows of each
notebook: `cells` lists the cells, or is absent for every cell, and `code` marks
a page that shows tracebacks.

`src/Grant.ts` cuts the notebook's state to that once per connection, before
an element or the page API reads it. A cell outside the grant keeps its status and
its exception's name, and has no output, console, or error message.
`CellResult.shown` is false for it, as for `lab:summary` when the grant for `lab`
leaves out `summary`, and a `<marimo-cell>` that names it reports
`projection-target-not-allowed`. The gateway and a recording leave that
content out already. A notebook that runs in the page holds all of it.

## Result hosts

| Element                          | Module                | Shows                                                      |
| -------------------------------- | --------------------- | ---------------------------------------------------------- |
| `<marimo-cell name>`             | `src/cells/Host.ts`   | One cell's output, console, and error                      |
| `<marimo-output value [accept]>` | `src/outputs/Host.ts` | One value, rendered by marimo's renderer or as plain media |
| `<marimo-output render>`         | `src/renders/Host.ts` | The files a render published                               |
| `mo-value` on any element        | `src/values/Host.ts`  | One value as text and as the `marimoValue` property        |

Each element's lifecycle is a pure `transition` over tagged states. A custom
element runs its work on a lease of the connection, and its disconnect
releases the lease, which interrupts that work. Every element reports through
`Readiness.report`, which writes `data-state`, `aria-busy`, `data-freshness`,
`data-freshness-reason`, `data-marimo-diagnostic-code`, and the element's Lens
marks. `Freshness.forState` in `packages/notebook` computes freshness once per
notebook state. A cell element reports its execution's. A value or output element
compares the revision it shows with the variable's record: a gone or rebound
variable is `replaced`, a later update is `updated`, and otherwise the value is
as fresh as the execution that bound it.
`Readiness.ts` sets `data-marimo-studio-state` on `<html>` to `connecting`,
`loading`, `reconnecting`, `ready`, or `error`, fires
`marimo-studio:runtime-ready`, and hands the connections' diagnostics to the
notice in `src/Notice.ts`, with `state-unrecorded` while an export's controls
select no recorded state.
It also owns the page's diagnostics: an element in `error` reports its failure, an
element in `missing` a warning once its notebook has run a cell, and
`src/PageErrors.ts` the errors the page's own scripts leave uncaught, without
those of the runtime's modules. In a Preview frame, `composition.ts` posts
`Entry.PAGE_DIAGNOSTICS` to the shell's origin once the shell's `FRAME_SHOWN`
arrives, and again on each change. The page's notice then stays empty, because
the shell says itself that a notebook or Studio does not answer.
`_delivery/pages/html.py` inserts the runtime without adding lines, so a line a
browser reports is the line in the view's source.

A value or output element names a value: one the view's `view.toml` declares,
such as `order-counts`, or a selector, such as `summary.total`. It reads that
value through `studio.value.read` under the name `hostName` in
`@marimo-studio/protocol/experimental/ValueNames` gives it for its media
types:

| Element                                | Request                                                               |
| -------------------------------------- | --------------------------------------------------------------------- |
| `mo-value="summary"`                   | `summary?accept=application/vnd.apache.arrow.stream,application/json` |
| `<marimo-output value="summary">`      | `summary@display?accept=*/*`                                          |
| `<marimo-output value="chart" accept>` | `chart@image/svg+xml,image/png?accept=image/svg+xml,image/png`        |

The request carries the name and the media types, never a variable id, a
pointer, or code. An element follows the `variable` record of the variable its
value reads, and reads again when that record's revision changes: the
declared value's variable, which `data-marimo-studio-sources` names, or the
selector's root. `notebook.value(name)` reads the same names in the one type
its `codec` asks for. A read tied to a variable sends its revision as
`execution_id` and `update`. The client checks the response's variable ID
and revision before fetching a handle. `protocols/studio/values/conformance/cases/` holds the
selector, element name, and element accept-list cases the gateway's tests read too.

## Page API

`src/api.ts` is the `marimo-studio` module. `connect()` returns a `Notebook`
over every notebook of the page, with `source()`, `snapshot()`, `subscribe()`, `cell()`, `run()`,
`set()`, `value()`, `follow()`, and `close()`, and failures are `StudioError` with a stable `code`.
`src/values/Follow.ts` runs a follower on the lifecycle and shared reads of a
`mo-value` element, on a lease of its own that stopping it releases. A follower does
not count toward the page's readiness. The React and Svelte starters place
`_deno/page-api.d.ts`, the parts of the API their code uses, in a new view. An
example declares its own. `apps/browser/tests/page-types.test.ts` compiles each
file against `api.ts`.

`set()` waits until every variable is bound and the page may send, then posts
one `set_controls` request per notebook through `Widgets.set`, and reads the
widget state again so the controls on the page follow. Each element resolves a
variable to its control where it holds the answer:

| Transport  | Finds the control                                                           | Whether the page shows it                                  |
| ---------- | --------------------------------------------------------------------------- | ---------------------------------------------------------- |
| Gateway    | `WidgetChannel.resolve`, which reads the variable's HTML with marimo-export | `Shown.admit`, as for every send                           |
| `Browser`  | The variable's HTML from the read program, in `internal/controls.ts`        | The outputs of shown cells, and values an element displays |
| `Snapshot` | The recorded state's `controls`                                             | The recorded outputs and displayed reads                   |

`apps/e2e/tests/set-controls.ts` holds the one expectation all three meet.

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
revision, and keeps the person's place across the reload and across
Preview's frames. A place is the chain of elements that span the viewport's
top edge, each found by its `id` or else by its index and tag, with the
distance from its top to the edge. It is saved in session storage under the
page's path. The next page holds the deepest of those elements that it
still has at that distance, up to the element's height: it turns off the
browser's scroll anchoring and scrolls to the place each time its body
resizes, until the person scrolls. Any scroll the hold did not make, such
as a wheel over a cell's own frame, is the person's. `previewScroll` holds
the place saved now in each Preview frame, again when the frame shows, and
saves the frame's own place once the frame is on screen and the person
scrolls it. `keepScroll` holds the place a reloaded page's predecessor
saved, and turns off the browser's own scroll restoration for that reload.

`src/connection/Lifecycle.ts` holds each connection's lifecycle as one
tagged state: `Connecting`, `Live`, `Idle` and `Stopped` for a live notebook
without a runtime, `Interrupted`, `Reconnecting`, and `Lost` while the stream
is down, and `Failed` after a terminal failure. `Connection.ts` folds every
notebook state into it and delivers a tick at each deadline on the
connection's Effect clock. A drop stays silent for 3 seconds, so the client's
first reconnects can succeed unseen, then reports `reconnecting` with a
warning, and after 30 seconds `Lost` with an error. The page is `error` once
every connection is lost or failed. The client keeps reconnecting every
10 seconds, and the next `ready` makes the connection `Live` again. The
gateway answers `502 host-unauthorized` when marimo refuses Studio's
token, which no wait fixes, so that failure is `Lost` at once. Only a
connection to a host the page does not control, the `Session` transport,
reports a missing runtime: `Idle` waits 3 seconds, since Studio may be
starting that runtime, before `Stopped` reports `no-runtime`.

## Outputs and widgets

`packages/outputs/scripts/build.ts` builds marimo's output renderer,
unpatched, from `@marimo-team/frontend` into
`packages/outputs/dist/renderer/`. The browser build copies it to
`_static/browser/renderer/`, and `Marimo.ts` loads it on the first media that
needs it. `Routed.ts` sends plain text, JSON, and images to `Static.ts`.

`Widgets.layer` in `packages/notebook/src/Widgets.ts` follows each notebook's
current operations and runtime. Reads synchronize widget state. Writes
enable controls, subject to the active recording's control list. A reset
or permission change cancels work that belonged to the previous state.
The gateway passes on messages of a widget model only once an output the page
shows renders it, and a runtime opens the model before that output. So
`Marimo.ts` asks for a read with `Widgets.refresh` when it mounts a model the
page holds no state of, or when a model's state comes to name one.
`WidgetUpdates` (`packages/outputs/src/internal/WidgetUpdates.ts`) owns what
a control shows. With no edit pending, it shows what the runtime last
reported. An edit shows at once and stays while the runtime reports the
page's pending values, or the value before them. A read of another value
shows once marimo answers the newest send, and `CONFIRM_WAIT` after that
answer the control shows the last value a read reported since the edit.
A failed send reverts to the runtime's value.
[`Controls.tla`](../../tests/model-check/README.md#controls) checks that pages setting one
control converge on the runtime's value.

A served view's page posts `Entry.CONTROLS_SENT` to the window that frames it
after marimo accepts a value for a control of the view's own notebook
(`announcing` in `composition.ts`). marimo's editor keeps its own controls at
their earlier values after another client sets them, so the shell marks the
Notebook pane, or the dock, behind until marimo's editor reloads.

## Lens dock

`src/dock/Dock.ts` mounts the notebook's Lens while the notebook lists
`studio.widget.send` and one is open. `composition.ts` offers the dock on a
view's own notebook behind a live host, and the gateway discloses a Lens that no
shown cell holds [only during authoring](capabilities.md#lens).

The connection runs `Dock.follow` while it is open. It folds the notebook's
ready runtime and `Widgets.messages` through `transition` in
`src/dock/Lifecycle.ts`, and `docked` names the oldest open Lens of that runtime.
The page therefore follows a Lens that opens, closes, or moves to a new runtime
as marimo reports it. `Dock.follow` mounts `<marimo-anywidget>` for the model
with the page's `OutputRenderer`, in a fixed, zero-height element at the end of
`<body>`, outside `#app-shell`. A reconnection reads the widgets again, and the
dock stays mounted when that read holds the same Lens.

`Widgets` retries a read whose outcome is unknown, and logs the first of the
reads that fail in a row as a console warning.

`<marimo-cell>` elements also write `data-marimo-lens-output-cell-id` while they
show output (`src/Lens.ts`), so Lens captures a cell's image from the element.

## Extend

A transport implements `HttpClient` and runs the `Notebook` contract kit,
`contract(name, layer)` in `packages/notebook/src/testing/Contract.ts`. A
renderer implements `OutputRenderer`. Only `composition.ts` imports adapter
modules from `@marimo-studio/hosts` and `@marimo-studio/outputs`, which
`vite.config.ts` enforces.

## Tests

| Invariant                                                    | Test                                                                                                                             |
| ------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| Every transport meets the `Notebook` contract                | `packages/notebook/tests/Notebook.test.ts`, `Browser.test.ts`, `Snapshot.test.ts`                                                |
| The page API, `follow()` included                            | `packages/presentation/tests/page-api.test.ts`                                                                                   |
| State reduction and freshness                                | `packages/notebook/tests/State.test.ts`, `Freshness.test.ts`                                                                     |
| A view shows the same cells on every transport               | `packages/presentation/tests/page-api.test.ts`, `cell-host.test.ts`, and `apps/e2e/tests/shown-cells.ts` on each transport       |
| Element lifecycles                                           | `packages/presentation/tests/cell-lifecycle.test.ts`, `value-lifecycle.test.ts`, `render-lifecycle.test.ts`                      |
| Shared value reads and the connection's lifetime             | `packages/presentation/tests/value-reads.test.ts`, `connection.test.ts`                                                          |
| A connection reports down, lost, recovered, and idle         | `packages/presentation/tests/connection-lifecycle.test.ts`, `connection.test.ts`, `notice.test.ts`                               |
| One Lens dock, of the runtime the stream reports             | `packages/presentation/tests/dock-lifecycle.test.ts`, `lens-dock.test.ts`                                                        |
| Selectors, element names, and accept lists match the gateway | `packages/protocol/tests/values/names.test.ts`                                                                                   |
| Revision reloads                                             | `packages/presentation/tests/revisions.test.ts`                                                                                  |
| A reload and a Preview frame keep the person's place         | `packages/presentation/tests/revisions.test.ts`, `preview-scroll-properties.test.ts`, `apps/e2e/tests/shell.spec.ts`             |
| Cells, values, outputs, controls, reconnects in Chromium     | `apps/e2e/tests/cells.spec.ts`, `values.spec.ts`, `outputs.spec.ts`, `controls.spec.ts`, `reconnect.spec.ts`, `page-api.spec.ts` |
| A page loses and recovers a notebook's host in Chromium      | `apps/e2e/tests/course.spec.ts`                                                                                                  |
