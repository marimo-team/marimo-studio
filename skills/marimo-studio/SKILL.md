---
name: marimo-studio
description: >-
  Create, inspect, and refine notebook views and multi-notebook sites. Use for Studio
  view source, notebook projections, declared values, builds, validation,
  Lens selections, and static exports.
---

# Author Studio views

Studio views present results from a notebook or a site’s named notebook sources.
Each notebook owns its computation, data, controls, and domain decisions. Each view
owns presentation and browser interaction. Studio owns view projects, builds,
and the gateway that serves each view in front of a marimo host under that
view's grant.

## Choose the requested work

| Request                                                | Start with                                                                               |
| ------------------------------------------------------ | ---------------------------------------------------------------------------------------- |
| Explain or inspect a view                              | Inspect its source and notebook producers. Keep the task read-only.                      |
| Create a new view or slide deck                        | Inspect existing views, check `starters`, create, build, and validate a first result.    |
| Build views for a topic that has no notebook yet       | Write the notebook file first, then create each view.                                    |
| Change an existing view                                | Read its `AGENTS.md` and affected documents, then edit, build, and validate.             |
| Read a transformed or custom-formatted notebook value  | Declare it under `[values.NAME]` (and optional `rules`) in `view.toml`, then project it. |
| Show views or use Lens with the user                   | Run `marimo-studio open` and share the printed links. Read [lens](references/lens.md).   |
| Share a view as static files                           | Run `marimo-studio view export` and hand over the output folder.                         |
| Recover from a failed command, build, or browser check | Match the symptom in [gotchas](references/gotchas.md).                                   |

This page covers the core authoring workflow. Read the linked references only
when the task needs their detail.

## Inspect sources before editing a site

A site’s `studio.toml` maps source names to notebooks and page names to
`views/<page>/`. Each notebook can run on a separate host. Inspect the running
notebooks before choosing a variable or cell.

```sh
project=studio-coin-lab  # Site directory or notebook file

uvx marimo-studio site sources "$project" \
  --json  # Read the latest host previews and execution status
```

Match `sources[].alias` and `items[].kind` with `items[].name`. Check
`status` before relying on a `preview`. Previews are bounded text and can
be empty. Inspection leaves offline notebooks stopped. Treat previews as
private notebook data.

Use `available` or `marimo-studio site targets "$project" --json` to find a
running notebook. For a source selected at launch, pass the same
`--bind NAME HOST_ID NOTEBOOK_ID` to `site sources` and `open`. Keep
session IDs out of project files. A source with `host` and `notebook_id`
reads a notebook on a host that `[hosts.NAME]` names by URL. Its token
comes from `token_env` or `token_file`, so never write a token into the
project. Studio starts nothing on such a host. When a host asks a question before
a start, ask the user which option to pass with
`--decide NAME DECISION OPTION`.

Read the page's `view.toml` before editing. Each `[sources.NAME]` has
its own capabilities. Use `[]` for cell outputs or `["values"]` for
variable reads. Preserve existing grants. In The Coin Lab, the same name
refers to different values depending on the source.

```html
<span mo-source="theory" mo-value="expected_heads"></span>
<span mo-source="lab" mo-value="expected_heads"></span>
<marimo-cell source="lab" name="probability_chart"></marimo-cell>
```

Edit the page files under `views/<page>/`. Run `marimo-studio open "$project"`
and check the editor’s **Sources** sheet and live **Preview**. With `--json`,
`studio` opens the editor and `url` opens the default page. Verify that a
control changes the intended notebook and leaves the other results intact.

## Work from the saved notebook

Studio operates on the saved notebook file. Authoring commands take
`--target` and need no running marimo host:

```sh
view=dashboard      # Name for the new view
target=notebook.py  # Notebook for the view

uvx marimo-studio status --target "$target"
uvx marimo-studio view create "$view" --target "$target"
uvx marimo-studio view build "$view" --target "$target"
uvx marimo-studio view inspect "$view" --target "$target"
uvx marimo-studio validate "$view" --target "$target"
```

Add `--json` for machine-readable stdout. Diagnostics and progress write to
stderr as JSON Lines.

The Python API binds the same notebook with `open_workspace()`. Handle
methods are coroutines run in one event loop:

```python
import asyncio

from marimo_studio.authoring import open_workspace


async def main() -> None:
    workspace = open_workspace("notebook.py")
    print(await workspace.status())


asyncio.run(main())
```

Python snippets below show the body of such a `main()`. See
[setup](references/setup.md) for environment selection and dependency checks.

