# Projections and custom rendering

Read when consuming dataframe values, adding custom renderers, or choosing
dynamic projection targets. Use the selected project's adapters and types.

## Consume live values

`mo-value` accepts a declared value name from `view.toml` (such as
`order-counts`) or a selector (such as `metrics.total`). It exposes the
current value as `host.marimoValue` and publishes later values through
`marimo-value-updated`. JSON-compatible Python values become
their corresponding browser values. An eager dataframe that the active Python
environment can write as Arrow IPC becomes a shared
[Flechette `Table`](https://github.com/uwdata/flechette). Treat the table as
immutable. Its primary API is `numRows`, `numCols`, `names`, `schema`,
`get(index)`, `getChild(name)`, `select(names)`, and `toColumns()`.

`getChild(name)` returns a column with `length`, `nullCount`, `at(index)`, and
`toArray()`, or `undefined` for an unknown name. `column.toArray()` returns a
typed array, such as `Float64Array` or `Int32Array`, for a numeric, date, or
timestamp column with no nulls. Dates and timestamps read as epoch
milliseconds. It returns a plain `Array` for a numeric, date, or timestamp column with a
null and for every string and boolean column, with `null` for each missing value. A list
column returns an `Array` of cells. A cell is a typed array when the batch's
list values are floats or integers up to 32 bits with no nulls, and an `Array`
otherwise. A null cell is `null`. Use `Array.from(cell)` on a non-null cell when
code needs a plain array. Copy an array
from `toArray()` before sorting or writing to it, because it can be the table's
own array.

64-bit integers read as numbers, and reading a value beyond
`Number.MAX_SAFE_INTEGER` throws.

Read columns for charts, tables, and aggregates. `table.toArray()` and
`table.get(index)` build one object per row: on a 1,000,000-row table in
Chromium, `table.toArray()` took about 300 ms and `toArray()` on one float
column about 1 ms. Each `toArray()` call on a string column decodes it again,
so keep the result. The
[value codecs reference](https://marimo-team.github.io/marimo-studio/reference/projections#value-codecs)
has the column table.

Page code follows a value with `notebook.follow(name, listener)` from the
`marimo-studio` module. The listener gets the value's `status`, `value`,
`revision`, `freshness`, and `error` now and after each change. `status` uses the
words of a host's `data-state`, and `value` stays the same object until the value
changes. The React starters wrap it as `useNotebookValue(name)`, the Svelte
starter as the `notebookValue(name)` store, and Notebook Kit as the
`notebookValue(name)` generator. Keep an explicit `mo-value` host in authored
source, or a `[values.NAME]` entry in `view.toml`, so the view may read the name.
A host and a follower of one value share one read.

`table[DATA_SOURCE]`, with `DATA_SOURCE` imported from `marimo-studio`, holds a
table's codec, fingerprint, and shared Arrow IPC bytes. Copy the bytes before
mutating them.

A host whose cell was edited or whose inputs changed since it ran stays
`data-state="ready"` and carries `data-freshness="outdated"` with
`data-freshness-reason` `replaced`, `updated`, or `edited`.

Materialize lazy or remote dataframe queries in the notebook before projecting
them. The notebook's kernel needs PyArrow, or another Arrow writer, to read a
dataframe as Arrow. A projected dataframe must encode within 64 MiB of Arrow
IPC. Any other value travels as JSON within 1,000,000 bytes.
Filter, aggregate, or split larger tables into separate notebook values, then
select one at runtime as described in [Select targets](#select-targets).

## Select targets

`<marimo-cell name="...">` takes the name of a notebook cell's function.
Literal `name`, `value`, and `mo-value` selectors need no wildcard.
Add `data-marimo-allow="*"` when runtime code intentionally selects a target
that the provider cannot enumerate from source. `view export` refuses a view
with a wildcard host, because an export records only the values the page
declares.

When a table exceeds the 64 MiB Arrow limit, publish a compact index
table plus a dictionary of per-item frames with string keys, such as
`details = {str(key): frame for key, frame in groups}` and
`default_details = details[default_key]`. Start the host on `default_details`,
then change its selector to a key read from a row of the index table:

```html
<span id="details" hidden mo-value="default_details" data-marimo-allow="*"></span>
```

```js
const select = (key) =>
  document.getElementById("details").setAttribute("mo-value", `details[${JSON.stringify(key)}]`);
```

Keep the key as a column in each frame so the view can match arriving rows to
the current selection. A wildcard host resolves its target while the notebook
runs.

Views change notebook state through native marimo controls. Project a
control's cell with `<marimo-cell>`, and keep other selection state in the
browser.

Reconsider the projection kind before changing notebook code to make a
projection host render. Presentation requirements stay in the view when the
notebook already defines the intended value.

## Connect custom results to their producers

The `data-marimo-lens-*` attributes name each custom result, the notebook
inputs it shows, and the source that renders it. Keep metadata on authored
regions and projection hosts, outside native marimo output subtrees.

Custom JavaScript rendering must consume live projections, handle their
updates, and declare every kernel input:

- Place hidden `mo-value` hosts directly inside the result, or use
  `data-marimo-lens-inputs="rows-data summary-data"` to reference projection hosts by
  unique, stable HTML IDs in the same document. Include every input, including
  shared inputs used through JS transforms. References must point directly to
  mounted `mo-value`, `marimo-output`, or `marimo-cell` hosts. Missing or duplicate
  IDs leave the result without its inputs. Never fabricate runtime metadata.
- Annotate individual metrics, rows, charts, and report pages. Prefer narrow
  selectors such as `summary.events`. Bind dynamic selectors and source IDs to
  the state that renders the result. Use `data-marimo-allow="*"` for selectors
  the provider cannot bound at build time.
- Link browser-only aggregates to their actual kernel inputs and label the
  browser calculation. Canvas and PDF picking is limited to the chart or page
  unless the renderer supplies finer DOM targets.
- Set `aria-busy="true"` during asynchronous rendering and clear it on completion.
  Verify selection and producer context after data updates. These links declare
  dependencies, not automatic JS dataflow or historical values.
- Studio supplies native projection labels. Give custom regions a
  `data-marimo-lens-label` and optional `data-marimo-lens-detail`. Display text
  supplements the source links that connect results to the analytical graph.
- Give custom regions a `data-marimo-lens-render-source` JSON reference with
  their actual project-relative source `path` and optional `symbol`. Keep it
  current as source moves. Use `data-marimo-lens-context` on a chart, card, or
  section when it defines the intended image context for selections.
