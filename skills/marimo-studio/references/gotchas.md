# Recover from common failures

Read when a Studio command, build, or browser check fails, or when a result
looks different from the source you wrote. Each entry starts with what you
observe, then gives the cause and the next step.

## Launch and environment

**`no-host-record`: the marimo command did not publish a host record.**
`open`, `view export`, `validate --level runtime`, and
`notebook inspect --runtime` start `marimo edit` with the `--marimo` command
when no running marimo serves the notebook. That marimo must serve the host protocol at `/api/marimo/v1`. List
marimo and the notebook's packages in its PEP 723 script block, which Studio
then runs with uv, or pass `--marimo` a command that runs such a marimo in
the notebook's environment, such as `--marimo "uv run marimo"`.
`details.cause` holds marimo's own output.

**`configuration-error`: several running marimo hosts serve the notebook.**
The hint lists one `--attach HOST_ID NOTEBOOK_ID` per host. Pick the one
the user works in. `marimo-studio site targets` lists them.

**`notebook-unsaved`: marimo's editor holds unsaved changes.**
The command would rewrite the notebook's script header, and marimo started
with `--watch` reloads the file over unsaved cells. Ask the user to save in
marimo, then rerun the command.

**Runtime validation reports `cell-runtime-incomplete` with `The running notebook holds no cell with this cell's saved source`.**
The user has the notebook open in marimo with unsaved edits. Ask them to
save, then validate again.

**`starters` reports React, Svelte, Reveal.js, or Notebook Kit as unavailable.**
The environment that runs Studio lacks the `deno` extra. Run the command with
`marimo-studio[deno]`, for example
`uvx --from "marimo-studio[deno]" marimo-studio starters --target notebook.py`.

**`starters` reports Typst, Quarto, or LaTeX as unavailable.**
Typst needs the `typst` extra in the environment that runs Studio. Run the
command with `marimo-studio[typst]`. Quarto needs Quarto 1.9.38 or newer on
`PATH`. Install it from https://quarto.org/docs/get-started/ or with
`pixi global install quarto`, then run the command again. When the reason says
the environment is not activated, Quarto comes from a pixi or conda environment
that the command started without activating. Activate that environment, for
example with `pixi shell`, then run the command again. LaTeX needs Tectonic
0.15 or newer. Declare it in the notebook's `[tool.pixi.dependencies]`, or
install it with `pixi global install tectonic`. When the reason says the
notebook's pixi environment is unavailable, the rest of the reason is pixi's
error. Check the result with
`marimo-studio starters --target notebook.py --json`.

**A command says another marimo-studio runs it (`studio-environment`).**
The notebook's script block or its uv project declares a different Studio,
and `status`, `validate`, `doctor`, and the `view` commands run the declared
one through uv. The message names both versions and the declaring entry, and
an error from the declared Studio carries `details.studio`. To try the
invoked Studio without editing pins, add `--studio invoked`. To keep it,
run the `uv add` command the hint prints. `marimo-studio doctor --target
notebook.py --json` reports the same decision under `studio`.

**A Studio command reports that the notebook uses a pixi workspace.**
Studio runs inside the workspace environment and never re-enters it. Run the
command the error prints, which starts `marimo-studio` through `pixi run`.

**A Typst or LaTeX view shows `render-value-not-json`.**
The render reads a value without a JSON form, such as a model object or a
figure. Read one of its fields, or a table, dictionary, list, text, number, or
date that the notebook computes. Renders read dataframes as lists of rows and
dates as ISO 8601 text, so project nothing for the render.

**A Typst or LaTeX view shows `Showing the default for <target>`.**
A `marimo_output()` or `\marimographics` read targets a value without an
image form the render places, such as a table, so the render uses the
template's default. Typst places PDF, SVG, PNG, JPEG, WebP, and GIF, and LaTeX
places PDF, PNG, and JPEG. Read a figure, such as a
matplotlib figure or an Altair chart, and install `vl-convert-python` for
Altair. Studio renders matplotlib figures and Altair charts as PDF with
embedded fonts, at the width the document places them at, so the notebook
needs no output settings or page widths.

**A build reports `provider-download-limit` or `provider-build-limit`.**
A provider downloads its dependencies, such as npm packages or TeX packages,
on a view's first build, under a 600 second download limit, and compiles or
bundles within a 120 second build budget. `provider-download-limit` means the
download ran out of time. Studio keeps what finished downloading, so build the
view again to continue. `provider-build-limit` means the compiler or bundler
ran out of time with its dependencies in place, for example on a recursive
macro, so fix the source.

