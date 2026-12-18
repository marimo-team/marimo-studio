---
title: Guides
description: Task guides for building, styling, exporting, and serving marimo Studio views.
---

# Guides

New to Studio? [Get started](getting-started.md) builds a first view.

## Build views

| Task                                                                             | Guide                                         |
| -------------------------------------------------------------------------------- | --------------------------------------------- |
| Open the Studio shell, use the Notebook pane, Add view, or dock in `marimo edit` | [Work in the Studio shell](work-in-studio.md) |
| Place cells, outputs, values, and PDFs on a page, and call the Page API          | [Place results on a page](view-pages.md)      |
| Declare named values, write selectors, and run transforms and rules              | [Read and transform values](values.md)        |
| Pick HTML, React, Reveal.js, Svelte, Notebook Kit, Quarto, Typst, or LaTeX       | [Choose a format](formats.md)                 |
| Style a page, theme placed outputs, and match light or dark mode                 | [Style a view](styling.md)                    |
| Hand view authoring and validation to a coding agent                             | [Work with coding agents](coding-agents.md)   |
| Select parts of a view in Preview and hand them with their cells to an agent     | [Select results with Lens](lens.md)           |
| Build a Python view provider for another framework or build tool                 | [Add a view provider](view-providers.md)      |

## Ship and debug views

| Task                                                              | Guide                                             |
| ----------------------------------------------------------------- | ------------------------------------------------- |
| Export a view as static files or as an in-browser Pyodide page    | [Export a view](export.md)                        |
| Record control combinations so an exported view stays interactive | [Record states for an export](recorded-states.md) |
| Serve live views to readers behind a password and reverse proxy   | [Serve views to readers](serve.md)                |
| Diagnose startup, page, build, export, or serving failures        | [Troubleshoot Studio](troubleshooting.md)         |

Exact flags, `view.toml` keys, API signatures, and error codes live in the
[Reference](../reference/index.md).
