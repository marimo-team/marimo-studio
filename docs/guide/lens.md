---
title: Select results with Lens
description: Select elements of a view in Preview, including placed cells, charts drawn in JavaScript, and PDF regions, and hand them with their notebook cells to a coding agent.
---

# Select results with Lens

Install [marimo-lens](https://github.com/marimo-team/marimo-lens) in your
notebook's Python environment to select any chart, value, or PDF region in
Preview and hand it with its backing notebook cells to a coding agent:

```console
marimo-studio open analysis.py --marimo "uv run --no-project --with marimo==0.26.0 --with marimo-lens marimo"
```

In a uv project, run `uv add marimo-lens` and restart Studio. Connect a coding
agent to the live notebook (for example through
[`marimo pair`](https://marimo.io/pair)), select a region in Preview, add a
note, and prompt the agent:

> Use Lens to address my current selection in this Studio view.

## Set up Lens

When a cell imports `marimo`, marimo opens a Lens in the runtime. Under
`marimo-studio open` and inside `marimo edit`, Studio mounts that Lens dock
outside `#app-shell` at the bottom of every view page with the `controls`
[capability](../concepts/grants-and-capabilities.md), without modifying view
source. Selections made in Preview reach the same agent as selections made
inside marimo.

- If a page loads before cells run, the dock appears once the first run
  finishes.
- If a notebook constructs `marimo_lens.Lens()` explicitly, Studio uses that
  instance (oldest open Lens wins if multiple exist).
- If `marimo-lens` is not installed in the notebook's environment, Studio omits
  the dock until you install it and restart the notebook runtime.
- Views without `controls`, `marimo-studio serve`, and
  `marimo-studio view export` omit the dock.

## What selections trace to

Each host on a page tags its rendered DOM with its source cell and selector:

| Selected element               | Source in view                                          | Traced back to                                          |
| ------------------------------ | ------------------------------------------------------- | ------------------------------------------------------- |
| Placed cell                    | `<marimo-cell name="region_control">`                   | Cell `region_control`                                   |
| Placed output                  | `<marimo-output value="quarterly_chart">`               | Variable `quarterly_chart` and its defining cell        |
| Placed value                   | `<strong mo-value="summary.orders">`                    | Selector `summary.orders` and cell `summary`            |
| Chart drawn by page JavaScript | Element carrying `data-marimo-lens-inputs`              | Listed hosts with their selectors and defining cells    |
| Region of a PDF or video       | [Render region](../reference/glossary.md#render-region) | Selector (such as `report.rows[2].orders`) and its cell |
| Authored text or layout        | Element inside `data-marimo-lens-scope`                 | The view page itself, with no notebook cells            |

Lens follows marimo's
[dataflow graph](https://docs.marimo.io/guides/editor_features/dataflow/)
upstream to include producing cells and control values. See the
[Lens documentation](https://marimo-team.github.io/marimo-lens/how-lens-works)
for the exact payload an agent receives.

## Automatic host attributes

Every host displaying a result sets these attributes automatically with no
extra markup:

- `data-marimo-lens-cell-id`: the cell whose execution produced the result.
- `data-marimo-lens-selector`: the value name or selector on `mo-value` and
  `<marimo-output value>` hosts.
- `data-marimo-lens-output-cell-id`: added on `<marimo-cell>` hosts so
  selections can capture an image of the cell's output.

Empty hosts omit these attributes. Author-defined `data-marimo-lens-*`
attributes (such as `data-marimo-lens-label`) are preserved. See
[Hosts, states, and events](../reference/projections.md#states).

## Make custom JavaScript drawings selectable

Studio cannot trace arbitrary JavaScript drawing code back to its input hosts.
Link a rendered container to the hosts it reads with `data-marimo-lens-inputs`:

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

`data-marimo-lens-inputs` takes a space-separated list of host IDs in the same
document (`mo-value`, `<marimo-output>`, or `<marimo-cell>`). Any missing,
duplicate, or unbound ID disables selection on that region.

Group hidden data hosts inside a hidden wrapper element: Lens treats the parent
of a hidden host as its target, so placing a hidden host directly inside
`#app-shell` makes the entire page a single target. Set `aria-busy="true"` on
the container while rendering and clear it once drawing completes.

## Select authored text and layout

Add `data-marimo-lens-scope` with a CSS selector list so clicks on non-notebook
text and layout snap to meaningful regions:

```html
<main id="app-shell" data-marimo-lens-scope=".card, header, figure">
  <header id="intro" data-marimo-lens-target data-marimo-lens-label="Introduction">
    <h1>Regional outlook</h1>
  </header>
</main>
```

Adding `data-marimo-lens-target` with a stable `id` lets Lens preserve a
selection across view rebuilds. Selections of authored regions reference the
view page with no notebook cells, signaling the agent to edit the view.

## Mark selectable regions in PDFs

The built-in [Typst](https://typst.app/) and
[LaTeX](https://www.latex-project.org/) providers automatically emit render
regions for every figure and cell output. Wrap value-driven text or table cells
to make them selectable as well:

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
to up to 64 results read by that render. Custom
[view providers](view-providers.md) report regions from `render()`, documented
in [Locate parts of rendered files](../reference/provider-api.md#locate-parts-of-rendered-files).
