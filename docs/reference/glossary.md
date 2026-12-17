---
title: Glossary
description: Definitions of the terms marimo Studio's documentation uses across notebooks, results, views, the host protocol, the Studio shell, builds, exports, and view providers.
---

# Glossary

Hover over a linked term or focus it with the keyboard to read its definition
while you work.

## Notebook and protocol

### Notebook {#notebook}

The Python file where you write cells. In the host protocol, a notebook includes the [document](#document) and the results the host retains across [kernel](#kernel) restarts.
Use [`notebook inspect`](cli.md#notebook-inspect) to list the cells in the saved file.

### Document {#document}

The notebook's editable Python source, organized into ordered [cells](#cell), each with its own code, settings, and [etag](#etag).

### Cell {#cell}

A block of Python code in a notebook. In the saved file, a named cell is a function such as `def region_control(mo):`. Use `region_control` in `<marimo-cell>` to display its output. Functions named `_` represent unnamed cells.

### Kernel {#kernel}

The Python environment that runs your cells and holds the variables they define. A live view can read those variables through the marimo host, subject to the view’s [grant](#grant).

### Runtime {#runtime}

The host protocol’s record of the [kernel](#kernel) attached to a notebook and its status. A notebook can have at most one active runtime. The host can retain cell outputs after the kernel stops.

### Run {#run}

One round of cell evaluations in the kernel, triggered by a request or a change to a control.
If evaluating one cell triggers dependent cells, each evaluation has its own [execution](#execution) inside the same run.

### Execution {#execution}

One attempt to evaluate a cell or scratch code inside a [run](#run).
A cell execution owns the [output](#output), console entries, input prompts, and bound variables it produced.

### Control {#control}

An interactive marimo UI element that a cell creates with `mo.ui`, such as `mo.ui.slider` or `mo.ui.dropdown`.
In a live view, changing a control triggers a run and requires the `controls` [capability](../concepts/grants-and-capabilities.md). In a recorded export, a control selects a saved state.

### marimo host {#marimo-host}

A `marimo edit` server that owns a notebook's shared state and serves marimo's [host protocol](#host-protocol) at `/api/marimo/v1`.
[`marimo-studio open`](cli.md#open) attaches to a running host or starts one, and [`marimo-studio serve`](cli.md#serve) starts one per reader.

### Client {#client}

A program that connects to a host over the [host protocol](#host-protocol) to read notebook state, follow an [event stream](#event-stream), and request [operations](#operation).
Studio acts as a client of the marimo host and as a host for each view page.

### Host protocol {#host-protocol}

marimo's HTTP and [server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events) contract at `/api/marimo/v1` between a host and its clients.
Studio limits each view to the operations its grant allows. See [The host protocol and Studio](../concepts/host-protocol.md) and [Studio API](studio-api.md#the-host-protocol).

### Operation {#operation}

A named action a client can request over HTTP, such as `runtime.run`, `notebook.edit`, or `studio.value.read`.
Each `host` and `notebook` record lists the operations the client may request in its `operations` array.

### Etag {#etag}

An opaque token identifying the current contents of a [document](#document) or [cell](#cell).
A host rejects an edit carrying a stale etag so concurrent changes never overwrite each other.

### Record {#record}

An immutable description of one notebook object at a point in time, published on an [event stream](#event-stream).
When a cell changes, the host sends a replacement record with the same ID, and clients replace their local copy.

### Event stream {#event-stream}

A server-sent events (SSE) stream carrying [records](#record) for a host catalog (`GET /events`) or one notebook (`GET /notebooks/{notebook_id}/events`).
Studio's gateway forwards, rewrites one for one, or drops each frame without inserting or reordering events.

### Snapshot {#snapshot}

The initial set of current [records](#record) a host sends when a client opens an [event stream](#event-stream), ending with a [`ready`](#ready) event.

### Ready {#ready}

The `ready` event marking the end of an initial [snapshot](#snapshot) on an [event stream](#event-stream) and carrying the client's first [cursor](#cursor).

### Cursor {#cursor}

An opaque event ID marking a position on an [event stream](#event-stream).
To resume after a disconnect, a client sends its last cursor in `Last-Event-ID`, or reads a fresh [snapshot](#snapshot) if the host answers with `reset`.

### Host record {#host-record}

The discovery file a marimo host or Studio writes under `~/.local/state/marimo/hosts-v1/` with its URL and bearer token so local clients can connect, as [Studio API](studio-api.md#the-host-protocol) describes.

### Gateway {#gateway}

The part of Studio that checks requests between a view and the marimo host. It limits the operations a view can discover and call, and filters events while preserving their order and cursors.

### Experimental operation {#experimental-operation}

An operation in the Values, Widgets, or Lens experimental feature (`studio.value.read`, `studio.widget.send`, `studio.widget.read`, or `studio.lens.read`), defined in [Studio API](studio-api.md#experimental-operations).
Studio forwards each operation when the marimo host offers it, emulates it when possible, and leaves it out otherwise.

## Results

### Result {#result}

A cell’s output, the rendered form of a variable, or data you read from a variable. Choose a [page element](projections.md) according to what you want to show.

### Output {#output}

What marimo displays when a cell runs. Use `<marimo-cell>` for the full cell output or `<marimo-output value="...">` to render a single Python variable.

### Value {#value}

Data you read from a Python variable, such as a number, a dictionary field, or a table. Use [`mo-value`](projections.md#value-codecs) or `notebook.value()` to read it as JSON or Apache Arrow.

### Declared value {#declared-value}

A `[values.NAME]` entry in [`view.toml`](configuration.md#view-toml) that gives your view a name for a Python variable with an optional [RFC 6901 JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901), transform, and accepted media types.

### Selector {#selector}

A reference to a Python variable or part of it, such as `summary.total`. Combine `.name`, `[index]`, or `["key"]` steps as defined in [Hosts, states, and events](projections.md#selectors).

### Target {#target}

The reference a host or render uses to look up its input, such as a cell name, a [declared value](#declared-value) name, or a [selector](#selector), resolved by [Hosts, states, and events](projections.md#value-names).

## Views and grants

### View {#view}

A page, slide deck, or document you build from cell outputs and Python variables. Each view has its own [project folder](#view-project), permissions, and URL.

### Site {#site}

A collection of views that share navigation and draw on the notebooks named in [`studio.toml`](configuration.md#site). Each page has its own view project.

### Notebook source {#notebook-source}

The name a [site](#site) gives a notebook, such as `lab`. A page uses that name to select its results and request permissions. The same page can use a live kernel for one source and recorded results for another. See [Combine notebooks in a site](../guide/sites.md).

### View project {#view-project}

The folder of source files for one view beside the notebook, such as `studio/analysis/dashboard/`, containing its [`view.toml`](configuration.md#view-toml).

### Views folder {#views-folder}

The directory that holds a notebook's view projects, `studio/<notebook-stem>/` by default or the `view_root` set in [Configuration](configuration.md#tool-marimo-studio).

### `view.toml` {#view-toml}

The schema 2 manifest in each view project that names its [view provider](#view-provider), [capabilities](#capability), provider options, [declared values](#declared-value), and value rules, specified in [Configuration](configuration.md#view-toml).

### Capability {#capability}

A word in `view.toml` (`values`, `controls`, `run`, `edit`, or `execute`) that grants a view's page a set of host protocol operations, mapped in [Grants and capabilities](../concepts/grants-and-capabilities.md).

### Grant {#grant}

The host protocol operations a view's capabilities allow and the values its `view.toml` and page hosts declare.
The gateway checks every request against the view's grant as specified in [Studio API](studio-api.md#the-host-protocol).

### Format {#format}

The kind of source a view project holds, such as plain HTML, React, Svelte, Reveal.js, Observable Notebook Kit, Quarto, Typst, or LaTeX, compared in [Choose a format](../guide/formats.md).

### Starter {#starter}

The initial files and default capabilities a view provider writes when creating a view, such as `marimo-studio/react:reveal`, listed by [`marimo-studio starters`](cli.md#starters).

### View provider {#view-provider}

A Python package registered under the `marimo_studio.view_provider` entry point that inspects view projects of one format, builds their pages, and optionally renders files, defined in the [View provider API](provider-api.md).

### Provider key {#provider-key}

A view provider's distribution name and entry-point registration name joined by a slash, such as `marimo-studio/react`, listed in [Built-in view providers](built-in-providers.md).

## Pages and hosts

### Page {#page}

The HTML document and assets Studio serves at `/<view>/` or writes to an export folder. See [Display outputs and variables](../guide/view-pages.md).

### Host {#host}

An HTML element that displays a cell’s output, a Python variable, or a rendered file. Use `<marimo-cell>`, `<marimo-output>`, any element with `mo-value`, or a render host, specified in [Hosts, states, and events](projections.md).

### App shell {#app-shell}

The single element with `id="app-shell"` in a built page that holds its hosts, verified during every [view build](provider-api.md#build-browser-files).

### Render {#render}

A file a view provider generates using cell outputs or Python variables, such as a PDF report. In a live view, Studio regenerates it when an input changes.

### Render region {#render-region}

A rectangle on a rendered file, such as a figure on a PDF page or a video frame range, linked to the variables or cells it shows and its source line in [View provider API](provider-api.md#locate-parts-of-rendered-files).

### Result host {#result-host}

The source of a page’s data. A live view uses `server` (a marimo host behind Studio) or `browser` ([Pyodide](https://pyodide.org/) in the reader's browser), and a recorded export uses `snapshot`. See [Configuration](configuration.md#tool-marimo-studio).

## Authoring and Lens

### Studio shell {#studio-shell}

The authoring web app served by [`marimo-studio open`](cli.md#open) with Preview, Code, the Notebook pane, and Sources, covered in [Work in the Studio shell](../guide/work-in-studio.md).

### Preview {#preview}

The pane of the [Studio shell](../guide/work-in-studio.md) that displays a view's published page and updates when new revisions publish.

### Sources {#sources}

The [sheet](../guide/work-in-studio.md#inspect-notebook-results) listing each notebook’s variables, named cells, and latest previews.

### Code {#source}

The pane of the [Studio shell](../guide/work-in-studio.md) that lists and edits a view project's source documents alongside build diagnostics.

### Notebook pane {#notebook-pane}

The pane of the [Studio shell](../guide/work-in-studio.md) that embeds the marimo editor of a marimo host Studio started, sharing the kernel with server-backed views.

### Dock {#dock}

Studio running inside `marimo edit` through marimo's server entry points so you can open views and [work in Studio](../guide/work-in-studio.md) beside marimo's editor without a separate command.

### Lens {#lens}

A [selection tool](https://github.com/marimo-team/marimo-lens) for sharing part of a view and its source with a coding agent. When you select a result, Lens includes the cells and control settings that produced it.
Under `marimo-studio open`, Studio mounts the notebook's Lens dock on view pages that grant `controls`.

## Building and shipping

### Build {#build}

One run of a view provider that turns a view project's build inputs into a page, triggered on file save during `open` or explicitly by [`view build`](cli.md#view-build).

### Build input {#build-input}

A file of a view project that a build reads, declared by the view's provider in [View provider API](provider-api.md#inspect-the-project).
Saving a build input starts a new build.

### Source document {#source-document}

A UTF-8 text file of a view project that the Code pane lists as editable or read-only, read and written through [`view read`](cli.md#view-read) and [`view write`](cli.md#view-write).

### Revision {#revision}

The content identity of a published page or source document, such as `sha256:fdb6...`, reported by [`view inspect`](cli.md#view-inspect).
A standalone view page reloads when its view publishes a new revision.

### Publication hold {#publication-hold}

A timed lock taken with [`view hold`](cli.md#view-hold) that keeps a view's published revision unchanged while source files are edited, until released with `view release` or expired.

### Export {#export}

A folder of static files that [`view export`](cli.md#view-export) writes for publication. It includes either recorded states or the notebook source and a Python runtime for the browser.

### Recorded state {#recorded-state}

The cell outputs, variable values, and rendered files saved for one combination of control settings. Specify the combinations in [`states.yaml`](configuration.md#states-yaml).

### Reader {#reader}

A person who uses a view delivered by [`marimo-studio serve`](cli.md#serve) or [`marimo-studio view export`](cli.md#view-export).
Under `serve`, each reader gets an isolated marimo host process.

## View provider API

These terms appear in the [View provider API](provider-api.md) and [Add a view provider](../guide/view-providers.md).

### Starter key {#starter-key}

A starter's local name within its provider, such as `default` or `reveal`, stored in [`ProviderStarter.key`](provider-api.md#provider-records).

### Starter ID {#starter-id}

A provider key and starter key joined by a colon, such as `marimo-studio/react:reveal`, passed to [`view create --starter`](cli.md#view-create).

### Provider options {#provider-options}

The `[options]` table in [`view.toml`](configuration.md#view-toml).
A provider declares the option names it reads in `ProviderInfo.options`, and Studio rejects unknown options.

### Cell target {#cell-target}

The name of the cell a starter displays in a `<marimo-cell>` host, passed through [`StarterCellTarget`](provider-api.md#starter-records).

### Projection site {#projection-site}

The source location, kind, byte offset, and targets of one host in a view project, reported as a [`ProjectionSite`](provider-api.md#report-projection-sites).

### Build snapshot {#build-snapshot}

A private copy of a view project's build inputs passed to [`build()`](provider-api.md#build-browser-files) with a `data-marimo-studio-site` attribute inserted on each host.

### Render template {#render-template}

The private files a build writes beneath [`BuildRequest.template_root`](provider-api.md#requests-and-results) that each subsequent `render()` starts from.

### Render value {#render-value}

A Python value supplied to `render()` as JSON, declared as a [`RenderValue`](provider-api.md#inspection-records).

### Render output {#render-output}

A Python variable, such as a figure, converted to the first supported media type in your accept list. Declare it as a [`RenderOutput`](provider-api.md#inspection-records).

### Render cell {#render-cell}

A named cell whose output Studio supplies to `render()` as media, declared as a [`RenderCell`](provider-api.md#inspection-records).

### Rendered files {#rendered-files}

The files returned by one `render()` call in [`RenderResult`](provider-api.md#requests-and-results), including a main file and an optional preview file.

### Render host {#render-host}

A `<marimo-output render="...">` element on a page that displays a render's files, specified in [Hosts, states, and events](projections.md#attributes).

### Accept list {#accept-list}

The ordered list of media types that a host, declared value, or render accepts, used in [`view.toml`](configuration.md#view-toml) and [`RenderOutput.accept`](provider-api.md#inspection-records).

### Diagnostic {#diagnostic}

A structured warning or error in a view project with a code, message, hint, and optional source location, listed in [Errors and JSON](errors-and-json.md#build-diagnostics).
