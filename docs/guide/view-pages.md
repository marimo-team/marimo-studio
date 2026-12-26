---
title: Display outputs and variables
description: Build a view from cell outputs and Python variables. Choose what marimo renders and what you format yourself in HTML or JavaScript.
---

# Display outputs and variables {#use-cells-and-variables-on-a-page}

Choose **South** in either dropdown. The chart in your view updates
alongside the one in the notebook, and the order count changes from
**534** to **430**.

<llm-exclude>

<StudioResultMap />

</llm-exclude>

In `index.html`, choose how to display each result.

- **A cell’s output.** Use `marimo-cell` to show the whole `region_control` cell.
- **A single variable.** Use `marimo-output` to show just the chart.
- **A value in your own text.** Use `mo-value` to insert the order count.

```html
<main id="app-shell">
  <marimo-cell name="region_control"></marimo-cell>
  <marimo-output value="quarterly_chart"></marimo-output>
  <p>Orders: <strong mo-value="summary.orders"></strong></p>
</main>
```

::: details See the Python behind the dashboard

This is the whole `analysis.py`. Run it with
`uvx marimo edit --sandbox analysis.py`, which installs the packages its
header lists.

```python
# /// script
# dependencies = ["marimo", "matplotlib", "pandas"]
# ///
import marimo

app = marimo.App()


@app.cell
def _():
    import marimo as mo
    import matplotlib.pyplot as plt
    import pandas as pd
    return mo, pd, plt


@app.cell
def _(pd):
    _regions = ["North"] * 534 + ["South"] * 430
    orders = pd.DataFrame(
        {
            "region": _regions,
            "quarter": [f"Q{index % 4 + 1}" for index in range(len(_regions))],
        }
    )
    return (orders,)


@app.cell
def _(plt):
    def plot_quarters(orders, region):
        counts = orders[orders["region"] == region].groupby("quarter").size()
        figure, axes = plt.subplots(figsize=(5, 3))
        axes.bar(counts.index, counts.values)
        axes.set_title(f"{region} orders")
        return figure
    return (plot_quarters,)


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


if __name__ == "__main__":
    app.run()
```

:::

When the kernel reruns a cell, Studio updates the corresponding [elements](../reference/glossary.md#host)
in place. Keep them inside the starter’s `<main id="app-shell">` element.
The HTML provider rejects hosts outside `#app-shell`.

## Show a cell’s output {#place-a-cell}

`<marimo-cell name="...">` displays a cell as marimo renders it: output, live
controls, console output, and errors.

```html
<marimo-cell name="region_control"></marimo-cell>
```

`name` matches the cell's Python function name (`region_control` for
`def region_control(mo):`). Name a cell in marimo's **Name** field or by
renaming the function in the file. Run
`uvx marimo-studio notebook inspect --target analysis.py` to list every cell and
its name. You can display the same cell in several places. Each copy updates
when the cell runs.

## Render a single variable {#place-one-output}

The `quarterly_section` cell displays a heading and a chart. To show just
the chart, use the Python variable `quarterly_chart` with `<marimo-output>`.

```html
<marimo-output value="quarterly_chart"></marimo-output>
```

Add `accept` to request an image representation instead of marimo's native
renderer. The host displays the first listed media type the value supports.
A page reads each value one way, so use this host in place of the one above,
not beside it:

```html
<marimo-output value="quarterly_chart" accept="image/svg+xml image/png"></marimo-output>
```

Supported image types are `image/svg+xml`, `image/png`, `image/jpeg`, and
`image/gif`. Matplotlib figures and Altair charts served as PNG carry display
metadata at 2x pixel density for high-DPI displays. SVGs render at their
intrinsic dimensions, and images with explicit display metadata (such as
`IPython.display.Image(data, width=300)`) preserve that size and aspect ratio.

## Read a variable in HTML or JavaScript {#place-a-value}

