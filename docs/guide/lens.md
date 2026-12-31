---
title: Select results with Lens
description: Share a selection in Preview and its source with a coding agent. Trace results to the Python cells and control settings that produced them.
---

# Select results with Lens

Select part of your view in Preview to show a coding agent what you want
to change. Lens links results to the Python cells and control settings
that produced them. For text or layout you wrote in the view, Lens points
the agent to the page source.

Use [uv](https://docs.astral.sh/uv/) to start Studio with
[marimo-lens](https://github.com/marimo-team/marimo-lens) in the kernel’s
Python environment.

```sh
# uvx          Run Studio with marimo
# --with       Lets you select results in Preview
# analysis.py  Notebook to open

uvx --with "marimo>=0.26.0" \
  --with marimo-lens \
  marimo-studio open \
  analysis.py
```

In a uv project, run `uv add marimo-lens` and restart Studio. Connect a coding
agent to the live notebook (for example through
[`marimo pair`](https://marimo.io/pair)), select a region in Preview, add a
note, and prompt the agent:

> Use Lens to address my current selection in this Studio view.

## Set up Lens

marimo starts Lens when a cell imports `marimo`. Studio then shows the Lens dock at
the bottom of every page whose view grants `controls`, under `open` and inside
`marimo edit`. Readers of a served or exported page do not see it. When the dock
is missing, run the notebook, and check that its environment has `marimo-lens`.
If the page could not read the notebook's widgets, the browser console says why.

## What selections trace to

What the agent receives depends on what you select in Preview.

| Selected element               | Source in view                                          | Traced back to                                          |
| ------------------------------ | ------------------------------------------------------- | ------------------------------------------------------- |
| Full cell output               | `<marimo-cell name="region_control">`                   | Cell `region_control`                                   |
| Chart or figure                | `<marimo-output value="quarterly_chart">`               | Variable `quarterly_chart` and its defining cell        |
| Inline value                   | `<strong mo-value="summary.orders">`                    | Selector `summary.orders` and cell `summary`            |
| Chart drawn by page JavaScript | Element carrying `data-marimo-lens-inputs`              | Listed elements with their selectors and defining cells |
| Region of a PDF or video       | [Render region](../reference/glossary.md#render-region) | Selector (such as `report.rows[2].orders`) and its cell |
| Authored text or layout        | Element inside `data-marimo-lens-scope`                 | The view page itself, with no notebook cells            |

Lens follows marimo's
[dataflow graph](https://docs.marimo.io/guides/editor_features/dataflow/)
upstream to include producing cells and control values. See the
[Lens documentation](https://marimo-team.github.io/marimo-lens/how-lens-works)
for the exact payload an agent receives.

## Make custom JavaScript drawings selectable

Lens cannot tell what a chart you draw in JavaScript shows. Name the elements it
reads in `data-marimo-lens-inputs`:

```html
<div hidden>
  <span id="rows-data" hidden mo-value="rows"></span>
  <span id="summary-data" hidden mo-value="summary.total"></span>
</div>
<section
  data-marimo-lens-inputs="rows-data summary-data"
  data-marimo-lens-label="Revenue forecast"
  data-marimo-lens-detail="Monthly revenue · selected region"
>
  <!-- JavaScript renders the chart here. -->
</section>
```

List the IDs of `mo-value`, `<marimo-output>`, or `<marimo-cell>` elements on the
page, separated by spaces. When one is missing or used twice, the drawing cannot
be selected.

Keep hidden elements inside a hidden wrapper, as here. Lens selects the parent of
a hidden element, which would otherwise be the whole page. Set `aria-busy="true"`
on the drawing while it changes.

## Select authored text and layout

To make text and layout selectable, list the containers in
`data-marimo-lens-scope`:

```html
<main id="app-shell" data-marimo-lens-scope=".card, header, figure">
  <header id="intro" data-marimo-lens-target data-marimo-lens-label="Introduction">
    <h1>Regional outlook</h1>
  </header>
</main>
```

With `data-marimo-lens-target` and an `id`, a selection survives a rebuild.

## Mark selectable regions in PDFs

The built-in [Typst](https://typst.app/) and
[LaTeX](https://www.latex-project.org/) providers emit render regions for every
figure and cell output. Wrap value-driven text or table cells to make them
selectable:

::: code-group

```typst [Typst]
#import "marimo.typ": marimo_region, marimo_value

#marimo_region("summary.rooms", label: "Rooms in use")[
  Rooms in use: #marimo_value("summary.rooms", default: 0)
]
```

```latex [LaTeX]
Rooms in use: \marimoregion[Rooms in use]{summary.rooms}{\marimovalue{summary.rooms}}
```

:::

Selectors may narrow a value with `.field` and `[index]` steps such as
`rows[2].orders`. Keep each region on a single page (mark individual rows or
cells of multi-page tables). Clicking a PDF outside named regions traces back
to up to 64 results read by that render. Read
[Locate parts of rendered files](../reference/provider-api.md#locate-parts-of-rendered-files)
to report regions from a custom [view provider](view-providers.md)'s `render()`
method.
