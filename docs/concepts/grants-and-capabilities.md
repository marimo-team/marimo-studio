---
title: Grants and capabilities
description: Choose which variables a view can read and whether readers can use controls, rerun cells, or edit code.
---

# Grants and capabilities

Set `capabilities` in `view.toml` to choose what your view can do. For
example, let readers change controls, rerun cells, and read the Python
variables your view declares.

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["run", "controls", "values"]
```

Studio turns those [capabilities](../reference/glossary.md#capability) and the
view's declared values into a **[grant](../reference/glossary.md#grant)**. On
every stream and HTTP request, Studio's
[gateway](../reference/glossary.md#gateway) narrows marimo's host protocol to
that grant.

Turn off **values** and check the response to **Read a declared value**.
Then compare the operations available when you open and serve the view.

<llm-exclude>

<StudioGrantFigure />

</llm-exclude>

## Available capabilities {#available-capabilities}

`capabilities` is required in `view.toml`. Every view may open the catalog and
notebook event streams (`events` and `notebook.events`), which never appear in
`operations`, and read the state of the controls it shows
(`studio.widget.read`). A view with `capabilities = []` still shows
`<marimo-cell>` outputs read-only, with each control at the value the runtime
holds.

| Capability | The page may                                              | Host protocol operations                                                             |
| ---------- | --------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `values`   | Read declared values and render them as outputs           | `studio.value.read` (and media handles)                                              |
| `controls` | Update the controls and widgets the page shows            | `studio.widget.send`                                                                 |
| `run`      | Run cells, interrupt or cancel runs, and answer `input()` | `runtime.start`, `runtime.run`, `runtime.interrupt`, `runtime.cancel`, `input.reply` |
| `edit`     | Edit and save notebook cells                              | `notebook.edit`, `notebook.save`                                                     |
| `execute`  | Execute Python code outside notebook cells                | `runtime.execute` (also permits `runtime.interrupt` and `runtime.cancel`)            |
| `code`     | Receive cell source and tracebacks on the notebook stream | None                                                                                 |

Under `marimo-studio open` and inside `marimo edit`, a view with `controls` also
gains `studio.lens.read` so Studio can mount the notebook's
[Lens](../guide/lens.md) dock.

Built-in interactive starters (HTML, React, Reveal.js, Svelte, Notebook Kit)
default to `["run", "controls", "values"]`. Quarto, Typst, and LaTeX starters
default to `["run", "values"]`. Grant `edit` and `execute` only to views you
trust with the notebook's files and Python runtime.

Page code checks the active grant through `notebook.operations`:

```js
import { connect } from "marimo-studio";

