---
title: Quadratic programs
description: Compare a lecture deck, a reading explainer, an interactive geometry lab, and a typeset report backed by one quadratic program notebook.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Quadratic programs

[`quadratic_program.py`](https://github.com/marimo-team/marimo-studio/blob/main/examples/quadratic_program.py)
formulates a quadratic program with [CVXPY](https://www.cvxpy.org/), a Python
library for convex optimization, and solves it across four objective shapes and
linear-term directions. Each cell holds one step of the lesson (standard form,
geometry, duality, and summary), and all four views read their results from
these cells.

## Compare the views

<StudioExample family="quadratic-programs" />

**Lecture** is a [Reveal.js](https://revealjs.com/) slide deck. Each slide
places a notebook cell or draws from the `region`, `bowl`, and `solution`
values. Step through the two-dimensional example to introduce the constraints,
feasible region, level curves, and optimum, then adjust **Shape of P** and
**Direction of q** with the notebook's own controls.

**Explainer** is a plain HTML page. Its reading column places the notebook's
Markdown cells while the figure, solution summary, and dual-value table stay
beside it. **Shape of P** and **Direction of q** switch among 48 recorded
states.

**Lab** is a [Svelte](https://svelte.dev/) view drawn with
[D3](https://d3js.org/). Drag the dial handle or scrub the value curve to
rotate _q_. The notebook's `sweep` value supplies 180 precomputed directions so
the optimum, level curves, readout, and active constraints update smoothly in
the browser. **Shape of P** switches among four recorded states.

**Report** is a two-page worked example typeset with
[Typst](https://typst.app/). It sets the standard form in math, embeds the
notebook's matplotlib figures as vector graphics, and tabulates each
constraint's slack and dual value. Changing **Shape of P** or
**Direction of q** in a live session recompiles the PDF with the new solution.

Open `quadratic_program.py` in the view caption to inspect the shared notebook.

## Run locally

From a repository clone prepared as described in
[Run an example locally](index.md#run-an-example-locally):

```console
pixi run uv run marimo-studio open examples/quadratic_program.py \
  --marimo "uv run --no-project --with marimo==0.26.0 --with-requirements $PWD/examples/quadratic_program.py marimo"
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
