---
title: Troubleshoot Studio
description: Match symptoms from marimo-studio open, view pages, builds, Source conflicts, exports, or serve to their cause and fix.
---

# Troubleshoot Studio

Find the message you see below for its cause and fix. Add `--json` to any
command to get diagnostics with a stable `code`
([Errors and JSON](../reference/errors-and-json.md)):

```console
marimo-studio view build dashboard --target analysis.py --json
```

## Studio does not start

**`The marimo command ... failed during discovery`** (`no-host-record`). The
marimo process exited or failed to write its discovery record before the
deadline. Check the startup stderr and confirm `--marimo` runs marimo 0.26.0.
See [Getting started](getting-started.md#install-studio-and-marimo).

**`The marimo host did not become ready`** (`host-startup-error`). Read the
underlying error printed after the message. Run with `--json` to inspect the
host error code and HTTP status.

**`'marimo' is not on PATH`.** No `marimo` executable is installed in the
current environment. Pass the full command via `--marimo`.

**`Studio could not run the notebook's cells: ...`, and hosts stay `missing`.**
Studio started marimo, but the initial cell run failed. Do not pass `--sandbox`
after `--`, and add every package the notebook imports to `--marimo` with
`--with`.

## A page does not show results

**This page needs a session.** Each launch link printed by `open` is single-use
and expires when Studio stops. Open a fresh link from the terminal or click
**Open preview in new tab** in **Workspace options**.

**Preview says `This notebook has not run.`** Studio attached to a marimo that
was already running, where you run the notebook. Select **Open in marimo**, or
go to the marimo tab you have open, and run the cells.

**A host stays `missing`.** The cell has not run, no notebook cell matches
`name`, or no cell defines the requested variable. In a marimo you started, run
the notebook's cells there. `marimo-studio validate <view> --target analysis.py`
lists unresolved hosts, and `marimo-studio notebook inspect --target analysis.py`
shows cell names.

**`projection-target-not-allowed`.** Page code called `notebook.value()` for a
name or selector that neither `view.toml` nor any host declares. Declare it in
`view.toml`, add a hidden `mo-value` host, or add `data-marimo-allow="*"` on a
host when selectors are chosen dynamically. See
[Declared values and selectors](values.md).

**`forbidden`.** `view.toml` does not grant the capability the request needs
(such as `values` for `notebook.value()` or `run` for `notebook.run()`). See
[Grants and capabilities](../concepts/grants-and-capabilities.md).

**Output text does not match the page theme.** marimo reads the theme from
`<body>` and `<html>`, so a page that paints its dark background on an inner
element reads as light. Set `color-scheme` on `:root` or a `dark` class on
`<body>`. See
[Follow light and dark](styling.md#follow-light-and-dark).

**Controls are disabled.** The view omits `controls`, Studio attached to an
already-running `marimo edit` process instead of starting one, or `marimo edit`
started with `--no-token`. See
[How controls behave on a page](../concepts/grants-and-capabilities.md#controls-on-a-page).

## A build fails

Preview keeps the last published revision and overlays the build diagnostic
with its file and line. Inspect builds from the CLI:

```console
marimo-studio view build dashboard --target analysis.py
marimo-studio view inspect dashboard --target analysis.py
```

**`View provider '...' is unavailable`.** A required extra or external binary
is missing: `marimo-studio[deno]` (React, Reveal.js, Svelte, Notebook Kit),
`marimo-studio[typst]` (Typst), Quarto 1.9.38+ (Quarto), or Tectonic 0.15+
(LaTeX). Run `marimo-studio starters` or see [Choose a format](formats.md).

**`value-not-acceptable`.** A host reads a declared value in media types that
disagree with the declaration's `accept` list in `view.toml`. Remember that
`<marimo-output>` without `accept` requests `"*/*"`, and entries match by exact
equality. See [Declared values and selectors](values.md#media-types-and-dataframes).

**`publication-held`.** An active `view hold` freezes the published revision.
Release it with `marimo-studio view release` using its token or wait for it to
expire.

**`prepared-states-invalid`.** `states.yaml` does not match the recording plan
schema. See [Configuration](../reference/configuration.md#states-yaml).

## Source shows a conflict

A file changed on disk while you had unsaved edits in Source. Click **Compare**
to review both versions, then choose **Use saved version** or **Overwrite saved
version with my edits**. In the CLI, `source-conflict`,
`view-generation-conflict`, and `workspace-generation-conflict` mean the file
or catalog changed since your last read: run `view read --json` again and retry.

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
`python -m http.server --directory dist/dashboard`) or over HTTPS.

**Exported page shows `not-found` for its notebook.** Web Crypto requires HTTPS
or `localhost`, and every file is verified against its SHA-256 hash. Editing
files inside the export directory invalidates the recording. Re-export into an
empty directory.

**A control does nothing on an exported page.** `states.yaml` omits that
control or skips its current value (export warns with
`prepared-states-skip-control-values`). See
[Record states for an export](recorded-states.md).

**`render-results-unavailable`.** Typst and LaTeX renders require server-side
results and cannot run under `host = "browser"`. Use `host = "server"` for
views with renders.

## Readers cannot reach a served view

**`Studio answers only at <origin>`.** The incoming `Host` or `Origin` header
does not match `--origin`. Set `--origin` to the exact public scheme, host, and
port readers open.

**Pages lose their path prefix or return 404.** Omit `--base-url` when the
reverse proxy strips the prefix, and pass `--base-url` when the proxy forwards
the prefix unchanged. See
[Serve below a path prefix](serve.md#serve-below-a-path-prefix).

**Every reader place is taken.** All `--max-readers` slots have open pages.
Raise `--max-readers` or wait for a reader to close their pages.

**That password is not right.** Check the password in `--token-password-file`
(leading and trailing whitespace is ignored).

**Too many wrong passwords. Try again in a minute.** That peer address sent 10
wrong passwords within 60 seconds and is rate-limited (`429`) until the oldest
attempt ages past 60 seconds. Behind a reverse proxy, all readers share the
proxy's address.
