---
title: Upgrade from Studio 0.4.2
description: The edits that move a notebook and its views from Studio 0.4.2 to this release, each with the message Studio prints until it is done.
---

# Upgrade from Studio 0.4.2

This release replaces several settings, flags, and commands of Studio 0.4.2.
Studio reads only the new shapes. Each old one fails where Studio reads it,
with `replaced-configuration`, `usage-error`, or
`browser-requirement-conflict` and a hint that names the edit (see
[Errors and JSON](../reference/errors-and-json.md#command-errors)). Work
through the checklist, then export.

The examples use a notebook `pid.py` with a view `dashboard`.

## 1. Declare this Studio

A notebook whose first view 0.4.2 created declares `marimo-studio==0.4.2`,
so commands run 0.4.2 and say so:

```console
marimo-studio 0.4.2 runs this command instead of the invoked 0.4.3, because pid.py declares it with "marimo-studio==0.4.2" in dependencies.
```

Replace the declaration:

```sh
uv remove --script pid.py marimo-studio
uv add --script pid.py "marimo-studio==0.4.3"
```

For a uv project, run the same commands without `--script pid.py`. To try
this release first without editing the pin, add `--studio invoked` to a
command (see [Which Studio runs a command](../reference/cli.md#which-studio-runs)).

## 2. Name cells instead of aliasing them

`[tool.marimo-studio.cells]` aliases gave cells names for views. Name the
cell in the notebook instead, and delete the table.

Before:

```python
# /// script
# [tool.marimo-studio.cells]
# gain_control = {ref = "cell:v1:ff8f…:ff8f…:0"}
# ///

@app.cell
def _(mo):
    gain = mo.ui.slider(0.1, 2.0, value=1.0, label="Gain")
    gain
    return (gain,)
```

After:

```python
@app.cell
def gain_control(mo):
    gain = mo.ui.slider(0.1, 2.0, value=1.0, label="Gain")
    gain
    return (gain,)
```

::: v-pre

Use the name in the view, as `<marimo-cell name="gain_control">`, or
`{{< marimo cell="gain_control" >}}` in a Quarto document.
`marimo-studio notebook inspect --target pid.py` lists each cell's name and
line. `notebook bind` is gone with the aliases.

An `output` host reads a variable. `<marimo-output value="chart">` and
`{{< marimo output="chart" >}}` fail with
`projection-output-variable-not-found` when `chart` names a cell, and the
message points at `<marimo-cell name="chart">` or `cell="chart"`.

:::

## 3. Choose a host instead of a runtime

| Studio 0.4.2                        | This release                                    |
| ----------------------------------- | ----------------------------------------------- |
| `runtime = "server"`                | `host = "server"`                               |
| `runtime = "wasm"`                  | `host = "browser"`                              |
| `runtimes = ["server", "wasm"]`     | `hosts = ["server", "browser"]`                 |
| `"zero-python"` in `runtimes`       | `"snapshot"` in `hosts`                         |
| `view export --runtime wasm`        | `host = "browser"`, then `view export`          |
| `view export --runtime zero-python` | `host = "server"`, then `view export`           |
| `view export --prepare-timeout 30`  | `view export --record-timeout 30`               |
| `preserve_session = true`           | Delete it. `serve` keeps one session per reader |
| `show_cell_logs = false`            | Delete it. `<marimo-cell>` shows console output |

`host` and `hosts` sit in `[tool.marimo-studio]`, where `runtime` was. See
[Two kinds of export](export.md#two-kinds-of-export).

## 4. Move each view.toml to schema 2

Schema 2 lists what the page may do with the notebook. Before:

```toml
schema = 1
provider = "marimo-studio/vanilla"
```

After:

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["run", "controls", "values"]
```

`capabilities = []` makes a read-only view. See
[Grants and capabilities](../concepts/grants-and-capabilities.md).

## 5. Pin browser packages to Pyodide's versions

A `host = "browser"` notebook runs in [Pyodide](https://pyodide.org/), which
ships its own build of packages such as NumPy, pandas, and Matplotlib.
`view export` checks the script block's pins against them before it builds:

```console
Error: pid.py requires numpy==2.3.4 and pandas==2.3.3, and the browser runtime, Pyodide 314.0.0, provides numpy 2.4.3 and pandas 3.0.2. A reader's page cannot install the required versions.
Hint: Pin the provided versions in the script block, for example with `uv add --script pid.py "numpy==2.4.3" "pandas==3.0.2"`, or widen each range to include them, then export again.
```

Run the `uv add` command the hint prints, or widen each range so that it
includes the provided version.

## 6. Use the replaced commands

| Studio 0.4.2     | This release                                                    |
| ---------------- | --------------------------------------------------------------- |
| `view preflight` | `marimo-studio validate VIEW --target NOTEBOOK --level runtime` |
| `view preview`   | `marimo-studio open NOTEBOOK`, which prints a link per view     |
| `view show`      | `marimo-studio open NOTEBOOK`                                   |
| `notebook bind`  | A cell name in the notebook, as in step 2                       |

## 7. Export

```sh
marimo-studio view export dashboard --target pid.py --output _site
```

To export in CI, see
[Export in CI with a pinned Studio](export.md#export-in-ci).
