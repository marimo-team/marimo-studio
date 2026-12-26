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

| Attribute                 | Applies to                            | Contract                                                                                                                               |
| ------------------------- | ------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `name`                    | `<marimo-cell>`                       | Cell function name. Changing it retargets the host                                                                                     |
| `value`                   | `<marimo-output>`                     | A [value name](#value-names)                                                                                                           |
| `accept`                  | `<marimo-output value>`               | Up to 32 image types from `image/svg+xml`, `image/png`, `image/jpeg`, `image/gif`, separated by spaces or commas. Read once on connect |
| `render`                  | `<marimo-output>`                     | Project-relative path of a provider render source, such as `main.typ`                                                                  |
| `mo-value`                | Any element                           | A [value name](#value-names). Changing it retargets the host                                                                           |
| `data-marimo-allow="*"`   | `<marimo-output value>`, `[mo-value]` | Permits page code to switch the target to any selector at runtime. Rejected by `export`                                                |
| `data-marimo-studio-site` | Any host                              | Reserved. Written by Studio during builds                                                                                              |

`render` cannot appear with `value`, `accept`, or `data-marimo-allow`. A host
cannot be nested inside another host.

## Results of another notebook {#several-notebooks}

A page that reads several notebooks puts a notebook's name and a colon in
front of each cell name and value name:

```html
<marimo-cell name="lab:controls"></marimo-cell>
<marimo-output value="theory:chart"></marimo-output>
<strong mo-value="lab:summary.total"></strong>
<span mo-value="lab:summary" data-marimo-allow="lab:*"></span>
```

`lab` and `theory` are the names under `[sources]` in `view.toml`. A page with
one source leaves the name out. The same text names the result in page code,
Typst and LaTeX commands, Quarto shortcodes, events, and diagnostics. Values
in `[sources.lab.values.NAME]` keep their plain names there.

A name without a source on a page with several reports `source-required`, whose
hint lists the names to write, such as `lab:total or theory:total`. A source
the view does not declare reports `unknown-source`.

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
`notebook.value()` or `notebook.follow()`:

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

`mo-value` hosts, `notebook.value()`, and `notebook.follow()` decode values in
one of two codecs:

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
`"arrow-ipc-v1"`. `notebook.follow()` reads as a `mo-value` host does unless
`options.codec` names one codec. A `<marimo-output>` host renders at most 5,000,000 bytes.

## States {#states}

Each host reflects its lifecycle on `data-state`:

| `data-state` | Meaning                                                                   |
| ------------ | ------------------------------------------------------------------------- |
| `connecting` | No notebook state has arrived yet. Host is empty                          |
| `loading`    | Waiting for a result. Host is empty                                       |
| `updating`   | Showing the previous result while a new one arrives                       |
| `ready`      | Showing the current result                                                |
| `missing`    | No result yet. Once the notebook has run, Preview names the cell or value |
| `error`      | Showing an error and setting `data-marimo-diagnostic-code`                |

Busy hosts set `aria-busy="true"`: `<marimo-cell>` while `connecting` or
`loading`, and all other hosts while `connecting`, `loading`, or `updating`. A
`mo-value` host in `error` sets `data-marimo-error`, `data-marimo-error-code`,
and `data-marimo-diagnostic-hint`. A render host in `error` keeps its previous
rendered files and sets `data-marimo-diagnostic-message` and
`data-marimo-diagnostic-hint`.

### Freshness {#freshness}

A `<marimo-cell>`, `<marimo-output value>`, or `mo-value` host that shows a
result also says whether that result is up to date with the notebook, by the
[host protocol](../concepts/host-protocol.md)'s freshness rule:

| Attribute               | Values                         |
| ----------------------- | ------------------------------ |
| `data-freshness`        | `current` or `outdated`        |
| `data-freshness-reason` | Why an `outdated` result is so |

| Reason     | Condition                                                                         |
| ---------- | --------------------------------------------------------------------------------- |
| `replaced` | A cell that bound a value the result depends on ran again, or the host's cell did |
| `updated`  | A value the result depends on changed in place, as when a control moves           |
| `edited`   | The code of the cell, or of a cell it depends on, changed since it ran            |

`data-state` and `data-freshness` are independent: after an edit that nobody has
run, a host stays `ready` and becomes `outdated`. The attributes are absent
while a host shows no result and while the cell behind it runs. A
`<marimo-output render>` host has neither.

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

| Value          | Condition                                                                                                                                               |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `connecting`   | Before a notebook's first state arrives                                                                                                                 |
| `loading`      | While any host is `connecting`, `loading`, or `updating`, while one of several notebooks connects, or when a connection dropped less than 3 seconds ago |
| `reconnecting` | A connection has been down for 3 seconds. The page keeps its last results and keeps reconnecting                                                        |
| `ready`        | Every host is `ready`, `missing`, or `error`                                                                                                            |
| `error`        | Every notebook's connection has been down for 30 seconds or failed for good                                                                             |

`globalThis.marimoStudio.ready()` resolves when `<html data-marimo-studio-state>`
is `ready`. `globalThis.marimoStudio.diagnostics()` returns up to 200 current
[diagnostics](page-api.md#globals-and-element-properties): one per host in
`error` or `missing`, one per notebook whose connection failed, one per error
the page's own scripts raised and did not catch, and `state-unrecorded` while
an export's controls select no recorded state. [Codes](#codes) lists every
code. A host in `missing` counts once its notebook has run a cell.

In Studio's Preview, a host in `missing` or `error` shows which cell or value
it cannot show and why. Preview lists the diagnostics of hosts and scripts over
the page, without the errors of the notebook's own cells, which the page and
marimo show. A served or exported page shows readers an empty host instead, so a
host never keeps an earlier value beside an error.

A page whose connection is `reconnecting` or lost keeps reconnecting. When
the notebook answers again, the page shows its current results and returns
to `ready` without a reload. A connection that failed for good, such as an
ended session, stays `error`.

### Connection diagnostics {#connection-diagnostics}

Each notebook's connection reports at most one diagnostic with scope
`runtime`:

| Code                | Severity           | Condition                                                                                             |
| ------------------- | ------------------ | ----------------------------------------------------------------------------------------------------- |
| `host-unavailable`  | `warning`, `error` | The notebook's host stopped answering Studio                                                          |
| `host-unauthorized` | `error`            | The notebook's host refused Studio's token. Run `marimo-studio open` again                            |
| `connection-failed` | `warning`, `error` | The page cannot reach Studio, for example after `marimo-studio open` or `marimo-studio serve` stopped |
| `connection-lost`   | `warning`, `error` | The notebook's stream ended and has not come back                                                     |
| `no-runtime`        | `warning`          | A notebook on a host that Studio does not start has had no runtime for 3 seconds                      |
| `unauthorized`      | `error`            | The page's session ended                                                                              |

A connection diagnostic is a `warning` while the page reconnects and an
`error` once the connection is lost.

On an exported page with recorded states, `<html>` also sets
`data-marimo-studio-swapping` while switching states and
`data-marimo-studio-unrecorded` while controls hold values outside the recorded
states. While it is set, the page's notice says that the results show the last
recorded state.

### Notice {#notice}

The notice tells readers what the connection diagnostics report, and that an
export's controls select no recorded state. Studio fills the first element with
`data-marimo-studio-notice` in the document, or adds one at the end of
`<body>`, pinned to the bottom of the viewport. Place your own element to
position and style it:

```html
<aside data-marimo-studio-notice class="status"></aside>
```

The element is a `role="status"` live region and carries `data-severity`,
`warning` or `error`. It holds one `<p data-marimo-diagnostic-code>` per
diagnostic, with the hint in a `<small>`, and is `hidden` while the page has
nothing to report. The default element's style has no specificity, so any rule
in the page restyles it. `controls-unread` concerns the view's author and stays
out of it. In Studio, Preview says itself what the connection lacks, so the
page's notice stays empty there.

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
connection becomes live. For [another notebook](#several-notebooks),
`event.detail.source` holds its name.
The `marimo-studio:idle` event fires when the whole page becomes `ready`.
See [Page API](page-api.md#render-records) for `RenderRecord` and
`RenderErrorDetail`.

## Codes {#codes}

Hosts write these codes to `data-marimo-diagnostic-code` and error event
details, and `marimoStudio.diagnostics()` reports them. Methods in the
[Page API](page-api.md) reject with `StudioError` carrying the same codes.

| Code                                                                                      | Condition                                                                                                                                 |
| ----------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `cell-name-missing`                                                                       | `<marimo-cell>` lacks a `name` attribute                                                                                                  |
| `duplicate-cell-host`                                                                     | Another host already displays this cell                                                                                                   |
| `duplicate-output-host`                                                                   | Another output host already displays this target                                                                                          |
| `output-accept-conflict`                                                                  | Another output host displays this target with a different `accept` list                                                                   |
| `cell-missing`, `output-missing`                                                          | Warning: the host's cell or value has no result yet. Preview names it                                                                     |
| `execution-failed`                                                                        | The cell raised an exception. The host shows the error, and the traceback with `code`                                                     |
| `execution-cancelled`                                                                     | The cell run was cancelled                                                                                                                |
| `execution-skipped`                                                                       | marimo skipped the cell run                                                                                                               |
| `forbidden`                                                                               | The view's `capabilities` grant leaves out the operation                                                                                  |
| `projection-target-not-allowed`                                                           | The view does not declare this value, or does not show this cell or control                                                               |
| `projection-target-empty`                                                                 | Empty selector                                                                                                                            |
| `projection-target-invalid`                                                               | Name is neither a declared value nor a valid [selector](#selectors), or `notebook.set()` got more than a variable                         |
| `projection-target-too-large`                                                             | Selector exceeds 4,096 bytes or 64 steps                                                                                                  |
| `projection-unpaired-surrogate`                                                           | Selector contains an unpaired UTF-16 surrogate                                                                                            |
| `projection-accept-invalid`                                                               | `accept` lists an unsupported media type or more than 32 entries                                                                          |
| `value-not-found`                                                                         | No current value at the selector or declared JSON Pointer                                                                                 |
| `value-missing`                                                                           | No cell binds the variable. A `mo-value` host warns, and `notebook.value()` and `notebook.set()` reject with it                           |
| `value-unavailable`, `output-media-unavailable`                                           | Value has no acceptable representation, or its transform, rules, or representation is nondeterministic. Message ends with the fix         |
| `value-too-large`, `output-too-large`                                                     | Value or output exceeds its byte or item limit                                                                                            |
| `value-size-mismatch`, `value-decode-failed`                                              | Returned bytes failed decoding or size verification                                                                                       |
| `value-changed`                                                                           | Variable revision kept changing across read retries                                                                                       |
| `render-host-invalid`                                                                     | Render host also sets `value`                                                                                                             |
| `render-unknown`                                                                          | View declares no render for that source path                                                                                              |
| `source-required`, `unknown-source`                                                       | A page that reads several notebooks got a name without its source, or a source its view does not declare                                  |
| `render-results-unavailable`                                                              | Page runs the notebook in the browser, where server-side renders have no results                                                          |
| `render-file-unavailable`                                                                 | Rendered file fetch failed. Reload the page                                                                                               |
| `render-host-unavailable`                                                                 | Page could not load its render host module, as after a redeploy. Reload the page                                                          |
| `render-failed`                                                                           | Provider render failed. Host exposes its diagnostics                                                                                      |
| `unknown-cell`                                                                            | `notebook.run()` named a cell absent from the notebook                                                                                    |
| `invalid-request`                                                                         | `notebook.run()` or `notebook.set()` received nothing, a control does not take the value, or the view's transform or rules failed to load |
| `closed`                                                                                  | Method called after `notebook.close()`                                                                                                    |
| `unauthorized`                                                                            | The page's session ended. The message says how to open the page again                                                                     |
| `no-runtime`, `unsupported-operation`, `conflict`, `not-found`, `internal`, `read-failed` | Host protocol problem passed through from the gateway                                                                                     |
| `connection-failed`                                                                       | The page could not reach Studio                                                                                                           |
| `host-unavailable`                                                                        | The notebook's host did not answer Studio                                                                                                 |
| `host-unauthorized`                                                                       | The notebook's host refused Studio's token                                                                                                |
| `controls-unread`                                                                         | Warning on a live notebook whose host offers no `studio.widget.read`. Controls show the value their cell rendered with                    |
| `page-script-error`                                                                       | A page script raised an error it did not catch. `location` names where                                                                    |
| `state-unrecorded`                                                                        | Warning on an export whose controls select no recorded state. The page shows the last recorded one                                        |
