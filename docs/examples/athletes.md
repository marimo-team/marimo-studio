---
title: Rio 2016 athletes
description: Explore the Rio 2016 Olympic roster by sport, age, and medal status. Compare the same data in an interactive chart, a 3D presentation, and a paper.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Rio 2016 athletes

How do athletes’ ages, heights, and medal counts vary by sport?
[`athletes.py`](https://github.com/marimo-team/marimo-studio/blob/main/examples/athletes.py)
uses [Polars](https://pola.rs/), a Python library for working with tables, to
analyze the Rio 2016 Olympic roster.

<StudioExample id="compare-the-views" family="athletes" />

In **Overview**, choose a sport and watch the roster, medal counts, and
`top_sports` chart update together. The export includes 29 recorded settings.

In **Explorer**, click a sport or drag across an age range to filter the
other charts. [Mosaic](https://uwdata.github.io/mosaic/), a library for
linked charts, applies the filters to the athlete data in your browser.

In **Field**, step through the [Three.js](https://threejs.org/) presentation
to see the same athletes regrouped by sport, medal status, and body measurements.
You can use the same sport settings as in **Overview**.

In **Paper**, change **Sport** to compare how the relationship between height
and mass varies across sports. The fitted values in the text and tables
update alongside the plot. [Quarto](https://quarto.org/) publishes the
article and [KaTeX](https://katex.org/) typesets the equations.

Open `athletes.py` below the view to inspect the calculations.

## Run locally

From a repository clone prepared as described in
[Run an example locally](index.md#run-an-example-locally):

```sh
# notebook  Notebook to open
# pixi      Use the project’s tools
# --marimo  Use the notebook’s packages

notebook=examples/athletes.py
pixi run uv run \
  marimo-studio open "$notebook" \
  --marimo \
    "uv run --no-project --with-requirements '$PWD/$notebook' marimo"
```

Studio opens `overview`, the default view. Switch among `overview`, `explorer`,
`field`, and `paper`. `paper` builds with `quarto` from the repository's
[pixi](https://pixi.prefix.dev/) environment and loads KaTeX from a CDN, so no
TeX installation is required. The notebook fetches the pinned athlete CSV from
`raw.githubusercontent.com`, and `explorer` and `field` load remote fonts and
modules declared in their source.

## Read the source

- [Notebook](https://github.com/marimo-team/marimo-studio/blob/main/examples/athletes.py)
- [Overview](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/athletes/overview)
- [Explorer](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/athletes/explorer)
- [Field](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/athletes/field)
- [Paper](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/athletes/paper)
