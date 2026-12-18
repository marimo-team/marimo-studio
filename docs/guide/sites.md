---
title: Combine notebooks in a site
description: Build a course site with shared navigation and compare results from independent marimo kernels on the same page.
---

# Combine notebooks in a site

Your students have a notebook that explains a model and another that
lets them experiment with it. A Studio **site** puts the results side by
side on a web page. Each notebook keeps its own code and variables.

## Try The Coin Lab

Run the demo with [uv](https://docs.astral.sh/uv/getting-started/installation/).
Its `uvx` command downloads Studio and [marimo](https://marimo.io/) on the first run.

```sh
uvx marimo-studio demo \
  --multi-notebook  # Create and run The Coin Lab
```

Follow **Open The Coin Lab at** in the terminal. Studio opens the **Compare**
page in the editor. **Code** shows the page files and **Preview** shows
the live charts. Each chart names the notebook that supplies it. The demo
starts a separate [marimo host](../how-studio-works.md) for each notebook.

- Set **Heads probability** to **75%**. The average in `lab.py` rises
  to **7.5** heads per ten flips. The fair coin in `theory.py` stays at **5**.
- Set it to **50%**. The bars now match.
- Open **Lesson**. The page uses the same running notebooks, so the slider
  stays at **50%**.

Open `studio-coin-lab/` in your editor to explore the
[project files](https://github.com/marimo-team/marimo-studio/tree/main/examples/multi-notebook).
The demo creates that folder in your current directory.

::: details Stop and reopen the site

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> to stop Studio and both hosts. Your files
stay in `studio-coin-lab/`. Run this command in the parent directory to
open the saved project.

```sh
uvx --with "marimo>=0.26.0" \
  marimo-studio open \
  studio-coin-lab  # Folder containing studio.toml
```

:::

## Find a result to use

Open **Sources** in the toolbar and search for `expected_heads`. Hover over
each match or focus it with the keyboard. The preview at the bottom of the
sheet shows the value reported by that notebook. Click a name or press
<kbd>Enter</kbd> to copy its HTML. Paste it into `index.html` to display the result.

Choose **Open in marimo** beside `lab` to edit the running notebook in a
new tab. When you run a cell, every copy of its output updates in **Preview**.

The HTML for the lab result includes the name of its source.

```html
<span mo-source="lab" mo-value="expected_heads"></span>
```

To inspect another running notebook, choose **Add source** (+) in the sheet.
Select the notebook, give it a name, and click **Add source**. Studio saves
the name in `studio.toml`. For a file inside the site, Studio saves its
relative path too. For other notebooks, use [`--bind`](#attach-to-a-running-notebook)
when you reopen the site.

Each page chooses which sources it uses. To read variables from the new
source, click **Copy grant** and paste it into **View configuration** for
that page. Then paste the HTML into `index.html` and check **Preview**.

## Name the notebooks

Both notebooks define `expected_heads`. Give each notebook a **source** name
in `studio.toml` so a page can ask for either result. The page names match
the folders under `views/`. Their titles appear in the site navigation.

```toml
title = "The Coin Lab"
default = "compare"

[sources.theory]
notebook = "theory.py"
delivery = "recorded"

[sources.lab]
notebook = "lab.py"

[pages.compare]
title = "Compare"

[pages.lesson]
title = "Lesson"
```

Both notebooks run live in the demo. The `delivery = "recorded"` setting
takes effect when you [serve the site to readers](#share-the-course).

## Add a page

A page is a folder under `views/` beside `studio.toml`. The folder holds the
page's `view.toml` and `index.html`. To add a page named `summary` to The Coin
Lab, create its folder and list it in `studio.toml`.

```sh
# studio-coin-lab/views/summary  Folder of the new page

mkdir -p \
  studio-coin-lab/views/summary
```

```toml
[pages.summary]
title = "Summary"
```

Write `views/summary/view.toml` and `views/summary/index.html` the way the
next section writes the **Compare** page's files, then reopen the site.
**Summary** appears in the site navigation and in the shell's page menu.

## Choose what a page can do

In `views/compare/view.toml`, let the page read values from both sources
and change controls in the lab.

```toml
schema = 2
provider = "marimo-studio/vanilla"

[sources.theory]
capabilities = ["values"]

[sources.lab]
capabilities = ["values", "controls"]
```

In `views/compare/index.html`, put the results next to each other. Use
`source` on a cell or output and `mo-source` beside `mo-value`.

```html
<!doctype html>
<html lang="en">
  <head>
    <title>Compare the coins</title>
  </head>
  <body>
    <main id="app-shell">
      <p>Fair coin: <strong mo-source="theory" mo-value="expected_heads"></strong></p>
      <p>Adjustable coin: <strong mo-source="lab" mo-value="expected_heads"></strong></p>
      <marimo-cell source="lab" name="coin_bias"></marimo-cell>
    </main>
  </body>
</html>
```

Moving the slider reruns the cells in `lab.py` that depend on it. The
page updates the value marked `mo-source="lab"`. The value marked
`mo-source="theory"` stays at **5** even though both variables have the
same name. Each notebook sends its results as soon as they’re ready.

You can also [connect to a source in JavaScript](../reference/page-api.md#connect)
to follow its results in your own interface.

## Attach to a running notebook

When you reopen a site, Studio looks for a running host for each notebook
and starts marimo if needed. A host can serve several notebooks.

While the demo runs, open another terminal and run
`uvx marimo-studio site targets` to see the host and notebook IDs for
`theory.py` and `lab.py`.

If several hosts serve the same file, select the host and notebook for
this session with `--bind`. Substitute the identifiers printed by the command.

```sh
# studio-coin-lab           Folder with studio.toml
# --bind                   Bind a running notebook
# lab                      Source name in studio.toml
# HOST_ID                  Host ID from site targets
# NOTEBOOK_ID              Notebook ID on that host

uvx --with "marimo>=0.26.0" \
  marimo-studio open \
  studio-coin-lab \
  --bind \
    lab \
    HOST_ID \
    NOTEBOOK_ID
```

An explicit binding attaches to the existing notebook. Studio leaves the
host running when you close the site. Keep host credentials out of project
files and page code.

### Show an existing result

To display a cell that another session runs, set `observe = true` in
`studio.toml`. You can leave out the notebook path and select the source
with `--bind` each time you open the site.

```toml
[sources.forecast]
observe = true
```

Give the page access to the source in its `view.toml`.

```toml
[sources.forecast]
capabilities = []
```

Use the cell's name in your page.

```html
<marimo-cell source="forecast" name="trend"></marimo-cell>
```

Open the site with `--bind forecast HOST_ID NOTEBOOK_ID`, or name the host
and notebook in `studio.toml` as
[Build views over another host](other-hosts.md) shows. The page can
display the last output the host kept, even after the kernel stops.
Studio leaves execution to the host. Reading a variable in this mode
requires both the page's `values` capability and a host that serves
`studio.value.read` directly. When you observe another Studio gateway,
use cell outputs. A variable read through that gateway could run Python.

To serve or export a site, give each source a notebook file that Studio can run.

Reopen the site after changing its source bindings or navigation. You can
edit the page itself while Studio is running.

## Share the course

Use `serve` for a live experiment. With the Coin Lab settings, Studio
records the theory results and gives each reader a private lab kernel.
Readers can move between lessons while keeping their own slider settings.

```sh
# uvx                      Run Studio with marimo
# studio-coin-lab           Folder with studio.toml
# --no-token               Skip sign-in for local testing

uvx --with "marimo>=0.26.0" \
  marimo-studio serve \
  studio-coin-lab \
  --no-token
```

The command accepts anyone who can reach the listening address. Keep it on
loopback for a local trial. For a class, [configure reader access](serve.md)
and review every notebook and page you expose. Pages share a reader session.
Each page receives the results of the cells it shows from each source, and
cell source only from a source whose grant holds `code`, as
[What a page receives](../concepts/grants-and-capabilities.md#what-a-page-receives)
lists. Cell and variable names stay visible, so keep private solutions in a
separate project.

For a static course, export the pages and their recorded results together.

```sh
# uvx                      Run Studio with marimo
# studio-coin-lab           Folder with studio.toml
# --output                 Folder for all pages and recordings
# --directory              Serve the exported folder
# --bind                   Keep the preview local
# 0                        Let the system choose a free port

uvx --with "marimo>=0.26.0" \
  marimo-studio site export \
  studio-coin-lab \
  --output course

python -m http.server \
  --directory course \
  --bind 127.0.0.1 \
  0
```

Open the address the server prints and move the slider. The exported lab
includes every setting in `states.lab.yaml` beside `studio.toml`. Each step
loads the chart and average recorded at that probability. The theory
notebook keeps its original results.

You can give each source a [recording plan](../reference/configuration.md#states-yaml)
named `states.NAME.yaml`. Record the settings students need for that
notebook. A recorded page opens at its default setting each time you
visit it. Use a private kernel to keep changes across pages or run new
calculations.

Before you publish, review the files in `course`. The export includes the
outputs and values each page selects, plus notebook structure and recorded
widget state. You can check which notebook revisions and recording plans
produced the site in `course/_studio/provenance.json`.
