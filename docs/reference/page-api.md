---
title: Page API
description: The marimo-studio module imported by view page code, including connect(), Notebook, StudioError, record types, and page globals.
---

# Page API

Use `connect()` in your page’s JavaScript to read Python variables, follow
cell updates, or request a run. Give your view the `values` capability and
add `<span mo-value="metrics.total"></span>` to the page. Wait for the page
to display the total before reading it in JavaScript.

```js
import { connect } from "marimo-studio";

const notebook = await connect();
const unsubscribe = notebook.subscribe((snapshot) => {
  console.log(snapshot.cells);
});
await globalThis.marimoStudio.ready();
const { value } = await notebook.value("metrics.total");
console.log(value);
const stop = notebook.follow("metrics.total", (state) => {
  console.log(state.status, state.value);
});
stop();
unsubscribe();
notebook.close();
```

Studio provides `marimo-studio` through an import map. Keep it external
when bundling your page. The built-in React, Svelte, and Notebook Kit
providers do this for you.

To rerun the `summary` cell in a live kernel, call `await notebook.run(["summary"])`
on an open connection with the `run` capability. The promise resolves when
marimo accepts the request. Use `subscribe()` to follow the cell’s execution.
An immediate `value()` call can still return the previous value.

API failures reject with [`StudioError`](#studioerror). Aborted calls
reject with `signal.reason`.

## `connect` {#connect}

```ts
function connect(options?: RequestOptions): Promise<Notebook>;
```

Resolves when the notebook's initial state arrives. The page's elements and
every handle share one connection. Close each handle when you finish.

- `options.signal` accepts an optional `AbortSignal`.
- The promise resolves to a `Notebook` handle.
- It rejects with a `StudioError` (`connection-failed` or `unauthorized`), or
  with `signal.reason` when aborted.

## `Notebook`

```ts
interface Notebook {
  readonly id: string;
  readonly name: string;
  readonly operations: readonly string[];
  source(name: string): NotebookSource;
  snapshot(): NotebookSnapshot;
  subscribe(listener: (snapshot: NotebookSnapshot) => void): () => void;
  cell(name: string): CellResult | undefined;
  run(names: readonly string[], options?: RequestOptions): Promise<void>;
  set(
    controls: { readonly [variable: string]: JsonValue },
    options?: RequestOptions,
  ): Promise<void>;
  value(name: string, options?: ValueOptions): Promise<NotebookValue<MarimoValue>>;
  follow<Value = MarimoValue>(
    name: string,
    listener: (state: ValueState<Value>) => void,
    options?: ValueOptions,
  ): () => void;
  close(): void;
}
```

| Member                             | Signature / Type                                                                              | Behavior                                                                                                                                                                 |
| ---------------------------------- | --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `id`, `name`                       | `readonly string`                                                                             | Notebook ID on its host and notebook name                                                                                                                                |
| `operations`                       | `readonly string[]`                                                                           | Host protocol operations granted to this view (such as `runtime.run`)                                                                                                    |
| `source(name)`                     | `(name: string) => NotebookSource`                                                            | One notebook of a [page that reads several](#several-notebooks), by its source name                                                                                      |
| `snapshot()`                       | `() => NotebookSnapshot`                                                                      | Current snapshot of named cells and runtime status. Cells named `_` are omitted                                                                                          |
| `subscribe(listener)`              | `(listener: (snapshot: NotebookSnapshot) => void) => () => void`                              | Calls `listener` on every state change and returns an unsubscribe function. A listener that throws is reported and the others still run. Returns a no-op after `close()` |
| `cell(name)`                       | `(name: string) => CellResult \| undefined`                                                   | Latest result for the cell named `name`, or `undefined`                                                                                                                  |
| `run(names, options?)`             | `(names: readonly string[], options?: RequestOptions) => Promise<void>`                       | Runs the named cells and resolves once the host accepts the run. Requires the `run` capability                                                                           |
| `set(controls, options?)`          | `(controls: { [variable: string]: JsonValue }, options?: RequestOptions) => Promise<void>`    | [Sets controls](#set) by the variables that hold them and resolves once the notebook accepted the values. Requires the `controls` capability                             |
| `value(name, options?)`            | `(name: string, options?: ValueOptions) => Promise<NotebookValue<MarimoValue>>`               | Reads the current value of a [declared value or selector](projections.md#value-names) once bound. Requires `values` and a declared name                                  |
| `follow(name, listener, options?)` | `(name: string, listener: (state: ValueState) => void, options?: ValueOptions) => () => void` | [Follows a value](#follow) and returns the function that stops it. Returns a no-op after `close()`                                                                       |
| `close()`                          | `() => void`                                                                                  | Releases this `Notebook` handle, removes its listeners, and stops its followers. Page elements keep their own connection                                                 |

**Errors:**

- `run()` rejects with `forbidden` without `run`, `unknown-cell` for a missing
  cell name, `invalid-request` for an empty `names` array, and `closed` after
  `close()`.
- `set()` rejects with the codes under [its section](#set).
- `source()` throws `unknown-source` for a name the view does not declare.
- `value()` rejects with `closed` after `close()` or any host value error code
  listed in [Codes](projections.md#codes), such as `forbidden`,
  `projection-target-not-allowed`, `value-missing`, `value-unavailable`,
  `value-too-large`, or `value-changed`.

### `set(controls, options?)` {#set}

```js
const notebook = await connect();
document.querySelector("#total").addEventListener("change", ({ target }) => {
  notebook.set({ total: target.valueAsNumber });
});
```

Sets marimo controls from controls your page draws itself. Name each one by the
variable that holds it, with its [source](#several-notebooks) in front for
another notebook: `notebook.set({ total: 5, "lab:rate": 0.2 })`. The values for
one notebook arrive together, so the cells that read them run once.

- **Values:** Pass what the control reports: a number for a slider, `true` for
  a checkbox, a list for a multiselect. For a dropdown, pass the option's label,
  or `null` for none.
- **Results:** The promise resolves once the notebook accepted the values, before
  the cells that read them run. Follow their results with
  [`follow()`](#follow) or `subscribe()`. A control the page shows moves to the
  new value too.
- **Which controls:** The view needs the `controls` capability, and the page must
  [show the control](../concepts/grants-and-capabilities.md#what-a-page-receives):
  in the output of a cell a `<marimo-cell>` places or `cells` in `view.toml`
  lists, or in a `<marimo-output>`. List the cell in `cells` when your page draws
  the control in its place.
- **Exported pages:** Setting a control of the
  [recording plan](../guide/recorded-states.md) shows the state recorded for the
  values, as moving it does. Values no state was recorded for leave the page as
  it is, with `data-marimo-studio-unrecorded` on `<html>`.

| Code                            | Condition                                                                                              |
| ------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `forbidden`                     | The view does not have the `controls` capability                                                       |
| `projection-target-not-allowed` | The page does not show a control the variable holds                                                    |
| `projection-target-invalid`     | The name is not a variable, such as `total.value`                                                      |
| `value-missing`                 | No cell binds the variable                                                                             |
| `invalid-request`               | The control does not take the value, such as a number above a slider's range, or `controls` names none |
| `unsupported-operation`         | An exported page whose recording plan does not set the control, or a host that lets no page change one |
| `closed`                        | Called after `close()`                                                                                 |

### `follow(name, listener, options?)` {#follow}

```js
import { connect } from "marimo-studio";

const notebook = await connect();
notebook.follow("metrics.total", ({ status, value, freshness, error }) => {
  if (status === "ready") console.log(value, freshness?.kind);
  if (status === "error") console.error(error.code, error.message);
});
```

Calls `listener` with the [state](#value-state) of a value, first in a task
after `follow()` returns and then each time that state changes. `name` is a
[declared value or selector](projections.md#value-names) the view may read, as
for `value()`.

- **Reads:** Without `options.codec`, a table arrives as Arrow and any other
  value as JSON, as on a `mo-value` element. A follower and the page's elements share
  one read of the same value.
- **Order:** A state never carries a value older than one the listener already
  received.
- **Identity:** `value` stays the same object until the value changes, so a
  listener that redraws on each new value can compare it with the last one. Each
  listener gets its own copy of a JSON value.
- **Errors:** A failure arrives as the `error` state, with the codes `value()`
  rejects with. A variable no cell binds is `missing`. The next revision of the
  variable is read again. An exception the listener throws is reported to
  `window` and the follower continues.
- **Stopping:** The returned function, aborting `options.signal`, and `close()`
  each stop the follower, cancel a read no one else waits for, and release its
  hold on the notebook connection.

### Results of another notebook {#several-notebooks}

`connect()` covers every notebook of the page. Put the source name in front of
a result of a named one, as in its [hosts](projections.md#several-notebooks):

```js
const notebook = await connect();
const { value } = await notebook.value("lab:metrics.total");
notebook.follow("theory:metrics.total", ({ value }) => console.log(value));
await notebook.run(["lab:summary"]);
if (notebook.source("lab").connection === "failed") console.warn("No lab results");
```

```ts
interface NotebookSource {
  readonly id: string;
  readonly name: string;
  readonly operations: readonly string[];
  readonly connection: "connecting" | "live" | "reconnecting" | "failed";
  readonly runtime: "starting" | "ready" | "stopping" | "ended" | null;
}
```

`source()` returns what the page knows of one notebook at that moment.
`snapshot().cells` lists the cells of all of them under the names their elements
use, and `snapshot().connection` is the least live of their connections.
`connect()` resolves with the page's own notebook, or, where every notebook has
a name, with the first that answers. The others join later: `source()` reports
one as `"connecting"` until then, `snapshot().cells` gains its cells, and
`value()`, `run()`, and `set()` wait for it. `connect()` rejects when none answers. On a page where every notebook has a name, `id`, `name`, and
`operations` throw `source-required`, and `snapshot().runtime` is `null`.

## `StudioError` {#studioerror}

```ts
class StudioError extends Error {
  readonly name: "StudioError";
  readonly code: string;
  readonly hint: string | undefined;
}
```

`code` is a stable machine-readable code from [Codes](projections.md#codes).
`hint` carries an actionable next step when available.

## Records

### Notebook state

```ts
interface RequestOptions {
  readonly signal?: AbortSignal | undefined;
}

interface NotebookSnapshot {
  readonly connection: "connecting" | "live" | "reconnecting" | "failed";
  readonly runtime: "starting" | "ready" | "stopping" | "ended" | null;
  readonly cells: readonly CellResult[];
}

interface CellResult {
  readonly name: string;
  readonly id: string;
  readonly shown: boolean;
  readonly status: CellStatus;
  readonly output: Media | null;
  readonly freshness: Freshness | null;
  readonly error: { readonly name: string | null; readonly message: string } | null;
}

type CellStatus = "idle" | "queued" | "running" | "succeeded" | "failed" | "cancelled" | "skipped";

type Freshness =
  | { readonly kind: "current" }
  | { readonly kind: "outdated"; readonly reason: "replaced" | "updated" | "edited" };

interface Media {
  readonly mimetype: string;
  readonly data: string;
}
```

- `connection` is `"reconnecting"` while recovering from a dropped stream, and
  `"failed"` once the stream stops for good. Both keep the last `cells`.
- `runtime` is `null` when no kernel is attached to the notebook.
- `shown` says whether the page shows the cell's results: a `<marimo-cell>`
  element shows the cell, or `cells` in [`view.toml`](configuration.md#view-toml)
  lists it. When it is `false`, `output` is `null` and `error.message` is empty
  whatever the cell produced, while `status` and `freshness` stay current.
- `status` is `"idle"` before a cell executes. `freshness` is `null` while the
  cell runs or has no result.
- While a cell is queued or running, `output` is its previous output until the
  cell shows or clears one. It is `null` when the notebook host has already
  removed the previous result, as marimo 0.26.0 does.
- `Media.data` holds plain text for text media types and base64 for binary
  media types.

### Values

```ts
interface ValueOptions extends RequestOptions {
  readonly codec?: "json-v1" | "arrow-ipc-v1" | undefined;
}

interface NotebookValue<Value> {
  readonly value: Value;
  readonly revision: { readonly executionId: string; readonly update: number };
}

type MarimoValue = JsonValue | MarimoTable;

type JsonValue =
  | null
  | boolean
  | number
  | string
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };

interface MarimoTable<Row extends object = MarimoRow> extends Iterable<Row> {
  readonly [DATA_SOURCE]?: DataSource;
  readonly numRows: number;
  readonly numCols: number;
  readonly names: readonly (keyof Row & string)[];
  readonly schema: {
    readonly fields: readonly {
      readonly name: string;
      readonly type: { readonly typeId: number };
      readonly nullable: boolean;
    }[];
  };
  get(index: number): Row;
  getChild<Name extends keyof Row & string>(name: Name): MarimoColumn<Row[Name]> | undefined;
  select<Name extends keyof Row & string>(names: readonly Name[]): MarimoTable<Pick<Row, Name>>;
  toColumns(): { readonly [Name in keyof Row]: ArrayLike<Row[Name]> & Iterable<Row[Name]> };
  toArray(): Row[];
}

interface MarimoRow {
  readonly [column: string]: MarimoCell;
}

interface MarimoColumn<Cell = MarimoCell> extends Iterable<Cell | null> {
  readonly length: number;
  readonly nullCount: number;
  at(index: number): Cell | null;
  toArray(): ArrayLike<Cell | null> & Iterable<Cell | null>;
}

type MarimoCell = string | number | bigint | boolean | object | null;

const DATA_SOURCE: unique symbol;

interface DataSource {
  readonly codec: "arrow-ipc-v1";
  readonly fingerprint: string;
  readonly bytes: Uint8Array<ArrayBuffer>;
}
```

For `value()`, `codec` defaults to `"json-v1"`. Pass `codec: "arrow-ipc-v1"` to
read a table as a [Flechette](https://github.com/uwdata/flechette) `Table`. A
table is immutable. `table[DATA_SOURCE]`, with `DATA_SOURCE` imported from
`marimo-studio`, holds the Arrow IPC bytes it was decoded from, and is absent on
a table that `select()` made. Copy the bytes before writing to them.
[Value codecs](projections.md#value-codecs) lists size limits.

### Value state {#value-state}

```ts
type ValueState<Value = MarimoValue> =
  | {
      readonly status: "ready" | "updating";
      readonly value: Value;
      readonly revision: { readonly executionId: string; readonly update: number };
      readonly freshness: Freshness | null;
    }
  | { readonly status: "connecting" | "loading" | "missing" }
  | { readonly status: "error"; readonly error: StudioError };
```

`status` uses the words of [`data-state`](projections.md#states). `value`,
`revision`, `freshness`, and `error` are `undefined` in the states that lack
them, so a listener can destructure every state.

- `updating` keeps the previous value while a rerun or read is in flight.
- `connecting` comes before the notebook's first state. Use it as a component's
  initial state while `connect()` is pending.
- `freshness` says whether the cell that bound the value is
  [current or outdated](projections.md#freshness). It is `null` while that cell
  still runs.

### Render records {#render-records}

A `<marimo-output render>` element stores its latest files on `element.marimoRender`
and dispatches them in `marimo-output-ready` and `marimo-output-updated`
events:

```ts
interface RenderRecord {
  readonly render: string;
  readonly bundle: string;
  readonly main: string;
  readonly preview: string | null;
  readonly files: readonly RenderFileRecord[];
  readonly warnings: readonly RenderDiagnostic[];
  readonly absent: readonly string[];
  readonly regions: readonly RenderRegion[];
}

interface RenderFileRecord {
  readonly path: string;
  readonly mediaType: string;
  readonly size: number;
  readonly url: string;
}

interface RenderRegion {
  readonly file: string;
  readonly rect: {
    readonly x: number;
    readonly y: number;
    readonly width: number;
    readonly height: number;
  };
  readonly reads: readonly string[];
  readonly page: number | null;
  readonly start: number | null;
  readonly end: number | null;
  readonly source: SourceLocation | null;
  readonly label: string | null;
}

interface RenderErrorDetail {
  readonly render: string;
  readonly code: string;
  readonly message: string;
  readonly hint: string;
  readonly diagnostics: readonly RenderDiagnostic[];
}

interface RenderDiagnostic {
  readonly code: string;
  readonly severity: "warning" | "error";
  readonly message: string;
  readonly hint: string;
  readonly source: SourceLocation | null;
}

interface SourceLocation {
  readonly path: string;
  readonly line: number;
  readonly column: number;
}
```

- `bundle` is the content digest of the rendered files. `main` and `preview`
  name entries in `files`, and `url` is the path the page fetches.
- `absent` lists targets the render declared that had no current value.
- `RenderRegion.rect` uses normalized coordinates (`0..1`) from the surface's
  top-left corner on PDF `page` (1-based) or video interval `[start, end]` in
  seconds.

## Globals and element properties

| Name                                    | Type / Value                                                                |
| --------------------------------------- | --------------------------------------------------------------------------- |
| `globalThis.marimoStudio.ready()`       | `Promise<void>` resolving when `<html data-marimo-studio-state>` is `ready` |
| `globalThis.marimoStudio.diagnostics()` | `readonly Diagnostic[]` with up to 200 current page diagnostics             |
| `element.marimoValue`                   | Read-only decoded value on a `mo-value` element                             |
| `element.marimoRender`                  | Current `RenderRecord` on a `<marimo-output render>` element                |

A `Diagnostic` identifies a problem with the notebook connection, a page
element, or the page's own scripts. For an element, `target` identifies the cell
name, value selector, or render source when available. `source` names the
notebook of a page that [uses another one](#several-notebooks).

```ts
interface Diagnostic {
  readonly code: string;
  readonly message: string;
  readonly hint?: string | undefined;
  readonly severity: "error" | "warning";
  readonly scope: "runtime" | "page" | "cell" | "output" | "value";
  readonly source?: string | undefined;
  readonly target?: string | undefined;
  readonly location?: { readonly url: string; readonly line: number; readonly column: number };
}
```

| `scope`                   | Reports                                                                                                                                                                                |
| ------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `runtime`                 | A notebook connection that failed, or `state-unrecorded` on an export, which the page's [notice](projections.md#notice) shows                                                          |
| `cell`, `output`, `value` | An element in `error`, with the element's error code, or an element in `missing` as a `warning` with code `cell-missing`, `output-missing`, or `value-missing`                         |
| `page`                    | `page-script-error`: an error a page script raised and did not catch, or a promise it left rejected. `location` names the script's URL, line, and column when the browser reports them |

Line numbers in `location` match the view's source file: Studio inserts the
runtime into a served page without adding lines.

See [Elements, states, and events](projections.md) for the elements and DOM
attributes.