`marimo-studio notebook inspect` and `workspace.inspect_notebook()` read
saved source. Add `--runtime` (or `runtime=True`) to include each cell's
latest execution and bound variables from a marimo host.

## Select or create a view

Reuse an existing view when the user asks to edit it. Create a new view only
when needed, and build the starter early so a working result exists before
refining layout or styling.

Check installed starters and availability before choosing a framework or
document format:

```console
uvx marimo-studio starters --target notebook.py
```

Pass the starter ID to `view create --starter`. Pass starter settings as
`--setting key=value` (for example `--setting paper=us-letter`), the display
title as `--title`, and `--make-default` to serve the view at `/`. Build a
slide deck from the starter titled `Reveal.js slides`. Resolve unavailable
requirements before building. The default starter creates an editable HTML
page with notebook result hosts:

```python
workspace = open_workspace("notebook.py")
status = await workspace.status()
if any(item.name == "dashboard" for item in status.views):
    view = workspace.view("dashboard")
else:
    view = await workspace.create_view("dashboard")
await view.build()
```

To rename a view or replace its starter, read
[authoring](references/authoring.md#rename-or-replace-a-view).

For a standalone notebook outside a Python project, creating the first view
adds a [PEP 723](https://peps.python.org/pep-0723/) inline script header with
`marimo-studio`. Declare notebook packages with
`uv add --script notebook.py <package>` and check missing declarations with
`marimo-studio doctor --dependencies --target notebook.py`.

## Inspect and edit view source

Inspect the view's editable documents and read its project instructions
first:

```python
view = open_workspace("notebook.py").view("dashboard")
inspection = await view.inspect()
print(inspection.root)
for document in inspection.documents:
    print(document.path, document.language, document.access)
if any(doc.path.as_posix() == "AGENTS.md" for doc in inspection.documents):
    print((await view.read("AGENTS.md")).content)
```

Preserve accumulated decisions in the project's `AGENTS.md`. For visual
direction, follow the user's brief, then `DESIGN.md` if present, then
[marimo's design guidance](https://raw.githubusercontent.com/marimo-team/marimo/refs/heads/main/DESIGN.md).
Theme native marimo output through CSS variables on its host
(`--marimo-cell-font`, `--marimo-cell-heading-font`,
`--marimo-cell-foreground`, `--marimo-cell-accent`,
`--marimo-cell-font-size`). See the
[styling guide](https://marimo-team.github.io/marimo-studio/guide/styling).

Inspect notebook cells before editing producers or adding hosts:

```sh
target=notebook.py  # Notebook to inspect
cell=summary        # Name of a saved cell

uvx marimo-studio notebook inspect --target "$target"
uvx marimo-studio notebook inspect \
  --target "$target" \
  --cell "$cell" \
  --include-code \
  --context upstream  # Include the cells this one depends on
```

Read [notebook analysis](references/notebook-analysis.md) before changing
analytical cells. Keep data loading, transformations, controls, and shared
results in notebook cells.

Use guarded writes for existing editable documents:

```python
view = open_workspace("notebook.py").view("dashboard")
document = await view.read("index.html")
updated = document.content.replace("Current heading", "Quarterly revenue")
await view.write("index.html", updated, expected_revision=document.revision)
```

A `SourceConflictError` means another edit landed first: read again, merge,
and write against the new revision. You can also edit files under
`inspection.root` directly, then inspect again. Leave `.artifacts/` and
`.locks/` to Studio, and keep `MARIMO_STUDIO_STATE_DIR` consistent across
commands. For new files, manifest edits, and publication holds, read
[authoring](references/authoring.md).

To add browser packages to a Deno-backed view (React, Svelte, Reveal.js,
Notebook Kit), update `deno.lock` from `inspection.root` with the same Python
environment's Deno module, using the project's flags (such as
`--package-json` for Svelte), then build:

```python
import subprocess
import sys

view = open_workspace("notebook.py").view("dashboard")
root = (await view.inspect()).root
add = ["add", "--frozen=false", "npm:vega-embed@6"]
subprocess.run([sys.executable, "-m", "deno", *add], cwd=root, check=True)
await view.build()
```

## Grant capabilities and declare values

`view.toml` names the provider, what the page may do with the notebook, and
any declared values or representation rules:

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["run", "controls", "values"]
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
pointer = "/rows"
transform = "transforms.py:count_by_region"
accept = ["application/json"]
```

| Capability | The page may                                                       |
| ---------- | ------------------------------------------------------------------ |
| `run`      | Start the notebook's runtime and run cells                         |
| `controls` | Set marimo controls and anywidget models in projected cells        |
| `values`   | Read values for `mo-value`, `<marimo-output value>`, and page code |
| `edit`     | Change and save the notebook source                                |
| `execute`  | Run arbitrary code in the notebook's kernel                        |
| `code`     | Receive cell source and tracebacks, live and in an export          |

Starters grant `["run", "controls", "values"]`. Without `controls`, marimo
controls render disabled at the value the runtime holds, and Lens stays
hidden. An empty `capabilities`
list makes a read-only view.

A page receives the output, console, and error of the cells its
`<marimo-cell>` hosts name, the state of the controls those cells render,
the values it declares, and cell source only with `code`. Show a cell with a `<marimo-cell>` host before reading its
result from page code. A view with `edit` or `execute` receives the whole
notebook stream.

Use `[values.NAME]` when a view needs a transformed, narrowed, or
type-pinned value from a notebook variable without sending code from the
browser:

- `variable` (required) names the notebook variable to read.
- `pointer` (optional) is an
  [RFC 6901 JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901) into that
  variable (for example `"/rows/0"`).
- `transform` (optional) runs after the pointer: `"FILE.py:FUNCTION"` in the
  view project directory, or one Python expression that evaluates to a
  callable.
- `accept` (optional) restricts the media types the value answers in (use
  `"*/*"` for marimo's own display rendering). A page host whose read types
  share no entry with `accept` fails the build with `value-not-acceptable`.
- `rules` (optional top-level list) names `.py` files in the view project
  that define `register(rules)` to register data and media converters ahead
  of the defaults.

Reference a declared value by its `NAME` in `mo-value="order-counts"`,
`<marimo-output value="order-counts">`, or
`await notebook.value("order-counts")`.

## Project notebook results

| Needed result                                            | Authored host                                       |
| -------------------------------------------------------- | --------------------------------------------------- |
| Complete displayed cell, including controls and errors   | `<marimo-cell name="summary"></marimo-cell>`        |
| One Python object rendered by marimo                     | `<marimo-output value="chart"></marimo-output>`     |
| JSON-compatible data or eager dataframe for browser code | `<strong mo-value="metrics.total"></strong>`        |
| Files a provider renders, such as a Typst or LaTeX PDF   | `<marimo-output render="main.typ"></marimo-output>` |

Check each cell's `name`, `definitions`, and `has_output_expression` first.
Name an anonymous cell's function in the notebook before projecting it with
`<marimo-cell>`. Project a bound object that a cell does not display using
`<marimo-output value="...">` or `mo-value="..."`.

Never hard-code notebook-derived numbers, dates, categories, or analytical
claims in view source. Keep native marimo output subtrees opaque and mount
authored hosts inside `#app-shell`.

Browser code reaches the same notebook through the `marimo-studio` external
import:

```js
import { connect } from "marimo-studio";

const notebook = await connect();
notebook.subscribe((snapshot) => console.log(snapshot.cells));
await notebook.run(["summary"]);
const { value } = await notebook.value("order-counts");
```

`connect()` resolves once notebook state arrives and shares the page's
connection with its hosts. `notebook.cell(name)` returns a cell's latest
`status`, `output`, `freshness`, and `error`. `run()` requires `run`, and
`value()` requires `values` plus a declared value or selector. Failures
reject with `StudioError` carrying a stable `code`.

Read [projections](references/projections.md) for Flechette Arrow tables,
dynamic selectors (`data-marimo-allow="*"`), and linking custom charts to
their producers for Lens. Keep view-only UI state in the URL fragment and
Python-read state in `mo.query_params()`. See
[Work in the Studio shell](https://marimo-team.github.io/marimo-studio/guide/work-in-studio).

## Build and validate

After editing, build and inspect freshness and warnings:

```sh
view=dashboard      # Name chosen with view create
target=notebook.py  # Notebook that owns the view

uvx marimo-studio view build "$view" --target "$target"
uvx marimo-studio view inspect "$view" --target "$target"
```

`view build` prints warnings as `warning <code>: <message>` (and under
`issues` with `--json`) while exiting 0. Resolve or explain every warning
before handing off. A failed build retains the previous published artifact,
so repair diagnostics before trusting a working page.

Building never runs notebook Python. Validate saved source and projection
declarations first, then validate against a live run:

```sh
view=dashboard      # Name chosen with view create
target=notebook.py  # Notebook that owns the view

uvx marimo-studio validate "$view" --target "$target"
uvx marimo-studio validate "$view" \
  --target "$target" \
  --level runtime  # Check the values in a running kernel
```

Runtime validation checks that every projected cell ran and displayed output,
every projected variable is bound, every value reads in the media types the
page requests, and no producing cell failed. Failures carry codes such as
`cell-execution-error`, `missing-variable`, `projected-cell-empty`, or
`not-json-serializable`. See [verification](references/verification.md) for
the Python API.

### How commands reach a marimo host

`validate --level runtime`, `notebook inspect --runtime`, `open`, and
`view export` connect to a marimo host:

- If a running marimo host already serves the notebook, `validate`,
  `notebook inspect`, and `open` attach to it and read its current results
  (ask the user to save unsaved edits first, or cells report
  `cell-runtime-incomplete`). This works beside a running
  `marimo-studio open`: Studio's own gateway record is never a candidate.
- When several running hosts serve the notebook, the command fails with
  `configuration-error` and a hint per host. Choose one with
  `--attach HOST_ID NOTEBOOK_ID` from `marimo-studio site targets`.
- Otherwise they start `marimo edit --headless` with `--marimo` (default
  `marimo`) and run every cell once. `view export` always starts a private
  host on a copy of the notebook folder.
- Pass notebook packages in `--marimo` and extra marimo flags after `--`:

```sh
view=dashboard                        # Name chosen with view create
target=notebook.py                    # Notebook to inspect
kernel="uv run --with polars marimo"  # Add Polars to the kernel

uvx marimo-studio validate "$view" \
  --target "$target" \
  --level runtime \
  --marimo "$kernel" \
  -- --sandbox  # Forward this option to marimo
```

`--runtime-timeout` bounds runtime validation and inspection (60 seconds by
default). `validate`, `notebook inspect`, and `view export` stop any host
they started before returning.

## Open views and use Lens

```console
uvx marimo-studio open notebook.py
```

`open` builds any unbuilt views, rebuilds on source edits, and prints the
Studio shell link plus one link per view (or one JSON object with `studio`
and `views[].url` under `--json`). Give the user those links. Run it in the
background and stop it with Ctrl+C or `SIGTERM`.

With `marimo-lens` installed in the notebook's environment, every view under
`open` whose `view.toml` grants `controls` mounts the notebook's Lens dock
automatically outside `#app-shell`. Read [lens](references/lens.md) to enable
Lens, link custom charts or authored regions, and address selections.

## Export a view as static files

```sh
view=dashboard         # Name chosen with view create
target=notebook.py     # Notebook to run
output=dist/dashboard  # Folder to publish

uvx marimo-studio view export "$view" \
  --target "$target" \
  --output "$output"
```

With the default `server` host, `view export` builds the view for
production, runs the notebook on a private marimo host, and records cells,
projected outputs, declared values, controls, and renders into a
marimo-export recording (`recording.json`, `states/`, `media/`) beside the
view page. The destination must be empty unless `--force` is passed, and is
replaced atomically.

Serve the exported folder over HTTPS or at `localhost` (for example
`python -m http.server --directory dist/dashboard`) because the page verifies
SHA-256 digests with Web Crypto. With `host = "browser"` in workspace
configuration, `view export` writes a Pyodide browser-host bundle instead of
a recording.

To let readers switch controls between recorded states, add `states.yaml`
beside `view.toml` and grant `controls`:

```yaml
default_state: default
states:
  default: {}
matrix:
  threshold: [0.25, 0.5, 0.75]
  region: [[North], [South]]
```

Each key names a notebook variable holding a control, and each value matches
what its frontend sends (such as a one-item list for a dropdown). Omit
`reads`, `outputs`, and `rules` from `states.yaml`: Studio takes those from
the view's hosts and `view.toml`.

Export caveats:

- A wildcard host (`data-marimo-allow="*"`) fails `view export` with
  `export-error`: replace it with literal hosts or `[values.NAME]` entries.
- An unbound variable warns with `value-missing` and an unavailable
  representation warns with `value-unavailable`, while a failing read (such
  as a broken transform or nondeterministic value) fails the export.

From Python:

```python
from pathlib import Path

result = await view.export(Path("dist/dashboard"))
print(result.output, result.files, [warning.code for warning in result.warnings])
```

Report the notebook, view, changed files, artifact revision, checks run, and
any kept build warnings with their reasons.

## Read a conditional reference

Read a packaged reference from the installed package:

```python
import agent_plugins

skill = agent_plugins.locate("marimo-studio").skill("marimo-studio")
print(skill.file("references/projections.md").read_text())
```

Use `help(view)` for method signatures and the
[documentation index](https://marimo-team.github.io/marimo-studio/llms.txt)
for full guides.
