---
title: Work with coding agents
description: Point a coding agent at Studio's bundled skill instructions, follow its CLI build and validation loop, and automate view operations from Python.
---

# Work with coding agents

Point a coding agent (such as Claude Code or Codex) at Studio's bundled skill
instructions so it creates, builds, and validates views through the
`marimo-studio` CLI or `marimo_studio.authoring` Python API:

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and build
a Typst report of analysis.py that leads with the headline results.
```

[Agent Plugins](https://github.com/peter-gy/agent-plugins) prints the packaged
skill and its reference file paths via [uv](https://docs.astral.sh/uv/)'s
`uvx`. Without an existing notebook, ask the agent to write both the notebook
and its views:

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and create
a scrollytelling report and a slide deck explaining calculus basics.
```

## The command-line loop

Each command targets a notebook via `--target`. Passing `--json` emits one
result object on stdout and structured diagnostics on stderr as JSON Lines:

| Step                              | Command                                                             |
| --------------------------------- | ------------------------------------------------------------------- |
| Inspect views and workspace state | `marimo-studio status --target analysis.py`                         |
| List available starters           | `marimo-studio starters --target analysis.py`                       |
| Create a view                     | `marimo-studio view create report --target analysis.py --starter …` |
| List notebook cells and names     | `marimo-studio notebook inspect --target analysis.py`               |
| Read and write view source        | `marimo-studio view read` and `view write`, or direct file edits    |
| Build and read diagnostics        | `marimo-studio view build report` and `view inspect report`         |
| Validate names against a run      | `marimo-studio validate report --level runtime`                     |
| Preview live                      | `marimo-studio open analysis.py`                                    |
| Export static files               | `marimo-studio view export report --output dist/report`             |

The agent keeps computation in notebook cells and presentation in the
[view project](../reference/glossary.md#view-project), following each view's
`AGENTS.md` and `DESIGN.md`.

`view write` checks the document revision, catalog generation, and view
generation returned by `view read --json`, so an agent never silently
overwrites edits you made in Source:

```console
marimo-studio view read report main.typ --target analysis.py --json
marimo-studio view write report main.typ --target analysis.py \
  --expected-revision <revision> --catalog-generation <catalog> \
  --view-generation <view> --from main.typ
```

Across a multi-file edit, an agent can freeze the published preview with
`marimo-studio view hold` and resume automatic builds with `view release`. See
[CLI](../reference/cli.md#view-hold).

## Watch the agent work live

Run `marimo-studio open analysis.py -- --watch` with
`watcher_on_save = "autorun"` in `analysis.py`
([Open a notebook](work-in-studio.md#open-a-notebook)). As the agent edits
files, Source displays **Updated from disk**, Preview reloads after each
passing build, and views reflect rerun notebook cells automatically.

## Write an effective request

Specify the audience, the structure, and concrete checks:

> Create a view named `briefing` for a quarterly review. Use the notebook's
> existing measures and controls. Lead with the headline results, then show
> the evidence behind them. Check the view at desktop and phone widths, and
> verify that moving a control updates its results.

Keep Python in the notebook and layout in the view project
([Project layout and the Studio shell](../what-is-studio.md#project-layout-and-the-studio-shell)).
Ask the agent to record lasting decisions such as audience and visual direction
in `DESIGN.md`.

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
