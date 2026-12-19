---
title: Building occupancy
description: Compare sensor readings and test how changing an occupancy threshold affects false alarms and missed detections.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Building occupancy

Can a room’s sensors tell you when someone is there?
[`occupancy.py`](https://github.com/marimo-team/marimo-studio/blob/main/examples/occupancy.py)
uses [Polars](https://pola.rs/), a Python library for working with tables, to
compute an occupancy score for each reading in the training split of the
[UCI Occupancy Detection dataset](https://doi.org/10.24432/C5X01N).

<StudioExample id="compare-the-views" family="occupancy" />

In **Monitor**, choose a set of observations and a sensor to compare readings.
The export includes 12 combinations. The dashboard uses
[Observable Notebook Kit](https://observablehq.com/notebook-kit/kit)
for the layout and [Observable Plot](https://observablehq.com/plot/) for
the charts.

In **Field report**, choose a set of observations and download the PDF.
The report uses `occupancy_analysis` to summarize room use and compare
sensor readings. [pdfcn](https://github.com/shadcn-labs/pdfcn) supplies
the page components and [Takumi](https://takumi.kane.tw/docs/pdf) creates
the PDF in your browser.

Open **Journal paper** to compare the plots and tables in a
[LaTeX](https://www.latex-project.org/) paper. It uses the
[IEEE TVCG](https://www.computer.org/csdl/journal/tg) template and
[Tectonic](https://tectonic-typesetting.github.io/) compiler. In a live
session, change **Scope** or **Occupancy threshold** to recompile the PDF.

In **Model review**, drag the threshold to compare false alarms with missed
detections. Watch how precision and recall change as you move across the
17 settings on the [Recharts](https://recharts.org/) plot.

Open `occupancy.py` below the view to inspect the sensor calculations.

## Run locally

`paper` compiles with [Tectonic](https://tectonic-typesetting.github.io/),
supplied by the repository's [pixi](https://pixi.prefix.dev/) environment. From
a clone prepared as described in
[Run an example locally](index.md#run-an-example-locally):

```sh
# notebook  Notebook to open
# pixi      Use the project’s tools
# --marimo  Use the notebook’s packages

notebook=examples/occupancy.py
pixi run uv run \
  marimo-studio open "$notebook" \
  --marimo \
    "uv run --no-project --with-requirements '$PWD/$notebook' marimo"
```

Studio opens `monitor`, the default view. Switch among `monitor`, `pdf-report`,
`paper`, and `model-review`.

The paper's first build downloads the TeX packages it uses, which can take a
few minutes while Studio shows **Downloading dependencies**. A build that runs
out of the download limit reports `provider-download-limit`. Build again to
resume from the cache, or pre-fetch the packages once from a checkout prepared
with `pnpm bootstrap`:

```console
node scripts/tex-packages.ts
```

The notebook fetches the pinned occupancy CSV from `raw.githubusercontent.com`,
and `pdf-report` loads Takumi's WebAssembly module from jsDelivr. See
[LaTeX](../guide/formats.md#latex).

## Read the source

- [Notebook](https://github.com/marimo-team/marimo-studio/blob/main/examples/occupancy.py)
- [Monitor](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/occupancy/monitor)
- [Field report](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/occupancy/pdf-report)
- [Journal paper](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/occupancy/paper)
- [Model review](https://github.com/marimo-team/marimo-studio/tree/main/examples/studio/occupancy/model-review)
