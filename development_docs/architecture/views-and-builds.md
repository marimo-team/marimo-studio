# Views and builds

A view is a project folder with a `view.toml` and source that a view provider
builds into an artifact. Studio owns the workspace configuration, view
projects, provider discovery, builds, publications, the workspace API the
shell uses, and the development loop that rebuilds views while `open` serves
them. None of it needs a running marimo host: notebook structure comes from
saved files.

## The workspace

`StudioWorkspace` (`_workspace/models.py`) is the one model behind every
command, the Python API, the shell, and the dock: sources, views, and a default
view. A `Source` is a notebook file, or a name a running notebook is attached
to, with its `delivery` setting. `attach` names it on a server the
workspace gives an address. `sources` is keyed by name, and
the default notebook's key is `None`. Code that loops over sources serves one
notebook and several alike, and nothing a person writes for one notebook names
a source.

`load_studio` in `_workspace/config.py` is the only loader. `path` is the file
that names the workspace, which every command accepts as its target:

| Configuration                              | `path`        | Default notebook       | Views in         |
| ------------------------------------------ | ------------- | ---------------------- | ---------------- |
| `[tool.marimo-studio]` in a script header  | The notebook  | The notebook           | `studio/<stem>/` |
| `[tool.marimo-studio]` in `pyproject.toml` | The notebook  | `notebook`             | `studio/<stem>/` |
| `studio.toml`                              | `studio.toml` | `notebook`, when given | `views/`         |

The three hold the same keys otherwise, and `[sources.NAME]` adds a notebook in
any of them. A notebook target selects its own configuration, then the nearest
`pyproject.toml` or `studio.toml` at or above its folder that lists it. The dock
follows the same rule, so marimo's editor opens the workspace its notebook
belongs to.

These rules follow from the data:

- The view folders are the catalog. `views`, when the configuration has it, puts
  them in order. Creating, renaming, and removing a view keep that list and
  `default` current in one transaction.
- `title` in `view.toml` names a view, and defaults to one made from its folder. `title`
  in the configuration names the workspace, and gives its pages a navigation
  bar.
- The top level of `view.toml` holds the default notebook's grant, and
  `[sources.NAME]` holds the same keys for another. A name without a prefix
  means the default notebook, so adding or removing a named source changes no
  existing file. A view that grants a source its workspace does not declare
  fails to load.
- A workspace without a default notebook has none for its views either. A view
  that reads one source needs no prefix, and a view that reads several writes
  one on each name.
- `states.yaml` beside `view.toml` plans the default notebook's recording, and
  `states.NAME.yaml` the recording of a named one.
- `runtime = "browser"` runs each source that has a file in a worker of its own.
- A page reaches the default notebook at the view's root, and another below
  `sources/NAME/`.

Studio's own host API relays one marimo host, so `open` serves it for the default
notebook alone.

## Files on disk

```text
analysis.py                                         notebook with [tool.marimo-studio]
studio/analysis/dashboard/view.toml                 view manifest
studio/analysis/dashboard/index.html                view source
studio/analysis/.owners/dashboard.toml              view owner record, generated
__marimo__/studio/analysis/dashboard/.artifacts/    build state, generated
```

`_workspace/locations.py` places the catalog in `studio/<notebook stem>/`
unless `view_root` names another folder, and build state in
`<state root>/<view>/.artifacts/`. `MARIMO_STUDIO_STATE_DIR`, then
`state_dir`, select a state directory with one folder per notebook path
hash.

