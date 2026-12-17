---
title: Quadratic programs
description: Solve a quadratic program, change its objective, and compare the solution in slides, an HTML explanation, a geometry lab, and a PDF.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Quadratic programs

When does the minimum of a quadratic function fall on a constraint?
[`quadratic_program.py`](https://github.com/marimo-team/marimo-studio/blob/main/examples/quadratic_program.py)
solves each case with [CVXPY](https://www.cvxpy.org/), a Python library for
convex optimization.

<StudioExample id="compare-the-views" family="quadratic-programs" />

In **Lecture**, step through the constraints and the feasible region.
On slide 6, change **Shape of P** or **Direction of q** and watch the
optimum move. The [Reveal.js](https://revealjs.com/) slides combine cell
outputs with diagrams drawn using `region`, `bowl`, and `solution`.

In **Explainer**, read the derivation beside the plot and the solution
table. Try the same controls to compare 48 recorded combinations.

In **Lab**, drag the handle or move along the curve to rotate _q_. The
`sweep` table contains solutions for 180 directions. The browser looks up
each solution as you drag. Changing **Shape of P** loads another recorded
table. The lab uses [Svelte](https://svelte.dev/) for the interface and
[D3](https://d3js.org/) for the diagrams.

In **Report**, compare each constraint’s slack and dual value with the
plot. The [Typst](https://typst.app/) report embeds the figures as vector
graphics. In a live session, change either control to recompile the PDF.

Open `quadratic_program.py` below the view to see how the kernel computes
the solutions.

## Run locally

From a repository clone prepared as described in
[Run an example locally](index.md#run-an-example-locally):

```sh
# notebook  Notebook to open
# pixi      Use the project’s tools
# --marimo  Use the notebook’s packages

notebook=examples/quadratic_program.py
pixi run uv run \
  marimo-studio open "$notebook" \
  --marimo \
    "uv run --no-project --with-requirements '$PWD/$notebook' marimo"
```

Studio opens `explainer`, the default view. `lecture` and `lab` build with
`marimo-studio[deno]` and load fonts from jsDelivr. `report` compiles with
`marimo-studio[typst]` and its embedded fonts.

## Read the source

- [Notebook](https://github.com/marimo-team/marimo-studio/blob/main/examples/quadratic_program.py)
- [Lecture view](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/quadratic_program/lecture)
- [Explainer view](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/quadratic_program/explainer)
- [Lab view](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/quadratic_program/lab)
- [Report view](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/quadratic_program/report)

The notebook adapts the
[quadratic program notebook](https://github.com/marimo-team/learn/blob/main/optimization/04_quadratic_program.py)
from marimo's learn repository, published under the
[MIT License](https://github.com/marimo-team/learn/blob/main/LICENSE).
