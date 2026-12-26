# Renders

A provider combines a template with Python values and cell outputs to
generate files for a view. For example, the Typst provider compiles
`main.typ` to PDF. A page displays it with `<marimo-output render="main.typ">`.

Declare the template and its inputs in `ProjectInspection.renders` and
implement `render()`. Studio supplies the data for each call.

A render reads any mix of the view's notebooks, by the
[references](references.md) its source writes. Capturing results is per
notebook and yields data. `combine` in `_renders/capture.py` gives the provider
the captures of every notebook it reads, keyed by reference.

## Owner and lifecycle

`Renders` in `_renders/service.py` belongs to the composition root. It
serves `open`, exports, and `serve`, and is absent when the notebook's host
is `browser`. For each view revision a page follows, it keeps a `Session`
with one `Results` per notebook and one `RenderLoop` per render. A loop
follows its notebooks through a `Group`, so it waits until all of them
settled and renders again when any of its reads changes. The session ends
when the last page stops following that revision. Each reader's `Renders`
publishes to the shared workspace feed, and a page receives only the records
of its own session.

The composition passes `open_source`, which holds the notebook a source
names, from the same pool as the page's requests, so a render and the page's
hosts read one kernel. A session holds only the notebooks its
renders read. A notebook that goes away is
opened again with backoff. Meanwhile its renders keep their files, as the
page's hosts keep their results, and render again once it is back. They report
`render-results-unavailable` with the reason when Studio or the host refuses
the notebook, which is when the page's hosts report it.

Provider tools come from `Views.tools(source)`: the notebook file of the only
source a render reads, or of the default notebook for a render that reads
several. Without one, provider calls find their tools on the
`PATH` of the Studio command. A page
with one source also builds with that notebook's tools.

| Module                 | Role                                                                                                                                                                                                                                           |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `_renders/results.py`  | Follows the notebook stream and tracks when the results a render reads change. Ignores Studio's own runs                                                                                                                                       |
| `_renders/capture.py`  | Reads those results from one notebook through the `ValueReader` with the view's declared values and rules, and cell outputs from the stream. Raises `Unsettled` when the notebook ran again meanwhile. `combine` joins the captures of several |
| `_renders/loop.py`     | Waits, renders, reads. A change during a render cancels it, and the replacement runs to the end                                                                                                                                                |
| `_renders/run.py`      | Runs a provider's `render()` for one set of inputs, and describes the files it made                                                                                                                                                            |
| `_renders/recorded.py` | Captures each recorded state, renders the combinations, and writes the page's index                                                                                                                                                            |
| `_renders/store.py`    | `Bundles`: rendered files stored once by content, within a 2 GiB budget                                                                                                                                                                        |
| `_views/renders.py`    | `run_render`, bundle ids, and the limits: values 8 MiB, media 16 MiB, 300 seconds                                                                                                                                                              |

The provider runs in a thread through `run_provider_operation`. Rendered
bundles are served below `/<view>/_studio/renders/`. A loop whose runtime
ended reports `render-results-unavailable` and keeps its last files.

## Reaching the page

`Renders` publishes a `Rendered` record to the workspace feed. The view
stream at `/<view>/_studio/events` (`_gateway/preview.py`) sends it to the
page as a `render` event, and `packages/presentation/src/renders/` shows the
bundle by media type: PDF pages through pdf.js, an image, or a video. The
`Render` schema is in `packages/protocol/src/Render.ts`.

On a page whose notebooks all run in the browser there is no gateway to
render, and every render element reports `render-results-unavailable`.

## Recorded notebooks

Notebooks are recorded one at a time, each in its own states. Meanwhile
`ReadRecorder` captures what the page's renders read in each state into a
private temporary directory. Once every notebook is recorded, `render_states`
renders each combination of the states a render reads, once per distinct set of
captures, and writes `_studio/renders/index.json` beside the bundles.
`check_combinations` counts the combinations before anything runs, refuses more
than 10,000 for a page, and names the plans to narrow. A captured input never
enters the export, only the files rendered from it.

The page loads the index in `packages/presentation/src/renders/Records.ts` and
shows the record whose states its notebooks show.

`serve` shares recorded sources between readers and gives each reader private
ones. Renders that read recorded sources alone come from the index. For the
rest, the page names the states it shows in its view stream,
`_studio/events?state=<source>:<state>`, and opens it again when they change.
The session combines the captures of those states with the reader's running
notebooks. A state no recording holds answers `404`.

## Tests

| Invariant                                                                         | Test in `packages/marimo-studio/tests/`                                             |
| --------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| A render runs again with each change, keeps its last files when the runtime ends  | `renders/test_loop.py`                                                              |
| Captures refuse moving results                                                    | `renders/test_capture.py`                                                           |
| Sessions per revision                                                             | `renders/test_service.py`                                                           |
| Typst and LaTeX re-render on a live host                                          | `renders/test_live.py`                                                              |
| The view stream carries a render until its PDF is ready, exports keep each render | `gateway/test_renders.py`                                                           |
| A render combines a recorded state with a private notebook                        | `gateway/test_named_source_renders.py`, `apps/e2e/tests/course.spec.ts`             |
| Each combination of recorded states has one entry, within the limit               | `renders/test_recorded.py`                                                          |
| A reader receives only their own renders                                          | `renders/test_service.py`                                                           |
| Render elements in the page                                                       | `packages/presentation/tests/render-host.test.ts`, `apps/e2e/tests/renders.spec.ts` |
