---
title: Troubleshoot Studio
description: Match symptoms from marimo-studio open, view pages, builds, Code conflicts, exports, or serve to their cause and fix.
---

# Troubleshoot Studio

Start with what you see in the terminal or in Preview. For a command that
fails, add [`--json`](../reference/errors-and-json.md) to get its error code.

## Studio does not start

**Studio can’t find marimo, or marimo exits during startup.** Try running
Studio and marimo together with [uv](https://docs.astral.sh/uv/).

```sh
# uvx          Run Studio with marimo
# analysis.py  Notebook to open

uvx --with "marimo>=0.26.0" \
  marimo-studio open \
  analysis.py
```

If you see `no-host-record`, check the first error marimo printed. Include
[packages your notebook imports](work-in-studio.md#open-a-notebook)
with `--with`.

**`The marimo host did not become ready`** (`host-startup-error`). Read the
underlying error printed after the message. Run with `--json` to inspect the
host error code and HTTP status.

**`Studio could not run the notebook's cells: ...`, and hosts stay `missing`.**
Studio started marimo, but the initial cell run failed. If an import failed,
add the package with `--with` before `marimo-studio` in the command. Under
`-- --sandbox`, marimo installs the notebook's script block first, so a block
that pins another Studio or marimo release can fail to resolve. The message
names marimo's answer.

**A command says another Studio runs it.** The notebook or its project
declares a Studio, and the command runs that one
([Which Studio runs a command](../reference/cli.md#which-studio-runs)). Add
`--studio invoked` to run the Studio you started, or change the declaration
with the command the message prints. A project made with Studio 0.4 reports
`replaced-configuration` for each setting this release replaced, with the
edit to make ([Upgrade from Studio 0.4.2](upgrade.md)).

## A page does not show results

**This page needs a session.** Each launch link printed by `open` is single-use
and expires when Studio stops. Open a fresh link from the terminal or click
**Open preview in new tab** in **Workspace options**.

**The page says it lost its connection to the notebook.** The page's
notebook stopped answering, and `data-marimo-studio-state` is `reconnecting`,
then `error` after 30 seconds. The page keeps its last results and picks the
notebook up again on its own once it answers. The diagnostic's code in
`marimoStudio.diagnostics()` names the cause
([Connection diagnostics](../reference/projections.md#connection-diagnostics)):

- `host-unavailable`: the notebook's marimo host stopped. Start it again.
- `connection-failed`: Studio itself stopped. `marimo-studio open` exits with
  `host-stopped` when the marimo host it serves stops. Run `open` again and
  open a link it prints.
- `host-unauthorized`: the site's host refused Studio's token, for example
  after it restarted with a new one. Update the token in the file or
  variable `studio.toml` names, then open the site again.

**The page says the notebook is not running.** The source's host holds the
notebook without a runtime, and Studio starts nothing on a host it attached
to. Start the notebook in its host's editor, or run its cells from a page
that has the `run` capability ([Build views over a notebook on another host](other-hosts.md)).

**A `mo-value` shows nothing.** Open the view in Studio's Preview. The host
names the selector and the reason, such as `No notebook value for
“total_next_halff”` for a misspelled variable or `Variable or pointer is
missing` for a `[values.NAME]` entry whose `pointer` matches nothing, and
Preview lists every such problem below the page. Fix the name in the page or
in `view.toml` and save. `marimoStudio.diagnostics()` lists the same problems
in the browser's console.

**A host stays `missing`.** For `<marimo-cell>`, check the cell’s function
name with `uvx marimo-studio notebook inspect --target analysis.py`. For
`<marimo-output value>` or `mo-value`, check that the variable exists in
the kernel and the selector points to a field it contains.
[Validate the page](view-pages.md#validate-the-page) against a live run.

**`projection-target-not-allowed`.** Page code called `notebook.value()` for a
name or selector that neither `view.toml` nor any host declares. Declare it in
`view.toml`, add a hidden `mo-value` host, or add `data-marimo-allow="*"` on a
host when selectors are chosen dynamically, as shown in
[Read and transform values](values.md).

**`forbidden` or `value-unavailable`.** Check the notebook's `operations`
and the source's [grant](../concepts/grants-and-capabilities.md) in
`view.toml`. For example, `notebook.value()` needs the `values` capability
and the notebook must allow `studio.value.read`. If the operation is
available, check which media types the value can provide.

**Output text does not match the page theme.** marimo reads the theme from
`<body>` and `<html>`, so a page that paints its dark background on an inner
element reads as light. Set `color-scheme` on `:root` or a `dark` class on
`<body>` ([Follow light and dark](styling.md#follow-light-and-dark)).

**Controls are disabled.** In a static export, [record the settings](recorded-states.md)
you want readers to try. For a live view, check that `view.toml` grants
[`controls`](../concepts/grants-and-capabilities.md#controls-on-a-page).
If Studio attached to an existing editor or you started marimo with
`--no-token`, `open` says so with `attached-host` and the page reports
`host-without-widgets`. Stop the editor and [open the notebook in Studio](work-in-studio.md#open-a-notebook).

**marimo's editor shows a control at its old value after a view moved it.**
The notebook's outputs follow the new value, but marimo tells no other client
that a control's value changed, so the editor's own copy of the control stays
where it was. Choose **Reload notebook** in the Notebook pane, or **Reload
editor** beside the `marimo edit` dock, to load the editor with the value the
notebook holds
([Controls on a page](../concepts/grants-and-capabilities.md#controls-on-a-page)).

## A build fails

Preview keeps the last published revision and overlays the build diagnostic
with its file and line. The page keeps only the capabilities that the
`view.toml` on disk also names, and none while Studio cannot read that file,
as [Grants and capabilities](../concepts/grants-and-capabilities.md#how-grants-change-across-modes)
describes. Inspect builds from the CLI:

```sh
# dashboard  View to rebuild
# --target   Notebook for this view

uvx marimo-studio view build \
  dashboard \
  --target analysis.py

uvx marimo-studio view inspect \
  dashboard \
  --target analysis.py
```

**`View provider '...' is unavailable`.** A required extra or external binary
is missing: `marimo-studio[deno]` (React, Reveal.js, Svelte, Notebook Kit),
`marimo-studio[typst]` (Typst), Quarto 1.9.38+ (Quarto), or Tectonic 0.15+
(LaTeX). Run `marimo-studio starters` or check setup commands in
[Choose a format](formats.md).
The diagnostic's **What you can do** gives the command that restarts Studio
with a missing extra.

**`The <marimo-cell> start tag is not closed`.** A start tag lost its `>`,
as in `<marimo-cell name="chart"</marimo-cell>`, so the browser reads the next
tag as part of it. Add `>` at the end of the start tag on the line the
diagnostic names.

**`A host cannot contain another host`** (`projection-host-nested`). A host
such as `<marimo-cell>` lacks its end tag, so the hosts after it sit inside
it. Close each host with its end tag, such as `</marimo-cell>`, before the next
one starts.

**`JavaScript syntax error`** (`script-syntax-invalid`). A page script has a
typo at the line and column the diagnostic names. Click the location to open
it in Code.

**`value-not-acceptable`.** None of the requested media types match the `accept` list in `view.toml`. `<marimo-output>`
without `accept` requests `"*/*"`, and entries match by exact equality
([Read and transform values](values.md#media-types-and-dataframes)).

**`publication-held`.** An active `view hold` freezes the published revision.
Release it with `marimo-studio view release` using its token or wait for it to
expire.

**`prepared-states-invalid`.** `states.yaml` does not match the recording plan
schema. Check every allowed field in
[Configuration](../reference/configuration.md#states-yaml).

**`project-changing`.** Files kept changing while Studio copied the view's
project, as during an agent's burst of writes. Studio builds again once the
writes stop, and Preview keeps the last published page meanwhile.

**The view reads Removed from disk** (`view-project-missing`). The view's
folder is gone while the notebook still names the view. Run
`marimo-studio view create VIEW` to start it again, or pick another default
with `marimo-studio view default VIEW`. A draft you were editing stays in its
Code tab until you discard it.

## Code shows a conflict

A file changed on disk while you had unsaved edits in Code. Click **Compare**
to review both versions, then choose **Use saved version** or **Overwrite saved
version with my edits**. In the CLI, `source-conflict`,
`view-generation-conflict`, and `workspace-generation-conflict` mean the file
or catalog changed since your last read: run `view read --json` again and retry.

**`notebook-unsaved`.** `view create`, `view default`, or renaming or
removing the default view would rewrite the notebook's script header while
marimo's editor holds unsaved cell edits. Save in marimo, then rerun the
command ([Work with coding agents](coding-agents.md)).

**`view-in-use`.** A running `open` or `serve` serves the view. Rename or
remove it from that Studio's shell, or stop the process first.

## An export fails or looks wrong

**`export-error` with `details.code` `unsupported-operation`.** Add
`"controls"` to `view.toml` when `states.yaml` sets controls, and `"values"`
when the view reads values.

**`record-timeout`.** Recording a single state exceeded `--record-timeout`
(30 seconds by default). Raise `--record-timeout` for slow cells.

**`export-error` on a `data-marimo-allow="*"` host.** Exports record only
statically declared reads. Replace the wildcard host with explicit hosts or
`[values.NAME]` entries in `view.toml`.

**This page needs a web server.** Exported folders cannot load over `file://`.
Serve the output directory over HTTP on `localhost` (for example
`python -m http.server --bind 127.0.0.1 --directory dist/dashboard`) or over HTTPS.

**Exported page shows `not-found` for its notebook.** Web Crypto requires HTTPS
or `localhost`, and every file is verified against its SHA-256 hash. Editing
files inside the export directory invalidates the recording. Re-export into an
empty directory.

**An exported control is disabled or the view stops updating.** Controls
omitted from `states.yaml` stay disabled. If you move a slider to an unrecorded step,
the page keeps showing the last recorded data. Look for
`prepared-states-skip-control-values`, then [add the missing settings](recorded-states.md)
and export again.

**`browser-requirement-conflict`.** A notebook with `host = "browser"` pins a
package version that Pyodide does not ship. Pin the version the message names,
or widen the range to include it
([The notebook in the browser](export.md#the-notebook-in-the-browser)).

**`render-results-unavailable`.** Typst and LaTeX renders require server-side
results and cannot run under `host = "browser"`. Use `host = "server"` for
views with renders.

## Readers cannot reach a served view

**`Studio answers only at <origin>`.** The incoming `Host` or `Origin` header
does not match `--origin`. Set `--origin` to the exact public scheme, host, and
port readers open.

**Pages lose their path prefix or return 404.** Omit `--base-url` when the
reverse proxy strips the prefix, and pass `--base-url` when the proxy forwards
the prefix unchanged
([Serve below a path prefix](serve.md#serve-below-a-path-prefix)).

**Every reader place is taken.** All `--max-readers` slots have open pages.
Raise `--max-readers` or wait for a reader to close their pages.

**That password is not right.** Check the password in `--token-password-file`
(leading and trailing whitespace is ignored).

**Too many wrong passwords. Try again in a minute.** That peer address sent 10
wrong passwords within 60 seconds and is rate-limited (`429`) until the oldest
attempt ages past 60 seconds. Behind a reverse proxy, all readers share the
proxy's address.