**A LaTeX compile fails with `is not among the values Studio supplied`.**
A marimo command reads a selector that a macro builds, such as
`\newcommand\pct[1]{\marimonum{#1}}`, so Studio never saw it. Write the
selector in full where it is read, and name repeated number settings with
`\DeclareMarimoFormat{name}{keys}`.

**A LaTeX number prints `??` or an em dash.**
`??` means Studio has no value for the read yet, for example because its
notebook cell failed, and an em dash means the value is null, including a step
through `None` such as `peak.label` while `peak` is `None`. Change them with
`\marimosetup{missing=..., null=...}` or the read's own `missing=` and `null=`
keys.

**A Typst `marimo_cell()` or LaTeX `\marimocell` read shows its default.**
The cell has not run, or its output is text, a table, or another output
without an image form. These reads place the output as marimo shows it, such
as a PNG for a cell that ends with a matplotlib figure. Read the figure's
variable with `marimo_output()` or `\marimographics` for a vector PDF.

## Views

**`LastViewError: Studio keeps at least one view`.**
To change a name, rename the view. To replace a view, create and build the
replacement, then remove the old view, as in
[authoring](authoring.md#rename-or-replace-a-view). Removing the default view
promotes the first remaining view to default.

**`PublicationHeldError` or `publication-held` from `hold_publication()` or a view rename.**
Another publication hold is active on that view. Release it with its token as
in [authoring](authoring.md), or wait for the expiry named in the message.

**The starter leaves out a cell.**
Starters place every displayable cell that has a name. Name the cell's
function in the notebook file, then create the view again or add
`<marimo-cell name="...">` for it.

**A build fails with `path:line:column: message. Inspect the view to list 2 more diagnostics.`**
The exception carries the first diagnostic. Read every diagnostic of the
development build before editing:

```python
inspection = await view.inspect()
for item in inspection.latest_build.diagnostics:
    where = item.source and f"{item.source.path}:{item.source.line}:{item.source.column}"
    print(item.code, where or "view.toml", item.message, item.hint)
```

**`module-path-outside-project` when views import a shared component.**
A view builds from files inside its own project. Copy the component into each
view that uses it, and rebuild every view after changing a copy.

## Verification

**`data-marimo-studio-state` is `reconnecting`, then `error`.**
The page's notebook stopped answering. The state is `reconnecting` after 3
seconds and `error` after 30, while the page keeps its last results, shows a
notice, and keeps reconnecting. `marimoStudio.diagnostics()` lists one
diagnostic with scope `runtime` whose code names the cause:
`host-unavailable` (the marimo host stopped), `connection-failed` (Studio
stopped), or `host-unauthorized` (a site's host refused Studio's token, which
reconnecting cannot fix). When the marimo host that `marimo-studio open`
serves stops, `open` exits with status 3 and a `host-stopped` diagnostic.
Start `open` again and open the view from a link it prints.

**A page over a site's host is `ready` with no results.**
`marimoStudio.diagnostics()` lists `no-runtime`: the host holds the notebook
without a runtime, and Studio starts nothing on a host it attached to. Start
the notebook in the host's editor, or run its cells from a page with the
`run` capability.

**An exported folder opened from disk shows no notebook results.**
Browsers block the folder's scripts on `file://` pages. Serve the folder over
HTTP, for example with `python -m http.server --directory dist/dashboard`.

## Data in views

**A value host fails with `value-too-large`.**
A projected JSON value must encode within 1,000,000 bytes and a projected
dataframe within 64 MiB of Arrow IPC. Project tables as dataframes, filter or
aggregate them in the notebook, or split the data into per-item values and
select one at runtime, as in [projections](projections.md#select-targets).

**A click in custom view code needs to change a notebook computation.**
Route the change through a native marimo control, as in
[projections](projections.md#select-targets).

**`projection-target-not-allowed` after changing `mo-value` at runtime.**
The host lacks `data-marimo-allow="*"`, so its mount accepts its authored
selector alone. Add the wildcard to every host whose selector changes in the
browser.

**`view export` fails with `export-error` for a host with `data-marimo-allow="*"`.**
An export records only the values the page declares, and a wildcard host can
read any value. Give each value the host shows its own literal host or a
`[values.NAME]` entry in `view.toml`, then remove the wildcard.

**A build fails with `view-values-invalid`, `value-undeclared`, or `value-not-acceptable`.**
`view-values-invalid` means a `[values.NAME]` entry or `rules` path in
`view.toml` is malformed or points to a missing `.py` file or function.
`value-undeclared` means a host or render names a value that is neither a
selector nor declared under `[values.NAME]`. `value-not-acceptable` means a
host's read media types share no entry with the declared value's `accept`
list: align `accept` in `view.toml` with the host, or remove `accept` from
the declaration.
