---
title: Choose a format
description: Pick a built-in starter for a view, including HTML, React, Reveal.js, Svelte, Notebook Kit, Quarto, Typst, and LaTeX, and install any required build tools.
---

# Choose a format

Pick a [starter](../reference/glossary.md#starter) to set a view's
[format](../reference/glossary.md#format) and initial
[view project](../reference/glossary.md#view-project) files, either in the
**New view** dialog or with `marimo-studio view create --starter`:

```console
marimo-studio view create report --target analysis.py --starter marimo-studio/vanilla:default
```

| Starter                              | Output                                                   | Extra setup            |
| ------------------------------------ | -------------------------------------------------------- | ---------------------- |
| `marimo-studio/vanilla:default`      | Plain HTML page with inline CSS and JavaScript           | None                   |
| `marimo-studio/react:default`        | React app written in TypeScript                          | `marimo-studio[deno]`  |
| `marimo-studio/react:reveal`         | [Reveal.js](https://revealjs.com/) web slide deck        | `marimo-studio[deno]`  |
| `marimo-studio/svelte:default`       | Svelte app built with Vite                               | `marimo-studio[deno]`  |
| `marimo-studio/notebook-kit:default` | Observable notebook of JavaScript and HTML cells         | `marimo-studio[deno]`  |
| `marimo-studio/quarto:default`       | [Quarto](https://quarto.org/) Markdown document          | Quarto 1.9.38 or newer |
| `marimo-studio/typst:default`        | PDF typeset with [Typst](https://typst.app/)             | `marimo-studio[typst]` |
| `marimo-studio/latex:default`        | PDF typeset with [LaTeX](https://www.latex-project.org/) | Tectonic 0.15 or newer |

The first six starters build an interactive browser
[page](../reference/glossary.md#page) whose controls stay live. Typst and LaTeX
starters compile a PDF [render](../reference/glossary.md#render) inside Studio,
recompile whenever a notebook result it reads changes, and display the PDF with
a download link.

Start with HTML for a single page, React or Svelte for component trees and
bundled npm packages, or Typst and LaTeX for print and PDF distribution. Load
any browser visualization library (such as D3, Mosaic, Three.js, or Observable
Plot) through script tags in HTML or npm dependencies in React, Svelte, and
Notebook Kit. To integrate another framework or build tool, write or install a
[view provider](view-providers.md).

## HTML

```console
marimo-studio view create report --target analysis.py
```

Creates `index.html` (with every named output cell placed) and `AGENTS.md`, and
loads pinned [UnoCSS](https://unocss.dev/) and
[Iconify Icon](https://iconify.design/docs/iconify-icon/) scripts from jsDelivr.
Write CSS and JavaScript inline or link local files directly:

```html
<link rel="stylesheet" href="./style.css" />
<script type="module" src="./main.js"></script>
```

Studio publishes directly referenced `.css`, `.js`, and `.mjs` files unchanged.
For CSS imports, asset URLs inside CSS, or bundled npm modules, use React or
Svelte. The HTML build rejects `<base href>` because Studio serves the page
under the view's own route.

## React, Reveal.js, Svelte, and Notebook Kit

These starters bundle JavaScript with [Deno](https://docs.deno.com/) via the
`marimo-studio[deno]` extra:

```console
uv tool install 'marimo-studio[deno]'
```

In a Python project, run `uv add 'marimo-studio[deno]'` and invoke Studio via
`uv run`. `view create` also adds `marimo-studio[deno]` to the notebook's
inline dependencies so `view build` and `view export` resolve it.

::: code-group

```console [React]
marimo-studio view create operations --target analysis.py \
  --starter marimo-studio/react:default
```

```console [Reveal.js]
marimo-studio view create briefing --target analysis.py \
  --starter marimo-studio/react:reveal
```

```console [Svelte]
marimo-studio view create explorer --target analysis.py \
  --starter marimo-studio/svelte:default
```

```console [Notebook Kit]
marimo-studio view create monitor --target analysis.py \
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

Add an npm package inside the view project with Studio's Deno binary:

```console
uv run -- deno add --frozen=false --save-exact npm:d3@7
```

Pass `--package-json` for Svelte and Notebook Kit views (which track
dependencies in `package.json`) and commit the updated lockfile. Studio builds
with `--frozen` to lock package versions. Outside a uv project, run
`python -m deno` with Studio's Python environment.

## Quarto

Install [Quarto](https://quarto.org/) 1.9.38 or newer (for example with
`pixi global install quarto`), then create a view:

```console
marimo-studio view create article --target analysis.py \
  --starter marimo-studio/quarto:default
```

Place notebook results in `index.qmd` using the `marimo` shortcode. Put `cell`
and `output` shortcodes on their own lines between blank lines, and `value`
shortcodes inline:

```markdown
Rooms in use today: {{< marimo value="summary.rooms" >}}.

{{< marimo cell="occupancy_chart" >}}
```

Studio invokes Quarto with `--no-execute`, so Python blocks inside `index.qmd`
never execute. Keep Python in the notebook and place results via shortcodes.
See the **Bulletin** view of [Earthquake watch](../examples/earthquakes.md).

## Typst

Install the [Typst](https://typst.app/docs/) compiler via `marimo-studio[typst]`
(or combine extras with `uv tool install 'marimo-studio[deno,typst]'`), then
create a view:

```console
uv tool install 'marimo-studio[typst]'
marimo-studio view create report --target analysis.py \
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

```console
pixi global install tectonic
marimo-studio view create paper --target analysis.py \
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
values print `??`, missing figures reserve a frame of their declared size, and
the first compile downloads needed TeX packages, which can take a few minutes.
See the **Journal paper** view of
[Building occupancy](../examples/occupancy.md).

## When PDFs render

| Mode                               | What Typst and LaTeX views show                     |
| ---------------------------------- | --------------------------------------------------- |
| `marimo-studio open` and `serve`   | A PDF recompiled whenever a result it reads changes |
| `marimo-studio view export`        | One precompiled PDF for each recorded state         |
| A notebook with `host = "browser"` | A `render-results-unavailable` error                |

To generate a PDF inside the browser on every result host including Pyodide,
draw it in page code from `mo-value` data with a JavaScript PDF library, as the
**Field report** view of [Building occupancy](../examples/occupancy.md) does
with [pdfcn](https://github.com/shadcn-labs/pdfcn).

## List installed starters

```console
marimo-studio starters --target analysis.py
```

Prints every installed starter ID, provider, availability status, and required
setup. Pass `--json` to include the files each starter creates. See
[Built-in view providers](../reference/built-in-providers.md) for every
starter's files and options.
