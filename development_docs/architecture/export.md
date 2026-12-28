# Export and recorded states

`marimo-studio view export VIEW -o DIR` writes one view as a folder of static
files, and without `VIEW` every view of the workspace, each in a folder of its
name. With the default `server` host the folder of a view is a
[marimo-export recording](https://github.com/marimo-team/marimo-export/tree/main/protocols/recording)
with the view's page beside it, and the page loads `packages/hosts/src/Snapshot.ts`
to answer its Studio API from the recorded states. With `host = "browser"` in
the workspace configuration the folder runs the notebook in the reader's
browser instead, as [Browser host](browser-host.md) describes.

```sh
view=dashboard         # View created by marimo-studio demo
target=analysis.py     # Notebook that supplies the results
output=dist/dashboard  # Folder to publish

marimo-studio view export "$view" \
  --target "$target" \
  --output "$output"

python -m http.server \
  --directory "$output" \
  --bind 127.0.0.1  # Preview on this machine
```

The page checks the recording's digests with Web Crypto, so open the folder at
`localhost` or over HTTPS.

## Flow

`export_views` in `_composition.py` opens notebooks, and `export_views` in
`_delivery/workflow.py` records and writes. One view and every view of the
workspace take the same path:

1. Loads the workspace, picks the views, and settles each notebook they read: a
   running one `--attach` names, or its file. A notebook that runs in the page
   takes no part until step 7.
2. Checks the destination (`_delivery/export.py`) and loads the recording plan
   each view has for each notebook (`_views/plan.py`): `states.yaml`, or
   `states.NAME.yaml` for a named one.
3. Attaches to the running notebooks, which fails before a build when one is
   gone, and builds the views for production.
4. Reads the values (`reads_of`) and cells (`cells_of`) each view declares, and
   counts the combinations of states its renders read.
5. Opens each notebook the first time a view records it. `_recording_source`
   runs a file once (`OpenRun`) on a private copy, and leaves a running notebook
   as it is. The `Source` a recording takes holds the host, the view's grant for
   that notebook, the frame rule of the view's `Surface`, and the render
   service.
6. `record_source` in `_delivery/recording.py` calls marimo-export's `record`
   with one named read per declared value under the value's name, a data
   host's and a display host's reads of one selector apart, as
   [Gateway](gateway.md#grants) names them, the view's rules as the session's
   rules, the ids of the cells its hosts show as `outputs`, and the plan's
   states, widgets, and limits. marimo-export runs the transforms and rules.
   A failed read follows its read problem table: the recording keeps `404`,
   `406`, and `413` and the export warns with `value-unavailable`, and every
   other problem, such as `409 nondeterministic` or a rules source that fails
   to load, fails the export. Each state must finish within
   `--record-timeout` of the previous one. Once the notebooks of a view are
   recorded, [its renders are made](renders.md#recorded-notebooks).
7. Writes the recordings, the files they reference at their paths, the pages,
   and the browser configuration of each notebook that runs in the page into a
   new folder beside `DIR`, and replaces `DIR` with it in one rename, restoring
   the previous folder on failure.

## The view's grant

The recorder is a client of the attached host. `_delivery/view_host.py` puts
the view's grant between them:

| Part          | What it applies                                                                                                                                                                                                                                                                           |
| ------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ViewHost`    | Serves the recorder event streams alone. Each frame passes `Surface.decide`, the rule the gateway relays the view's streams by. It holds no credential                                                                                                                                    |
| `ViewWidgets` | Reads widget state with `studio.widget.read` and sets controls with `studio.widget.send`, as the grant allows. Without the read, the recording holds no widget state. Of the widget models it returns those the page's cells and displayed values name, and the models these name in turn |
| `ViewValues`  | Gives a failed read Studio's problem type, as the gateway's value reader does. The reads are the view's declared values, and a grant without `values` refuses them                                                                                                                        |

A rule that withholds part of a stream or of widget state from a page belongs
in `Surface.decide` and `ViewWidgets.read`, where an export meets it too.

Anyone who opens the page can read its recordings, so `published` in
`view_host.py` also withholds what no page shows: input prompts, variable
previews, the app's configuration, tracebacks a cell printed, and the messages
of failed runs. The exception of a failed cell stays in the default notebook's
recording, where its host shows it. A named notebook's page says that the cell
failed. `serve` records its `delivery = "recorded"` sources by the same rule.

`ViewWidgets` leaves out the model of a widget the page does not show, for the
view's own notebook and an added one alike. A page that picks its cells while
it runs gets every model of its own notebook, since the recorder cannot tell
which it will show.

## Several notebooks

A view keeps what it holds of its default notebook at its root and of a named
one below `sources/NAME/`, where a served view answers for them. Each has a
recording of its own, or runs in a worker of its own when the workspace's
`host` is `browser` and the notebook has a file. A named notebook without a file
is recorded beside them.

## Export host

`_recording_source` attaches with a `PrivateCopy`, which starts `marimo edit`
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
the export stops the host, then removes the temporary directory on every exit
path.

The export leaves the cell cache to the notebook's configuration because marimo
0.26.0 fails every cell that runs after a restored cell that imported
matplotlib: `_reset_matplotlib_context` in
`marimo/_runtime/runner/hooks_post_execution.py` calls
`marimo._output.mpl.close_figures()`, and a restore never imports that module.
The `states` fixture view of `apps/e2e` trips it on a warm cache. Once marimo
fixes the hook, `_recording_source` passes `--config runtime.cache_cells=true` ahead
of the arguments after `--`.

The link is a directory symlink because a `cache.store` given with `--config`
does not make two hosts share entries: with
`cache.store={"type":"file","args":{"save_path":...}}` pointing at the
notebook's cache, a second export recomputed every state. Renders keep the
author's notebook, whose folder selects their tool environment.

### A running notebook

With `--attach`, Studio records the state a running notebook has. marimo-export
refuses what it cannot capture as it is: a run in progress, a shown cell whose results are outdated, and a referenced file
the host does not serve. marimo serves notebook files to its editor's token,
which a discovery record does not hold. The recording then also holds no widget
state. Studio refuses a notebook without results, a shown or rendered cell that
has not run, a view whose plan sets controls, and a view with renders once the
runtime has ended. Each `ExportError` carries the hint in `Source.fresh`, which
says how to record a fresh run and is empty for a notebook Studio ran.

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
files the outputs reference. `record_source`'s `extend_state` callback captures
what the view's renders read in that state, and
[the renders are made](renders.md#recorded-notebooks) once every notebook is
recorded. The manifest
extension `org.marimo.studio.values` holds `{"names": [...]}`, every value name
the view's grant reads. The recorder restores the notebook's inputs before it
publishes.

## Layout

```text
recording.json                the manifest: provenance, catalog, inputs, states, outputs
states/<sha256>.json          one recorded state
media/<sha256>                read values and referenced files
index.html                    entry document, whose sources attribute names the recording
_studio/renders/              rendered files by bundle id, and index.json
_marimo-studio/assets/        page runtime and marimo's renderer
@file/<size>-<name>           copies of the files outputs reference
public/...
sources/NAME/                 the recording of each named notebook
```

An export of every view writes this layout below each view's name, with one
`_marimo-studio/` at the root. Beside the assets it holds `provenance.json`
(`_delivery/provenance.py`): the default view, the hash of each notebook file,
and the build, recordings, and plans of each view. The export stops when a
notebook or a plan it names changed before the folder was complete.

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
loaded state, and serves the media route from the recording. A name the values extension lists that the state did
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
| Provenance, and sources that change meanwhile   | `packages/marimo-studio/tests/delivery/test_every_view.py`           |
| A page reads two notebooks, recorded or run     | `packages/marimo-studio/tests/test_added_notebook.py`                |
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
