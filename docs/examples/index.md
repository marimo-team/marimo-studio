---
title: Examples
description: Example marimo notebooks paired with interactive web pages, slide decks, Quarto articles, and typeset PDFs exported with recorded states.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Examples

Pick a tab to preview a view, then open the image to try it. The examples
use [recorded data](../guide/recorded-states.md), so you can try the
controls in your browser. [Run an example locally](#run-an-example-locally)
to edit the Python cells and explore the variables in your own kernel.

<div class="studio-example-gallery">
  <StudioExampleCard family="quadratic-programs" />
  <StudioExampleCard family="athletes" />
  <StudioExampleCard family="earthquakes" />
  <StudioExampleCard family="occupancy" />
</div>

## Run an example locally

To try editing a view with just [uv](https://docs.astral.sh/uv/),
[open the sample dashboard](../guide/getting-started.md).

To work on the examples in this gallery, clone the
[repository](https://github.com/marimo-team/marimo-studio). Install the tools
listed in
[Contributing](https://github.com/marimo-team/marimo-studio/blob/main/CONTRIBUTING.md#set-up)
and run `pnpm bootstrap` once in the repository root. Then open an example
notebook.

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

`pixi run` puts the repository's Quarto and Tectonic on `PATH`, and
`--with-requirements` reads the dependencies at the top of the notebook,
including `marimo>=0.26.0`. To run another example, set `notebook` to
`examples/athletes.py`, `examples/earthquakes.py`, or `examples/occupancy.py`.

Follow the link after `Open Studio at` to work in the Studio shell, or choose
a `view` link to open that view on its own. The examples fetch datasets and
load remote fonts, maps, and JavaScript modules.
