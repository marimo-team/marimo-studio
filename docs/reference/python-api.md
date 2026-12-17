---
title: Python API
description: The marimo_studio and marimo_studio.authoring modules for inspecting notebooks and creating, building, validating, and exporting views from Python.
---

# Python API

Use `marimo_studio` to inspect the cells and variable definitions in a saved
notebook. Use `marimo_studio.authoring` to work with views and inspect a
running kernel. Opening a workspace and selecting a view handle are synchronous.
All other `marimo_studio.authoring` operations are asynchronous.

```python
import asyncio

from marimo_studio.authoring import open_workspace


async def main() -> None:
    workspace = open_workspace("analysis.py")
    overview = await workspace.status()
    print(overview.default_view, overview.hosts)

    view = workspace.view("dashboard")
    build = await view.build()
    print(build.revision)


asyncio.run(main())
```

Failures raise subclasses of `marimo_studio.errors.MarimoStudioError`, each
carrying a stable `code` from [Errors and JSON](errors-and-json.md).

## `marimo_studio`

### `inspect_notebook(path, *, include_code=False, source=None)`

```python
def inspect_notebook(
    path: str | Path,
    *,
    include_code: bool = False,
    source: str | None = None,
) -> NotebookSpec: ...
```

Reads the source at `path` without starting a kernel and returns a
`NotebookSpec` carrying `path`, `revision`, `app_config`, and `cells`. Each
`CellSpec` carries `ref`, `index`, `kind`, `name`, `source`, `code_sha256`,
`preview`, `definitions`, `references`, `upstream`, `downstream`, `config`,
`may_display_output`, `markdown`, and (when `include_code=True`) `code`. Pass
`source` to inspect notebook text in memory with `path` as its source location.

```python
from marimo_studio import inspect_notebook

notebook = inspect_notebook("analysis.py")
print([cell.name for cell in notebook.cells if cell.may_display_output])
```

**Errors:** `ConfigurationError`, `NotebookSourceError`.

## `marimo_studio.authoring`

Public exports include `open_workspace`, `doctor`, `Workspace`, `View`, the
result records below, and input type aliases `CellSelector` (`CellRef | str |
int`), `InspectionContext` (`"selected" | "upstream"`), and `ValidationLevel`
(`"static" | "runtime"`). Import `BuildProfile` from
`marimo_studio.view_providers`.

### `open_workspace(target)`

```python
def open_workspace(target: str | Path) -> Workspace: ...
```

Returns a `Workspace` bound to a notebook, or to the `studio.toml` `target` names.
The notebook need not hold `[tool.marimo-studio]` yet (`create_view()` writes
it).

A `Workspace` and the `View` handles it creates remember the catalog and view
generations observed when opened. Any operation that detects a newer generation
raises `WorkspaceGenerationConflictError` or `ViewGenerationConflictError`.
Reopen the workspace handle and retry.

**Errors:** `ConfigurationError` when `target` does not exist.

### `Workspace`

| Method                                                                                                                                                                                                      | Returns               | Behavior                                                                                              |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------- | ----------------------------------------------------------------------------------------------------- |
| `await status()`                                                                                                                                                                                            | `StudioOverview`      | Configuration source, locations, default view, hosts, and view summaries                              |
| `await starters()`                                                                                                                                                                                          | `tuple[Starter, ...]` | Installed starters with availability                                                                  |
| `await create_view(name, *, starter=None, title=None, settings=None, make_default=False)`                                                                                                                   | `View`                | Creates a view from `starter` (ID string or `Starter`) and returns its handle                         |
| `view(name)`                                                                                                                                                                                                | `View`                | Returns a handle for one view by non-empty `name`. Raises `ValueError` for an empty string            |
| `await inspect_notebook(*, runtime=False, include_code=False, selectors=(), may_display_output=False, context="selected", limit=None, runtime_timeout=60.0, attach=None, marimo=("marimo",), arguments=())` | `InspectionResult`    | Lists saved cells. Set `runtime=True` for execution status and metadata about variables in the kernel |
| `await validate(*, level="static", view=None, runtime_timeout=60.0, attach=None, marimo=("marimo",), arguments=())`                                                                                         | `ValidationReport`    | Validates every view, or only `view`                                                                  |
| `await export(output, *, force=False, attach=None, marimo=("marimo",), arguments=(), progress=None)`                                                                                                        | `ExportResult`        | Exports every view into one folder                                                                    |

