---
title: What is Studio?
description: marimo Studio builds pages, slide decks, and papers around a marimo notebook's results and keeps them current as the notebook reruns.
sidebar: false
aside: false
pageClass: studio-overview-page
next:
  text: Get started
  link: /guide/getting-started
---

# What is Studio?

marimo Studio builds the pages readers see around a [marimo](https://marimo.io/)
notebook. Your Python stays in the notebook. Each presentation is a
**[view](reference/glossary.md#view)**, a project folder beside the notebook
that places notebook results by name and updates them as cells rerun.

These four views share one convex optimization notebook,
`quadratic_program.py`: a [Reveal.js](https://revealjs.com/) lecture, an HTML
explainer, a Svelte and D3 lab, and a [Typst](https://typst.app/) report.
Switch tabs and move the controls:

<StudioExample family="quadratic-programs" />

On this site each view is a static export, so its controls switch between
recorded states with no Python running.

## Place results by name

Three abridged cells in `quadratic_program.py` hold a slider, a solver, and a
figure:

```python
@app.cell
def pull_direction(mo):
    pull_direction = mo.ui.slider(0, 330, step=30, label="Direction of $q$")
    pull_direction
    return (pull_direction,)


@app.cell
def solution(q, solve):
    solution = solve(q)
    return (solution,)


@app.cell
def level_curves(bowl, draw_problem, region, solution):
    problem_figure = draw_problem(region, bowl, solution)
    problem_figure
    return (problem_figure,)
```

A view places a [cell](reference/glossary.md#cell) with its controls, one
[output](reference/glossary.md#output), or a
[value](reference/glossary.md#value) as data. Each format names them in its own
syntax:

::: code-group

```html [HTML]
<marimo-cell name="pull_direction"></marimo-cell>
<marimo-output value="problem_figure"></marimo-output>
<p>The optimal value is <strong mo-value="solution.value"></strong>.</p>
```

```markdown [Quarto]
{{< marimo cell="pull_direction" >}}

{{< marimo output="problem_figure" >}}

The optimal value is {{< marimo value="solution.value" >}}.
```

```typst [Typst]
#import "marimo.typ": marimo_output, marimo_value

#marimo_output("problem_figure", width: 100%)

The optimal value is #marimo_value("solution.value", default: 0)
with $q$ pointing at #marimo_value("pull_direction.value", default: 0) degrees.
```

```latex [LaTeX]
\usepackage{marimo}

\marimographics[width=\linewidth]{problem_figure}

The optimal value is \marimonum{solution.value}
with $q$ pointing at \marimovalue{pull_direction.value} degrees.
```

:::

The HTML view becomes a live page, and the Typst view compiles to a PDF:

<StudioPlacement :markup="false" />

The page renders the slider and figure with marimo's own output renderer, so
tables, charts, and widgets behave as they do in marimo. Typst and LaTeX read
the slider's value as data and embed the figure as a vector graphic.

## Work beside the notebook {#project-layout-and-the-studio-shell}

Views live in [view projects](reference/glossary.md#view-project) under
`studio/` beside the notebook:

```text
quadratic_program.py
studio/quadratic_program/
  explainer/   index.html, view.toml, states.yaml
  lab/         a Svelte and Vite project
  lecture/     a React and Reveal.js project
  report/      main.typ, marimo.typ, view.toml
```

Commit `studio/` with the notebook. Build artifacts go under
`__marimo__/studio/quadratic_program/`.

`marimo-studio open` shows each view beside the notebook and rebuilds it when
you save its source. With `marimo-studio` installed beside marimo,
`marimo edit` shows the same shell in a dock beside the editor.

![The Studio shell on athletes.py, with the Overview view's Preview above the Source pane open on index.html](/screenshots/studio-athletes.png)

## Ship a view

| Command                     | What readers get                                                         |
| --------------------------- | ------------------------------------------------------------------------ |
| `marimo-studio view export` | Static files: recorded states without Python, or the notebook in Pyodide |
| `marimo-studio serve`       | Live views behind a sign-in, with a private marimo host per reader       |

[Live, served, and exported](concepts/delivery-modes.md) helps you choose.

## How Studio talks to marimo

Studio reaches marimo over marimo's
[host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host)
and imports nothing from marimo. It handles reconnects and stream recovery for
every view, and limits each view to the
[capabilities](reference/glossary.md#capability) its `view.toml` grants. Read
[How Studio works](how-studio-works.md) to follow one view end to end, or
[The host protocol and Studio](concepts/host-protocol.md) for the wire model.
