# Select the environment

Use the notebook's Python environment for Studio operations. A terminal can
read the briefing before any command runs:

```console
uvx --with marimo-studio agent-plugins read marimo-studio
```

Reading guidance is passive. It does not bind a workspace or build a view.
Reuse instructions while the environment and installation remain the same.

## Work from a saved notebook

Bind the saved notebook explicitly:

```python
import asyncio

from marimo_studio.authoring import open_workspace

workspace = open_workspace("notebook.py")
print(asyncio.run(workspace.status()))
```

Saved-workspace APIs support source inspection, view authoring, builds, and
validation. The CLI targets the same notebook with
`--target notebook.py`. When needed, a Studio command reruns itself through uv
with requirements derived from the notebook's saved views and Python metadata.

## Check missing capabilities

Inspect installed starter availability with
`marimo-studio starters --target notebook.py`. Use dependency diagnostics
before validation or export:

```sh
project=.           # Use the current project’s environment
target=notebook.py  # Notebook to inspect

uv run --project "$project" \
  marimo-studio doctor \
  --target "$target" \
  --json \
  --dependencies  # Compare installed and required packages
```

Read its `environment`, interpreter path, declaration drift, provider
requirements, and import availability. For a notebook whose PEP 723 script
block lists dependencies, the check reruns in the environment uv builds from
that block, the one that runs its kernel, and `environment` is `script`.
Otherwise it checks the Python that runs Studio and `environment` is
`current`. This inspects dependencies without executing notebook cells.
Preserve project-managed execution with `uv run --project <root>`, or with
`pixi run` in a pixi workspace. Let PEP 723 dependencies own execution for a
standalone notebook. `marimo-studio status` reports the exact
`launch_requirements` the saved views need.

`metadata-drift` compares notebook declarations with the owning project's direct
`project.dependencies`. It can occur when imports are available through a
workspace or dependency group. The command exits with status 1 for any reported
issue. Inspect `issues`, `declarations`, and `imports` separately, confirm which
environment owns execution, and repair missing requirements in that environment.
An intentional declaration difference alone does not establish a missing import
or require changing unrelated project metadata.

Framework starters need the Deno supplied by `marimo-studio[deno]` in the
notebook's environment. Run dependency commands from the view root with
`python -m deno`, using that environment's Python, and follow the project's
`AGENTS.md`. Updates and Studio builds then use the same Deno. Preserve the
project's dependency age policy and commit changed dependency manifests with
their lockfiles.
