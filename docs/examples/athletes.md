---
title: Rio 2016 athletes
description: Compare an overview report, a Mosaic explorer, a Three.js field presentation, and a Quarto paper with live equations backed by one Rio 2016 athlete notebook.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Rio 2016 athletes

[`athletes.py`](https://github.com/marimo-team/marimo-studio/blob/main/examples/athletes.py)
loads the Rio 2016 Olympic roster with [Polars](https://pola.rs/), a dataframe
library for Python, computes age, medal counts, sport participation, and
athlete profiles, and fits body-mass scaling against height. All four views
read their results from these cells.

## Compare the views

<StudioExample family="athletes" />

In **Overview**, change **Sport** to switch among 29 recorded states. Four
`mo-value` totals, the client-drawn roster, and the `top_sports` chart update
together.

In **Explorer**, click a sport bar or brush an age range.
[Mosaic](https://uwdata.github.io/mosaic/) coordinates cross-filtering in the
browser over the complete athlete table supplied by the notebook.

In **Field**, step through the roster in a four-chapter
[Three.js](https://threejs.org/) 3D view that regroups athletes by sport, medal
status, height, weight, and age. Its sport control shares the same 29 recorded
states as Overview.

In **Paper**, change **Sport** to refit a short note on stature scaling.
[Quarto](https://quarto.org/), a publishing system built on Pandoc, renders
numbered equations, theorem environments, cross-references, and citations, with
[KaTeX](https://katex.org/) typesetting math in the browser. Running text and
tables read fitted values from the notebook, and one placed cell displays the
fitted lines rendered by marimo beside Quarto's math.

Open `athletes.py` in the view caption to inspect the controls and Polars cells.

## Run locally

From a repository clone prepared as described in
[Run an example locally](index.md#run-an-example-locally):

```console
pixi run uv run marimo-studio open examples/athletes.py \
  --marimo "uv run --no-project --with marimo==0.26.0 --with-requirements $PWD/examples/athletes.py marimo"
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
