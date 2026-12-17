---
title: Grants and capabilities
description: A view's view.toml capabilities decide what its page may read, trigger, or change, and how its controls behave.
---

# Grants and capabilities

A view's `view.toml` lists what its page may do with the notebook:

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

Toggle capabilities or switch how Studio runs to see the `notebook.operations`
list the view receives and how the gateway answers each request:

<llm-exclude>

<StudioGrantFigure />

</llm-exclude>

## The five capability words

`capabilities` is required in `view.toml`. Every view may open the catalog and
notebook event streams (`events` and `notebook.events`), which never appear in
`operations`, so a view with `capabilities = []` still shows `<marimo-cell>`
outputs read-only.

| Capability | The page may                                                          | Host protocol operations                                                             |
| ---------- | --------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `values`   | Read declared values and outputs                                      | `studio.value.read` (and media handles)                                              |
| `controls` | Change sliders, dropdowns, tables, and widgets, and read widget state | `studio.widget.send`, `studio.widget.read`                                           |
| `run`      | Run cells, interrupt or cancel runs, and answer `input()`             | `runtime.start`, `runtime.run`, `runtime.interrupt`, `runtime.cancel`, `input.reply` |
| `edit`     | Edit and save notebook cells                                          | `notebook.edit`, `notebook.save`                                                     |
| `execute`  | Execute Python code outside notebook cells                            | `runtime.execute` (also permits `runtime.interrupt` and `runtime.cancel`)            |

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

## How the gateway enforces a grant

The gateway enforces a grant in two places:

1. **Advertised `operations`.** On `host` and `notebook` records, the gateway
   rewrites `operations` to the intersection of what the gateway serves for the
   attached host and what the view's grant allows.
2. **Request check order (`501` then `403`).** For an operation the gateway does
   not serve, it answers `501 unsupported-operation`. For an operation the
   gateway serves that the view's grant leaves out, it answers `403 forbidden`,
   and the [Page API](../reference/page-api.md) rejects with a `StudioError`
   whose `code` is `forbidden`.

## Value narrowing

Granting `values` enables `studio.value.read`, narrowed to the exact names the
view declares through `[values.NAME]` entries in `view.toml` or through its page
hosts' selectors. Requesting any undeclared variable answers `403 forbidden`
before the gateway touches the notebook runtime.

See [Read and transform values](../guide/values.md) for selector syntax,
transforms, conversion rules, `accept` negotiation, and `data-marimo-allow="*"`.

## How grants change across modes

| Command                                   | Active grant                                                                                                        |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `marimo-studio open` / `marimo edit` dock | Every capability in `view.toml`, plus `studio.lens.read` when `controls` is granted                                 |
| `marimo-studio serve`                     | Every capability in `view.toml` except `edit`, which `serve` always removes. `studio.lens.read` is omitted          |
| `marimo-studio view export`               | Declared values and widget state recorded at export. Controls named in `states.yaml` switch between recorded states |

## How controls behave on a page {#controls-on-a-page}

A [control](../reference/glossary.md#control) is an interactive element a cell
creates with `mo.ui`, such as a slider, dropdown, searchable table, or
[anywidget](https://anywidget.dev/) model. A `<marimo-cell>` host renders it
with marimo's own renderer.

When the view holds `controls` and the gateway offers widget operations, moving
a control sends `studio.widget.send` through the gateway to marimo. marimo
reruns dependent cells, and every open view updates with the new results.

The page shows the new control value at once and holds it for up to 10 seconds
while marimo confirms it. If the notebook rejects the value or the request
fails, the control reverts to the notebook's value.

Without `controls`, controls show the notebook's current value and stay disabled
(`aria-disabled="true"`). Controls also stay disabled whenever the host cannot
accept updates:

- Studio attached to an already-running `marimo edit` process instead of
  starting marimo itself, or `marimo edit` ran with `--no-token`. Start
  `marimo-studio open` without a separate `marimo edit` on that notebook, or run
  Studio inside `marimo edit` with a token enabled.
- An exported view whose `states.yaml` plan omits that control. See
  [Record states for an export](../guide/recorded-states.md).

Style disabled controls with `[data-marimo-controls-unavailable]`, shown in
[Style a view](../guide/styling.md#style-loading-error-and-disabled-states).
