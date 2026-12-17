---
title: Use another notebook
description: Show a result from a second notebook on your page, keep several notebooks in one folder, choose the running notebooks Studio reads, and share the views.
---

# Use another notebook

You have a view of `analysis.py`, and now you want to show a result that
`rates.py` computes. Put the name you give that notebook in front of the result:

```html
<p>Revenue: €<span mo-value="total"></span></p>
<p>Dollars per euro: <span mo-value="rates:usd"></span></p>
```

`total` still comes from `analysis.py`, and so does every other name on your
page. `rates:usd` is the variable `usd` in `rates.py`. Each notebook runs in its
own kernel, so both can define a variable with the same name.

## Add the notebook

1. Open `rates.py` in marimo and run it.
2. In Studio, open **Results** and click **Add notebook** (+). Choose `rates.py`
   and keep the name `rates`.
3. **Results** shows two lines to add to `view.toml`. Copy them, open **View
   configuration** in **Code**, and paste them at the end.

   ```toml
   [sources.rates]
   capabilities = ["values"]
   ```

4. Click `usd` in **Results** to copy it, and paste it into your page.

Studio saves the name in the script header of `analysis.py`. You can also write
it yourself:

```python
# [tool.marimo-studio.sources.rates]
# notebook = "rates.py"
```

The prefix works wherever you name a result: in `<marimo-cell name="rates:chart">`,
in `notebook.value("rates:usd")`, and in [Quarto, Typst, and LaTeX
documents](formats.md). A cell output of the second notebook shows in a frame, so
your page's CSS does not reach inside it.

## Keep notebooks in a folder {#the-coin-lab}

When no notebook comes first, describe the folder instead. Try it with The Coin
Lab, which compares a fair coin with one you can adjust:

```console
uvx marimo-studio demo --multi-notebook
```

Set **Heads probability** to **75%**. The average from `lab.py` rises to **7.5**
heads, and the one from `theory.py` stays at **5**. Both notebooks call it
`expected_heads`, so the page writes `lab:expected_heads` and
`theory:expected_heads`.

`studio.toml` names the notebooks, and `views/` holds the views:

```text
studio-coin-lab/
  studio.toml
  theory.py
  lab.py
  views/
    compare/
    lesson/
```

```toml
title = "The Coin Lab"
default = "compare"
views = ["compare", "lesson"]

[sources.theory]
notebook = "theory.py"

[sources.lab]
notebook = "lab.py"
```

`title` adds a bar that links the pages in the order of `views`. A page that
reads only one of the notebooks can leave its name out.

Give any command the folder where it takes a notebook:

```sh
# studio-coin-lab  Folder that holds studio.toml

uvx --with "marimo>=0.26.0" \
  marimo-studio open \
  studio-coin-lab
```

## Choose a running notebook {#running-notebooks}

Studio uses the marimo that already has a notebook open, and starts one for each
of the others. If two have it open, choose with `--attach`. This command lists
what to write:

```console
uvx marimo-studio notebook list
```

```console
uvx marimo-studio open studio-coin-lab --attach lab=HOST_ID/NOTEBOOK_ID
```

A notebook outside the folder works too. **Add notebook** saves its name without
a file, so pass `--attach` for it each time you open Studio.

Studio runs no cells of a marimo it found until you ask. To keep a page from
changing a notebook that others work in, grant it `capabilities = []` in
`view.toml`. The page then shows its cell outputs and nothing more.

## Share the views {#share-the-views}

Leave out the view's name to [export](export.md) every view into one folder:

```sh
# --target  Folder that holds studio.toml
# --output  Write the pages here

uvx --with "marimo>=0.26.0" \
  marimo-studio view export \
  --target studio-coin-lab \
  --output course
```

To let readers move a control of `lab.py`, list its settings in
`states.lab.yaml` beside `view.toml`. It has the same format as
[`states.yaml`](recorded-states.md).

[`marimo-studio serve studio-coin-lab`](serve.md) gives each reader a private
kernel for each notebook. When a notebook has nothing to adjust, add
`delivery = "recorded"` below its name. Studio then runs it once and shows every
reader the same results.
