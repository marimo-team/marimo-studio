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
function connect(source: string, options?: RequestOptions): Promise<Notebook>;
```

Resolves when the selected notebook's initial state arrives. On a
[site page](../guide/sites.md) that uses several notebooks, pass the source
name, for example `await connect("lab")`. Each source shares its connection
with the page elements that read it. Close each handle when you finish.

- `source` selects a notebook declared by the view. You can omit it for a single source.
- `options.signal` accepts an optional `AbortSignal`.
- The promise resolves to a `Notebook` handle.
- If you omit the source on a page with several notebooks, `connect()`
  rejects with `source-required`. An undeclared name yields `unknown-source`.
  See [diagnostic codes](projections.md#codes) for connection errors.

## `Notebook`

```ts
interface Notebook {
  readonly id: string;
  readonly name: string;
  readonly operations: readonly string[];
  snapshot(): NotebookSnapshot;
  subscribe(listener: (snapshot: NotebookSnapshot) => void): () => void;
  cell(name: string): CellResult | undefined;
  run(names: readonly string[], options?: RequestOptions): Promise<void>;
  value(name: string, options?: ValueOptions): Promise<NotebookValue<MarimoValue>>;
  close(): void;
}
```

| Member                  | Signature / Type                                                                | Behavior                                                                                                                                                                 |
| ----------------------- | ------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `id`, `name`            | `readonly string`                                                               | Notebook ID on its host and notebook name                                                                                                                                |
| `operations`            | `readonly string[]`                                                             | Host protocol operations granted to this view (such as `runtime.run`)                                                                                                    |
| `snapshot()`            | `() => NotebookSnapshot`                                                        | Current snapshot of named cells and runtime status. Cells named `_` are omitted                                                                                          |
| `subscribe(listener)`   | `(listener: (snapshot: NotebookSnapshot) => void) => () => void`                | Calls `listener` on every state change and returns an unsubscribe function. A listener that throws is reported and the others still run. Returns a no-op after `close()` |
| `cell(name)`            | `(name: string) => CellResult \| undefined`                                     | Latest result for the cell named `name`, or `undefined`                                                                                                                  |
| `run(names, options?)`  | `(names: readonly string[], options?: RequestOptions) => Promise<void>`         | Runs the named cells and resolves once the host accepts the run. Requires the `run` capability                                                                           |
| `value(name, options?)` | `(name: string, options?: ValueOptions) => Promise<NotebookValue<MarimoValue>>` | Reads the current value of a [declared value or selector](projections.md#value-names) once bound. Requires `values` and a declared name                                  |
| `close()`               | `() => void`                                                                    | Releases this `Notebook` handle and removes its listeners. Page hosts keep their own connection                                                                          |

**Errors:**

- `run()` rejects with `forbidden` without `run`, `unknown-cell` for a missing
  cell name, `invalid-request` for an empty `names` array, and `closed` after
  `close()`.
- `value()` rejects with `closed` after `close()` or any host value error code
  listed in [Codes](projections.md#codes), such as `forbidden`,
  `projection-target-not-allowed`, `value-missing`, `value-unavailable`,
  `value-too-large`, or `value-changed`.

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
  readonly connection: "live" | "reconnecting" | "failed";
  readonly runtime: "starting" | "ready" | "stopping" | "ended" | null;
  readonly cells: readonly CellResult[];
}

interface CellResult {
  readonly name: string;
  readonly id: string;
  readonly status: CellStatus;
  readonly output: Media | null;
  readonly freshness: CellFreshness | null;
  readonly error: { readonly name: string | null; readonly message: string } | null;
}

type CellStatus = "idle" | "queued" | "running" | "succeeded" | "failed" | "cancelled" | "skipped";

type CellFreshness =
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
- `status` is `"idle"` before a cell executes. `freshness` is `null` while the
  cell runs or has no result.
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

interface MarimoTable {
  readonly numRows: number;
  readonly numCols: number;
  getChild(name: string): MarimoColumn | undefined;
}

interface MarimoColumn {
  readonly length: number;
  readonly nullCount: number;
  at(index: number): MarimoCell;
  toArray(): ArrayLike<MarimoCell>;
}

type MarimoCell = string | number | bigint | boolean | object | null;
```

`codec` defaults to `"json-v1"`. Pass `codec: "arrow-ipc-v1"` to read a table
as a [Flechette](https://github.com/uwdata/flechette) `Table`, whose metadata
symbol `Symbol.for("marimo-studio.data-source")` exposes its codec,
fingerprint, and Arrow IPC bytes. See [Value codecs](projections.md#value-codecs)
for size limits.

### Render records {#render-records}

A `<marimo-output render>` host stores its latest files on `host.marimoRender`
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
| `element.marimoValue`                   | Read-only decoded value on a `mo-value` host                                |
| `host.marimoRender`                     | Current `RenderRecord` on a `<marimo-output render>` host                   |

A `Diagnostic` identifies a problem with the notebook connection, a page
host, or the page's own scripts. For a host, `target` identifies the cell
name, value selector, or render source when available. On a site page,
`source` identifies the notebook that reported the problem.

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

| `scope`                   | Reports                                                                                                                                                                                                      |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `runtime`                 | The notebook connection or the notebook itself: a connection that is down, `no-runtime`, `host-without-widgets`, and `state-unrecorded` on an export. The page's [notice](projections.md#notice) shows these |
| `cell`, `output`, `value` | A host in `error`, with the host's error code, or a host in `missing` as a `warning` with code `cell-missing`, `output-missing`, or `value-missing`                                                          |
| `page`                    | `page-script-error`: an error a page script raised and did not catch, or a promise it left rejected. `location` names the script's URL, line, and column when the browser reports them                       |

Line numbers in `location` match the view's source file: Studio inserts the
runtime into a served page without adding lines.

See [Hosts, states, and events](projections.md) for the host elements and DOM
attributes.
