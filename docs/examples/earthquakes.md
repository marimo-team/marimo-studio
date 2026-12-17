---
title: Earthquake watch
description: Filter a week of earthquake data by magnitude and review status, explore a map, and compare the findings in slides and a bulletin.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Earthquake watch

Explore a week of earthquakes recorded by the
[U.S. Geological Survey](https://earthquake.usgs.gov/).
[`earthquakes.py`](https://github.com/marimo-team/marimo-studio/blob/main/examples/earthquakes.py)
uses [Polars](https://pola.rs/), a Python library for working with tables, to
group events by day and measure how often earthquakes of each magnitude occur.

<StudioExample id="compare-the-views" family="earthquakes" />

Scroll through **Story** to compare the strongest earthquakes with the
ones people reported feeling. Point to a circle on the map or tap it,
then follow the link below the map to open the USGS record.

In **Operations**, raise the minimum magnitude and compare the remaining
events with the priority list. The magnitude and review filters cover
138 recorded combinations.

In **Briefing**, drag the comparison slider to see how a change in magnitude
affects amplitude and energy. The slider uses data already in your browser.
The catalog filters load recorded states. Press <kbd>Esc</kbd> to see all
slides in the [Reveal.js](https://revealjs.com/) presentation.

In **Bulletin**, adjust the magnitude and frequency controls and compare
the counts with the fitted curve. The article uses [Quarto](https://quarto.org/)
for publishing and [Observable Plot](https://observablehq.com/plot/) to
draw the maps and charts using `seismic_analysis`.

Open `earthquakes.py` below the view to see how Python computes the
counts and fits the curve.

## Run locally

From a repository clone prepared as described in
[Run an example locally](index.md#run-an-example-locally):

```sh
# notebook  Notebook to open
# pixi      Use the project’s tools
# --marimo  Use the notebook’s packages

notebook=examples/earthquakes.py
pixi run uv run \
  marimo-studio open "$notebook" \
  --marimo \
    "uv run --no-project --with-requirements '$PWD/$notebook' marimo"
```

Studio opens `story`, the default view. Switch among `story`, `operations`,
`briefing`, and `bulletin`. `bulletin` builds with `quarto` from the
repository's [pixi](https://pixi.prefix.dev/) environment. The notebook fetches
the pinned [GeoJSON](https://geojson.org/) feed from `raw.githubusercontent.com`,
and the browser needs access to jsDelivr for the story’s fonts,
[World Atlas](https://github.com/topojson/world-atlas) coastlines,
and Observable Plot. [MapLibre](https://maplibre.org/) draws the Operations
map, and Reveal.js loads the slide controls in the browser.

## Read the source

- [Notebook](https://github.com/marimo-team/marimo-studio/blob/main/examples/earthquakes.py)
- [Story](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/earthquakes/story)
- [Operations](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/earthquakes/operations)
- [Briefing](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/earthquakes/briefing)
- [Bulletin](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/earthquakes/bulletin)
