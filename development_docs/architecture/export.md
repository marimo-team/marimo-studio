# Export and recorded states

`marimo-studio view export VIEW -o DIR` writes one view as a folder of static
files. With the default `server` host the folder is a
[marimo-export recording](https://github.com/marimo-team/marimo-export/tree/main/protocols/recording)
with the view's page beside it, and the page loads `packages/hosts/src/Snapshot.ts`
to answer its Studio API from the recorded states. With `host = "browser"` in
the workspace configuration the folder runs the notebook in the reader's
browser instead, as [Browser host](browser-host.md) describes.

```console
marimo-studio view export dashboard --target analysis.py -o dist/dashboard
python -m http.server --directory dist/dashboard
```

The page checks the recording's digests with Web Crypto, so open the folder at
`localhost` or over HTTPS.

## Flow

`export_view` in `_delivery/workflow.py` runs the export:

1. Loads the workspace and checks the destination (`_delivery/export.py`).
2. Builds the view for production.
3. For a `browser` host, writes the browser configuration and assets and
   stops.
4. Otherwise reads the view's declared values (`reads_of`), the cells its cell
   hosts show (`cells_of`), and its recording plan, `states.yaml`
   (`_views/plan.py`), then calls `_open_source` in `_composition.py`.
5. `_open_source` attaches to a host on a private copy of the notebook's
   folder and runs the notebook once (`OpenRun`). With `--attach` it attaches
   to the running notebook a `NotebookRef` names and runs nothing. The `Source`
   it yields holds the host, the view's grant, the frame rule of the view's
   `Surface`, and the render service.
6. `record_view` in `_delivery/recording.py` calls marimo-export's `record`
   with one named read per declared value under the value's name, a data
   host's and a display host's reads of one selector apart, as
   [Gateway](gateway.md#grants) names them, the view's rules as the session's
   rules, the ids of the cells its hosts show as `outputs`, and the plan's
   states, widgets, and limits. marimo-export runs the transforms and rules.
   A failed read follows its read problem table: the recording keeps `404`,
   `406`, and `413` and the export warns with `value-unavailable`, and every
   other problem, such as `409 nondeterministic` or a rules source that fails
   to load, fails the export. Each state must finish within
   `--record-timeout` of the previous one. The recorder publishes a verified
   recording into a new directory beside `DIR`.
7. Writes the files the recorded outputs reference at their paths, then the
   view's page, into that directory, and replaces `DIR` with it in one
   rename, restoring the previous folder on failure.

## The view's grant

The recorder is a client of the attached host. `_delivery/view_host.py` puts
the view's grant between them:

| Part          | What it applies                                                                                                                                                      |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ViewHost`    | Serves the recorder event streams alone. Each frame passes `Surface.decide`, the rule the gateway relays the view's streams by. It holds no credential               |
| `ViewWidgets` | Reads widget state with `studio.widget.read` and sets controls with `studio.widget.send`, as the grant allows. Without the read, the recording holds no widget state |
| `ViewValues`  | Gives a failed read Studio's problem type, as the gateway's value reader does. The reads are the view's declared values, and a grant without `values` refuses them   |

A rule that withholds part of a stream or of widget state from a page belongs
in `Surface.decide` and `ViewWidgets.read`, where an export meets it too.

## Export host

## Export host

`_open_source` attaches with a `PrivateCopy`, which starts `marimo edit`
on a private copy of the notebook's folder. The launcher links the copy's
`__marimo__/cache` to the notebook's own cache:

```text
<temporary directory>/
  analysis/
    analysis.py
    __marimo__/
      cache          a link to <notebook's folder>/__marimo__/cache
```

Set `runtime.cache_cells` in the notebook's marimo configuration or pass
`-- --config runtime.cache_cells=true` to `marimo-studio view export`. With
the cache enabled, marimo keys a cell's cache entry by its
code and inputs, a control by its value, and writes the entries of a host on
the copy into the notebook's cache. A state the author or an earlier export
computed restores from the cache. An author session with the cache on
also restores the states the export computed. The copy's host writes its own
`__marimo__/session/`, so the author's session file stays untouched. Leaving
`_open_source` stops the host, then removes the temporary directory on
every exit path.

The export leaves the cell cache to the notebook's configuration because marimo
0.26.0 fails every cell that runs after a restored cell that imported
matplotlib: `_reset_matplotlib_context` in
`marimo/_runtime/runner/hooks_post_execution.py` calls
`marimo._output.mpl.close_figures()`, and a restore never imports that module.
The `states` fixture view of `apps/e2e` trips it on a warm cache. Once marimo
fixes the hook, `_open_source` passes `--config runtime.cache_cells=true` ahead
of the arguments after `--`.

The link is a directory symlink because a `cache.store` given with `--config`
does not make two hosts share entries: with
`cache.store={"type":"file","args":{"save_path":...}}` pointing at the
notebook's cache, a second export recomputed every state. Renders keep the
author's notebook, whose folder selects their tool environment.

### A running notebook

With `--attach`, Studio records the state a running notebook has.
marimo-export refuses what it cannot capture as it is: a run in progress, a
shown cell whose results are outdated, and a referenced file the host does not
serve. marimo serves notebook files to its editor's token, which a discovery
record does not hold. The recording then also holds no widget state. Studio
refuses a notebook without results, a shown or rendered cell that has not run,
a view whose plan sets controls, and a view with renders once the runtime has
ended. Each `ExportError` carries the hint `FRESH`.

The recorder checks the cells and values of the page, so `_check_current` in
`recording.py` holds the cells behind each render to the same rule.

## Recorded states

`states.yaml` beside `view.toml` is a marimo-export recording plan, which
`RecordingPlan.from_file` loads. Studio follows its `default_state`, `states`,
`matrix`, `widgets`, `include_code`, and `limits`, and refuses a plan that
names `ordinary`, `reads`, or `outputs`, which the view's hosts decide, or
`rules`, which `view.toml` lists for the page and its recording alike. The
refusal comes before the plan resolves anything, so a plan that names rules
fails at that key's line whatever the rules list holds. Every build loads
the plan and fails with `prepared-states-invalid` when it cannot.

For each state, marimo-export's recorder sets the controls through
`ViewWidgets`, waits until the notebook settled, and records the notebook
stream up to `ready`, every read with its bytes, the widget state, and the
files the outputs reference. `record_view`'s `extend_state` callback then
settles the view's renders, which it holds with `Renders.acquire`, against the
state's latest executions, reads their files with `Renders.open_file`, and
records them under the extension `org.marimo.studio.renders`: `data` holds
`{"renders": [Render, ...]}` and `media` the bundle files, each named
`<bundle id>/<path>`, which the record's file `url` repeats. The manifest
extension `org.marimo.studio.values` holds `{"names": [...]}`, every value name
the view's grant reads. The recorder restores the notebook's inputs before it
publishes.

## Layout

```text
recording.json                the manifest: provenance, catalog, inputs, states, outputs
states/<sha256>.json          one recorded state
media/<sha256>                read values, referenced files, and rendered files
index.html                    entry document, data-marimo-studio-snapshot="./"
_marimo-studio/assets/        page runtime and marimo's renderer
@file/<size>-<name>           copies of the files outputs reference
public/...
```

marimo's renderer loads an anywidget's module only from a `./@file/` path, so
the export copies each state's `files` to their logical paths, and refuses two
states that hold different bytes at one path.

`packages/hosts/src/Snapshot.ts` opens the recording with marimo-export's
browser reader, which checks each state and media file's size and SHA-256 as
it reads it. The recorded catalog lists no operations, so the snapshot host
lists those it plays back: `studio.value.read` when the default state
holds reads, `studio.widget.read` when it holds widget state, and
`studio.widget.send` when an input is a control. It answers a value read
with `state.read(name, { accept })`, a handle it names for that read of the
loaded state, serves the media route from the recording, and shows render
files as object URLs. A name the values extension lists that the state did
not record answers `404 not-found`, since no variable bound it in that state,
and any other unrecorded name answers `403 forbidden`.
A `set_values` request resolves each control id through the shown state's
`controls`, then switches to the state whose inputs match, and the page
swaps the whole state at once. Other mutations answer
`unsupported-operation`. A notebook stream reads the shown state and
subscribes to switches in one step, so it sends `reset` and the new
snapshot for every switch that commits after it opens.

A switch crosses two awaits: the new state loads, then the page's swap
commits it. `phase` in `Snapshot.open` is the one field that holds where it
stands, `Showing` a state or `Switching` to one, and a switch commits only
while it is still the phase, so a later choice supersedes it. A value read
answers wholly from the state shown when it arrives, its revision and its
bytes alike, though a switch can commit while the read awaits the bytes. The
page then drops the answer, whose revision no longer matches the variable
record of the state it shows, and reads again.

## Tests

| Invariant                                       | Test                                                                 |
| ----------------------------------------------- | -------------------------------------------------------------------- |
| A failed export leaves the previous folder      | `packages/marimo-studio/tests/delivery/test_export.py`               |
| The page lands beside the recording             | `packages/marimo-studio/tests/delivery/test_export.py`               |
| Reads come from the declared values by name     | `packages/marimo-studio/tests/delivery/test_recording.py`            |
| A declared value records its transform's hash   | `packages/marimo-studio/tests/cli/test_export.py`                    |
| `states.yaml` loads as a recording plan         | `packages/marimo-studio/tests/views/test_plan.py`                    |
| Recorded read problems and failing reads        | `packages/marimo-studio/tests/cli/test_export.py`                    |
| An export reads the frames a page receives      | `packages/marimo-studio/tests/delivery/test_view_host.py`            |
| `--attach` records a running notebook unchanged | `packages/marimo-studio/tests/delivery/test_attached_export_live.py` |
| Export end to end on a live host                | `packages/marimo-studio/tests/cli/test_export.py`                    |
| A second export restores states from the cache  | `packages/marimo-studio/tests/cli/test_export.py`                    |
| An export leaves the author's session file      | `packages/marimo-studio/tests/cli/test_export.py`                    |
| Recorded values match with the cell cache off   | `packages/marimo-studio/tests/cli/test_export.py`                    |
| The snapshot host follows marimo-export's cases | `packages/hosts/tests/Snapshot.test.ts`                              |
| Reads answer from the state they arrived in     | `packages/hosts/tests/Snapshot.test.ts`                              |
| A declared unbound value answers not-found      | `packages/hosts/tests/Snapshot.test.ts`                              |
| Declared values and controls share names        | `packages/marimo-studio/tests/cli/test_export.py`                    |
| The snapshot host meets the `Notebook` contract | `packages/notebook/tests/Snapshot.test.ts`                           |
| Exported pages and state swaps in Chromium      | `apps/e2e/tests/export.spec.ts`, `apps/e2e/tests/states.spec.ts`     |