const notebook = await connect();
const canRun = notebook.operations.includes("runtime.run");
```

## What a page receives {#what-a-page-receives}

A page's notebook stream carries what the page needs to place results and
tell whether they are current: each cell's id, name, settings, and version,
the document order, the runtime, runs, executions, and each variable's name
and revision. Content reaches the page only as the grant names it, on the
stream and in the answers to the page's own requests:

| Content                                                        | Reaches the page                                                                                                                                                                                                  |
| -------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A cell's output, console, `input()` prompts, and error message | When a `<marimo-cell>` host on the page names the cell, `cells` in `view.toml` lists it, or a host on the page picks its cell at runtime                                                                          |
| Cell source, and tracebacks in errors and consoles             | With `code`                                                                                                                                                                                                       |
| Variable values                                                | Through `values`, for the values the view declares. Variable records carry no preview or type                                                                                                                     |
| Scratch runs and their results                                 | Never                                                                                                                                                                                                             |
| A control's value, its widget model, and messages to it        | When the page shows the control in the output of a cell, in a value it displays, or in the Lens dock. The models a widget holds come with it. With `controls`, the page can change what it shows and nothing else |
| Custom events, such as an agent's messages                     | Never                                                                                                                                                                                                             |
| Other events marimo publishes, such as editor settings         | Never                                                                                                                                                                                                             |
| The notebook's path, app settings, and the project's directory | Never                                                                                                                                                                                                             |
| Why a run or the notebook's runtime failed as a whole          | Never                                                                                                                                                                                                             |

List the cells your scripts read in `cells` when no `<marimo-cell>` shows
them. For example, a page that draws its own chart from the output of
`regions` declares:

```toml
capabilities = ["run"]
cells = ["regions"]
```

`notebook.cell("regions").output` then holds the output. For a cell the page
does not show, `shown` is `false` and `output` is `null`, and a
`<marimo-cell>` that a script points at it reports
`projection-target-not-allowed`. For
[another notebook](../guide/several-notebooks.md), put `cells` in its
`[sources.NAME]` table. `cells = ["regions"]` in `[sources.lab]` lets the page
read `notebook.cell("lab:regions")`.

A view with `edit` or `execute` can change or run the notebook's code, so its
page receives the notebook stream as marimo sends it. `marimo-studio serve`
withholds both, so its readers get the table above.

A page still sees the notebook's cell names, variable names, which cells
each cell depends on, the marimo version, and the kind and name of other
clients attached to the notebook. Keep a notebook whose names alone are
private out of the pages you publish.

::: warning Print a reader's text as text
marimo writes a control into a cell's output as HTML. Text that a cell prints as
HTML can hold the same tag and name any control of the notebook, and the page
then reads that control, and changes it with `controls`. So print what a reader
typed as text, with `mo.plain_text(name.value)`, or with
`html.escape(name.value)` inside `mo.md`. `mo.md(name.value)`,
`mo.Html(name.value)`, and the contents of `mo.accordion` print it as HTML.
:::

When a cell the page shows fails, the page shows the exception's name and
message, and its traceback only with `code`. The author reads the full
traceback in marimo's editor. The Studio shell's Preview shows the view
under its grant, as readers see it. `notebook.snapshot().cells` in the
[Page API](../reference/page-api.md) lists every named cell, and `shown` says
whether the page receives its results.

The same rule covers `marimo-studio open`, views inside `marimo edit`,
`serve`, every notebook of a view, and [exports](../guide/export.md): an export
records cell source and tracebacks only with `code`. A page whose notebook runs
in the [reader's browser](../guide/export.md) shows the same cells, errors, and
tracebacks, and its files hold the notebook's source, so a reader can open
them.

## How the gateway enforces a grant

The gateway checks both the page's grant and the notebook's current
permissions.

1. **Advertised `operations`.** On `host` and `notebook` records, the gateway
   rewrites `operations` to the intersection of what the gateway serves for the
   attached host and what the view's grant allows. A notebook can restrict
   those operations further.
2. **Request check order (`501` then `403`).** For an operation the gateway does
   not serve, it answers `501 unsupported-operation`. For an operation the
   gateway serves that the view or notebook disallows, it answers `403 forbidden`,
   and the [Page API](../reference/page-api.md) rejects with a `StudioError`
   whose `code` is `forbidden`.

## Choose which variables a view can read {#value-narrowing}

With `values`, a view can read the selectors in its page and the values you
declare in `[values.NAME]` entries in `view.toml`. For example, declaring
`summary.orders` lets the page request the order count. Reading all of
`summary` requires its own declaration. The gateway rejects undeclared reads with `403 forbidden`
before they reach the kernel.

See [Read and transform values](../guide/values.md) for selector syntax,
transforms, conversion rules, `accept` negotiation, and `data-marimo-allow="*"`.

## How grants change across modes

| Command                                   | Active grant                                                                                                         |
| ----------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `marimo-studio open` / `marimo edit` dock | Every capability in `view.toml`, plus `studio.lens.read` when `controls` is granted                                  |
| `marimo-studio serve`                     | Readers keep the granted `values`, `controls`, and `run` capabilities. Studio withholds `edit`, `execute`, and Lens. |
| `marimo-studio view export` (recorded)    | Readers can see saved values and switch between the control settings in `states.yaml`.                               |

Under `open` and the `marimo edit` dock, a build that fails keeps the last
published page. Its grant then holds only the capabilities that both the
published page and the `view.toml` on disk name, so removing a capability
takes effect even when the same edit breaks the build. A `view.toml` Studio
cannot read names none, and the page keeps its notebook streams alone until
the view builds again: controls turn read-only and `notebook.run()` rejects
with `forbidden`. The Studio shell shows the failed build's diagnostic as
for any failed build. Declared values and `cells` follow the published page
until the view builds again. `serve` and exports serve the publication they built
when they started.

## How controls behave on a page {#controls-on-a-page}

A [control](../reference/glossary.md#control) is an interactive element a cell
creates with `mo.ui` or an [anywidget](https://anywidget.dev/) model. A
`<marimo-cell>` host renders it with marimo's output renderer.

When the view holds `controls` and the gateway offers widget operations, moving
a control sends `studio.widget.send` through the gateway to marimo. marimo
reruns dependent cells, and every open view updates with the new results.

The page applies the new control value immediately and keeps it while marimo
applies the page's values in order. When another page sets the same control
at nearly the same time, each page shows the value marimo kept once marimo
answers its request. When that value matches one the page sent earlier, the
page shows it 10 seconds after the answer. If the notebook rejects the value
or the request fails, the control reverts to the notebook's value.

marimo's own editor, in the Notebook pane or around the `marimo edit` dock,
keeps showing a control at its earlier value after a view moves it, while
its outputs follow the new value. The Notebook pane then offers **Reload
notebook**, and the dock offers **Reload editor**, to bring marimo's editor
up to date.

If the notebook withdraws write access, the page cancels pending edits and
shows the last confirmed values. Controls become interactive again when
access returns.

Without `controls`, controls show the notebook's current value and stay disabled
(`aria-disabled="true"`). Controls also stay disabled whenever the host cannot
accept updates:

- Studio attached to an already-running `marimo edit` process instead of
  starting marimo itself, or `marimo edit` ran with `--no-token`. Controls
  there show the value their cell rendered with, because the host lets Studio
  read no control values. The page reports a `controls-unread` warning in
  `marimoStudio.diagnostics()`. Start `marimo-studio open` without a separate
  `marimo edit` on that notebook, or run Studio inside `marimo edit` with a
  token enabled.
- An exported view whose `states.yaml` plan omits that control. See
  [Record states for an export](../guide/recorded-states.md).

See [Style a view](../guide/styling.md#style-loading-error-and-disabled-states)
to style disabled controls with `[data-marimo-controls-unavailable]`.
