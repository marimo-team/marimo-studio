---
title: Export a view
description: Publish a static site with recorded data or run Python in each reader’s browser with Pyodide.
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
# uvx        Run Studio with marimo
# dashboard  Created by marimo-studio demo
# --target   Read results from this notebook
# --output   Write the site here

uvx --with "marimo>=0.26.0" \
  marimo-studio view export \
  dashboard \
  --target analysis.py \
  --output dist/dashboard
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
The demo includes every slider setting in `states.yaml`. For a view
without a recording plan, readers see the initial result and the controls
stay disabled.

Publish the contents of `dist/dashboard/` together on an HTTPS site.
Use `--force` to replace an existing export.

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

The page verifies every recorded file's SHA-256 hash using
[Web Crypto](https://developer.mozilla.org/en-US/docs/Web/API/SubtleCrypto),
which browsers expose only in a
[secure context](https://developer.mozilla.org/en-US/docs/Web/Security/Secure_Contexts)
(HTTPS or `localhost`). Opening `index.html` directly from `file://` shows
**This page needs a web server.**

## Two kinds of export

`host` under `[tool.marimo-studio]` sets how the exported page runs:

| `host` setting       | Export contents                                                            | What readers get                            |
| -------------------- | -------------------------------------------------------------------------- | ------------------------------------------- |
| `"server"` (default) | Recorded results replayed by the `snapshot` result host, no Python runtime | Recorded states, cell code only with `code` |
| `"browser"`          | Notebook source and marimo wheel, executed by the `browser` result host    | Live Python in their browser via Pyodide    |

## Recorded results

By default, an export captures one recorded state matching the notebook's
initial values. Controls show their recorded values and stay disabled, and
`notebook.run()` rejects with `forbidden`. Add a `states.yaml` plan beside
`view.toml` to record multiple control combinations so readers can switch
between them ([Record states for an export](recorded-states.md)).

The recording holds what the page receives live, as
[What a page receives](../concepts/grants-and-capabilities.md#what-a-page-receives)
lists: the outputs of the cells the page shows or lists in `cells`, the values
it declares,
and cell source when `capabilities` in `view.toml` lists `code`. Check the
recorded data and files before publishing.

To inspect the export in Python, open the
[marimo-export recording](https://marimo-team.github.io/marimo-export/reference/recording)
with `open_recording`.

```python
from marimo_export import open_recording

recording = open_recording("dist/dashboard")
recording.verify()
print([entry.names for entry in recording.states])
print(recording.state().read_names)
```

Recording constraints:

- **Declared reads only.** A value or output host with `data-marimo-allow="*"`
  fails the export with `export-error`. An export records the outputs of the cells
  that `<marimo-cell>` hosts display and `cells` in `view.toml` lists.
- **Failed cells.** The page shows a failed cell's exception name and message, so
  the recording holds them, and its traceback with `code`.
- **Per-state problems.** An unbound variable emits a `value-missing` warning,
  for a page host and for a value a PDF reads. A missing pointer, unacceptable
  media type, or oversized value records as `404`, `406`, or `413` and emits
  `value-unavailable`. A nondeterministic transform, load error, or raised
  exception fails the export with `export-error`.
- **Timeout.** `--record-timeout` bounds each recorded state (30 seconds by
  default).
- **Cell cache.** The private copy shares the notebook's `__marimo__/cache`.
  Enable marimo's cell cache with `-- --config runtime.cache_cells=true` (or
  `cache_cells = true` under `[tool.marimo.runtime]`) to reuse previously
  computed states. In marimo 0.26.0, leave cell caching off for notebooks that
  import matplotlib, which fails when restoring a cached matplotlib import.

See [Studio API](../reference/studio-api.md#exported-view-recordings) for the
recording extension layout.

## Record a running notebook

Pass `--attach` to record the state a notebook has in a marimo that is already
running:

```console
marimo-studio view export dashboard --target analysis.py --output dist/dashboard \
  --attach HOST_ID/NOTEBOOK_ID
```

`marimo-studio open analysis.py` prints `HOST_ID/NOTEBOOK_ID` on its `attach`
line. Studio runs none of the notebook's cells and changes none of its controls.
The view and `states.yaml` come from the files beside `--target`, which must be
the file that notebook runs from.

The export fails with `export-error` when it cannot record the notebook as it
is:

- a cell the page shows has not run, or a run is in progress
- a cell or value the page shows, or a PDF reads, comes from an outdated result
- the page reads values or renders a PDF, and the notebook's runtime has ended
- `states.yaml` sets controls, which would move the controls in the author's
  editor
- an output refers to a `public/` or `@file/` file, which marimo serves only
  with its editor's token

Leave out `--attach` to run the notebook fresh. A running marimo also gives
Studio no widget state, so a control shows the value its cell created it with.

## The notebook in the browser

Set `host = "browser"` in the notebook's inline script metadata to run Python
inside each reader's browser:

```python
# /// script
# dependencies = ["polars"]
#
# [tool.marimo-studio]
# host = "browser"
# ///
```

Exporting a browser-host notebook needs no local marimo run. Studio writes the
notebook source and a marimo wheel alongside the page. When a reader opens the
page, it loads [Pyodide](https://pyodide.org/) from jsDelivr, installs the
declared dependencies from PyPI, and runs the notebook in a web worker.
Controls, `run()`, and value reads run live against that browser kernel.
`marimo-studio open` previews these pages in the same browser worker.

::: warning Browser exports publish the notebook source
Readers download the saved notebook file and its dependency list. Keep secrets
and private code out of browser-host notebooks, and ensure every dataset URL is
reachable from the reader's browser.
:::

A browser export requires:

- browser network access to `cdn.jsdelivr.net` and `pypi.org`
- a [secure context](https://developer.mozilla.org/en-US/docs/Web/Security/Secure_Contexts)
  (HTTPS or `localhost`)
- Python packages supported by Pyodide

Server-side renders such as Typst and LaTeX PDFs cannot run against a browser
kernel and display `render-results-unavailable`. The export warns with the same
code for each document.

## External scripts and network access

Exported pages preserve external `https:` scripts, stylesheets, fonts, images,
and data URLs referenced by the view source. Studio embeds a content security policy
`<meta>` tag allowing `https:` origins.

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

Pass `attach="HOST_ID/NOTEBOOK_ID"` to record a running notebook, and call
`export()` on the workspace to export every view.

See [Python API](../reference/python-api.md) for `ExportResult` and progress
callbacks.
