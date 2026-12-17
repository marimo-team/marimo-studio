---
title: What is Studio?
description: Design interactive pages, slides, and reports around the results of a marimo notebook. Keep the calculations in Python and give each audience its own view.
sidebar: false
aside: false
pageClass: studio-overview-page
next:
  text: Get started
  link: /guide/getting-started
---

# What is Studio?

Studio lets you build custom **views** of a [marimo](https://marimo.io/)
Python notebook. A view presents the notebook’s cell outputs and variables
in a layout you design.

Imagine teaching a class with this notebook. Turn the dial in **Lab**
to move the red point. Switch to **Lecture** or **Report** to see the
same calculation in slides or a printable handout.

<StudioExample family="quadratic-programs" initial="lab" />

## What changes between views? {#place-results-by-name}

On a web page, students can drag a slider to choose an angle. On paper,
they need to see which angle produced the plot.

Move the slider on the HTML page and watch the angle appear in the PDF.
Select a Python variable to highlight where each view uses it.

<StudioPlacement :markup="false" />

The page displays the slider defined in the `pull_direction` cell.
The report prints its value, `pull_direction.value`, in a sentence.
Both use the plot stored in `problem_figure`.

## Where do you make changes? {#project-layout-and-the-studio-shell}

Edit the calculation in the notebook. In a live session, marimo reruns
the cells that depend on it and Studio updates each view.

To change the layout, edit the view’s own files beside the notebook.
You or a coding agent can add another view without copying Python code
or adding layout instructions to your cells.

![Studio shows the Python cell that defines the angle slider on the left, with the plot and the HTML that places the slider on the right.](/screenshots/studio-quadratic.png)

Each view has its own folder under `studio/`. You can use a web framework,
a typesetting tool such as [Typst](https://typst.app/), or
[connect your own tools](guide/view-providers.md) to build another format.

## How do you share the result? {#ship-a-view}

For a class handout, share the PDF. For an exercise, you can
[export a web page](guide/export.md) with the results students can
explore, as in the lab above. If each student needs to run new calculations,
[serve the view](guide/serve.md) with a separate Python session for each student.
