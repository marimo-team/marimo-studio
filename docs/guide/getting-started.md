---
title: Get started
description: Install marimo-studio, create an HTML view for a marimo notebook, and watch a slider update a value on the page.
---

# Get started

Create a `dashboard` [view](../reference/glossary.md#view) for a
[marimo](https://marimo.io/) notebook, open it, and drag a slider that updates
a number on the page. You need [uv](https://docs.astral.sh/uv/) and Python 3.10
through 3.14.

## 1. Install `marimo-studio` {#install-studio-and-marimo}

```console
uv tool install marimo-studio
```

The commands on this page run marimo 0.26.0 through `uv run`, so marimo needs
no separate install. [Compatibility](../reference/compatibility.md#marimo)
lists supported versions.

## 2. Write a notebook

Save this notebook as `analysis.py`:

```python
# /// script
# requires-python = ">=3.10,<3.15"
#
# [tool.marimo.runtime]
# watcher_on_save = "autorun"
# ///

import marimo

app = marimo.App()


@app.cell
def _():
    import marimo as mo
    return (mo,)


@app.cell
def sales_summary(mo):
    summary = mo.md("## Revenue is on target")
    summary
    return (summary,)


if __name__ == "__main__":
    app.run()
```

The function name `sales_summary` is the cell name the view places.
`watcher_on_save = "autorun"` reruns changed cells whenever `analysis.py` is
saved.

## 3. Create the view

```console
marimo-studio view create dashboard --target analysis.py
```

Studio writes a [view project](../reference/glossary.md#view-project) beside
the notebook and adds `[tool.marimo-studio]` to `analysis.py`:

```text
analysis.py
studio/analysis/
  dashboard/
    view.toml     provider and capabilities
    index.html    page source
    AGENTS.md     instructions for coding agents
```

`index.html` already places every named output cell with a
[host](../reference/glossary.md#host):

```html
<marimo-cell name="sales_summary"></marimo-cell>
```

Commit `studio/` with `analysis.py`. Build artifacts go under
`__marimo__/studio/analysis/`.

## 4. Open Studio

```console
marimo-studio open analysis.py --marimo "uv run --no-project --with marimo==0.26.0 marimo" -- --watch
```

`--marimo` names the command that starts the
[marimo host](../reference/glossary.md#marimo-host), and flags after `--` pass
to `marimo edit`. Studio starts marimo, runs every cell once, binds OS-picked
loopback ports, and prints one-time sign-in links:

```text
Open Studio at http://127.0.0.1:54197/open#key=eAbUfEVDbmeUMXwa415BfNSBbm5RCUtABKAU1r1lWD8
  view dashboard http://127.0.0.1:54196/_studio/open?view=dashboard#key=Dov9z04Fr5pGhnUMF-5rvvMTnKidBsiMoS-77wEYmvU
  notebook http://127.0.0.1:54195/?access_token=q3VrZ8x1mTn0bLcY5wPa
Serving the Studio API at http://127.0.0.1:54196/api/marimo/v1
  record /Users/you/.local/state/marimo/hosts-v1/9c6f6591-2568-4f7c-bd84-edb06d05aee6.json
Press Ctrl+C to stop.
```

Open the `Open Studio at` link in a browser. The Studio shell opens with the
Notebook pane beside Preview showing **Revenue is on target**.

![The Studio shell with Preview of the dashboard view above its Source](/screenshots/studio-shell.png)

## 5. Wire a live control and value

Add two cells to `analysis.py` above `if __name__ == "__main__":`, then save:

```python
@app.cell
def target_control(mo):
    target = mo.ui.slider(50, 150, value=100, label="Target")
    target
    return (target,)


@app.cell
def _(target):
    revenue = {"actual": 120, "target": target.value}
    return (revenue,)
```

Click **Edit view source** in the toolbar and add two lines below the
`sales_summary` host in `index.html`:

```html
<marimo-cell name="target_control"></marimo-cell>
<p>Target: <span mo-value="revenue.target"></span></p>
```

Source saves when you stop typing, and Preview reloads with the slider and
**Target: 100**. Drag the slider. marimo reruns the dependent cell, and
**Target** updates on the page with no rebuild.

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> in the terminal to stop Studio and the
marimo process it started.

To share the result, [export the view](export.md) as static files or
[serve it to readers](serve.md).
