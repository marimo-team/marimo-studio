---
title: Earthquake watch
description: Compare a scrolling story, an operations map, a briefing deck, and a Quarto bulletin backed by one weekly earthquake notebook.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Earthquake watch

[`earthquakes.py`](https://github.com/marimo-team/marimo-studio/blob/main/examples/earthquakes.py)
loads a pinned USGS weekly feed with [Polars](https://pola.rs/), computes daily
activity, logarithmic magnitude comparisons, a frequency-magnitude fit, and
filtered event tables, and exposes one shared `seismic_analysis` value.

## Compare the views

<StudioExample family="earthquakes" />

Scroll **Story** to step through the map sequence. In **Operations**, raise the
minimum magnitude: the map, priority list, and summary switch among 138
recorded states covering the magnitude and review-status controls.

In **Briefing**, a [Reveal.js](https://revealjs.com/) presentation, drag the
comparison slider to recompute amplitude and energy ratios, change the catalog
filter to update the count and epicenter map, and adjust the frequency
threshold to compare cumulative counts against the fit. The lesson sliders
filter notebook-computed rows in the browser, while the catalog controls switch
recorded states. Press <kbd>Esc</kbd> for the Reveal slide overview.

**Bulletin** is a long-form [Quarto](https://quarto.org/) article with an
abstract, table of contents, cross-references, callouts, margin notes, and
citations. Inline numbers read directly from the notebook, the magnitude and
frequency sections place the notebook's controls, and
[Observable Plot](https://observablehq.com/plot/) draws the epicenter map,
daily activity, and Gutenberg-Richter figures from `seismic_analysis`.

Open `earthquakes.py` in the view caption to inspect the calculations and
controls.

## Run locally

From a repository clone prepared as described in
[Run an example locally](index.md#run-an-example-locally):

```console
pixi run uv run marimo-studio open examples/earthquakes.py \
  --marimo "uv run --no-project --with marimo==0.26.0 --with-requirements $PWD/examples/earthquakes.py marimo"
```

Studio opens `story`, the default view. Switch among `story`, `operations`,
`briefing`, and `bulletin`. `bulletin` builds with `quarto` from the
repository's [pixi](https://pixi.prefix.dev/) environment. The notebook fetches
the pinned [GeoJSON](https://geojson.org/) feed from `raw.githubusercontent.com`,
and [MapLibre](https://maplibre.org/), Observable Plot, and Reveal.js load
their declared fonts, styles, or modules in the browser.

## Read the source

- [Notebook](https://github.com/marimo-team/marimo-studio/blob/main/examples/earthquakes.py)
- [Story](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/earthquakes/story)
- [Operations](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/earthquakes/operations)
- [Briefing](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/earthquakes/briefing)
- [Bulletin](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/earthquakes/bulletin)
