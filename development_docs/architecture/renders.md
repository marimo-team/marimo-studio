# Renders

A render turns one file of a view project and the notebook's results into
files a page shows, such as `main.typ` compiled to a PDF. A provider declares
renders in `ProjectInspection.renders`, names the values, outputs, and cells
each reads, and implements `render()`. The Typst and LaTeX built-in
providers render. A page shows a render with `<marimo-output render="main.typ">`.

## Owner and lifecycle

`Renders` in `_renders/service.py` belongs to the composition root. It
exists for `open` and `view export`, and is absent when the notebook's host
is `browser`. For each view revision a page follows, it keeps a `Session`
with one `Results` and one `RenderLoop` per render. The session ends when the
last page stops following that revision.

| Module                | Role                                                                                                                                                                                |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `_renders/results.py` | Follows the notebook stream and tracks when the results a render reads change. Ignores Studio's own runs                                                                            |
| `_renders/capture.py` | Reads those results through the `ValueReader` with the view's declared values and rules, and cell outputs from the stream. Raises `Unsettled` when the notebook ran again meanwhile |
| `_renders/loop.py`    | Waits, renders, reads. A change during a render cancels it, and the replacement runs to the end                                                                                     |
| `_renders/store.py`   | `Bundles`: rendered files stored once by content, within a 2 GiB budget                                                                                                             |
| `_views/renders.py`   | `run_render`, bundle ids, and the limits: values 8 MiB, media 16 MiB, 300 seconds                                                                                                   |

The provider runs in a thread through `run_provider_operation`. Rendered
bundles are served below `/<view>/_studio/renders/`. A loop whose runtime
ended reports `render-results-unavailable` and keeps its last files.

## Reaching the page

`Renders` publishes a `Rendered` record to the workspace feed. The view
stream at `/<view>/_studio/events` (`_gateway/preview.py`) sends it to the
page as a `render` event, and `packages/presentation/src/renders/` shows the
bundle by media type: PDF pages through pdf.js, an image, or a video. The
`Render` schema is in `packages/protocol/src/Render.ts`.

On a `browser` host page there is no gateway to render, and every render
host reports `render-results-unavailable`. An export records each render
once per state under the `org.marimo.studio.renders` extension, storing its
bundle files in the recording's `media/<sha256>` directory (see
[Export](export.md#recorded-states)).

## Tests

| Invariant                                                                         | Test in `packages/marimo-studio/tests/`                                             |
| --------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| A render runs again with each change, keeps its last files when the runtime ends  | `renders/test_loop.py`                                                              |
| Captures refuse moving results                                                    | `renders/test_capture.py`                                                           |
| Sessions per revision                                                             | `renders/test_service.py`                                                           |
| Typst and LaTeX re-render on a live host                                          | `renders/test_live.py`                                                              |
| The view stream carries a render until its PDF is ready, exports keep each render | `gateway/test_renders.py`                                                           |
| Render hosts in the page                                                          | `packages/presentation/tests/render-host.test.ts`, `apps/e2e/tests/renders.spec.ts` |