Add `mo-value` to an HTML element to display data from your kernel. Use a
[selector](../reference/projections.md#selectors) such as `summary.orders`
or a [value you declared](values.md) in `view.toml`.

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
in `view.toml` declares a value without a host.

Dataframes and lists of records normally arrive as [Apache Arrow](https://arrow.apache.org/)
tables. Studio decodes them into a
[Flechette](https://github.com/uwdata/flechette) `Table`. Other values arrive
as JSON. See [Read and transform values](values.md) for selector syntax,
transforms, conversion rules, and `data-marimo-allow="*"`.

## Show a rendered file

Use `<marimo-output render="...">` to show a file your view provider generates,
such as a PDF compiled from `main.typ`.

```html
<marimo-output render="main.typ"></marimo-output>
```

By default, the host renders PDFs page by page and displays images, video,
audio, or HTML in a sandboxed frame with a toolbar and a **Download** link. A
PDF also gets an **Open** link, which hands it to the browser's own viewer. On
a phone the pages fill the width, and on any touch screen both links grow to
thumb size. Placing child markup inside the host overrides the default viewer
so page code can render the files from `host.marimoRender`. The built-in
Typst and LaTeX providers generate a page with this host.

## Rerun a cell with a button {#read-the-notebook-from-page-code}

Give your view the `values` and `run` capabilities. Use `mo-value` to show
the order count and `notebook.run()` to rerun the `summary` cell when a
reader clicks **Refresh orders**.

```html
<p>Orders: <strong mo-value="summary.orders"></strong></p>
<button id="refresh" type="button">Refresh orders</button>
<script type="module">
  import { connect } from "marimo-studio";

  const notebook = await connect();
  const refresh = document.querySelector("#refresh");
  refresh.addEventListener("click", () => {
    notebook.run(["summary"]).catch(console.error);
  });
  notebook.subscribe(() => {
    const status = notebook.cell("summary")?.status;
    refresh.disabled = status === "queued" || status === "running";
  });
</script>
```

`connect()` resolves when the initial notebook state arrives. `run()` resolves
when marimo accepts the request. The button stays disabled while the cell
is queued or running. When it finishes, `mo-value` displays the latest count.
To read a cell's output in a script, show the cell with `<marimo-cell>` or
list it in [`cells`](../reference/configuration.md#view-toml) in `view.toml`.
If your view lacks a required capability, the call rejects with
`StudioError` and the code `forbidden`. See [Page API](../reference/page-api.md)
for the full list of methods and errors.

## Draw your own control {#set-a-control}

A `<marimo-cell>` shows marimo's slider as marimo draws it. To use an input of
your own, set the slider by its variable. For the slider `threshold` in the cell
`settings`, give your view the `values` and `controls` capabilities and list the
cell in `view.toml`:

```toml
capabilities = ["values", "controls"]
cells = ["settings"]
```

```html
<label>Threshold <input id="threshold" type="range" min="0" max="100" /></label>
<p>Orders: <strong mo-value="summary.orders"></strong></p>
<script type="module">
  import { connect } from "marimo-studio";

  const notebook = await connect();
  document.querySelector("#threshold").addEventListener("change", ({ target }) => {
    notebook.set({ threshold: target.valueAsNumber }).catch(console.error);
  });
</script>
```

marimo runs the cells that read `threshold`, and `mo-value` displays the new
count. An exported page shows the state
[recorded](recorded-states.md) for the value. See
[`set()`](../reference/page-api.md#set) for the values each control takes.

## Wait until the page is ready

`<html data-marimo-studio-state>` transitions through `connecting`, `loading`,
`reconnecting`, `ready`, and `error`. Individual hosts carry `data-state`:
`connecting`, `loading`, `updating` (while a rerun is in flight), `ready`,
`missing`, or `error`. A host whose cell was edited or whose inputs changed
since it ran carries `data-freshness="outdated"`. Await full page readiness
before measuring or screenshotting:

```js
await globalThis.marimoStudio.ready();
```

When the notebook's host stops answering, the page keeps its results, says
so in a notice at the bottom of the viewport, and picks the notebook up
again when it answers. To place or style that notice, add an element with
`data-marimo-studio-notice`, as
[Connection notice](../reference/projections.md#connection-notice) shows.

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

Check cell names and variable references before sharing your view.

```sh
# dashboard  View to check
# --target   Notebook to check
# --level    Check the values in a running kernel

uvx marimo-studio validate \
  dashboard \
  --target analysis.py

uvx --with "marimo>=0.26.0" \
  marimo-studio validate \
  dashboard \
  --target analysis.py \
  --level runtime
```

The default `static` level checks every host name against the saved notebook's
cells. `--level runtime` runs the notebook on a marimo host and verifies every
declared value and output.
