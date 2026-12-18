---
title: Choose a format
description: Pick a built-in starter for a view, including HTML, React, Reveal.js, Svelte, Notebook Kit, Quarto, Typst, and LaTeX, and install any required build tools.
---

# Choose a format

Choose **Add view** in Studio and pick a [starter](../reference/glossary.md#starter).
Each starter creates the files for a view and connects it to your kernel.

| I want to build                       | Start with                           |
| ------------------------------------- | ------------------------------------ |
| A web page                            | [HTML](#html)                        |
| An app with reusable components       | [React or Svelte](#web-apps)         |
| A slide deck                          | [Reveal.js](#web-apps)               |
| A page with reactive JavaScript cells | [Observable Notebook Kit](#web-apps) |
| An article in Markdown                | [Quarto](#quarto)                    |
| A PDF that updates with the data      | [Typst](#typst) or [LaTeX](#latex)   |

The commands use [uv](https://docs.astral.sh/uv/) to run Studio beside
`analysis.py`. Replace that filename with your notebook’s name.
For a different build tool, [add a view provider](view-providers.md).

## HTML

```sh
# report    New view name
# --target  Add the view to this notebook

uvx marimo-studio view create \
  report \
  --target analysis.py
```

Edit `index.html` to arrange the outputs of your named cells. The starter
loads [UnoCSS](https://unocss.dev/) for styling and
[Iconify Icon](https://iconify.design/docs/iconify-icon/) for icons from
jsDelivr. Write CSS and JavaScript inline or link local files directly.

```html
<link rel="stylesheet" href="./style.css" />
<script type="module" src="./main.js"></script>
```

Studio publishes directly referenced `.css`, `.js`, and `.mjs` files unchanged.
For CSS imports, asset URLs inside CSS, or bundled npm modules, use React or
Svelte. The HTML build rejects `<base href>` because Studio serves the page
under the view's own route.

## React, Reveal.js, Svelte, and Notebook Kit {#web-apps}

These starters use [Deno](https://docs.deno.com/) to bundle JavaScript.
Choose the tab for your format. The `deno` extra supplies the build tool.
`view create` runs in the notebook's environment with the starter's extra,
so the commands below work from a plain `uvx` install. A running
`marimo-studio open` builds views only with the extras it started with. When
one is missing, **New view** names the starter's requirement and the exact
command that restarts Studio with it, such as
`uvx --from 'marimo-studio[deno]==0.4.3' marimo-studio open analysis.py`.

::: code-group

```sh [React]
# uvx         Include Deno for the build
# operations  New view name
# --target    Add the view to this notebook
# --starter   React app starter

uvx --from "marimo-studio[deno]" \
  marimo-studio view create \
  operations \
  --target analysis.py \
  --starter marimo-studio/react:default
```

```sh [Reveal.js]
# uvx        Include Deno for the build
# briefing   New view name
# --target   Add the view to this notebook
# --starter  Reveal.js slide deck

uvx --from "marimo-studio[deno]" \
  marimo-studio view create \
  briefing \
  --target analysis.py \
  --starter marimo-studio/react:reveal
```

```sh [Svelte]
# uvx        Include Deno for the build
# explorer   New view name
# --target   Add the view to this notebook
# --starter  Svelte app starter

uvx --from "marimo-studio[deno]" \
  marimo-studio view create \
  explorer \
  --target analysis.py \
  --starter marimo-studio/svelte:default
```

```sh [Notebook Kit]
# uvx        Include Deno for the build
# monitor    New view name
# --target   Add the view to this notebook
# --starter  Notebook Kit page

uvx --from "marimo-studio[deno]" \
  marimo-studio view create \
  monitor \
  --target analysis.py \
  --starter marimo-studio/notebook-kit:default
```

:::

- **React** writes TypeScript, JSX, a `useMarimoValue` hook, `deno.json`, and a
  frozen lockfile. Builds type-check before bundling.
- **Reveal.js** creates a React slide deck with one starting slide per named
  output cell. Keep controls and the results they drive on the same slide.
- **Svelte** builds with [Vite](https://vite.dev/), provides a
  `use:observeMarimoValue` action, and runs `svelte-check` before bundling.
- **Notebook Kit** creates [Observable Notebook Kit](https://observablehq.com/notebook-kit/kit)
  cells in `src/index.html`. Place hosts in `type="text/html"` cells and read
  values into Observable's reactive graph with `marimoValue(host)`.

To add an npm package, run Deno inside the view project.

```sh
# --frozen  Let Deno update deno.lock
# npm:d3@7  Use version 7 of D3

uvx deno add \
  --frozen=false \
  npm:d3@7
```

Pass `--package-json` for Svelte and Notebook Kit views (which track
dependencies in `package.json`) and commit the updated lockfile. Studio builds
with `--frozen` to lock package versions.

## Quarto

Install [Quarto](https://quarto.org/) 1.9.38 or newer (for example with
`pixi global install quarto`), then create a view:

```sh
# article    New view name
# --target   Add the view to this notebook
# --starter  Quarto document starter

uvx marimo-studio view create \
  article \
  --target analysis.py \
  --starter marimo-studio/quarto:default
```

Use the `marimo` shortcode in `index.qmd` to display a cell or read a Python variable. Put `cell`
and `output` shortcodes on their own lines between blank lines, and `value`
shortcodes inline:

```markdown
Rooms in use today: {{< marimo value="summary.rooms" >}}.

{{< marimo cell="occupancy_chart" >}}
```

Keep Python in your notebook. Studio runs Quarto with `--no-execute`,
so it skips code blocks in `index.qmd`.

See the **Bulletin** view of [Earthquake watch](../examples/earthquakes.md).

## Typst

Run Studio with the [Typst](https://typst.app/docs/) compiler to create
a PDF report.

```sh
# uvx        Include the Typst compiler
# report     New view name
# --target   Add the view to this notebook
# --starter  Typst report starter

uvx --from "marimo-studio[typst]" \
  marimo-studio view create \
  report \
  --target analysis.py \
  --starter marimo-studio/typst:default
```

`view create` records the extra in the notebook's inline dependencies. Import
the starter's `marimo.typ` helper in `main.typ`:

```typst
#import "marimo.typ": marimo_output, marimo_value

Rooms in use: #marimo_value("summary.rooms", default: 0)

#marimo_output("occupancy_chart", width: 100%)
```

Until a value arrives, `marimo_value()` returns its `default`, so give each
call a default your markup can format. `marimo_output()` emits nothing until
its figure exists. You can compile `main.typ` outside Studio with
`typst compile main.typ` using those defaults. See the **Report** view of
[Quadratic programs](../examples/quadratic-programs.md).

## LaTeX

Studio compiles [LaTeX](https://www.latex-project.org/) with
[Tectonic](https://tectonic-typesetting.github.io/). Install Tectonic 0.15 or
newer on `PATH` (for example with [pixi](https://pixi.prefix.dev/)):

```sh
# pixi       Install the LaTeX compiler
# paper      New view name
# --target   Add the view to this notebook
# --starter  LaTeX document starter

pixi global install tectonic

uvx marimo-studio view create \
  paper \
  --target analysis.py \
  --starter marimo-studio/latex:default
```

Load the starter's `marimo.sty` package in `main.tex`:

```latex
\usepackage{siunitx}
\usepackage[en-GB, calc]{datetime2}
\usepackage{marimo}

Rooms in use on \marimodate{summary.day}: \marimonum{summary.rooms}.

\marimographics[width=\linewidth]{occupancy_chart}
```

`\marimonum` formats numbers via [siunitx](https://ctan.org/pkg/siunitx),
`\marimodate` formats dates via [datetime2](https://ctan.org/pkg/datetime2),
and `\marimorows` repeats a table row for each row of a dataframe. Missing
values print `??`, and missing figures reserve a frame of their declared size.
The first compile downloads needed TeX packages, which can take a few minutes.
See the **Journal paper** view of
[Building occupancy](../examples/occupancy.md).

## When PDFs render

| Mode                               | What Typst and LaTeX views show             |
| ---------------------------------- | ------------------------------------------- |
| `marimo-studio open` and `serve`   | A PDF that updates when its inputs change   |
| `marimo-studio view export`        | One precompiled PDF for each recorded state |
| A notebook with `host = "browser"` | A `render-results-unavailable` error        |

To generate a PDF inside the browser on every result host including Pyodide,
draw it in page code from `mo-value` data with a JavaScript PDF library, as the
**Field report** view of [Building occupancy](../examples/occupancy.md) does
with [pdfcn](https://github.com/shadcn-labs/pdfcn).

## List installed starters

```sh
# --target  Check tools available to this notebook

uvx marimo-studio starters \
  --target analysis.py
```

This command prints every installed starter ID, provider, availability status,
and required setup. Pass `--json` to include the files each starter creates. See
[Built-in view providers](../reference/built-in-providers.md) for every
starter's files and options.
