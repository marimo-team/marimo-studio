---
title: Views, projects, and results
description: The notebook holds the computation, a view project holds the presentation, and a view places cells, outputs, and values by name.
---

# Views, projects, and results

The notebook holds the computation. Each view project beside it holds one
presentation:

```text
analysis.py                 Python cells, data loading, and controls
studio/analysis/
  dashboard/                one view project (HTML, CSS, JS, or framework code)
    view.toml               provider, capabilities, and declared values
    index.html              page source placing notebook results by name
    AGENTS.md               instructions for coding agents
  report/                   a second view project (for example, Typst or Quarto)
    view.toml
    main.typ
```

Commit `studio/` with `analysis.py`. Build artifacts go under
`__marimo__/studio/analysis/`.

## Builds, reruns, and renders

Saving a view file never runs Python, and moving a slider never rebuilds the
view project:

<llm-exclude>

<StudioPipeline />

</llm-exclude>

- **Build (`view provider.build()`).** Runs when you save a
  [build input](../reference/glossary.md#build-input) in the view project. The
  provider reads a snapshot of your project files and writes a
  [page](../reference/glossary.md#page) whose result hosts are still empty. If
  a build fails, Preview keeps the last published
  [revision](../reference/glossary.md#revision) and shows the diagnostic beside
  your source.
- **Rerun (marimo host).** Runs when a reader changes a control, edits a cell,
  or calls `notebook.run()`. marimo evaluates dependent cells and publishes
  replacement records on the notebook event stream. Open pages update their
  hosts in place with no rebuild.
- **Render (`view provider.render()`).** Used by document formats without a live
  DOM, such as [Typst](https://typst.app/) and
  [LaTeX](https://www.latex-project.org/). Whenever a result the document reads
  changes, Studio fetches values as JSON and figures as media, calls `render()`,
  and updates the PDF preview and download link.

## Three kinds of notebook result

A view places notebook results by name. Each kind hands the page a different
amount of control:

| Kind                                      | HTML host                                 | What the page receives                                                                         |
| ----------------------------------------- | ----------------------------------------- | ---------------------------------------------------------------------------------------------- |
| [Cell](../reference/glossary.md#cell)     | `<marimo-cell name="region_control">`     | The cell's full output as marimo renders it, including live controls, console text, and errors |
| [Output](../reference/glossary.md#output) | `<marimo-output value="quarterly_chart">` | One variable rendered with marimo's native renderer, or as an image when `accept` is set       |
| [Value](../reference/glossary.md#value)   | `mo-value="summary.orders"`               | Data decoded as JSON or an Apache Arrow table for your own text, layout, or charts             |

Pick a region or a result kind to trace how each host connects to its cell in
`analysis.py`:

<llm-exclude>

<StudioResultMap />

</llm-exclude>

Format-specific views use the same three concepts in their own syntax: Quarto
uses the `marimo` shortcode, Typst imports `marimo_output` and
`marimo_value` from `marimo.typ`, and LaTeX loads `\marimographics`,
`\marimonum`, and `\marimovalue` from `marimo.sty`.

## View providers and starters

Each view project names a
[view provider](../reference/glossary.md#view-provider) in its `view.toml`, such
as `marimo-studio/vanilla` or `marimo-studio/react`. A provider owns one
[format](../reference/glossary.md#format):

- Its **[starters](../reference/glossary.md#starter)** write the initial files
  and default capabilities when you create a view.
- Its **inspection** declares which files appear in Source, which files trigger
  builds, and where hosts and renders sit in source.
- Its **build** (and optional **render**) turns those source files into a
  published page or PDF.

Studio validates every provider output, builds from snapshots, and serves the
page through the same gateway whichever framework built it.
