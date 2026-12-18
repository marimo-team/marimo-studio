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
lists: the outputs of the cells the page shows, the values it declares,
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

- **Declared reads only.** Views containing a `data-marimo-allow="*"` host fail
  export with `export-error`. Only outputs of cells displayed by `<marimo-cell>`
  hosts are recorded.
- **Per-state problems.** An unbound variable emits a `value-missing` warning.
  A missing pointer, unacceptable media type, or oversized value records as
  `404`, `406`, or `413` and emits `value-unavailable`. A nondeterministic
  transform, load error, or raised exception fails the export with
  `export-error`.
- **Timeout.** `--record-timeout` bounds each recorded state (30 seconds by
  default).
- **Cell cache.** The private copy shares the notebook's `__marimo__/cache`.
  Enable marimo's cell cache with `-- --config runtime.cache_cells=true` (or
  `cache_cells = true` under `[tool.marimo.runtime]`) to reuse previously
  computed states. In marimo 0.26.0, leave cell caching off for notebooks that
  import matplotlib, which fails when restoring a cached matplotlib import.

See [Studio API](../reference/studio-api.md#exported-view-recordings) for the
recording extension layout.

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

Pyodide ships its own build of packages such as NumPy, pandas, and
Matplotlib, and the page can install only that version. `view export`
checks the script block's pins against them before it builds and fails
with `browser-requirement-conflict`, naming the version the browser
runtime provides:

```console
Error: pid.py requires numpy==2.3.4, and the browser runtime, Pyodide 314.0.0, provides numpy 2.4.3. A reader's page cannot install the required versions.
Hint: Pin the provided versions in the script block, for example with `uv add --script pid.py "numpy==2.4.3"`, or widen each range to include them, then export again.
```

Server-side renders such as Typst and LaTeX PDFs cannot run against a browser
kernel and display `render-results-unavailable`.

## External scripts and network access

Exported pages preserve external `https:` scripts, stylesheets, fonts, images,
and data URLs referenced by the view source. Studio embeds a content security policy
`<meta>` tag allowing `https:` origins.

## Export in CI with a pinned Studio {#export-in-ci}

The notebook's script block or its uv project declares the Studio that runs
an export. Pin Studio there, and CI runs that Studio whichever one starts the
command (see [Which Studio runs a command](../reference/cli.md#which-studio-runs)).
`uv add` writes the pin, and for a wheel URL the `[tool.uv.sources]` entry
beside it. When Studio is pinned already, run `uv remove marimo-studio`
(with `--script pid.py` for a script block) first, because `uv add` keeps an
earlier version beside a new URL.

| The notebook lives in       | Pin a release                                   | Pin a wheel URL, such as a preview build                                 |
| --------------------------- | ----------------------------------------------- | ------------------------------------------------------------------------ |
| A uv project with `uv.lock` | `uv add "marimo-studio==0.4.3"`                 | `uv add "marimo-studio @ https://…/marimo_studio-….whl"`                 |
| Only its script block       | `uv add --script pid.py "marimo-studio==0.4.3"` | `uv add --script pid.py "marimo-studio @ https://…/marimo_studio-….whl"` |

### A uv project with a lockfile

`uv sync --locked` installs the Studio that `uv.lock` records, and
`uv run marimo-studio` runs it in place. The workflow below exports the
`site` view of `pid.py` and publishes it with
[GitHub Pages](https://docs.github.com/en/pages):

```yaml
# .github/workflows/export.yml
name: Export
on:
  push:
    branches: [main]
permissions:
  contents: read
  pages: write
  id-token: write
jobs:
  export:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v10
      - run: uv sync --locked
      - run: uv run marimo-studio view export site --target pid.py --output _site/pid
      - uses: actions/upload-pages-artifact@v5
        with:
          path: _site
  deploy:
    needs: export
    runs-on: ubuntu-latest
    environment:
      name: github-pages
    steps:
      - uses: actions/deploy-pages@v5
```

The same workflow runs a release pin and a wheel URL pin, because `uv.lock`
holds either one.

### A notebook with only a script block

Start the export with the Studio the script block declares, so it runs in
place. For a release:

```yaml
- uses: astral-sh/setup-uv@v10
- run: uvx marimo-studio==0.4.3 view export site --target pid.py --output _site/pid
```

For a wheel URL:

```yaml
- uses: astral-sh/setup-uv@v10
- run: >-
    uvx --from "marimo-studio @ https://…/marimo_studio-….whl"
    marimo-studio view export site --target pid.py --output _site/pid
```

Any other Studio runs the declared one through uv and says so on stderr.

A `host = "server"` export also starts marimo. Declare `marimo` in the
project or the script block, or pass `--marimo`, as
[CLI](../reference/cli.md#shared-options) describes.

To try another Studio build against the project without changing its pins,
pass `--studio invoked`:

```sh
uvx --from "marimo-studio @ https://…/marimo_studio-….whl" \
  marimo-studio view export site --target pid.py --output _site/pid \
  --studio invoked
```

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

See [Python API](../reference/python-api.md) for `ExportResult` and progress
callbacks.
