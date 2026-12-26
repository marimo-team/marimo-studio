---
title: Export a view
description: Publish a view as static files with recorded results, or run Python in each reader’s browser with Pyodide.
---

# Export a view

Share your view as a folder of static files. Readers can open it in a
browser and try the control settings you [record](recorded-states.md).
For new calculations, choose a [browser export](#the-notebook-in-the-browser)
or [serve the view](serve.md).

If you followed [Get started](getting-started.md), run `cd studio-demo` first.
Use [uv](https://docs.astral.sh/uv/) to export the dashboard. For your own
project, replace `dashboard` with the name you chose when you created the view.

```sh
# uvx  Run Studio with marimo
# -o   Write the site here

uvx --with "marimo>=0.26.0" marimo-studio export analysis.py dashboard \
  -o dist/dashboard
```

To preview the export locally, start a web server in the output folder.

```sh
# --directory  Serve the exported folder
# --bind       Keep the preview local

python -m http.server \
  --directory dist/dashboard \
  --bind 127.0.0.1
```

Open the address printed in your terminal and try the controls.
The demo records every slider setting that its `states.yaml` lists. Without
that file, readers see the initial results and the controls stay disabled.

Publish the contents of `dist/dashboard/` on an HTTPS site. The page checks each
file with [Web Crypto](https://developer.mozilla.org/en-US/docs/Web/API/SubtleCrypto),
which browsers offer over HTTPS and on `localhost`. Pass `-f` to replace an
existing export.

::: details What Studio saves

Studio runs a copy of your notebook in a private kernel and records the data
your view uses with [marimo-export](https://marimo-team.github.io/marimo-export/).
Your live session and `__marimo__/session/` stay untouched.

```text
dist/dashboard/
  index.html              page to open
  recording.json          available states
  states/                 results for each control setting
  media/                  recorded data and rendered files
  _marimo-studio/assets/  scripts and styles
  @file/                  files referenced by outputs
```

:::

## Check what you publish {#recorded-results}

An export holds what the page receives live: the outputs of the cells it shows
and the values it reads.
[What a page receives](../concepts/grants-and-capabilities.md#what-a-page-receives)
has the full list. Cell source is in it only when `capabilities` in `view.toml`
lists `code`. When a cell fails, the page shows its error message.

To look inside an export, open it in Python:

```python
from marimo_export import open_recording

recording = open_recording("dist/dashboard")
recording.verify()
print([entry.names for entry in recording.states])
print(recording.state().read_names)
```

Each recorded setting may take 30 seconds to run, or as long as
`--record-timeout` says. To reuse results between exports, turn on marimo's cell
cache with `cache_cells = true` under `[tool.marimo.runtime]`. In marimo 0.26.0,
leave it off for a notebook that imports matplotlib, which fails when marimo
restores the cached import. [Export codes](../reference/errors-and-json.md#export-codes)
says why an export fails or warns.

## Record a running notebook

Pass `--attach` to record the state a notebook has in a marimo that is already
running:

```console
marimo-studio export analysis.py dashboard \
  -o dist/dashboard \
  --attach NOTEBOOK_ID
```

`marimo pair list` prints the ID of each running notebook. Studio runs none of its
cells and changes none of its controls.
The view and `states.yaml` come from the files beside `analysis.py`, which must
be the file that notebook runs from.

The export fails with `export-error` when it cannot record the notebook as it
is:

- a cell the page shows has not run, or a run is in progress
- a cell or value the page shows, or a PDF reads, comes from an outdated result
- the page reads values or renders a PDF, and the notebook's runtime has ended
- `states.yaml` sets controls, which would move the controls in the author's
  editor
- an output refers to a `public/` or `@file/` file, which marimo serves only
  with its editor's token

Leave out `--attach` to run the notebook fresh. A running marimo does not tell
Studio where its controls are set, so each shows the value its cell gave it.

## The notebook in the browser

To run Python inside each reader's browser, set `runtime = "browser"` in the
notebook's script header:

```python
# /// script
# dependencies = ["polars"]
#
# [tool.marimo-studio]
# runtime = "browser"
# ///
```

The export then holds the notebook and marimo itself. When a reader opens the
page, it loads [Pyodide](https://pyodide.org/) from jsDelivr, installs the
declared dependencies from PyPI, and runs the notebook. Controls and
`notebook.run()` work as in a live view. `marimo-studio open` previews these
pages the same way.

::: warning Browser exports publish the notebook source
Readers download the notebook file. Keep secrets and private code out of it, and
load data from addresses a reader's browser can reach.
:::

Readers need network access to `cdn.jsdelivr.net` and `pypi.org`, and every
package must work in Pyodide. Typst and LaTeX PDFs need a server, so the page
shows `render-results-unavailable` in their place and the export warns of it.

## Export from Python

```python
import asyncio
from pathlib import Path

from marimo_studio.authoring import open_workspace

async def main() -> None:
    view = open_workspace("analysis.py").view("dashboard")
    result = await view.export(
        Path("dist/dashboard"),
        force=True,
        marimo=["uv", "run", "--no-project", "--with", "marimo>=0.26.0", "marimo"],
    )
    print(result.entrypoint, result.files, result.size)

asyncio.run(main())
```

Pass `attach="NOTEBOOK_ID"` to record a running notebook, and call
`export()` on the workspace to export every view.

`result.ok` is `False` when cells failed, and `result.failures` names them. See
[Python API](../reference/python-api.md) for `ExportResult` and progress
callbacks.
