---
title: Building occupancy
description: Compare a room monitor, a pdfcn PDF report, a LaTeX journal paper, and a model review backed by one room-sensor notebook.
sidebar: false
aside: false
outline: false
pageClass: studio-example-page
---

# Building occupancy

[`occupancy.py`](https://github.com/marimo-team/marimo-studio/blob/main/examples/occupancy.py)
loads the UCI Occupancy Detection training split with [Polars](https://pola.rs/)
and computes rolling sensor baselines, anomaly candidates, an occupancy score,
and a threshold sweep.

## Compare the views

<StudioExample family="occupancy" />

In **Monitor**, pick an observation scope and signal to switch among 12
recorded states. [Observable Notebook Kit](https://observablehq.com/notebook-kit/kit)
connects those results to [Observable Plot](https://observablehq.com/plot/)
charts in a field-notebook layout.

In **Field report**, choose one of three recorded scopes. This React view
formats the notebook's `occupancy_analysis` value with
[pdfcn](https://github.com/shadcn-labs/pdfcn) components as a room-use summary,
sensor comparison, and occupancy-score evidence.
[Takumi](https://takumi.kane.tw/docs/pdf), a WebAssembly layout engine, renders
the three A4 pages to a vector PDF directly in the browser beside a download
link.

In **Journal paper**, the notebook presents the occupancy score as a
[LaTeX](https://www.latex-project.org/) paper in the
[IEEE TVCG](https://www.computer.org/csdl/journal/tg) template, compiled by
[Tectonic](https://tectonic-typesetting.github.io/). It embeds matplotlib
figures as column-width vector graphics, turns dataframes into LaTeX tables,
formats numbers and dates in prose, and adapts wording when a scope has no
occupied readings. Changing **Scope** or **Occupancy threshold** in a live
session recompiles the paper.

In **Model review**, pick one of three recorded scopes and drag the threshold
across 17 notebook-computed operating points. Accuracy, precision, recall,
confusion counts, error evidence, and the
[Recharts](https://recharts.org/) threshold curve update immediately in the
browser.

Open `occupancy.py` in the view caption to inspect the sensor calculations and
threshold sweep.

## Run locally

`paper` compiles with [Tectonic](https://tectonic-typesetting.github.io/),
supplied by the repository's [pixi](https://pixi.prefix.dev/) environment. From
a clone prepared as described in
[Run an example locally](index.md#run-an-example-locally):

```console
pixi run uv run marimo-studio open examples/occupancy.py \
  --marimo "uv run --no-project --with marimo==0.26.0 --with-requirements $PWD/examples/occupancy.py marimo"
```

Studio opens `monitor`, the default view. Switch among `monitor`, `pdf-report`,
`paper`, and `model-review`.

The paper's first compile downloads required TeX packages and can exceed the
120-second build limit (`latex-compile-unfinished`). Build again to resume from
the cache, or pre-fetch the packages once from a checkout prepared with
`pnpm bootstrap`:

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