`ensure_artifact_root` in `_artifacts/store.py` writes a
[`CACHEDIR.TAG`](https://bford.info/cachedir/) into the folder Studio owns,
`__marimo__/studio/` or the notebook's folder in a state directory, beside a
`.gitignore`, so Git and backup tools that honor the tag skip build state.
Saved build state keys on content digests and the generation in `.owners/`,
never on inodes or timestamps, so a restored notebook folder reuses the
builds restored with it. A view restored without its build state reads as
unbuilt until its next build. In a state directory the notebook's folder
follows the notebook path, so a notebook restored to another path builds its
views again.

The configuration (`_workspace/config.py`) accepts `default`, `title`,
`views`, `runtime`, `hosts`, `state_dir`, `view_root`, `attach`, `delivery`, and
`sources`, with `provider_dependencies` in script metadata and `notebook` in
`pyproject.toml` and `studio.toml`. `runtime` is `server` or `browser` and defaults to
`server`. `hosts` gives servers an address, and `attach` names a notebook on one
([Upstream host](upstream-host.md#hosts-a-workspace-names)).

`view.toml` (`_workspace/project_manifest.py`) accepts `schema = 2`, `provider`,
`title`, `options`, `sources`, and the source keys `capabilities`, `cells`,
`values`, and `rules`. `capabilities` lists the words the
[gateway](gateway.md#grants) grants. An empty list makes a read-only view.
`cells` names the cells the page's scripts read, as their notebook names them.
`values` and `rules` declare the named values and representation rules the view
reads (`protocols/studio/values/spec.md`).

## Providers

Providers register under the `marimo_studio.view_provider` entry point
group. `_providers/host/registry.py` keys each by
`<distribution>/<entry point name>`, so `marimo-studio/vanilla` cannot be
claimed by another distribution. `_providers/host/identity.py` defines
provider keys, starter IDs, and the provenance saved with each build.
The built-in providers are `vanilla`, `react`, `svelte`, `notebook-kit`,
`quarto`, `typst`, and `latex` under `_providers/builtin/`. Built-ins run
in process. Third-party providers run each operation in a worker process that
Studio terminates on cancellation. `_processes/cancellation.py` propagates
cancellation from async callers and waits for the provider operation to exit.

The public provider SDK is `marimo_studio.view_providers`: `ViewProvider`,
`RenderProvider`, the records, and helpers. Built-in providers import only
its public names, their own package, and a declared shared library (`_deno`
for React, Svelte, and Notebook Kit, `_typeset` for Typst and LaTeX), which
`packages/marimo-studio/scripts/check_architecture.py` enforces. `view_providers/testing.py`
`check_provider` is the conformance kit for third-party providers. It runs
`inspect()` twice around a tree digest, so inspection must be read-only.

`_providers/host/conformance.py` validates every provider record before
core uses it: paths, limits, document identity, diagnostics, and sites.
`_filesystem/budgets.py` bounds build inputs to 4,096 files, 64 MiB each, and
512 MiB in all, and outputs to 4,096 files, 128 MiB each, and 1 GiB in all.

### Command budgets

`_processes/provider_runner.py` runs a request's commands one at a time
within two budgets: a 600 second download limit for commands a provider marks
with `downloads=True`, and `command_timeout` for every other command. Its
`_state` names the budget of the running command and ends in `exhausted` once
either budget runs out. The runner reports the request's activity to the
`ProviderOperationControl` in `_processes/cancellation.py`, whose `activity`
field moves between `building` and `downloading` and ends in
`downloads-exhausted` or `build-exhausted`. An installed provider's worker
appends each activity to a log beside its response, and the launcher relays
the lines to the control. `_TimeLimit` in `_providers/host/operations/process.py`
keeps the same two budgets for the worker as a whole, each with 10 seconds more,
and charges time to the one the latest line names. So a worker that hangs in the
provider's own code ends within the command budget, although it runs no command
the runner could stop. `observe_provider_activity` hands each operation an
observer: `Development` turns it into the `activity` of a running build
record, and `view build` and `view export` print `provider-downloading`.
`_fail_build` in `_views/build.py` leads a failed build's diagnostics with
`provider-download-limit` or `provider-build-limit` when the control ended
exhausted.

### Provider environments

A Studio command re-enters the environment that owns its target
(`_cli/environment.py`): `uv run` for a uv project or a standalone notebook,
in place for a pixi workspace. A standalone notebook whose metadata has a
`[tool.pixi]` table gets its pixi script environment installed for provider
calls in that command, and `_processes/tools.py` searches its executable
directories before `PATH`, so Tectonic resolves from there
(`_workspace/tools.py`). Deno comes from the `deno` Python package. Quarto
must be on `PATH`. Typst compiles through the `typst` Python package.

## Build and publication

`publish_view` in `_views/build.py`:

1. Checks provider availability and inspects the live project.
2. Copies the declared inputs into a private copy and inspects that copy,
   which is the build authority. A copy that overlaps a write starts over,
   up to five times, and then fails with `project-changing`.
3. Inserts `data-marimo-studio-site` attributes at each projection site
   (`_views/instrumentation.py`) and runs `build()` into staging.
4. Copies the candidate into a directory only Studio writes, validates paths,
   symlinks, budgets, reserved routes, and the entry document, and hashes it.
5. Confirms that the view still has the generation the build started with,
   then publishes.

`_artifacts/publication.py` renames the candidate into
`revisions/<digest>`, takes a lease, prunes, and writes the profile pointer.
The receipt names the private copy's revision, so a publication holds one
state of the project. A change to the live project during the build leaves
that publication whole, and the next build publishes the change. A failed or
cancelled build records its diagnostics and keeps the last publication. Leases (`_artifacts/retention.py`) pin a revision while
a page serves it, so pruning never removes a served revision.

A build holds the view build lock, then the artifact's `.build.lock`. Its
commit takes the view mutation lock, then the artifact's
`.publication.lock`, so source writes stay out of the final identity check.
`_workspace/mutation_lock.py` acquires the workspace catalog lock before any
view lock. Transactions that rewrite the notebook take the notebook write
lock inside the catalog lock. Discovery, hashing, and provider calls run
outside mutation locks and off the event loop.

## Workspace API

The shell reaches the workspace through `/api` on the Studio origin. The
contract is `packages/protocol/src/Workspace.ts` and `protocols/workspace/`.
`_gateway/workspace.py` serves it over the `Workspace` port in
`_workspace_api/port.py`, which `Authoring` (`_workspace_api/authoring.py`)
implements.

| Route                                                                   | Operations                                         |
| ----------------------------------------------------------------------- | -------------------------------------------------- |
| `GET /workspace`, `GET /events`                                         | `workspace.read`, `workspace.events`               |
| `GET /providers`, `GET /starters`, `GET /starters/{starter_id}/preview` | `provider.list`, `starter.list`, `starter.preview` |
| `GET`, `POST /views`                                                    | `view.list`, `view.create`                         |
| `GET`, `PATCH`, `DELETE /views/{view_name}`                             | `view.read`, `view.update`, `view.delete`          |
| `GET /views/{view_name}/documents`, `GET`, `PUT .../documents/{path}`   | `document.list`, `document.read`, `document.write` |
| `POST /views/{view_name}/launches`                                      | `view.launch`                                      |
| `GET /builds`                                                           | `build.list`                                       |

Mutations require `Idempotency-Key` and `If-Match`. A stale precondition
answers `412` with the current record. Receipts dedupe retries for 300
seconds. Document revisions are `sha256:` digests.

`Feed` (`_workspace_api/feed.py`) sends a snapshot, `ready`, then live
changes, with `<epoch>-<sequence>` cursors and a 256-frame buffer per
subscriber. A stale cursor gets `reset`.

## Development loop

`Development` (`_workspace_api/development.py`) keeps a notebook's views
built while `open` serves them. `Watcher` (`_workspace_api/watcher.py`)
shares one file observer per process and signals the loop. The loop polls
each view's `SourceChangeProducer` (`_workspace_api/changes.py`), reloads the
catalog when configuration or view folders change, and builds each view
whose inputs differ from the publication it serves. Builds run one at a
time per view. A change during a build marks the view pending, so a burst of
edits makes one build record, and each build in it publishes the state it
copied. The page advances while edits keep arriving. A publication swaps the
view's lease in one assignment. A failed build keeps the last one, and
`_build_sync` reads the capability words the `view.toml` on disk names, none
when Studio cannot read it. When those words withhold one the publication
grants, the view records them as `named` and publishes its record, and
`Published.named` carries them to the gateway. `served_grant` in
`_delivery/published.py` narrows the publication's grant to them, and
`ViewOrigin._stream_grant` ends each open stream whose grant changed. The next
publication clears `named`. A build that ends with `project-changing` runs
again.

After each build, and after each change the watcher reports, including a
notebook change, the loop resolves the sites the view serves against the
saved notebook and adds each target that no longer resolves to the view's
build record as a warning.

A served entry document carries `data-marimo-studio-revision`
(`_delivery/pages/html.py`). The page follows `/<view>/_studio/events`
(`_gateway/preview.py`) and reloads when the view record names another
revision.

## Notebook structure and validation

`read_notebook_source` in `_notebook/source_reader.py` uses Python's standard
library to parse marimo notebook source. It reads cell configuration from
decorators and analyzes each cell body for definitions and references. View
creation, inspection, and `check` call `inspect_notebook` in
`_notebook/inspection.py` to read the cell inventory.

`_views/project_inspection.py` reads provider project metadata and projection
sites for builds and view inspection. `_views/projections/studio.py`
resolves those sites against the saved notebook. Validation can also use the
sites recorded in a published artifact to check the targets the page serves.

`check --runtime` uses `HostNotebookRunner` (`_notebook/host_runner.py`), built by
`create_notebook_runner`. The runner reads the results of a running host that
serves the notebook when its cells ran in a live runtime, since values are
read from one. Beside such a host, the cells run on a private copy. When no host
serves the notebook, they run on a host started in place, where relative paths
such as `../data` and the project of `uv run marimo` resolve. Its host
record goes to a private state directory (`_undiscovered` in
`_composition.py`), so checks of one notebook never attach to each other.
`_views/validation/` checks the saved notebook and views before running
runtime checks.

The CLI (`_cli/`) and the Python API (`marimo_studio.authoring`,
`open_workspace`) expose the same operations: `check`, `export`, and the `view` group (`list`,
`starters`, `create`, `default`, `rename`, `remove`, `inspect`, `read`, `write`,
`hold`, `release`, `build`). Every command takes `--json`. A command names its
notebook first, as marimo's commands do, then the view.

## Tests

| Invariant                                                       | Test in `packages/marimo-studio/tests/`                                                       |
| --------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| Manifest and configuration shapes                               | `views/test_project_manifest.py`, `views/test_workspace_configuration.py`                     |
| A failed build keeps the last publication                       | `artifacts/test_build_lifecycle.py`                                                           |
| Retention keeps served revisions                                | `artifacts/test_retention.py`                                                                 |
| Candidate output stays contained                                | `artifacts/test_candidate_security.py`                                                        |
| Lock order and notebook locks                                   | `views/test_notebook_lock.py`, `filesystem/test_locks.py`                                     |
| Coalesced rebuilds                                              | `workspace_api/test_development.py`                                                           |
| A notebook change updates the build record's unresolved targets | `workspace_api/test_development.py`                                                           |
| A change during a build publishes, then rebuilds                | `artifacts/test_build_lifecycle.py`, `workspace_api/test_development.py`, `cli/test_serve.py` |
| Feed cursors and `reset`                                        | `workspace_api/test_feed.py`                                                                  |
| Preconditions, receipts, preview reload                         | `gateway/test_workspace.py`                                                                   |
| Every built-in provider passes `check_provider`                 | `providers/test_builtin_contract.py`                                                          |
| Third-party provider isolation                                  | `providers/test_process_isolation.py`                                                         |
| The source reader matches marimo's file format                  | `notebook/test_source_reader.py`                                                              |
| Runtime checks                                                  | `notebook/test_host_runner.py`, `cli/test_runtime_live.py`                                    |
