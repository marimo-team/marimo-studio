---
title: Hosts, states, and events
description: The host elements of a view page, value names and selectors, value codecs, host states, DOM events, and diagnostic codes.
---

# Hosts, states, and events

Choose a [host element](glossary.md#host) for what you want to display.
Use the cell’s function name for its full output. To render a variable or
read its data, use a selector such as `summary` or `summary.total`.

| Host                              | Renders                                                      | Events            |
| --------------------------------- | ------------------------------------------------------------ | ----------------- |
| `<marimo-cell name="...">`        | A cell's output, console output, and error                   | `marimo-cell-*`   |
| `<marimo-output value="...">`     | One value rendered by marimo's renderer or as an image       | `marimo-output-*` |
| `<marimo-output render="...">`    | Files a provider generates using cell outputs or variables   | `marimo-output-*` |
| any element with `mo-value="..."` | A value written as text and exposed on `element.marimoValue` | `marimo-value-*`  |

```html
<main id="app-shell">
  <marimo-cell name="controls"></marimo-cell>
  <marimo-output value="chart" accept="image/svg+xml image/png"></marimo-output>
  <marimo-output render="main.typ"></marimo-output>
  <strong mo-value="summary.total"></strong>
</main>
```

See [Display outputs and variables](../guide/view-pages.md) for examples.

## Attributes {#attributes}

| Attribute                 | Applies to                                             | Contract                                                                                                                               |
| ------------------------- | ------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| `source`                  | `<marimo-cell>`, `<marimo-output value>`               | Notebook name in the view’s [source declarations](configuration.md#site)                                                               |
| `mo-source`               | Any element with `mo-value`                            | Notebook that supplies the value                                                                                                       |
| `name`                    | `<marimo-cell>`                                        | Cell function name. Changing it retargets the host                                                                                     |
| `value`                   | `<marimo-output>`                                      | A [value name](#value-names)                                                                                                           |
| `accept`                  | `<marimo-output value>`                                | Up to 32 image types from `image/svg+xml`, `image/png`, `image/jpeg`, `image/gif`, separated by spaces or commas. Read once on connect |
| `render`                  | `<marimo-output>`                                      | Project-relative path of a provider render source, such as `main.typ`                                                                  |
| `mo-value`                | Any element                                            | A [value name](#value-names). Changing it retargets the host                                                                           |
| `data-marimo-allow="*"`   | `<marimo-cell>`, `<marimo-output value>`, `[mo-value]` | Allows a dynamic cell name or selector. Recorded exports require fixed targets                                                         |
| `data-marimo-studio-site` | Any host                                               | Reserved. Written by Studio during builds                                                                                              |

`render` cannot appear with `value`, `accept`, or `data-marimo-allow`. A host
cannot be nested inside another host.

## Value names {#value-names}

For `mo-value` and `<marimo-output value>`, use a
[declared value](glossary.md#declared-value) from `view.toml` (such as
`order-counts`) or a [selector](#selectors). When a `mo-value` host and a
`<marimo-output>` host show the same name, each requests it in its own media
types (`name` for `mo-value`, `name@display` or `name@<types>` for
`<marimo-output>`). A declared value name matches
`[A-Za-z_][A-Za-z0-9_-]{0,127}` and takes precedence over a selector of the
same text. See [Configuration](configuration.md#view-toml) for the
`[values.NAME]` schema and [Read and transform values](../guide/values.md) for
usage examples.

### Selectors {#selectors}

A selector starts with a Python variable and can include a path into its value.

```text
summary
summary.orders
report.rows[0]["total"]
```

Grammar: a variable identifier `[A-Za-z_][A-Za-z0-9_]*` followed by up to 64
steps, at most 4,096 UTF-8 bytes in total:

| Step      | Selects                                                       |
| --------- | ------------------------------------------------------------- |
| `.name`   | Mapping key or object attribute. `name` cannot start with `_` |
| `[index]` | Sequence item by non-negative integer without leading zeros   |
| `["key"]` | Mapping key written as a JSON string in double quotes         |

By default, your view can read the values declared in `view.toml` and the
exact selectors in its HTML. Declaring `summary.orders` grants access to
the order count alone. To read `summary.region`, declare it separately.
For a variable picker, see [dynamic selectors](../guide/values.md#dynamic-selectors-with-data-marimo-allow).

### Parts of a declared value

A declared value runs its `transform` on the variable it selects, while a
selector navigates variables directly. To display a single field of a
transformed value in a host, declare a separate `[values.NAME]` entry that
returns that field, or read the full declared value in JavaScript with
`notebook.value()`:

```toml
[values.order-counts]
variable = "orders"
transform = "transforms.py:count_by_region"

[values.north-orders]
variable = "orders"
transform = "transforms.py:north_count"
```

```html
<span mo-value="north-orders"></span>
```

## Value codecs {#value-codecs}

`mo-value` hosts and `notebook.value()` decode values in one of two codecs:

| Codec          | Python value                                                                    | Page receives                                                                           |
| -------------- | ------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `json-v1`      | JSON-compatible values: numbers, strings, booleans, `None`, lists, dictionaries | `JsonValue`, up to 1,000,000 bytes and 100,000 values and keys                          |
| `arrow-ipc-v1` | pandas, Polars, or PyArrow table                                                | `MarimoTable`, a [Flechette](https://github.com/uwdata/flechette) `Table`, up to 64 MiB |

A `mo-value` host requests Arrow first, falls back to JSON, exposes the decoded
value on `element.marimoValue`, and formats `element.textContent` as:

| Value                   | Text content         |
| ----------------------- | -------------------- |
| Number, string, boolean | `String(value)`      |
| `None`                  | Empty string         |
| List or dictionary      | Compact JSON         |
| Table                   | `N rows × M columns` |

`notebook.value()` defaults to `json-v1` unless `options.codec` is
`"arrow-ipc-v1"`. A `<marimo-output>` host renders at most 5,000,000 bytes.

## States {#states}

Each host reflects its lifecycle on `data-state`:

| `data-state` | Meaning                                                    |
| ------------ | ---------------------------------------------------------- |
| `connecting` | No notebook state has arrived yet. Host is empty           |
| `loading`    | Waiting for a result. Host is empty                        |
| `stale`      | Showing the previous result while a new one arrives        |
| `ready`      | Showing the current result                                 |
| `missing`    | No result yet. Preview names the missing cell or value     |
| `error`      | Showing an error and setting `data-marimo-diagnostic-code` |

Busy hosts set `aria-busy="true"`: `<marimo-cell>` while `connecting` or
`loading`, and all other hosts while `connecting`, `loading`, or `stale`. A
`mo-value` host in `error` sets `data-marimo-error`, `data-marimo-error-code`,
and `data-marimo-diagnostic-hint`. A render host in `error` keeps its previous
rendered files and sets `data-marimo-diagnostic-message` and
`data-marimo-diagnostic-hint`.

### Lens source attributes

Every host displaying a result writes source metadata for
[Lens](../guide/lens.md):

- `data-marimo-lens-cell-id`: cell ID whose execution produced the result
- `data-marimo-lens-selector`: selector on `mo-value` and `<marimo-output value>`
- `data-marimo-lens-output-cell-id`: cell ID on `<marimo-cell>` marking the
  cell's own output
- `data-marimo-lens-label`: target name written by Studio when the page did not
  provide its own `data-marimo-lens-label`

Hosts showing nothing clear these Studio-managed attributes while preserving
author-defined `data-marimo-lens-*` attributes.

### Page state

`<html data-marimo-studio-state>` summarizes the whole page:

| Value          | Condition                                                                                                              |
| -------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `connecting`   | At least one active source is waiting for its first state                                                              |
| `loading`      | Any host is `connecting`, `loading`, or `stale`, or a source's connection dropped less than 3 seconds ago              |
| `reconnecting` | A source's connection has been down for 3 seconds. The page keeps its last results and keeps reconnecting              |
| `ready`        | Every host is `ready`, `missing`, or `error`                                                                           |
| `error`        | A source's connection has been down for 30 seconds, its host refused Studio's token, or the connection failed for good |

`globalThis.marimoStudio.ready()` resolves when `<html data-marimo-studio-state>`
is `ready`. `globalThis.marimoStudio.diagnostics()` returns up to 200 current
[diagnostics](page-api.md#globals-and-element-properties): one per host in
`error` or `missing`, one per notebook connection that has something to
report, one per error the page's own scripts raised and did not catch, and
`state-unrecorded` while an export's controls select no recorded state.
[Codes](#codes) lists every code. On a site, the `source` field identifies
the affected notebook. Other notebooks can keep updating while that source
reconnects.

A page whose connection is `reconnecting` or lost keeps reconnecting. When
the notebook answers again, the page shows its current results and returns
to `ready` without a reload. A connection that failed for good, such as an
ended session, stays `error`.

In Studio's Preview, a host in `missing` or `error` shows which cell or value
it cannot show and why, and Preview lists the page's other diagnostics below
the page. A served or exported page shows readers an empty host instead, so a
host never keeps an earlier value beside an error.

### Connection diagnostics {#connection-diagnostics}

Each source's connection reports at most one diagnostic with scope
`runtime`: `host-unavailable`, `host-unauthorized`, `connection-failed`,
`connection-lost`, `no-runtime`, or `unauthorized`, and `host-without-widgets`
while it is live. A connection diagnostic is a `warning` while the page
reconnects and an `error` once the connection is lost. [Codes](#codes) says
what each one means.

### Notice {#notice}

The page runtime shows every diagnostic with scope `runtime` as text a reader
sees, in one element. It fills the first element with
`data-marimo-studio-notice` in the document, or adds
`<div data-marimo-studio-notice="runtime">` at the end of `<body>`, pinned to
the bottom of the viewport. Place your own element to position and style the
notice:

```html
<aside data-marimo-studio-notice class="status"></aside>
```

The element is a `role="status"` live region and carries `data-severity`,
`warning` or `error`. It holds one `<p data-marimo-diagnostic-code>` per
diagnostic, with the hint in a `<small>`, and is `hidden` while the page has
nothing to report.

The default element's style has no specificity, so any rule in the page
restyles it. Studio's Preview shows the notice inside the page, as readers
see it, and lists the page's other diagnostics below it.

On an exported page with recorded states, `<html>` also sets
`data-marimo-studio-swapping` while switching states and
`data-marimo-studio-unrecorded` while controls hold values outside the recorded
states. While it is set, the notice says the results show the last recorded
state (`state-unrecorded`).

## Events {#events}

All host events bubble and cross shadow roots (`bubbles: true`,
`composed: true`).

| Event                   | Dispatched by                                 | `detail`                                           |
| ----------------------- | --------------------------------------------- | -------------------------------------------------- |
| `marimo-cell-ready`     | `<marimo-cell>`, first result                 | `{ name, cellId, runtimeId, outputMime }`          |
| `marimo-cell-updated`   | `<marimo-cell>`, subsequent results           | `{ name, cellId, runtimeId, outputMime }`          |
| `marimo-cell-error`     | `<marimo-cell>`                               | `{ name, code, message, hint, cellId, runtimeId }` |
| `marimo-output-ready`   | `<marimo-output value>`, first result         | `{ selector, cellId, mimetype }`                   |
| `marimo-output-updated` | `<marimo-output value>`, subsequent results   | `{ selector, cellId, mimetype }`                   |
| `marimo-output-error`   | `<marimo-output value>`                       | `{ selector, cellId, code, message, hint }`        |
| `marimo-output-ready`   | `<marimo-output render>`, first render        | `RenderRecord`                                     |
| `marimo-output-updated` | `<marimo-output render>`, subsequent renders  | `RenderRecord`                                     |
| `marimo-output-error`   | `<marimo-output render>`                      | `RenderErrorDetail`                                |
| `marimo-value-updated`  | `[mo-value]`, every value including the first | `{ selector, value }`                              |
| `marimo-value-error`    | `[mo-value]`                                  | `{ selector, code, message, hint }`                |

`document` dispatches `marimo-studio:runtime-ready` whenever a notebook
connection becomes live. On a site, `event.detail.source` gives its name.
The `marimo-studio:idle` event fires when the whole page becomes `ready`.
See [Page API](page-api.md#render-records) for `RenderRecord` and
`RenderErrorDetail`.

## Codes {#codes}

Hosts write these codes to `data-marimo-diagnostic-code` and error event
details, and `marimoStudio.diagnostics()` reports them. Methods in the
[Page API](page-api.md) reject with `StudioError` carrying the same codes.

| Code                                                                        | Condition                                                                                                                                                                                           |
| --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `source-required`                                                           | The page has several sources. Select one with `source`, `mo-source`, or `connect(name)`.                                                                                                            |
| `unknown-source`                                                            | The selected notebook name is missing from the page's `view.toml`.                                                                                                                                  |
| `invalid-source`                                                            | The page's connection settings are incomplete or malformed.                                                                                                                                         |
| `cell-name-missing`                                                         | `<marimo-cell>` lacks a `name` attribute                                                                                                                                                            |
| `cell-missing`, `output-missing`                                            | Warning: the host's cell or value has no result yet. Preview names it                                                                                                                               |
| `duplicate-output-host`                                                     | Another output host already displays this target                                                                                                                                                    |
| `output-accept-conflict`                                                    | Another output host displays this target with a different `accept` list                                                                                                                             |
| `execution-failed`                                                          | The cell raised an exception. The host shows the error, and its traceback with `code`                                                                                                               |
| `execution-cancelled`                                                       | The cell run was cancelled                                                                                                                                                                          |
| `execution-skipped`                                                         | marimo skipped the cell run                                                                                                                                                                         |
| `forbidden`                                                                 | The notebook or the view's grant excludes the operation                                                                                                                                             |
| `projection-target-not-allowed`                                             | The view does not declare this value                                                                                                                                                                |
| `projection-target-empty`                                                   | Empty selector                                                                                                                                                                                      |
| `projection-target-invalid`                                                 | Name is neither a declared value nor a valid [selector](#selectors)                                                                                                                                 |
| `projection-target-too-large`                                               | Selector exceeds 4,096 bytes or 64 steps                                                                                                                                                            |
| `projection-unpaired-surrogate`                                             | Selector contains an unpaired UTF-16 surrogate                                                                                                                                                      |
| `projection-accept-invalid`                                                 | `accept` lists an unsupported media type or more than 32 entries                                                                                                                                    |
| `value-not-found`                                                           | No current value at the selector or declared JSON Pointer                                                                                                                                           |
| `value-missing`                                                             | No cell binds the variable. A `mo-value` host reports it as a warning, and `notebook.value()` rejects with it                                                                                       |
| `value-unavailable`, `output-media-unavailable`                             | The notebook disallows value reads, the value has no acceptable representation, or the transform or rules produced inconsistent results                                                             |
| `value-too-large`, `output-too-large`                                       | Value or output exceeds its byte or item limit                                                                                                                                                      |
| `value-size-mismatch`, `value-decode-failed`                                | Returned bytes failed decoding or size verification                                                                                                                                                 |
| `value-changed`                                                             | The variable or its revision changed during the read                                                                                                                                                |
| `render-host-invalid`                                                       | Render host also sets `value`                                                                                                                                                                       |
| `render-unknown`                                                            | View declares no render for that source path                                                                                                                                                        |
| `render-results-unavailable`                                                | Page runs the notebook in the browser, where server-side renders have no results                                                                                                                    |
| `render-file-unavailable`                                                   | Rendered file fetch failed. Reload the page                                                                                                                                                         |
| `render-host-unavailable`                                                   | Page could not load its render host module, as after a redeploy. Reload the page                                                                                                                    |
| `render-failed`                                                             | Provider render failed. Host exposes its diagnostics                                                                                                                                                |
| `unknown-cell`                                                              | `notebook.run()` named a cell absent from the notebook                                                                                                                                              |
| `invalid-request`                                                           | `notebook.run()` received an empty list, or the view's transform or rules failed to load                                                                                                            |
| `closed`                                                                    | Method called after `notebook.close()`                                                                                                                                                              |
| `unauthorized`                                                              | Page session ended. Open a new launch link                                                                                                                                                          |
| `unsupported-operation`, `conflict`, `not-found`, `internal`, `read-failed` | Host protocol problem passed through from the gateway                                                                                                                                               |
| `no-runtime`                                                                | The notebook has no runtime. A page on a host Studio does not start warns after 3 seconds                                                                                                           |
| `connection-failed`                                                         | The page cannot reach Studio, for example after `marimo-studio open` or `marimo-studio serve` stopped                                                                                               |
| `connection-lost`                                                           | The notebook's stream ended and has not come back                                                                                                                                                   |
| `host-unavailable`                                                          | The notebook's host stopped answering Studio                                                                                                                                                        |
| `host-unauthorized`                                                         | The notebook's host refused Studio's token. Update the token and open the site again                                                                                                                |
| `host-without-widgets`                                                      | Warning on a live notebook whose host offers no `studio.widget.read`. Controls show the value their cell rendered with. `open` uses the same code, or `attached-host` when it attached to that host |
| `page-script-error`                                                         | A page script raised an error it did not catch. `location` names where                                                                                                                              |
| `state-unrecorded`                                                          | Warning on an export whose controls select no recorded state. The page shows the last recorded one                                                                                                  |
