---
title: Work with coding agents
description: Ask a coding agent to build a view, check its Python variables, and verify that controls update the page.
---

# Work with coding agents

Ask your coding agent to read Studio’s bundled instructions and create
a view for your notebook. For example, paste this request into Claude Code
or Codex.

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and build
a view from the cell outputs and variables in analysis.py. Preview it
and check that the results update when you change a control.
```

[Agent Plugins](https://github.com/peter-gy/agent-plugins) prints the packaged
skill and its reference file paths via [uv](https://docs.astral.sh/uv/)'s
`uvx`. You can also ask the agent to write the notebook and its views together.

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and create
a marimo notebook that explains derivatives. Build a page where I can
move a point along a curve and see how the slope changes.
```

## Write a view request

Specify the audience, the structure, and concrete checks:

> Create a view named `briefing` for our quarterly review. Use the existing
> `revenue` and `target` variables. Show how far we are above or below target,
> and let readers adjust the target. Check that the difference updates when
> you move the slider on both desktop and mobile.

Keep Python in the notebook and layout in the view project
([Project layout and the Studio shell](../what-is-studio.md#project-layout-and-the-studio-shell)).
Ask the agent to record lasting decisions such as audience and visual direction
in `DESIGN.md`.

## Watch the agent work live

Run `uvx --with "marimo>=0.26.0" marimo-studio open analysis.py -- --watch` with
`watcher_on_save = "autorun"` in `analysis.py`
([Open a notebook](work-in-studio.md#open-a-notebook)). As the agent edits
files, **Code** displays **Updated from disk**, Preview reloads after each
passing build, and views update as notebook cells rerun.

With `--watch`, marimo reloads the whole notebook file whenever it changes on
disk, including cells you typed in its editor and have not saved. `view
create`, `view default`, and a rename or removal of the default view change
the notebook's `# /// script` header. Before such a change, Studio asks the
running marimo host whether its editor holds unsaved changes, waits a few
seconds for marimo to save them, and otherwise stops with
`notebook-unsaved`. Save in marimo, then rerun the command. An edit typed in
the moment between Studio's write and marimo's reload can still be lost, so
save before you ask the agent to change views.

## Find results across notebooks

For a [site](sites.md) such as The Coin Lab, ask your agent to inspect the
running notebooks before it edits a page.

```sh
site=studio-coin-lab  # Directory containing studio.toml

uvx marimo-studio site sources "$site" \
  --json  # Group previews and execution status by notebook
```

> Find `expected_heads` in both notebooks. Show both values on Compare
> and check that moving the slider changes just the lab value.

## The command-line loop

Use these commands to check an agent’s work. Prefix `marimo-studio` with
`uvx` to run it on demand. For commands that start a kernel, include
[marimo and the packages your notebook imports](work-in-studio.md#open-a-notebook).
Add [`--json`](../reference/errors-and-json.md) for structured results and diagnostics.

| Step                              | Command                                                             |
| --------------------------------- | ------------------------------------------------------------------- |
| Inspect views and workspace state | `marimo-studio status --target analysis.py`                         |
| List available starters           | `marimo-studio starters --target analysis.py`                       |
| Create a view                     | `marimo-studio view create report --target analysis.py --starter …` |
| List notebook cells and names     | `marimo-studio notebook inspect --target analysis.py`               |
| Read and write view source        | `marimo-studio view read` and `view write`, or direct file edits    |
| Build and read diagnostics        | `marimo-studio view build report` and `view inspect report`         |
| Check values in a running kernel  | `marimo-studio validate report --level runtime`                     |
| Preview live                      | `marimo-studio open analysis.py`                                    |
| Export static files               | `marimo-studio view export report --output dist/report`             |

When the notebook's `# /// script` block lists `marimo` and the packages it
imports, the kernel commands need no `--marimo`: Studio starts marimo in the
environment uv builds from that block. Declare packages with
`uv add --script analysis.py marimo pandas`. The runtime checks work while
`marimo-studio open` runs, and when several running hosts serve the
notebook, `--attach HOST_ID NOTEBOOK_ID` from `marimo-studio site targets`
selects one. `validate` builds a view whose build is stale before it checks
it, and reports that build as a `view-build:VIEW` check.

When the notebook or its project pins another Studio, these commands run the
pinned one through uv and say so first, with a `studio-environment`
diagnostic under `--json`. Pass `--studio invoked` to keep the Studio the
agent started, and see
[Export in CI with a pinned Studio](export.md#export-in-ci) for pinning one
in a repository.

The agent keeps computation in notebook cells and presentation in the
[view project](../reference/glossary.md#view-project), following each view's
`AGENTS.md` and `DESIGN.md`.

`view write` checks the document revision, catalog generation, and view
generation returned by `view read --json`. Start by reading the file you
plan to edit.

```sh
# report    Existing Typst view
# main.typ  File inside the view folder
# --target  Notebook for this view
# --json    Include IDs for view write

marimo-studio view read \
  report \
  main.typ \
  --target analysis.py \
  --json
```

Save your edits in a local `main.typ`. Replace the abbreviated identifiers
with the full values returned by the read before running the write.

```sh
# report                Existing Typst view
# main.typ              File inside the view folder
# --target              Notebook for this view
# --expected-revision   revision from view read --json
# --catalog-generation  catalog_generation from the same read
# --view-generation     view_generation from the same read
# --from                Local file with your edits

marimo-studio view write \
  report \
  main.typ \
  --target analysis.py \
  --expected-revision sha256:... \
  --catalog-generation 0123... \
  --view-generation abcd... \
  --from main.typ
```

For a multi-file edit, an agent can keep the published preview in place with
`marimo-studio view hold`. Release the hold with `view release` so the next
build can publish the changes.
Check hold flags and expiry in [CLI](../reference/cli.md#view-hold).

## Automate from Python

Scripts and Python agents call the same operations through
`marimo_studio.authoring`:

```python
import asyncio

from marimo_studio.authoring import open_workspace


async def main() -> None:
    workspace = open_workspace("analysis.py")
    view = await workspace.create_view("report", starter="marimo-studio/typst:default")
    build = await view.build()
    report = await view.validate()
    print(build.revision, report.ok)


asyncio.run(main())
```

See [Python API](../reference/python-api.md) for all methods and return types.
