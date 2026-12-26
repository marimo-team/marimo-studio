---
title: Live, served, and exported
description: Decide where to run Python, when to record control settings, and whether readers can see your notebook source.
---

# Live, served, and exported

Decide whether readers need a running [kernel](../reference/glossary.md#kernel).
If you can list the settings they’ll want to try, you can record the data
for each combination and publish static files. For new calculations, run
Python on your server or in each reader’s browser.

| Command                             | Where Python runs                              | What readers get                                                         |
| ----------------------------------- | ---------------------------------------------- | ------------------------------------------------------------------------ |
| `open`, or Studio inside marimo     | On your machine                                | Nothing. Only you see it                                                 |
| [`serve`](../guide/serve.md)        | On your server, in a private copy for each one | Live controls, behind a password                                         |
| [`export`](../guide/export.md)      | While you export                               | Static files with the [settings you record](../guide/recorded-states.md) |
| `export` with `runtime = "browser"` | In each reader's browser                       | Static files that hold your notebook and run it                          |

## Choose a mode

- **Preset inputs.** List the control settings in `states.yaml` and export
  with the default `runtime = "server"`.
- **New calculations on a static site.** Use `runtime = "browser"` if you can
  share the code and your packages run in [Pyodide](https://pyodide.org/),
  a Python runtime for the browser.
- **Private data, native libraries, or live PDF reports.** Run
  `marimo-studio serve` behind an HTTPS reverse proxy.
