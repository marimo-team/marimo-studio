---
title: Upgrade from 0.4
description: The steps that move a notebook and its views from Studio 0.4 to this release, and a table of old and new names.
---

# Upgrade from 0.4

This release reads the new names only. Work through the steps for each notebook.
The examples use `analysis.py`.

## 1. Ask for the new versions

Studio 0.4 pinned itself in the notebook's script header, and a notebook that
asks for 0.4.2 keeps running it. Edit `dependencies` by hand, and keep any extra
such as `[deno]`:

```python
# dependencies = [
#     "marimo>=0.26.0",
#     "marimo-studio[deno]>0.4.2",
# ]
```

In a uv project, make the same change in `pyproject.toml`. Studio no longer
installs marimo, so a project lists both.

## 2. Update the configuration

In `[tool.marimo-studio]`, replace or delete the settings
[in the table](#names). `default`, `view_root`, `state_dir`, and
`provider_dependencies` stay as they are.

## 3. Name the cells your views show

Studio 0.4 wrote names for unnamed cells below `[tool.marimo-studio.cells]`. Give
each of those cells a name in the notebook instead, delete the table, and write
the new name in your views. `cell-2` is the second cell of the notebook.

```python
@app.cell
def target_control(mo):
    target = mo.ui.slider(100, 150, value=120)
    target
    return (target,)
```

```html
<marimo-cell name="target_control"></marimo-cell>
```

## 4. Update each view

In `view.toml`, raise `schema` and say what the page may do. Put `capabilities`
above any `[options]` table:

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["run", "controls", "values"]
```

New views start with these three.
[Grants and capabilities](../concepts/grants-and-capabilities.md) explains each.

If the view has a `states.yaml`, delete its `schema:` line.

## 5. Check and look

```sh
uvx --with "marimo>=0.26.0" marimo-studio check analysis.py --runtime --sandbox
uvx --with "marimo>=0.26.0" marimo-studio open analysis.py --sandbox
```

`check` names what is left, one problem at a time for the configuration. For
React, Svelte, Reveal.js, or Notebook Kit views, start the command with
`uvx --from "marimo-studio[deno]"`. In a project, use `uv run marimo-studio` and
leave out `--sandbox`.

Then look at each page. Helpers that 0.4 put in a view, such as
`use-marimo-value.ts`, keep working.

## Old and new names {#names}

| 0.4                                                                             | Now                                                                    |
| ------------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| **Configuration**                                                               |                                                                        |
| `runtime = "wasm"`                                                              | `runtime = "browser"`                                                  |
| `runtimes`                                                                      | Delete it                                                              |
| `preserve_session`                                                              | Delete it                                                              |
| `show_cell_logs`                                                                | Delete it. `<marimo-cell>` always shows what its cell prints           |
| `[tool.marimo-studio.cells]`                                                    | The cell's name in the notebook                                        |
| `marimo-studio[lens]`                                                           | `marimo-lens`                                                          |
| `MARIMO_STUDIO_EDIT_ROOT`                                                       | Delete it. marimo's editor is at `/`, with Studio in its sidebar       |
| `MARIMO_STUDIO_ALLOWED_EMBED_ORIGINS`                                           | Delete it. See [Use Studio behind a proxy](../guide/hosted-editors.md) |
| `MARIMO_STUDIO_TRUSTED_SERVER_RUNTIME`                                          | Delete it                                                              |
| **`view.toml` and `states.yaml`**                                               |                                                                        |
| `schema = 1`                                                                    | `schema = 2` with `capabilities`                                       |
| `schema: marimo-export.states.v1`                                               | Delete it                                                              |
| **Page elements**                                                               |                                                                        |
| `<marimo-cell name="ALIAS">`                                                    | `<marimo-cell name="CELL">`                                            |
| `data-state="stale"`                                                            | `data-state="updating"`                                                |
| `event.detail.alias` of a cell event                                            | `event.detail.name`                                                    |
| `data-skeleton`, `--marimo-cell-skeleton-*`, `--marimo-value-skeleton-*`        | Delete them. An element is empty until its first result                |
| **Page API**                                                                    |                                                                        |
| `marimoStudio.publicUrl()`                                                      | `location.href`                                                        |
| `iframe#marimo-studio-presentation`                                             | The page itself                                                        |
| `?runtime=wasm`                                                                 | `runtime = "browser"`                                                  |
| Diagnostic `view-script-error`                                                  | `page-script-error`                                                    |
| Diagnostics `projection-host-*`, `render-host-invalid`, `duplicate-output-host` | The same with `element` for `host`                                     |
| Warning `prepared-states-skip-control-values`                                   | `recorded-states-skip-control-values`                                  |
| **Commands**                                                                    |                                                                        |
| `--target analysis.py`                                                          | `analysis.py`, before the view's name                                  |
| `marimo edit analysis.py`, for Studio                                           | [`open analysis.py`](cli.md#open)                                      |
| `marimo run analysis.py`, for views                                             | [`serve analysis.py`](cli.md#serve)                                    |
| `status`                                                                        | `view list`                                                            |
| `starters`, `doctor`                                                            | `view starters`                                                        |
| `doctor --dependencies`                                                         | marimo's packages panel                                                |
| `notebook inspect`                                                              | `results`, or `marimo pair`                                            |
| `notebook bind`                                                                 | The cell's name in the notebook                                        |
| `validate`                                                                      | `check`                                                                |
| `validate --level runtime`, `view preflight`                                    | `check --runtime`                                                      |
| `view show`, `view preview`                                                     | `open --json`, which prints a link for each view                       |
| `view export --runtime zero-python`                                             | [`export`](cli.md#export)                                              |
| `view export --runtime wasm`                                                    | `export`, with `runtime = "browser"`                                   |
| `--prepare-timeout`                                                             | `--record-timeout`                                                     |

The names in `marimo_studio` changed too. The [Python API](python-api.md) lists
the current ones.
