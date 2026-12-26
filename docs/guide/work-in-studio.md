---
title: Work in the Studio shell
description: Open a notebook with marimo-studio open or inside marimo edit, use the Notebook pane and Add view, edit source, follow builds, and manage views.
---

# Work in the Studio shell

Run `marimo-studio open` to edit a view beside its notebook with marimo's
editor in the Notebook pane, a Source editor, and a Preview that rebuilds on
every save:

```console
marimo-studio open analysis.py --marimo "uv run --no-project --with marimo==0.26.0 marimo" -- --watch
```

Open the `Open Studio at` link printed in the terminal. Each link works once
and signs that browser into the local session.

## Open a notebook

`marimo-studio open` needs a [marimo host](../reference/glossary.md#marimo-host)
serving the notebook:

- **Attach to a running marimo.** If `marimo edit analysis.py` already runs as
  your user on the same machine, Studio attaches through its file in
  `~/.local/state/marimo/hosts-v1/` (or `$XDG_STATE_HOME/marimo/hosts-v1/`).
  Views show the results the notebook has. When it has none, click **Open in
  marimo** in Preview and run its cells there. When several running hosts serve
  the notebook, `open` lists the `--attach HOST_ID/NOTEBOOK_ID` to pass for
  each. In this mode Studio holds only marimo's API token, so controls on view
  pages show their values without accepting changes, `@file/` URLs do not
  resolve, and the shell omits the Notebook pane.
- **Start a marimo host.** Otherwise Studio starts
  `<--marimo command> edit analysis.py --headless` with any arguments after
  `--` in the notebook's directory, runs every cell once, and stops that
  process when Studio exits. Controls and the Notebook pane work in this mode.

Add the packages your notebook imports to `--marimo`, such as
`uv run --no-project --with marimo==0.26.0 --with polars marimo`. Studio runs
the command inside the notebook's directory, so pass absolute paths inside
`--marimo`.

To pick up notebook edits saved by an external editor or coding agent, pass
`-- --watch` and set
[`watcher_on_save`](https://docs.marimo.io/guides/configuration/runtime_configuration/)
in the notebook's script metadata so marimo reruns changed cells on save and
open views update automatically:

```toml
# [tool.marimo.runtime]
# watcher_on_save = "autorun"
```

## Studio inside `marimo edit`

When `marimo-studio` is installed in the environment that runs marimo, marimo
loads Studio through its server entry points and shows a dock on the right edge
of the editor:

```console
uv run --no-project --with marimo==0.26.0 --with marimo-studio marimo edit analysis.py
```

Click the Studio mark on the right edge to open a resizable panel holding the
Studio shell (Preview, Source, and the view menu) beside the editor. Click
**Add view** on the edge to open the **New view** dialog directly. The browser
remembers panel width and open state, and the panel matches marimo's light or
dark theme.

Views attach to the editor's live session: changing a control on a view updates
the notebook, and running a cell in the editor updates Preview. Hosts of cells
that have not run stay empty until you run those cells in marimo.

Dock constraints:

- Under `marimo edit folder/`, each open notebook page attaches Studio when its
  panel opens. The folder listing and `marimo run` show no dock.
- Studio drives controls using marimo's editor token. Under
  `marimo edit --no-token`, controls show their values without accepting
  changes.
- Studio listens on loopback addresses, so the dock appears only when you open
  marimo at `localhost` or `127.0.0.1` on the same machine. Studio starts and
  stops with marimo's server.

## Toolbar and Notebook pane

The shell toolbar displays the notebook file name, the view menu, and three
controls:

- **Add view** opens the **New view** dialog.
- **Edit view source** shows or hides the Source pane.
- **Workspace options** opens Preview in a standalone tab, switches between
  **Notebook beside View**, **Focus View**, and **Focus Source**, and arranges,
  equalizes, saves, or restores panes.

In narrow windows, **Visible surface** switches between active panes.

When Studio starts marimo, the shell opens with the **Notebook pane** beside
Preview on the same live session, so running or editing a cell updates Preview
immediately. The editor stays loaded while you switch layouts, and **Arrange
panes** places it beside, above, or below Source and Preview.

## Add a view

Click **Add view** in the toolbar (or **New view** at the bottom of the view
menu) to open the **New view** dialog. Pick an installed
[starter](../reference/glossary.md#starter) and set:

- **Title**, written into the initial page
- **Default view**, serving the view at the notebook's main route
- Starter settings, such as paper size for a Typst report
- **Name**, using lowercase letters, digits, and hyphens

Click **Create view** to write the project under `studio/<notebook>/<name>/`,
build the first preview, and open Source. Missing build tools are named in the
dialog. See [Choose a format](formats.md) for setup requirements.

Create the same view from the CLI:

```console
marimo-studio view create report --target analysis.py \
  --starter marimo-studio/typst:default --setting paper=us-letter
```

## Edit source and resolve conflicts

The Source pane shows one tab per
[source document](../reference/glossary.md#source-document) declared by the
view provider, starting on the first editable file after **View configuration**
(`view.toml`). Files marked **Read-only**, such as `deno.lock`, open for
inspection only.

Source autosaves 350 ms after you stop typing. The status beside the tabs reads
**Saved**, **Unsaved**, **Saving…**, or **Updated from disk** when another tool
saves a file with no unsaved edits in Source.

If a file changes on disk while you hold unsaved edits in Source, Studio opens
a conflict prompt:

- **Compare** displays **Your edits** beside **Saved version**.
- **Use saved version** discards your unsaved edits.
- **Overwrite saved version with my edits** writes your buffer to disk.

## Builds and Preview

Saving any [build input](../reference/glossary.md#build-input) in Source, an
external editor, or a coding agent triggers a build. Click the status indicator
(**Not built**, **Building**, **Build failed**, or **Up to date**) to open
**Build status**:

| Build status | What Preview displays                                        |
| ------------ | ------------------------------------------------------------ |
| Up to date   | The page built from the current saved source                 |
| Building     | The last published page until the new revision finishes      |
| Failed       | The last published page with the error and its file location |

A failed build overlays a diagnostic with **What you can do**,
**Technical details**, and a link to the failing line in Source. Preview swaps
in a new revision only after it finishes loading. Following a relative link to
another view (such as `<a href="../report/">`) switches the view menu to that
view.

Editing the notebook never triggers a view build. Pages receive updated cell
results straight from marimo.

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
Standalone tabs reload automatically when a new revision publishes and preserve
scroll position.

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> in the terminal to stop Studio, stop any
marimo process it started, and remove its local host record.
