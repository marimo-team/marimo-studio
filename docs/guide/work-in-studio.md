---
title: Work in the Studio shell
description: Open a notebook with marimo-studio open or inside marimo edit, use the Notebook pane and Add view, edit source, follow builds, and manage views.
---

# Work in the Studio shell

Edit Python in the **Notebook** pane and your view in **Code**.
**Preview** shows the result. To start with a working project,
[try the dashboard](getting-started.md).

## Open a notebook

Run this command beside a [marimo](https://marimo.io/) notebook you trust.
Replace `analysis.py` with its filename. Studio runs the cells when it starts.

```sh
# uvx          Run Studio with marimo
# analysis.py  Your notebook file

uvx --with "marimo>=0.26.0" \
  marimo-studio open \
  analysis.py
```

[uv](https://docs.astral.sh/uv/getting-started/installation/) supplies
`uvx`, which runs Studio and marimo together. If your notebook imports
other packages, include them with `--with`, for example `--with polars`
before `marimo-studio`.

Follow **Open Studio at** in the terminal. Each link signs one browser in
once. If the editor says **Reconnected**, it has joined the kernel Studio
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

If `marimo edit` is serving the same notebook, Studio attaches to it.
Use the existing editor for Python changes. In this mode Studio omits
the Notebook pane, controls in Preview are read-only and show the value
their cell rendered with, and `@file/` URLs do not resolve. Stop the existing editor and rerun the command to use
controls in Preview, or [open Studio inside the editor](#studio-inside-marimo-edit).
:::

::: details Use a separate Python environment

If your project already provides `marimo`, run `uvx marimo-studio open analysis.py`.
Use [`--marimo`](../reference/cli.md#open) to choose a different command
for the kernel. Studio runs it in the notebook’s directory, so use absolute
paths inside that command. Studio stops any host it starts when you exit.
:::

::: details Edit Python in an external editor

Append `-- --watch` to the command and add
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

Click **Studio** on the right edge to open the panel beside your Python
cells. For your first view, click **Add view**, choose a
[starter](#add-a-view), and click **Create view**. If the rail says
**Studio unavailable**, open the panel to see why.

Drag the divider to resize the panel. The panel always leaves the notebook
at least 640 pixels. In a window narrower than 1000 pixels, the panel covers
the notebook while it is open. Click **Close Studio** in the toolbar or press
Escape with the divider or toolbar focused to return to the notebook. The
browser remembers the panel width and whether you left it open.

By default, Preview and the editor share a kernel. Change a control in
Preview to rerun dependent cells, or run a cell in the editor to update
Preview. The first time you open the panel, Studio runs any cells that
haven’t run yet and keeps the outputs of those that have.

With [`host = "browser"`](../concepts/delivery-modes.md), each page runs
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

Drag a divider to resize the panes. Studio remembers each split’s sizes in
your browser. In a narrow window, click a pane name to switch to it. Widen
the window to return to your split.

Open **Workspace options** and choose **Arrange panes** to swap sides or
stack panes. Each pane’s **Arrange** menu lets you move, add, or close a
pane. Click **Done** to return to the toolbar. Studio restores your custom
arrangement when you show the same set of panes again.

## Inspect notebook results

Open **Sources** to find a variable or named cell while you work on the
page. Hover over a name or focus it with the keyboard to see its latest
preview and execution status. Click the name or press <kbd>Enter</kbd> to
copy its HTML.

**Stale** means the code or an input has changed since the cell ran.
**Refresh sources** reads the latest results without running cells.

For notebooks Studio started, click **Open in marimo** beside the source name
to open the editor in another tab. A notebook attached through discovery
may provide results without giving Studio access to its editor.

With a single notebook open, **Add source** (+) lets you inspect another
running notebook for this session. To use results from both in the same
page, [open a site](sites.md#try-the-coin-lab). Site pages save their
source names in `studio.toml`.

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
# report     New view name
# --target   Add the view to this notebook
# --starter  Typst report starter
# --setting  Page size for the PDF

uvx --from "marimo-studio[typst]" \
  marimo-studio view create \
  report \
  --target analysis.py \
  --starter marimo-studio/typst:default \
  --setting paper=us-letter
```

## Edit source and resolve conflicts

The Code pane shows one tab per
[source document](../reference/glossary.md#source-document) declared by the
view provider, starting on the first editable file after **View configuration**
(`view.toml`). Files marked **Read-only**, such as `deno.lock`, open for
inspection only.

Code autosaves 350 ms after you stop typing. The status beside the tabs reads
**Saved**, **Unsaved**, **Saving…**, or **Updated from disk** when another tool
saves a file with no unsaved edits in Code.

If a file changes on disk while you hold unsaved edits in Code, Studio opens
a conflict prompt:

- **Compare** displays **Your edits** beside **Saved version**.
- **Use saved version** discards your unsaved edits.
- **Overwrite saved version with my edits** writes your buffer to disk.

## Builds and Preview

Saving any [build input](../reference/glossary.md#build-input) in Code, an
external editor, or a coding agent triggers a build. Click the status indicator
(**Not built**, **Building**, **Build failed**, **Published with problems**,
or **Up to date**) to open **Build status**:

| Build status            | What Preview displays                                                                                                                             |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| Up to date              | The page built from the current saved source                                                                                                      |
| Published with problems | The page built from the current saved source, while its build warns, such as a cell the notebook no longer defines, or the page reports a problem |
| Building                | The last published page until the new revision finishes                                                                                           |
| Failed                  | The last published page with the error and its file location                                                                                      |

A failed build overlays a diagnostic with **What you can do**,
**Technical details**, and a link to the failing line in Code. The link opens
the file in Code with the cursor on that line and column. Preview swaps
in a new revision only after it finishes loading. Following a relative link to
another view (such as `<a href="../report/">`) switches the view menu to that
view.

When you rerun a cell in the shared kernel, Studio updates the affected
outputs and values in Preview without rebuilding the view.

A build that is up to date can still ask for something the notebook does not
have. When the page cannot show a cell or a value, or one of its scripts
raises an error, Preview lists each problem below the page, such as
`No notebook value for “total_next_halff”`, and the host itself names the
missing value. A script error links to its line in Code. Readers of a served
or exported page see an empty host instead of these notes.

## Manage views and standalone tabs

Open the view menu to inspect each view's provider, build status, and revision,
or to run:

- **Make `<name>` the default view** to serve it at the notebook's main route
- **Rename `<name>` view** to rename its folder and URL
- **Remove `<name>` view** to delete its folder after confirmation (a notebook
  keeps at least one view)

If another command modifies the catalog while the menu is open, Studio shows
**This view changed since you opened it.** with **Continue from the current
state**.

To open one view without the shell, follow its `view <name>` link in the
terminal or choose **Open preview in new tab** under **Workspace options**.
Standalone tabs reload when a new revision publishes and preserve scroll
position.

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> in the terminal to stop Studio, stop any
marimo process it started, and remove its local host record.
