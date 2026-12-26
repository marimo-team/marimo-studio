---
title: Work with coding agents
description: Ask a coding agent to build a view, watch it work in marimo and Studio, and check the result.
---

# Work with coding agents

Studio comes with instructions for coding agents. Ask yours to read them and
build a view of your notebook. For example, paste this into Claude Code or Codex:

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and build
a view from the cell outputs and variables in analysis.py. Preview it
and check that the results update when you change a control.
```

[Agent Plugins](https://github.com/peter-gy/agent-plugins) prints the
instructions through [uv](https://docs.astral.sh/uv/)'s `uvx`.

## Say what you need

Name the audience, the structure, and what to check:

> Create a view named `briefing` for our quarterly review. Use the existing
> `revenue` and `target` variables. Show how far we are above or below target,
> and let readers adjust the target. Check that the difference updates when
> you move the slider on both desktop and mobile.

Ask the agent to write lasting decisions, such as the audience and the visual
direction, to `DESIGN.md` in the view's folder.

## Watch it work {#watch-it-work}

Open Studio and keep it open while the agent works:

```sh
uvx --with "marimo>=0.26.0" marimo-studio open analysis.py
```

- **The page.** The agent edits the view's files. Preview follows each save, and
  **Code** shows the same files.
- **The notebook.** The agent changes cells with
  [`marimo pair`](https://docs.marimo.io/guides/generate_with_ai/marimo_pair/), which works in the notebook you have
  open. You see each change in marimo, and the page updates as cells run.

If your agent edits the notebook's file instead, add `--watch` to the command.
marimo then reloads the file on every change, so save your own edits before you
hand over.

## Check the result

The agent uses the same commands you can run yourself:

```sh
uvx marimo-studio results analysis.py          # What a page can show
uvx marimo-studio check analysis.py --runtime  # What the pages ask for and miss
```

`check` names each missing cell or value with the file and line. Add
[`--json`](../reference/errors-and-json.md) for a script. The
[CLI reference](../reference/cli.md) lists every command.

## Automate from Python

`marimo_studio.authoring` has the same operations:

```python
import asyncio

from marimo_studio.authoring import open_workspace


async def main() -> None:
    workspace = open_workspace("analysis.py")
    view = await workspace.create_view("report", starter="marimo-studio/typst:default")
    build = await view.build()
    report = await view.check()
    print(build.revision, report.ok)


asyncio.run(main())
```

See [Python API](../reference/python-api.md) for all methods and return types.
