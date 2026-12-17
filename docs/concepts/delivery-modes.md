---
title: Live, served, and exported
description: Decide where to run Python, when to record control settings, and whether readers can see your notebook source.
---

# Live, served, and exported

Decide whether readers need a running [kernel](../reference/glossary.md#kernel).
If you can list the settings they’ll want to try, you can record the data
for each combination and publish static files. For new calculations, run
Python on your server or in each reader’s browser.

The [result host](../reference/glossary.md#result-host) tells you where
the page gets its data.

| Workflow                                         | Result host | Where Python runs                                                | What readers get                                                                       |
| ------------------------------------------------ | ----------- | ---------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `marimo-studio open` or `marimo edit` dock       | `server`    | One marimo host on your machine                                  | Live controls, live rebuilds on save, Notebook pane, Lens dock                         |
| `marimo-studio serve`                            | `server`    | One private marimo host per reader on your server                | Password sign-in, live controls, and a private copy of the notebook folder             |
| `marimo-studio view export` (`host = "server"`)  | `snapshot`  | Export time only                                                 | Static files with recorded states, SHA-256 verification, cell code excluded by default |
| `marimo-studio view export` (`host = "browser"`) | `browser`   | In each reader's browser through [Pyodide](https://pyodide.org/) | Static files with live Python in a web worker, notebook source sent to the browser     |

## Choose a mode

- **Preset inputs.** List the control settings in `states.yaml` and export
  with the default `host = "server"`.
- **New calculations on a static site.** Use `host = "browser"` if you can
  share the code and your packages run in [Pyodide](https://pyodide.org/),
  a Python runtime for the browser.
- **Private data, native libraries, or live PDF reports.** Run
  `marimo-studio serve` behind an HTTPS reverse proxy.

## Authoring live (`open` and the `marimo edit` dock)

`marimo-studio open` serves the Studio shell, each view, and the full Studio
host surface on separate loopback origins. Each view's narrowed host protocol
sits at `/<view>/api/marimo/v1`, and a local
[host record](../reference/glossary.md#host-record) publishes the full surface.
The operating system chooses every port.

With `marimo-studio` installed beside marimo, `marimo edit` loads the same
shell in a dock beside the editor. By default, your views share its kernel. See
[Work in the Studio shell](../guide/work-in-studio.md).

## Serving live readers (`serve`)

`marimo-studio serve` builds every view for production and serves them on one
origin. Readers sign in with the password in `--token-password-file`. Each
reader gets a dedicated marimo host on a private copy of the notebook folder,
stopped after `--idle-timeout` seconds with no page open. Studio withholds
`edit`, `execute`, and the Lens dock from readers. See
[Serve views to readers](../guide/serve.md).

## Exporting recorded states (`view export` with `host = "server"`)

`marimo-studio view export` starts a private marimo host on a folder copy, runs
the notebook, and records what the page reads through the same gateway and
grant a live page uses. The output folder holds `recording.json`, per-state
JSON documents, and content-addressed media under `media/<sha256>`, written by
[marimo-export](https://marimo-team.github.io/marimo-export/).

Opened over HTTPS or `localhost`, the `snapshot` result host verifies every
file's SHA-256 digest with Web Crypto and replays the recorded outputs, values,
and PDFs. Studio excludes cell code by default. Review the recorded data and the `include_code` setting before publishing. See
[Export a view](../guide/export.md) and
[Record states for an export](../guide/recorded-states.md).

## Running in WebAssembly (`view export` with `host = "browser"`)

Set `host = "browser"` under `[tool.marimo-studio]` in the notebook's script
metadata. `view export` then writes the notebook source and a marimo wheel
beside the page without running marimo locally. In the reader's browser, the
`browser` result host loads Pyodide in a web worker, installs declared
dependencies, and answers the same page API and value reads.

Trade-offs:

- Readers download the saved notebook source, so keep secrets and private logic
  out of `host = "browser"` notebooks.
- Typst and LaTeX renders need a Python host process and report
  `render-results-unavailable` under `host = "browser"`.
