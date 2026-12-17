---
title: Views, projects, and results
description: Organize your view projects and reuse cell outputs and Python variables across views.
---

# Views, projects, and results

You can build several views from the same cell outputs and Python variables.
Keep the calculations in your notebook. Each view has its own folder for
layout, styling, and configuration.

Here, a dashboard and a report share the [kernel](../reference/glossary.md#kernel)
running `analysis.py`.

```text
analysis.py                 Python cells, data loading, and controls
studio/analysis/
  dashboard/                one view project (HTML, CSS, JS, or framework code)
    view.toml               provider, capabilities, and declared values
    index.html              dashboard layout and references to Python variables
    AGENTS.md               instructions for coding agents
  report/                   a second view project (for example, Typst or Quarto)
    view.toml
    main.typ
```

Commit `studio/` with `analysis.py`. Build artifacts go under
`__marimo__/studio/analysis/`.

To draw on several kernels, [organize your views as a site](../guide/sites.md).
Each page names the notebooks it uses and requests access to each separately.
Two notebooks can define the same variable, and each page can display both values.

## Builds, reruns, and renders

Save a layout change to rebuild the page. Change a control to rerun Python.
If you use a variable in a PDF report, Studio also recompiles the report
when that variable changes.

<llm-exclude>

<StudioPipeline />

</llm-exclude>

- **Build.** When you save a [build input](../reference/glossary.md#build-input),
  Studio calls the provider’s `build()` with a snapshot of your project files.
  If the build fails, Preview keeps the last published
  [revision](../reference/glossary.md#revision) and shows the error beside your source.
- **Rerun.** When you change a control, marimo reruns the cells that depend
  on it. Studio updates open views in place. You can also request a run with
  `notebook.run()`.
- **Render.** For a [Typst](https://typst.app/) or
  [LaTeX](https://www.latex-project.org/) report, Studio passes data and
  figures to the provider’s `render()` method and updates the PDF in Preview.

## Choose what to display {#three-kinds-of-notebook-result}

Use a cell’s function name to display its full output, including any
controls. Use a Python variable to display an individual result or read
the underlying data.

| Kind                                      | HTML host                                 | What the page receives                                                                         |
| ----------------------------------------- | ----------------------------------------- | ---------------------------------------------------------------------------------------------- |
| [Cell](../reference/glossary.md#cell)     | `<marimo-cell name="region_control">`     | The cell's full output as marimo renders it, including live controls, console text, and errors |
| [Output](../reference/glossary.md#output) | `<marimo-output value="quarterly_chart">` | One variable rendered with marimo's native renderer, or as an image when `accept` is set       |
| [Value](../reference/glossary.md#value)   | `mo-value="summary.orders"`               | Data decoded as JSON or an Apache Arrow table for your own text, layout, or charts             |

Choose **South** to filter the orders. Select **Cell**, **Output**, or
**Value** to match each part of the dashboard to its Python and HTML source.

<llm-exclude>

<StudioResultMap />

</llm-exclude>

For [Quarto](https://quarto.org/) documents, use the `marimo` shortcode.
For PDFs, use the functions in `marimo.typ` or the commands in `marimo.sty`.
[Compare the formats](../guide/formats.md).

## View providers and starters

Choose a [view provider](../reference/glossary.md#view-provider) in
`view.toml` to tell Studio how to build your view. For example, use
`marimo-studio/vanilla` for plain HTML or `marimo-studio/react` for React.

- Its **[starters](../reference/glossary.md#starter)** write the initial files
  and default capabilities when you create a view.
- Its **inspection** declares which files appear in Source, which files trigger
  builds, and where your source references cells and variables.
- Its **build** (and optional **render**) turns those source files into a
  published page or PDF.

Studio validates every provider output, builds from snapshots, and serves the
page through the same gateway whichever framework built it.
