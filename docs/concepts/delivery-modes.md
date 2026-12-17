---
title: Live, served, and exported
description: One built view page runs during authoring, for live readers, as a static recording, or in WebAssembly through Pyodide.
---

# Live, served, and exported

A view build writes one page. When the page opens, it connects to one of three
**[result hosts](../reference/glossary.md#result-host)**, chosen by how you run
or ship the view:

| Workflow                                         | Result host | Where Python runs                                                | What readers get                                                                      |
| ------------------------------------------------ | ----------- | ---------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `marimo-studio open` or `marimo edit` dock       | `server`    | One marimo host on your machine                                  | Live controls, live rebuilds on save, Notebook pane, Lens dock                        |
| `marimo-studio serve`                            | `server`    | One private marimo host per reader on your server                | Live controls per reader, isolated folder copy, `edit` stripped, password gate        |
| `marimo-studio view export` (`host = "server"`)  | `snapshot`  | At export time only, never when readers open the page            | Static files with recorded states, SHA-256 verification, notebook source kept private |
| `marimo-studio view export` (`host = "browser"`) | `browser`   | In each reader's browser through [Pyodide](https://pyodide.org/) | Static files with live Python in a web worker, notebook source sent to the browser    |

## Choose a mode

- **A report, explainer, or preset dashboard on static hosting:** export with
  `host = "server"` and list control combinations in `states.yaml`.
- **Open-ended inputs on static hosting, with packages that run in Pyodide:**
  export with `host = "browser"`.
- **Private data, native libraries, or live Typst and LaTeX renders:** run
  `marimo-studio serve` behind an HTTPS reverse proxy.

## Authoring live (`open` and the `marimo edit` dock)

`marimo-studio open` serves the Studio shell, each view, and the full Studio
host surface on separate loopback origins. Each view's narrowed host protocol
sits at `/<view>/api/marimo/v1`, and a local
[host record](../reference/glossary.md#host-record) publishes the full surface.
The operating system chooses every port.

With `marimo-studio` installed beside marimo, `marimo edit` loads the same
shell in a dock beside the editor and shares the editor's session. See
[Work in the Studio shell](../guide/work-in-studio.md).

## Serving live readers (`serve`)

`marimo-studio serve` builds every view for production and serves them on one
origin. Readers sign in with the password in `--token-password-file`. Each
reader gets a dedicated marimo host on a private copy of the notebook folder,
stopped after `--idle-timeout` seconds with no page open. `serve` removes
`edit` from every grant and leaves out the Lens dock. See
[Serve views to readers](../guide/serve.md).

## Exporting recorded states (`view export` with `host = "server"`)

`marimo-studio view export` starts a private marimo host on a folder copy, runs
the notebook, and records what the page reads through the same gateway and
grant a live page uses. The output folder holds `recording.json`, per-state
JSON documents, and content-addressed media under `media/<sha256>`, written by
[marimo-export](https://marimo-team.github.io/marimo-export/).

Opened over HTTPS or `localhost`, the `snapshot` result host verifies every
file's SHA-256 digest with Web Crypto and replays the recorded outputs, values,
and PDFs. Notebook code and credentials stay on the build machine. See
[Export a view](../guide/export.md) and
[Record states for an export](../guide/recorded-states.md).

## Running in WebAssembly (`view export` with `host = "browser"`)

Set `host = "browser"` under `[tool.marimo-studio]` in the notebook's script
metadata. `view export` then writes the notebook source and a marimo wheel
beside the page without running marimo locally. In the reader's browser, the
`browser` result host loads Pyodide in a web worker, installs declared
dependencies, and answers the same page API and value reads.

Two trade-offs come with it:

- Readers download the saved notebook source, so keep secrets and private logic
  out of `host = "browser"` notebooks.
- Typst and LaTeX renders need a Python host process and report
  `render-results-unavailable` under `host = "browser"`.