`settings` maps starter setting keys to `str` or `bool`. `marimo` is a sequence
of command arguments, and `arguments` are appended to `marimo edit`.
`runtime_timeout` is in seconds (`0 < x <= 300.0`). `attach` names a running
notebook as `"HOST_ID/NOTEBOOK_ID"`, or takes a mapping from each
[notebook's name](configuration.md#other-notebooks) to one.

### `View`

| Member                                                                                                   | Type / Returns            | Behavior                                                                                                         |
| -------------------------------------------------------------------------------------------------------- | ------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `workspace`                                                                                              | `Workspace`               | Owning workspace                                                                                                 |
| `name`                                                                                                   | `str`                     | View name                                                                                                        |
| `catalog_generation`                                                                                     | `str`                     | Catalog generation captured by this handle                                                                       |
| `generation`                                                                                             | `str \| None`             | View generation captured when the view existed, or `None`                                                        |
| `await inspect()`                                                                                        | `ViewInspection`          | Source documents, diagnostics, build freshness, and publication hold                                             |
| `await read(path)`                                                                                       | `ViewDocument`            | Reads one source document (`str` or `PurePosixPath`) with its `revision`                                         |
| `await write(path, content, *, expected_revision)`                                                       | `ViewDocument`            | Replaces an editable document when `expected_revision` matches                                                   |
| `await build(*, profile="development")`                                                                  | `ViewBuild`               | Builds and publishes the view for `"development"` or `"production"`                                              |
| `await validate(*, level="static", runtime_timeout=60.0, attach=None, marimo=("marimo",), arguments=())` | `ValidationReport`        | Validates this view                                                                                              |
| `await export(output, *, force=False, attach=None, marimo=("marimo",), arguments=(), progress=None)`     | `ExportResult`            | Exports the view to `output` (`Path`), matching `marimo-studio view export`. `attach` is `"HOST_ID/NOTEBOOK_ID"` |
| `await hold_publication(*, owner, ttl=300.0)`                                                            | `PublicationHold`         | Holds the published revision until release or expiry (`0 < ttl <= 3600.0`)                                       |
| `await release_publication(token)`                                                                       | `PublicationHold \| None` | Releases the matching hold, or returns `None` when none is active                                                |
| `await make_default()`                                                                                   | `View`                    | Sets this view as the default and returns a handle on the updated catalog                                        |
| `await rename(new_name)`                                                                                 | `View`                    | Renames the view and returns a handle for `new_name`                                                             |
| `await remove()`                                                                                         | `ViewCatalog`             | Removes the view and returns the remaining catalog                                                               |

**Errors:** `write()` raises `SourceConflictError` (`source-conflict`) when the
file changed after `read()`. `make_default()`, `rename()`, `remove()`,
`hold_publication()`, and `release_publication()` raise `ViewNotFoundError` on
a handle opened for a non-existent view.

### `doctor(provider=None)`

```python
async def doctor(provider: str | None = None) -> ProviderReport: ...
```

Returns a `ProviderReport` whose `providers` tuple contains diagnostics for
every installed view provider, or only `provider` when given.

## Result records {#result-records}

Every result record implements `to_dict()` for JSON serialization.

| Record             | Fields                                                                                                                                                                                                                            |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `StudioOverview`   | `path`, `notebook`, `state`, `generation`, `config_path`, `config_source`, `title`, `sources`, `view_root`, `state_root`, `default_view`, `default_host`, `hosts`, `views`, `launch_requirements`                                 |
| `Starter`          | `id`, `title`, `summary`, `provider`, `documents`, `availability`, `format`, `icon`, `preview`, `homepage`, `requirement`, `settings`                                                                                             |
| `ViewInspection`   | `view`, `provider`, `documents`, `diagnostics`, `freshness`, `build`, `root`, `generation`, `catalog_generation`, `project_revision`, `published_project_revision`, `latest_build`, `files`, `files_complete`, `publication_hold` |
| `ViewDocument`     | `path`, `language`, `access`, `content`, `revision`                                                                                                                                                                               |
| `ViewBuild`        | `view`, `profile`, `revision`, `issues`                                                                                                                                                                                           |
| `ViewCatalog`      | `path`, `notebook`, `default_view`, `views`, `catalog_generation`                                                                                                                                                                 |
| `ValidationReport` | `path`, `notebook`, `view`, `level`, `ok`, `issues`, `evidence`                                                                                                                                                                   |
| `PublicationHold`  | `token`, `owner`, `generation`, `expires_at`, `released`                                                                                                                                                                          |
| `InspectionResult` | `notebook`, `cells`, `runtime`                                                                                                                                                                                                    |
| `ExportResult`     | `notebook`, `view`, `revision`, `output`, `files`, `size`, `warnings`, and property `entrypoint`                                                                                                                                  |
| `ProviderReport`   | `providers`                                                                                                                                                                                                                       |

### Export progress {#export-progress}

Recorded exports report build, recording, and bundle progress. Browser
exports skip the recording events.

`View.export(progress=...)` invokes the callback with a `StaticExportProgress`
holding `view`, `host`, and `event` (`kind`, plus `completed`, `total`,
`elapsed_seconds`, and `message` where applicable):

| `event.kind`      | Fires when                                                                   |
| ----------------- | ---------------------------------------------------------------------------- |
| `build_started`   | Production build starts                                                      |
| `build_finished`  | Production build publishes (`message` is revision)                           |
| `record_started`  | marimo runs the notebook's cells                                             |
| `state_recorded`  | One state finishes (`completed` of `total`)                                  |
| `record_finished` | All states finish recording                                                  |
| `render_started`  | Studio renders the recorded states                                           |
| `state_rendered`  | One document finishes for one combination of states (`completed` of `total`) |
| `render_finished` | All renders finish (`message` counts renders)                                |
| `bundle_started`  | Output folder assembly starts                                                |
| `bundle_finished` | Output folder completes (`message` counts files)                             |

```python
from pathlib import Path

from marimo_studio.authoring import StaticExportProgress


def report(progress: StaticExportProgress) -> None:
    print(progress.event.to_dict())


await view.export(Path("dist/dashboard"), force=True, progress=report)
```

To write a custom view provider, see [View provider API](provider-api.md).
