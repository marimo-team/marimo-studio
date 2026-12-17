---
title: How Studio works
description: Follow one view end to end, from the files on disk through the marimo host, Studio's gateway, and the browser page.
---

# How Studio works

This page follows one view, `dashboard` for `analysis.py`, through its files
on disk, the [marimo host](reference/glossary.md#marimo-host), Studio's
[gateway](reference/glossary.md#gateway), the
[view provider](reference/glossary.md#view-provider), and the browser page.

## 1. The notebook and the view project

Python computation and controls stay in `analysis.py`:

```python
@app.cell
def region_control(mo):
    region = mo.ui.dropdown(["North", "South"], value="North", label="Region")
    region
    return (region,)


@app.cell
def quarterly_section(mo, orders, plot_quarters, region):
    quarterly_chart = plot_quarters(orders, region.value)
    mo.vstack([mo.md("### Orders per quarter"), quarterly_chart])
    return (quarterly_chart,)


@app.cell
def summary(orders, region):
    rows = orders[orders["region"] == region.value]
    summary = {"orders": len(rows)}
    return (summary,)
```

Presentation lives in a [view project](reference/glossary.md#view-project)
beside the notebook:

```text
analysis.py
studio/analysis/
  dashboard/
    view.toml     provider, capabilities, and declared values
    index.html    page source placing notebook results by name
    AGENTS.md     instructions for coding agents
```

`index.html` places one cell, one output variable, and one value selector:

```html
<main id="app-shell">
  <h1>Regional orders</h1>
  <marimo-cell name="region_control"></marimo-cell>
  <marimo-output value="quarterly_chart"></marimo-output>
  <p>Orders: <strong mo-value="summary.orders"></strong></p>
</main>
```

## 2. Builds and reruns

Saving `index.html` runs the provider's `build()` on a snapshot of the project
files and publishes a new [page](reference/glossary.md#page) with empty hosts.
A build never runs Python. Moving the `Region` dropdown reruns dependent cells
in marimo and updates the open page without rebuilding. A Typst or LaTeX view
adds a `render()` path that recompiles a PDF whenever a result it reads changes.

<llm-exclude>

<StudioPipeline />

</llm-exclude>

<llm-only>

```text
studio/analysis/dashboard/   view project: your source
    │ build inputs
    ▼
view provider                build() and render()
    │ page files
    ▼
page                         HTML in the browser, with hosts
    ▲
    │ host protocol narrowed by grant, through Studio's gateway
    │
marimo host                  marimo runs analysis.py
```

</llm-only>

## 3. The gateway between page and marimo

marimo owns the notebook [document](reference/glossary.md#document), its
[runtime](reference/glossary.md#runtime), its reactive
[runs](reference/glossary.md#run), and its cell
[outputs](reference/glossary.md#output). Studio imports nothing from marimo.

Studio's gateway acts as a **[client](reference/glossary.md#client)** of the
marimo host at `/api/marimo/v1` and as a **host** for each view at
`/<view>/api/marimo/v1`. Under `marimo-studio open`, Studio binds OS-picked
loopback origins: one for the Studio shell, one per view, and one for the full
host API (published in a local [host record](reference/glossary.md#host-record)).

When `dashboard` opens in the browser, it subscribes to its notebook
[event stream](reference/glossary.md#event-stream). The host sends a
[snapshot](reference/glossary.md#snapshot) of current
[records](reference/glossary.md#record), ends with `ready` and a
[cursor](reference/glossary.md#cursor), and sends replacement records as cells
change:

```text
event: cell
data: {"cell":{"id":"c3","code":"x = 21","etag":"e1"}}

id: 95
event: ready
data: {}

id: 96
event: cell
data: {"cell":{"id":"c3","code":"x = 22","etag":"e2"}}
```

The gateway relays each upstream frame as is, rewrites it one for one, or
drops it. It never inserts or reorders frames, so marimo's cursors stay valid
and Studio keeps no event log. Runs the gateway starts for its own emulation
carry a private request key prefix, and the relay drops their events.
[The host protocol and Studio](concepts/host-protocol.md) steps through
snapshots, replacement records, and `Last-Event-ID` reconnects.

## 4. The grant

`studio/analysis/dashboard/view.toml` declares the view's
[capabilities](reference/glossary.md#capability):

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["run", "controls", "values"]
```

Studio translates those capabilities and the view's declared values into a
[grant](reference/glossary.md#grant). On every `host` and `notebook` record, the
gateway rewrites `operations` to what both the gateway serves and the grant
allows. On every HTTP request, the gateway checks `501 unsupported-operation`
first and `403 forbidden` second.

Toggle capabilities or modes to inspect the narrowed `notebook.operations`
and request outcomes:

<llm-exclude>

<StudioGrantFigure />

</llm-exclude>

[Grants and capabilities](concepts/grants-and-capabilities.md) lists all five
capabilities.

## 5. Controls and values on an open page {#hosts-receive-results-while-the-page-is-open}

When a reader selects **South** in the `region_control` dropdown:

1. The page sends `studio.widget.send` (`POST .../runtime/studio/widgets/send`)
   through the gateway to marimo.
2. marimo starts a reactive run, evaluates `quarterly_section` and `summary`,
   and publishes replacement execution and variable records on the notebook
   event stream.
3. The `<marimo-output>` and `mo-value` hosts call `studio.value.read`
   (`GET .../studio/values/...`) using only their declared name and `accept`
   preferences. The browser never sends Python code, pointers, or transforms.

Studio resolves each experimental operation (`studio.value.read`,
`studio.widget.send`, `studio.widget.read`, `studio.lens.read`) with one rule:
**forward** when the marimo host offers it, **emulate** when Studio can satisfy
it through [marimo-export](https://marimo-team.github.io/marimo-export/)'s host
client, and **omit** otherwise.

Trace how `studio.value.read` negotiates JSON, Arrow IPC media handles,
rendered outputs, and `403` or `406` responses:

<llm-exclude>

<StudioValueReadFigure />

</llm-exclude>

[Typst](https://typst.app/) and [LaTeX](https://www.latex-project.org/) views
compile to PDF. Whenever a result the document reads changes, Studio fetches the values as JSON and figures as
media, calls the provider's `render()`, and updates `<marimo-output render="...">`
with the new PDF and selectable [render regions](reference/glossary.md#render-region).

## 6. Live, served, and exported

Every mode serves the same built page and selects a
[result host](reference/glossary.md#result-host) for it:

| Mode                        | Result host | Where Python runs                                        | Controls and edits                                                         |
| --------------------------- | ----------- | -------------------------------------------------------- | -------------------------------------------------------------------------- |
| `marimo-studio open` / dock | `server`    | One marimo host on your machine                          | Live controls, live rebuilds on save, Lens dock                            |
| `marimo-studio serve`       | `server`    | One private marimo host per reader on your server        | Live controls per reader, `edit` stripped, isolated folder copy            |
| `marimo-studio view export` | `snapshot`  | Export time only (recorded through the same gateway)     | Controls switch between [recorded states](guide/recorded-states.md)        |
| `host = "browser"`          | `browser`   | Each reader's browser in [Pyodide](https://pyodide.org/) | Live controls and runs in a browser worker, notebook source sent to client |

An export records through the same gateway and grant that a live page uses,
so declared values, outputs, and error codes match between authoring and static
delivery. [Studio API](reference/studio-api.md) documents every route and
problem type.
