---
title: Place results on a page
description: Place notebook cells, outputs, values, and rendered files on a view page with hosts, and connect page JavaScript with the marimo-studio module.
---

# Place results on a page

Place notebook results on a view [page](../reference/glossary.md#page) with
HTML [hosts](../reference/glossary.md#host), and read notebook state from
JavaScript with the `marimo-studio` module:

```html
<main id="app-shell">
  <marimo-cell name="region_control"></marimo-cell>
  <marimo-output value="quarterly_chart"></marimo-output>
  <p>Orders: <strong mo-value="summary.orders"></strong></p>
</main>
```

Pick a region or result kind below to see how each host maps back to its cell
in `analysis.py`:

<llm-exclude>

<StudioResultMap />

</llm-exclude>

The examples below refer to three cells in `analysis.py`:

```python
@app.cell
def region_control(mo):
    region = mo.ui.dropdown(["North", "South"], value="North", label="Region")
    region
    return (region,)


@app.cell
def quarterly_section(mo, orders, plot_quarters, region):
    quarterly_chart = plot_quarters(orders, region.value)
    mo.vstack([mo.md("### Orders per quarter"), quarterly_chart])
    return (quarterly_chart,)


@app.cell
def summary(orders, region):
    rows = orders[orders["region"] == region.value]
    summary = {"orders": len(rows), "region": region.value}
    return (summary,)
```

Every host updates automatically when its notebook cell reruns, with no view
rebuild. Keep all hosts inside the single `id="app-shell"` element created by
each starter. The HTML provider rejects hosts outside `#app-shell`.

## Place a cell

`<marimo-cell name="...">` displays a cell as marimo renders it: output, live
controls, console output, and errors.

```html
<marimo-cell name="region_control"></marimo-cell>
```

`name` matches the cell's Python function name (`region_control` for
`def region_control(mo):`). Name a cell in marimo's **Name** field or by
renaming the function in the file. Run
`marimo-studio notebook inspect --target analysis.py` to list every cell and
its name. Place each cell at most once per page. A second `<marimo-cell>` for
the same cell reports `duplicate-cell-host`.

## Place one output

`<marimo-output value="...">` renders one variable using marimo's output
renderer without the rest of the cell's output. Even though `quarterly_section`
displays a heading and a chart, this host places only the chart:

```html
<marimo-output value="quarterly_chart"></marimo-output>
```

Add `accept` to request an image representation instead of marimo's native
renderer. The host displays the first listed media type the value supports:

```html
<marimo-output value="quarterly_chart" accept="image/svg+xml image/png"></marimo-output>
```

Supported image types are `image/svg+xml`, `image/png`, `image/jpeg`, and
`image/gif`. Matplotlib figures and Altair charts served as PNG carry display
metadata at 2x pixel density for sharp high-DPI rendering. SVGs render at their
intrinsic dimensions, and images with explicit display metadata (such as
`IPython.display.Image(data, width=300)`) preserve that size and aspect ratio.

## Place a value

Add `mo-value` to any HTML element to display a notebook value inline or read
it in JavaScript. The attribute takes a
[selector](../reference/projections.md#selectors) or a
[declared value](values.md) name from `view.toml`:

```html
<p>
  Orders in <span mo-value="summary.region"></span>:
  <strong mo-value="summary.orders"></strong>
</p>
```

Numbers, strings, and booleans render as text, `None` as an empty string, lists
and dictionaries as JSON, and dataframes as `N rows × M columns`. To consume
the decoded data in JavaScript, keep the host and
[follow the value](../reference/page-api.md#follow) by the same name:

```html
<span hidden mo-value="summary.orders"></span>
<script type="module">
  import { connect } from "marimo-studio";

  const notebook = await connect();
  notebook.follow("summary.orders", ({ status, value }) => {
    if (status === "ready") console.log("orders", value);
  });
</script>
```

The host declares the selector, so the view may read it. A `[values.NAME]` entry
in `view.toml` declares a value without a host. `element.marimoValue` and the
`marimo-value-updated` event also carry a host's value.

Dataframes from pandas, Polars, or PyArrow arrive as Arrow IPC decoded into a
[Flechette](https://github.com/uwdata/flechette) `Table`. Other values arrive
as JSON. See [Read and transform values](values.md) for selector syntax,
transforms, conversion rules, and `data-marimo-allow="*"`.

## Show a rendered file

`<marimo-output render="...">` displays files compiled by a view provider from
notebook results, such as a PDF produced from `main.typ`:

```html
<marimo-output render="main.typ"></marimo-output>
```

By default, the host renders PDFs page by page and displays images, video,
audio, or HTML in a sandboxed frame with a toolbar and a **Download** link. A
PDF also gets an **Open** link, which hands it to the browser's own viewer. On
a phone the pages fill the width, and on any touch screen both links grow to
thumb size.
Placing child markup inside the host overrides the default viewer so page code
can render the files from `host.marimoRender`. The built-in Typst and LaTeX
providers generate this page automatically.

## Read the notebook from page code

Every served page maps the `marimo-studio` module for programmatic access:

```html
<script type="module">
  import { connect } from "marimo-studio";

  const notebook = await connect();
  notebook.subscribe(() => {
    console.log(notebook.cell("summary")?.status);
  });

  const { value } = await notebook.value("summary.orders");
  console.log(value);

  document.querySelector("#refresh").addEventListener("click", () => {
    notebook.run(["summary"]);
  });
</script>
```

`connect()` resolves once initial notebook state arrives. `notebook.value()`
reads a value once and `notebook.follow()` keeps reading it. Both require the
`values` capability and a declared value name or selector.
`notebook.run()` requires `run`. Calls outside the view's capabilities reject
with a `StudioError` whose `code` is `forbidden`. See
[Page API](../reference/page-api.md).

## Wait until the page is ready

`<html data-marimo-studio-state>` transitions through `connecting`, `loading`,
`ready`, and `error`. Individual hosts carry `data-state`: `connecting`,
`loading`, `updating` (while a rerun is in flight), `ready`, `missing`, or
`error`. A host whose cell was edited or whose inputs changed since it ran carries
`data-freshness="outdated"`. Await full page readiness before measuring or screenshotting:

```js
await globalThis.marimoStudio.ready();
```

See [Hosts, states, and events](../reference/projections.md) for every state,
attribute, and event.

## Load external libraries and data

View pages can load scripts, stylesheets, fonts, images, and data from any
`https:` origin and the view's own origin. Plain `http:` subresources from
other hosts are blocked. Studio serves pages with a
[content security policy](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CSP)
that permits `eval` for charting libraries such as Vega. Review
[Serve views to readers](serve.md#security) before exposing third-party scripts
on a public deployment.

## Validate the page

Check host names and value reads before sharing a view:

```console
marimo-studio validate dashboard --target analysis.py
marimo-studio validate dashboard --target analysis.py --level runtime
```

The default `static` level checks every host name against the saved notebook's
cells. `--level runtime` runs the notebook on a marimo host and verifies every
declared value and output.
