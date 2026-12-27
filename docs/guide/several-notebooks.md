---
title: Read several notebooks
description: Add notebooks by name to a view, configure a folder of notebooks with studio.toml, choose running notebooks, and publish the views together.
---

# Read several notebooks

A view reads the notebook it sits beside. It can also read others, each under a
name you choose. Names without a prefix keep meaning the first notebook, so
nothing you have written changes.

## Add a notebook to a project

Name the second notebook in the configuration of the first:

```python
# /// script
# [tool.marimo-studio]
# default = "dashboard"
#
# [tool.marimo-studio.sources.rates]
# notebook = "rates.py"
# ///
```

Then grant it in the `view.toml` of each view that reads it, with the keys the
top level has for the first notebook:

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["values", "controls"]

[sources.rates]
capabilities = ["values"]
```

The page writes the name in front of a result of that notebook:

```html
<span mo-value="total"></span> <span mo-value="rates:usd"></span>
```

Cell outputs of a named notebook show in a frame, so the page's CSS does not
reach inside them. A cell that fails there says so without its exception once
the notebook is recorded. Style the values you read as part of the page.

Remove the `[sources.rates]` tables and the results that carry the name, and the
project is as it was.

## Configure a folder with `studio.toml`

When no notebook comes first, or the notebooks have no Python project, put the
same keys in a `studio.toml`. Its views live in `views/`:

```text
studio.toml
theory.py
lab.py
views/compare/view.toml
views/lesson/view.toml
```

```toml
title = "The Coin Lab"
default = "compare"
views = ["compare", "lesson"]

[sources.theory]
notebook = "theory.py"
delivery = "recorded"

[sources.lab]
notebook = "lab.py"
```

`title` puts a navigation bar on each page, with the views in the order `views`
gives them. A name there can wait for its view, and `validate` lists those that
have none yet. Each view is named by `title` in its `view.toml`, or by its
folder.

Views here name every notebook they read under `[sources.NAME]`. To let names
without a prefix mean one of the notebooks, set `notebook = "lab.py"` at the top
of `studio.toml` in place of its table, and use the top level of `view.toml` for
it.

Every command takes the folder or the file as it takes a notebook:

```console
marimo-studio open course
marimo-studio view create notes --target course
marimo-studio validate --target course --level runtime
```

A notebook that `studio.toml` lists opens the same workspace, in marimo's editor
too. One with `[tool.marimo-studio]` of its own opens its own views.

## Choose running notebooks

Studio reads the running marimo that has each notebook open, and starts one for
the rest. Pass `--attach` to choose, with the notebook's name in front:

```console
marimo-studio open course --attach lab=HOST_ID/NOTEBOOK_ID
```

`marimo-studio notebook list` prints what `--attach` takes for each running
notebook. A source without `notebook` always needs one.

Studio runs no cells of a marimo it found. What a page may do there is the
`capabilities` its view grants: `[]` shows cell outputs alone, and `values` lets
Studio read variables in the notebook's kernel.

## Publish the views together

`view export` without a view name writes every view into one folder:

```console
marimo-studio view export --target course --output dist/course
```

Studio records each notebook on its own. With `host = "browser"`, each notebook
that has a file runs in a worker of its own on the page, and its source is
published with it. To record states of a named notebook,
put its plan in `states.NAME.yaml` beside `view.toml`. See
[Record states for an export](recorded-states.md).

`marimo-studio serve course` serves the views live. A source with
`delivery = "recorded"` is recorded once and shared by every reader, and each
reader gets a private copy of the others.
