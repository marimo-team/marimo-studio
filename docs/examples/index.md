---
title: Examples
description: Example marimo notebooks paired with interactive web pages, slide decks, Quarto articles, and typeset PDFs exported with recorded states.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Examples

Each example is one [marimo](https://marimo.io/) notebook with several views.
Open one to switch between them. Every view on this site is a static export, so
changing a control listed in `states.yaml` switches to recorded results with no
Python running.

<div class="studio-example-gallery">
  <StudioExampleCard family="quadratic-programs">A lecture deck, a reading explainer, an interactive geometry lab, and a typeset Typst report.</StudioExampleCard>
  <StudioExampleCard family="athletes">An overview report, a linked Mosaic explorer, a Three.js field presentation, and a Quarto paper.</StudioExampleCard>
  <StudioExampleCard family="earthquakes">A scroll-driven story, an operations map, a Reveal.js briefing, and a Quarto bulletin.</StudioExampleCard>
  <StudioExampleCard family="occupancy">A room monitor, a pdfcn PDF report, a LaTeX journal paper, and an interactive model review.</StudioExampleCard>
</div>

## Run an example locally

Run any example from a clone of the
[repository](https://github.com/marimo-team/marimo-studio). Install the tools
listed in
[Contributing](https://github.com/marimo-team/marimo-studio/blob/main/CONTRIBUTING.md#set-up)
and run `pnpm bootstrap` once from the repository root. Then open an example
notebook:

```console
pixi run uv run marimo-studio open examples/quadratic_program.py \
  --marimo "uv run --no-project --with marimo==0.26.0 --with-requirements $PWD/examples/quadratic_program.py marimo"
```

`pixi run` puts the repository's Quarto and Tectonic on `PATH`, and
`--with-requirements` installs the notebook's dependencies beside marimo.
Replace `quadratic_program.py` with `athletes.py`, `earthquakes.py`, or
`occupancy.py` in both places to open another example. Open the printed
`Open Studio at` link to work in the Studio shell, or a `view` link to open one
view alone. The examples fetch pinned datasets and load any remote fonts, maps,
or modules referenced by their view source.
