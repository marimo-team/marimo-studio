# Results in page code

## Read results from a script

```js
import { connect } from "marimo-studio";

const notebook = await connect();
const { value } = await notebook.value("metrics.total");
const stop = notebook.follow("orders", ({ status, value, freshness, error }) => {});
notebook.subscribe((snapshot) => console.log(snapshot.cells));
await notebook.run(["summary"]);
await notebook.set({ threshold: 5 });
```

A script reads what the page declares: the target of an element, or a name below
`[values.NAME]` in `view.toml`. `notebook.cell(name)` returns a cell's `status`,
`output`, `freshness`, and `error`. List a cell that no element shows in
`cells = ["summary"]` in `view.toml`. A failed call rejects with a `StudioError`
that has a stable `code`.

`set()` moves a marimo control from a control the page draws, by the variable that
holds it. The page needs `controls`, and must show the control's cell or list it in
`cells`.

Keep what only the page needs, such as an open tab, in the URL fragment. Read
what Python needs with `mo.query_params()`.

## Declare a value {#declare-a-value}

Declare a value in `view.toml` when the page needs a part of a variable or another
shape of it:

```toml
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
pointer = "/rows"
transform = "transforms.py:count_by_region"
accept = ["application/json"]
```

Use the name like any other, as in `mo-value="order-counts"`. `pointer` is a
[JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901) into the variable.
`transform` is a function in a file of the view, or one Python expression that
gives a function. `accept` limits the media types, with `"*/*"` for marimo's own
display. Each file in `rules` defines `register(rules)` and adds converters.

## Show results of another notebook

Name it in the first notebook's script header, or in a `studio.toml` for a folder
of notebooks, and grant it in `view.toml`:

```python
# [tool.marimo-studio.sources.rates]
# notebook = "rates.py"
```

```toml
[sources.rates]
capabilities = ["values"]
```

Write its name in front of a result: `mo-value="rates:usd"`,
`<marimo-cell name="rates:chart">`, `notebook.value("rates:usd")`. Names without
a prefix keep meaning the first notebook.

## Work with values and tables

`mo-value` accepts a declared value name from `view.toml` (such as
`order-counts`) or a selector (such as `metrics.total`). It exposes the
current value as `element.marimoValue` and publishes later values through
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
words of an element's `data-state`, and `value` stays the same object until the value
changes. The React starters wrap it as `useNotebookValue(name)`, the Svelte
starter as the `notebookValue(name)` store, and Notebook Kit as the
`notebookValue(name)` generator. Keep an explicit `mo-value` element in authored
source, or a `[values.NAME]` entry in `view.toml`, so the view may read the name.
An element and a follower of one value share one read.

`table[DATA_SOURCE]`, with `DATA_SOURCE` imported from `marimo-studio`, holds a
table's codec, fingerprint, and shared Arrow IPC bytes. Copy the bytes before
mutating them.

An element whose cell was edited or whose inputs changed since it ran stays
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
that the provider cannot enumerate from source. `export` refuses a view
with a wildcard element, because an export records only the values the page
declares.

When a table exceeds the 64 MiB Arrow limit, publish a compact index
table plus a dictionary of per-item frames with string keys, such as
`details = {str(key): frame for key, frame in groups}` and
`default_details = details[default_key]`. Start the element on `default_details`,
then change its selector to a key read from a row of the index table:

```html
<span id="details" hidden mo-value="default_details" data-marimo-allow="*"></span>
```

```js
const select = (key) =>
  document.getElementById("details").setAttribute("mo-value", `details[${JSON.stringify(key)}]`);
```

Keep the key as a column in each frame so the view can match arriving rows to
the current selection. A wildcard element resolves its target while the notebook
runs.

Views change notebook state through native marimo controls. Project a
control's cell with `<marimo-cell>`, and keep other selection state in the
browser.

Reconsider the projection kind before changing notebook code to make a
result render. Presentation requirements stay in the view when the
notebook already defines the intended value.

## Connect custom results to their producers

The `data-marimo-lens-*` attributes name each custom result, the notebook
inputs it shows, and the source that renders it. Keep metadata on authored
regions and elements, outside native marimo output subtrees.

Custom JavaScript rendering must consume live projections, handle their
updates, and declare every kernel input:

- Place hidden `mo-value` elements directly inside the result, or use
  `data-marimo-lens-inputs="rows-data summary-data"` to reference elements by
  unique, stable HTML IDs in the same document. Include every input, including
  shared inputs used through JS transforms. References must point directly to
  mounted `mo-value`, `marimo-output`, or `marimo-cell` elements. Missing or duplicate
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
