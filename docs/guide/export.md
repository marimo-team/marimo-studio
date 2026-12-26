---
title: Export a view
description: Export a view as static files using either recorded notebook results with marimo-export or Python running in each reader's browser with Pyodide.
---

# Export a view

Run `marimo-studio view export` to write a view as a self-contained folder of
static files that any web server can host below any path:

```console
marimo-studio view export dashboard --target analysis.py --output dist/dashboard \
  --marimo "uv run --no-project --with marimo==0.26.0 marimo"
```

```text
dist/dashboard/
  recording.json          recording manifest: states and catalog
  states/<sha256>.json    one recorded state
  media/<sha256>          recorded values, keyed by SHA-256
  index.html              view entry document
  _studio/renders/        rendered files, such as PDFs, and their index
  _marimo-studio/assets/  page runtime and marimo's output renderer
  @file/...               files referenced by recorded outputs
```

Studio builds the view for production, starts a dedicated marimo host on a
private copy of the notebook's directory (leaving any live `open` session and
`__marimo__/session/` untouched), runs every cell, records what the page reads
with [marimo-export](https://marimo-team.github.io/marimo-export/), and stops
marimo. Pass `--force` to overwrite a non-empty `--output` directory.

Serve the folder over HTTP on `localhost` or over HTTPS:

```console
python -m http.server --directory dist/dashboard
```

The page verifies every recorded file's SHA-256 hash using
[Web Crypto](https://developer.mozilla.org/en-US/docs/Web/API/SubtleCrypto),
which browsers expose only in a
[secure context](https://developer.mozilla.org/en-US/docs/Web/Security/Secure_Contexts)
(HTTPS or `localhost`). Opening `index.html` directly from `file://` shows
**This page needs a web server.**

## Two kinds of export

`host` under `[tool.marimo-studio]` sets how the exported page runs:

| `host` setting       | Export contents                                                            | What readers get                                    |
| -------------------- | -------------------------------------------------------------------------- | --------------------------------------------------- |
| `"server"` (default) | Recorded results replayed by the `snapshot` result host, no Python runtime | Recorded states only, notebook source stays private |
| `"browser"`          | Notebook source and marimo wheel, executed by the `browser` result host    | Live Python in their browser via Pyodide            |

## Recorded results

By default, an export captures one recorded state matching the notebook's
initial values. Controls show their recorded values and stay disabled, and
`notebook.run()` rejects with `forbidden`. Add a `states.yaml` plan beside
`view.toml` to record multiple control combinations so readers can switch
between them ([Record states for an export](recorded-states.md)).

Studio records under the grant a live page has, so each
[declared value](values.md) keeps its name, media type, transform hash, and
rules, producing the same results and error codes live and exported. The export
folder is a standard
[marimo-export recording](https://marimo-team.github.io/marimo-export/reference/recording)
with the page beside it:

```python
from marimo_export import open_recording

recording = open_recording("dist/dashboard")
recording.verify()
print([entry.names for entry in recording.states])
print(recording.state().read_names)
```

Recording constraints:

- **Declared reads only.** Views containing a `data-marimo-allow="*"` host fail
  export with `export-error`. Only outputs of cells placed by `<marimo-cell>`
  hosts are recorded.
- **Failed cells.** The page shows a failed cell's exception and traceback, so
  the recording holds them. It leaves out variable previews and the app's
  configuration.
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

Exported pages preserve external `https:` scripts, fonts, map tiles, and data
URLs referenced by the view source. Studio embeds a content security policy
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
        marimo=["uv", "run", "--no-project", "--with", "marimo==0.26.0", "marimo"],
    )
    print(result.entrypoint, result.files, result.size)


asyncio.run(main())
```

Pass `attach="HOST_ID/NOTEBOOK_ID"` to record a running notebook, and call
`export()` on the workspace to export every view.

See [Python API](../reference/python-api.md) for `ExportResult` and progress
callbacks.
