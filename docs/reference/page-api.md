---
title: Page API
description: The marimo-studio module imported by view page code, including connect(), Notebook, StudioError, record types, and page globals.
---

# Page API

Every page Studio serves or exports maps the bare module specifier
`marimo-studio` to the page runtime through an import map:

```js
import { connect } from "marimo-studio";

const notebook = await connect();
const unsubscribe = notebook.subscribe((snapshot) => {
  console.log(snapshot.cells);
});
await notebook.run(["summary"]);
const { value } = await notebook.value("metrics.total");
unsubscribe();
notebook.close();
```

Bundlers keep `marimo-studio` external (the built-in React, Svelte, and
Notebook Kit providers configure this automatically). Every value returned is
plain data. API failures reject with [`StudioError`](#studioerror), and aborted
calls reject with `signal.reason`.

## `connect(options?)`

```ts
function connect(options?: RequestOptions): Promise<Notebook>;
```

Connects to the page's notebook and resolves once the initial notebook state
arrives. Shares the page's single notebook connection with `<marimo-cell>`,
`<marimo-output>`, and `mo-value` hosts.

- **Arguments:** `options.signal` (optional `AbortSignal`).
- **Returns:** `Promise<Notebook>`.
- **Errors:** Rejects with `StudioError` (`connection-failed`, `unauthorized`)
  or `signal.reason` when aborted.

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
- `runtime` is `null` when the notebook has no active runtime.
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
fingerprint, and Arrow IPC bytes. [Value codecs](projections.md#value-codecs)
lists size limits.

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

[Hosts, states, and events](projections.md) defines the host elements and DOM
attributes.
