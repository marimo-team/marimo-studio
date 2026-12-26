---
title: Work in Studio
description: Open a notebook in Studio or inside marimo edit, arrange the panes, find results, and create and edit views.
---

# Work in Studio

Edit Python in the **Notebook** pane and your view in **Code**.
**Preview** shows the result. To start with a working project,
[try the dashboard](getting-started.md).

## Open a notebook

Run this command beside a [marimo](https://marimo.io/) notebook you trust.
Replace `analysis.py` with its filename. Studio runs the cells when it starts.

```sh
uvx --with "marimo>=0.26.0" marimo-studio open analysis.py
```

[uv](https://docs.astral.sh/uv/getting-started/installation/) supplies
`uvx`, which runs Studio and marimo together. If your notebook imports
other packages, include them with `--with`, for example `--with polars`
before `marimo-studio`. If its `# /// script` header lists them, answer yes when
Studio asks to run in a sandbox, or pass `--sandbox`.

Studio opens in your browser. The link in the terminal opens it in one more
browser, once. If the editor says **Reconnected**, it has joined the kernel Studio
started. You can keep working.

To create a view, give an output cell a name in marimo and save the
notebook. Click **Add view**, choose **HTML document**, and click
**Create view**. Preview shows the outputs of your named cells.

If Preview looks empty, you can also [display a variable](view-pages.md#place-one-output)
directly. For a Python variable called `chart`, put this line inside
`<main>` in `index.html`.

```html
<marimo-output value="chart"></marimo-output>
```

::: details Already running marimo?

If `marimo edit` is serving the same notebook, Studio attaches to it and
Preview shows the results it has. If the notebook has not run, click **Open in
marimo** in Preview and run it there. Preview fills in as the cells run. If
several running editors serve the notebook, `open` lists the `--attach` option
for each.

Use the existing editor for Python changes. In this mode Studio omits
the Notebook pane, controls in Preview are read-only and show the value
their cell rendered with, and `@file/` URLs do not resolve. Stop the
existing editor and rerun the command to use controls in Preview, or
[open Studio inside the editor](#studio-inside-marimo-edit).
:::

::: details Use a separate Python environment

If your project already provides `marimo`, run `uvx marimo-studio open analysis.py`.
Use [`--marimo`](../reference/cli.md#open) to choose a different command
for the kernel. Studio runs it in the notebook’s directory, so use absolute
paths inside that command. Studio stops the marimo it started when you exit.
:::

::: details Edit Python in an external editor

Add `--watch` to the command, and add
[`watcher_on_save`](https://docs.marimo.io/guides/configuration/runtime_configuration/)
inside the notebook’s `# /// script` block to rerun changed cells on save.

```toml
# [tool.marimo.runtime]
# watcher_on_save = "autorun"
```
:::

## Studio inside `marimo edit`

To work in the marimo editor, start it with Studio in the same environment.

```sh
# uvx          Include the marimo editor
# --with       Load the Studio panel
# analysis.py  File to edit

uvx --from "marimo>=0.26.0" \
  --with marimo-studio \
  marimo edit \
  analysis.py
```

For a trusted notebook such as the demo, if marimo asks whether to run
in a sandbox, enter `n` to keep the environment that includes Studio.
Supply any extra packages the notebook imports with `--with`.

Click the Studio icon on the right edge to open the panel beside your Python
cells, and click it again to close it. For your first view, click **Add
view**, choose a [starter](#add-a-view), and click **Create view**. If the
icon turns red, Studio could not open, and the panel says why.

<kbd>Ctrl</kbd>+<kbd>'</kbd> opens and closes the panel.
<kbd>Ctrl</kbd>+<kbd>,</kbd> moves between the notebook and Studio, and returns
you to where you were typing.

Drag the divider to resize the panel, or drag it shut, as with marimo's own
panels. The browser remembers the panel width and whether you left it open. In
a narrow window the open panel covers the notebook.

By default, Preview and the editor share a kernel. Change a control in
Preview to rerun dependent cells, or run a cell in the editor to update
Preview. Outputs of cells that haven’t run stay empty until you run those
cells in marimo.

With [`runtime = "browser"`](../concepts/delivery-modes.md), each page runs
the saved notebook in a separate browser kernel.

::: details When the Studio panel is available

- Under `marimo edit folder/`, each open notebook page attaches Studio when its
  panel opens. The folder listing and `marimo run` show no dock.
- Studio drives controls with marimo's editor token, or without one under
  `marimo edit --no-token`.
- When you open marimo at `localhost` or `127.0.0.1`, each view gets a
  loopback origin of its own. Behind a proxy, below a `--base-url`, or at
  another `--host`, Studio serves on the editor's address. See
  [Use Studio behind a proxy](hosted-editors.md). Studio starts and stops
  with marimo's server.

:::

## Choose a layout {#toolbar-and-notebook-pane}

Click **Code** to edit view files alongside **Notebook** and **Preview**.
Click **Notebook** to hide the Python editor and give the other panes more
room. The toolbar highlights each visible pane. At least one stays open.

Drag a divider to resize the panes. In a narrow window, click a pane name to
switch to it. To move or stack panes, open **Workspace options** and choose
**Arrange panes**. Your browser remembers the arrangement.

## Find a result {#find-a-result}

Open **Results** to see the named cells and variables of your notebook. Hover
over a name, or focus it with the keyboard, to see its latest value. Click it or
press <kbd>Enter</kbd> to copy it, then paste it into your page.

**Stale** means the code or an input has changed since the cell ran. If the
notebook has not run or has stopped, click **Open in marimo** and run it there.

## Add a view

Click **Add view** to open the **New view** dialog. Once a view is open,
you can also choose **New view** at the bottom of the view menu. Pick an installed
[starter](../reference/glossary.md#starter) and set:

- **Title**, written into the initial page
- **Default view**, serving the view at the notebook's main route
- Starter settings, such as paper size for a Typst report
- **Name**, using lowercase letters, digits, and hyphens

Click **Create view** to write the project under `studio/<notebook>/<name>/`,
build the first preview, and open Code. The dialog names any missing build
tools. Find each format's setup requirements in [Choose a format](formats.md).

For example, to create a [Typst report](formats.md#typst) from the terminal, run

```sh
# uvx        Include the Typst compiler
# --starter  Typst report starter
# --setting  Page size for the PDF

uvx --from "marimo-studio[typst]" marimo-studio view create analysis.py report \
  --starter marimo-studio/typst:default \
  --setting paper=us-letter
```

## Edit files and resolve conflicts {#edit-source-and-resolve-conflicts}

The Code pane shows one tab per file of the view, starting on the first one you
can edit after `view.toml`. Files marked **Read-only**,
such as `deno.lock`, open for inspection only.

Code autosaves 350 ms after you stop typing. As in marimo,
<kbd>Cmd</kbd>/<kbd>Ctrl</kbd>+<kbd>S</kbd> saves at once. The status beside the
tabs reads **Saved**, **Unsaved**, **Saving…**, or **Updated from disk** when
another tool saves a file with no unsaved edits in Code.

**Not saved** means that Studio could not write your edits. They stay in Code,
and Studio saves them once its server answers again. Select **Retry** to save
them now. **Not opened** means the same for a file that Studio could not read.
When the server refuses the file, the reason appears below the tabs.

If a file changes on disk while you hold unsaved edits in Code, Studio opens
a conflict prompt:

- **Compare** displays **Your edits** beside **Saved version**.
- **Use saved version** discards your unsaved edits.
- **Overwrite saved version with my edits** writes your buffer to disk.

## Builds and Preview

Studio rebuilds the view when you save a file it is
[built from](../reference/glossary.md#build-input), in Code or in any other
editor. Preview keeps the last page until the new one has loaded. When a build
fails, Preview shows the error over that page, with a link to the failing line
in Code. Click the status beside the tabs, such as **Up to date** or **Build
failed**, to read what it means for Preview.

When a cell runs in marimo, Preview shows the new results without a build. If
marimo stops, Preview keeps the last results under **This notebook is not open in
marimo.** and follows the notebook again once you open it.

When the page names a cell or value the notebook does not have, Preview says so
in its place, such as `No notebook value for “total_next_halff”`. **Problems on
this page** collects these and opens by itself for a script error, with a link
to its line in Code. Readers of a served or exported page see an empty space
instead of these notes.

## Manage views {#manage-views-and-standalone-tabs}

Open the view menu to switch views, or to:

- **Make `<name>` the default view**, which readers see first
- **Rename `<name>` view**, with its folder and URL
- **Remove `<name>` view**, with its folder. A notebook keeps at least one view

To open a view in a tab of its own, choose **Open preview in new tab** under
**Workspace options**. The tab reloads after each build.

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> in the terminal to stop Studio and the marimo
it started.
