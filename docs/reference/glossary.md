---
title: Glossary
description: Definitions of the terms marimo Studio's documentation uses across notebooks, results, views, the host protocol, the Studio shell, builds, exports, and view providers.
---

# Glossary

Hover over a linked term or focus it with the keyboard to read its definition
while you work.

## Notebook and protocol

### Notebook {#notebook}

The Python file where you write cells. In the host protocol, a notebook includes the [document](#document) and the results marimo keeps when the [kernel](#kernel) restarts.

### Document {#document}

The notebook's editable Python source, organized into ordered [cells](#cell), each with its own code, settings, and [etag](#etag).

### Cell {#cell}

A block of Python code in a notebook. In the saved file, a named cell is a function such as `def region_control(mo):`. Use `region_control` in `<marimo-cell>` to display its output. Functions named `_` represent unnamed cells.

### Kernel {#kernel}

The Python environment that runs your cells and holds the variables they define. A live view can read those variables through the marimo host, subject to the view’s [grant](#grant).

### Runtime {#runtime}

The host protocol's record of the [kernel](#kernel) of a notebook and its status. A notebook has at most one.

### Run {#run}

One round of cell evaluations in the kernel, triggered by a request or a change to a control.
If evaluating one cell triggers dependent cells, each evaluation has its own [execution](#execution) inside the same run.

### Execution {#execution}

One attempt to evaluate a cell or scratch code inside a [run](#run).
A cell execution owns the [output](#output), console entries, input prompts, and bound variables it produced.

### Control {#control}

An interactive marimo UI element that a cell creates with `mo.ui`, such as `mo.ui.slider` or `mo.ui.dropdown`.
In a live view, changing one reruns cells and requires the `controls` [capability](#capability). In a recorded export, it selects a [recorded state](#recorded-state).

### marimo host {#marimo-host}

A program that serves notebooks over marimo's [host protocol](#host-protocol), such as `marimo edit`.
[`marimo-studio open`](cli.md#open) uses the one that has your notebook open or starts one, and [`marimo-studio serve`](cli.md#serve) starts one for each reader.

### Client {#client}

A program that connects to a host over the [host protocol](#host-protocol) to read a notebook, follow an [event stream](#event-stream), and request [operations](#operation).

### Host protocol {#host-protocol}

marimo's HTTP and [server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events) contract between a host and its clients. See [The host protocol and Studio](../concepts/host-protocol.md).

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

A server-sent events (SSE) stream of [records](#record), for every notebook of a host or for one notebook.

### Snapshot {#snapshot}

The initial set of current [records](#record) a host sends when a client opens an [event stream](#event-stream), ending with a [`ready`](#ready) event.

### Ready {#ready}

The `ready` event marking the end of an initial [snapshot](#snapshot) on an [event stream](#event-stream) and carrying the client's first [cursor](#cursor).

### Cursor {#cursor}

An opaque event ID marking a position on an [event stream](#event-stream).
To resume after a disconnect, a client sends its last cursor in `Last-Event-ID`, or reads a fresh [snapshot](#snapshot) if the host answers with `reset`.

### Host record {#host-record}

The private file in which a marimo host, or Studio, keeps its URL and bearer token so local clients can connect, as [Studio API](studio-api.md#the-host-protocol) describes.

### Gateway {#gateway}

The part of Studio that checks requests between a page and marimo. It limits what a page can discover, call, and read to its view's [grant](#grant).

### Experimental operation {#experimental-operation}

An operation Studio adds to the host protocol for values, widgets, or Lens, defined in [Studio API](studio-api.md#experimental-operations).

## Results

### Result {#result}

A cell’s output, the rendered form of a variable, or data you read from a variable. An [element](#element) shows one on a page.

### Output {#output}

What marimo displays when a cell runs. Use `<marimo-cell>` for the full cell output or `<marimo-output value="...">` to render a single Python variable.

### Value {#value}

Data you read from a Python variable, such as a number, a dictionary field, or a table. Use [`mo-value`](projections.md#value-codecs) or `notebook.value()` to read it as JSON or Apache Arrow.

### Declared value {#declared-value}

A `[values.NAME]` entry in [`view.toml`](configuration.md#values-name) that gives a Python variable, or what a transform makes of it, a name your view can read.

### Reference {#reference}

The text that names a result, such as `total`: a cell's name, a [selector](#selector), or the name of a [declared value](#declared-value). For another notebook, its name and a colon come first, as in `lab:total`.

### Selector {#selector}

A Python variable or a part of it, written as `summary` or `summary.total`. Combine `.name`, `[index]`, and `["key"]` steps as [Selectors](projections.md#selectors) defines.

### Target {#target}

What a [reference](#reference) names: the cell or value that an [element](#element) or a [render](#render) shows.

## Views and grants

### View {#view}

A page, slide deck, or document you build from cell outputs and Python variables. Each view has its own [project folder](#view-project), permissions, and URL.

### View project {#view-project}

The folder of source files for one view beside the notebook, such as `studio/analysis/dashboard/`, containing its [`view.toml`](configuration.md#view-toml).

### Views folder {#views-folder}

The directory that holds a notebook's view projects, `studio/<notebook-stem>/` by default or the `view_root` set in [Configuration](configuration.md#tool-marimo-studio).

### `view.toml` {#view-toml}

The file in each view project that names its [view provider](#view-provider), [capabilities](#capability), provider options, and [declared values](#declared-value), specified in [Configuration](configuration.md#view-toml).

### Capability {#capability}

A word in `view.toml` (`values`, `controls`, `run`, `edit`, `execute`, or `code`) that says what a view's page may do or receive. See [Grants and capabilities](../concepts/grants-and-capabilities.md#available-capabilities).

### Grant {#grant}

A view's [capabilities](#capability) and the cells and values it declares. Studio checks every request of the page against it.

### Format {#format}

The kind of source a view project holds, such as plain HTML, React, Svelte, Reveal.js, Observable Notebook Kit, Quarto, Typst, or LaTeX, compared in [Choose a format](../guide/formats.md).

### Starter {#starter}

The initial files and default capabilities a view provider writes when creating a view, such as `marimo-studio/react:reveal`, listed by [`marimo-studio view starters`](cli.md#view-starters).

### View provider {#view-provider}

A Python package registered under the `marimo_studio.view_provider` entry point that inspects view projects of one format, builds their pages, and optionally renders files, defined in the [View provider API](provider-api.md).

### Provider key {#provider-key}

A view provider's distribution name and entry-point registration name joined by a slash, such as `marimo-studio/react`, listed in [Built-in view providers](built-in-providers.md).

## Pages

### Page {#page}

The HTML document and assets Studio serves at `/<view>/` or writes to an export folder. See [Display outputs and variables](../guide/view-pages.md).

### Element {#element}

An HTML element that shows a cell’s output, a Python variable, or a rendered file: `<marimo-cell>`, `<marimo-output>`, or any element with `mo-value`. See [Elements, states, and events](projections.md).

### App shell {#app-shell}

The one element with `id="app-shell"` in a page. Every [element](#element) that shows a result sits inside it.

### Render {#render}

A file a view provider generates using cell outputs or Python variables, such as a PDF report. In a live view, Studio regenerates it when an input changes.

### Render region {#render-region}

A rectangle on a rendered file, such as a figure on a PDF page or a video frame range, linked to the variables or cells it shows and its source line in [View provider API](provider-api.md#locate-parts-of-rendered-files).

## Authoring and Lens

### Studio shell {#studio-shell}

The web app that [`marimo-studio open`](cli.md#open) opens, with Preview, Code, the Notebook pane, and Results. See [Work in Studio](../guide/work-in-studio.md).

### Preview {#preview}

The pane that shows a view's page and follows its builds.

### Code {#source}

The pane that lists and edits a view's files.

### Notebook pane {#notebook-pane}

The pane that holds the editor of a marimo Studio started. It shares the kernel with your views.

### Dock {#dock}

Studio beside marimo's editor, inside `marimo edit`. See [Studio inside `marimo edit`](../guide/work-in-studio.md#studio-inside-marimo-edit).

### Lens {#lens}

A [selection tool](https://github.com/marimo-team/marimo-lens) for showing a coding agent a part of a view and what produced it. See [Select results with Lens](../guide/lens.md).

## Building and shipping

### Build {#build}

One run of a view provider that turns a view's files into a page. `open` builds when you save, and [`view build`](cli.md#view-build) builds once.

### Build input {#build-input}

A file of a view that its builds read. Saving one starts a build. The [view provider](provider-api.md#inspect-the-project) lists them.

### Source document {#source-document}

A UTF-8 text file of a view that Code lists as editable or read-only.

### Revision {#revision}

The content identity of a built page or of a file, such as `sha256:fdb6...`.

### Publication hold {#publication-hold}

A timed lock taken with [`view hold`](cli.md#view-hold) that keeps a view's published revision unchanged while source files are edited, until released with `view release` or expired.

### Export {#export}

A folder of static files that [`export`](cli.md#export) writes. It holds a [recording](#recording), or the notebook to run in the reader's browser.

### Recording {#recording}

The results saved in an export: the outputs, values, and rendered files of each [recorded state](#recorded-state).

### Recorded state {#recorded-state}

The results of one combination of control settings. [`states.yaml`](configuration.md#states-yaml) lists the combinations.

### Reader {#reader}

A person who uses a view you [serve](cli.md#serve) or [export](cli.md#export).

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

The name of the cell a starter shows with `<marimo-cell>`, passed as [`StarterCellTarget`](provider-api.md#starter-records).

### Projection site {#projection-site}

The source location, kind, byte offset, and targets of one element in a view, reported as a [`ProjectionSite`](provider-api.md#report-projection-sites).

### Build copy {#build-copy}

A private copy of a view's build inputs that [`build()`](provider-api.md#build-browser-files) works on. Each element carries a `data-marimo-studio-site` attribute.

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

### Render element {#render-element}

A `<marimo-output render="...">` element, which shows the files of a [render](#render). See [Rendered files](projections.md#rendered-files).

### Accept list {#accept-list}

The ordered list of media types that an element, declared value, or render accepts, used in [`view.toml`](configuration.md#values-name) and [`RenderOutput.accept`](provider-api.md#inspection-records).

### Diagnostic {#diagnostic}

A structured warning or error in a view project with a code, message, hint, and optional source location, listed in [Errors and JSON](errors-and-json.md#build-diagnostics).
