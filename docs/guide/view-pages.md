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

When the kernel reruns a cell, Studio updates its elements in place. Keep them
inside the starter’s `<main id="app-shell">`. A page with one outside it does
not build.

## Show a cell’s output {#place-a-cell}

`<marimo-cell name="...">` displays a cell as marimo renders it: output, live
controls, console output, and errors.

```html
<marimo-cell name="region_control"></marimo-cell>
```

`name` matches the cell's Python function name (`region_control` for
`def region_control(mo):`). Name a cell in marimo's **Name** field or by
renaming the function in the file. **Results** in Studio lists every named cell.
You can display the same cell in several places. Each copy updates
when the cell runs.

## Render a single variable {#place-one-output}

The `quarterly_section` cell displays a heading and a chart. To show just
the chart, use the Python variable `quarterly_chart` with `<marimo-output>`.

```html
<marimo-output value="quarterly_chart"></marimo-output>
```

Add `accept` to show an image in place of marimo's own rendering. The page shows
the first listed type the value supports. A page shows each value one way, so
replace the first element with this one:

```html
<marimo-output value="quarterly_chart" accept="image/svg+xml image/png"></marimo-output>
```

See [Images](../reference/projections.md#images) for the types and sizes.

## Read a variable in HTML or JavaScript {#place-a-value}

Add `mo-value` to an HTML element to display data from your kernel. Use a
[selector](../reference/projections.md#selectors) such as `summary.orders`
or the name of a [value you transform](values.md).

```html
<p>
  Orders in <span mo-value="summary.region"></span>:
  <strong mo-value="summary.orders"></strong>
</p>
```

To use the data in JavaScript, keep the element and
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

## Show a rendered file

Use `<marimo-output render="...">` to show a file your view provider generates,
such as a PDF compiled from `main.typ`.

```html
<marimo-output render="main.typ"></marimo-output>
```

The page shows a PDF page by page, with **Open** and **Download** links. The
Typst and LaTeX starters include this element. To draw the file yourself, see
[Rendered files](../reference/projections.md#rendered-files).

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

The button stays disabled while the cell is queued or running. To read a cell's
output in a script, show the cell with `<marimo-cell>` or list it in
[`cells`](../reference/configuration.md#view-toml) in `view.toml`. See
[Page API](../reference/page-api.md) for every method and error.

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

## Load external libraries and data

A page can load scripts, stylesheets, fonts, images, and data from any `https:`
address. Plain `http:` addresses are blocked. A script you load can do
everything the page can, so read [Security](serve.md#security) before you serve
one to readers.

## Check the page

Check cell names and variable references before sharing your view.

```sh
uvx marimo-studio check analysis.py dashboard

uvx --with "marimo>=0.26.0" marimo-studio check analysis.py dashboard --runtime
```

`check` compares every name on the page with the saved notebook, and builds the
page. `--runtime` also runs the notebook and checks each value and output the
page reads.
