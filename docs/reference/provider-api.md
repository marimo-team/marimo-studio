---
title: View provider API
description: Register a view provider that creates, inspects, builds, and renders view projects.
---

# View provider API

Implement a [view provider](glossary.md#view-provider) in Python to add a
format to Studio. Use `marimo_studio.view_providers` to create project files,
inspect the source, build the page, and optionally render documents.
Studio handles publication and access. The marimo kernel runs your Python
cells. See [Add a view provider](../guide/view-providers.md) for a working example.

::: warning View providers are trusted code
Studio limits how long a provider runs and how much output it writes.
Its child process has your filesystem permissions, environment variables,
and network access. Review the package and its dependencies before
installing it in an environment with credentials or private source code.
:::

## Terms

Each term is defined in the [glossary](glossary.md) and maps to these API
records and fields:

| Term                                             | In the API                     |
| ------------------------------------------------ | ------------------------------ |
| [View project](glossary.md#view-project)         | `ViewProject`                  |
| [`view.toml`](glossary.md#view-toml)             | `ViewProject.manifest`         |
| [Provider key](glossary.md#provider-key)         | `ViewProject.provider`         |
| [Provider options](glossary.md#provider-options) | `ViewProject.options`          |
| [Starter](glossary.md#starter)                   | `ProviderStarter`              |
| [Starter key](glossary.md#starter-key)           | `ProviderStarter.key`          |
| [Starter ID](glossary.md#starter-id)             | `CheckedView.starter`          |
| [Cell target](glossary.md#cell-target)           | `StarterCellTarget`            |
| [Source document](glossary.md#source-document)   | `SourceDocument`               |
| [Build input](glossary.md#build-input)           | `BuildInput`                   |
| [Element](glossary.md#element)                   | Reported as a `ProjectionSite` |
| [Projection site](glossary.md#projection-site)   | `ProjectionSite`               |
| [Target](glossary.md#target)                     | `ProjectionSite.targets`       |
| [Build copy](glossary.md#build-copy)             | `BuildRequest.project`         |
| [Page](glossary.md#page)                         | `BuildResult.document`         |
| [Render](glossary.md#render)                     | `Render`                       |
| [Render template](glossary.md#render-template)   | `BuildRequest.template_root`   |
| [Render value](glossary.md#render-value)         | `RenderValue`                  |
| [Render output](glossary.md#render-output)       | `RenderOutput`                 |
| [Render cell](glossary.md#render-cell)           | `RenderCell`                   |
| [Rendered files](glossary.md#rendered-files)     | `RenderResult`                 |
| [Render region](glossary.md#render-region)       | `RenderRegion`                 |
| [Render element](glossary.md#render-element)     | Written by `render_page()`     |
| [Accept list](glossary.md#accept-list)           | `RenderOutput.accept`          |
| [Diagnostic](glossary.md#diagnostic)             | `ProjectDiagnostic`            |

## Register the provider

Publish one provider object through Python package metadata, and bind the
Studio dependency to the minor line the provider has tested:

```toml
[project]
name = "acme-views"
version = "0.1.0"
dependencies = ["marimo-studio>=0.4,<0.5"]

[project.entry-points."marimo_studio.view_provider"]
report = "acme_views:provider"
```

Studio derives the provider key from the canonical distribution name and the
entry point registration: distribution `acme-views` and registration `report`
produce `acme-views/report`. Moving a provider to another distribution changes
its key, so existing views must name the new key in `view.toml`.

One installed registration owns one provider key, and Studio rejects duplicate
registrations. A view stores its provider key in `view.toml`. Edits in **Code**
preserve that key. To switch a view to another provider, create a new view.

Test the provider against each Studio minor release before widening its
`marimo-studio` dependency. See [Compatibility and support](compatibility.md)
for the release policy.

## Implement the protocol

Publish an object that implements `ViewProvider`:

```python
class ViewProvider(Protocol):
    info: ProviderInfo

    def availability(self) -> ProviderAvailability: ...

    def starters(self) -> tuple[ProviderStarter, ...]: ...

    def create(
        self,
        starter: ProviderStarter,
        context: StarterContext,
    ) -> StarterPlan: ...

    def inspect(self, request: InspectionRequest) -> ProjectInspection: ...

    def build(self, request: BuildRequest) -> BuildResult: ...
```

A provider that declares renders implements `RenderProvider`, which adds
`render()`, described in
[Render files with Python data](#render-files-from-notebook-results).

```python
class RenderProvider(ViewProvider, Protocol):
    def render(self, request: RenderRequest) -> RenderResult: ...
```

Provider methods are synchronous. Studio runs them off the server event loop
and supplies a cancellation owner and a supervised command runner. Import
every name from `marimo_studio.view_providers`. Studio's other modules change
without notice.

`ProviderInfo` holds the title and summary shown in diagnostics, `options`,
the provider options the provider reads, and `requirement`, a short name for
what the provider needs to build, such as `"Quarto 1.9.38+"`. The **New view**
dialog shows "Needs Quarto 1.9.38+" beside each of its starters while the
provider is unavailable.

`snippets` holds the text that **Results** copies when an author picks a
variable or a named cell. `$name` stands for the name the view uses for the
result, such as `total`, or `rates:total` for a result of another notebook. The
default copies `mo-value` and `<marimo-cell>`, so set it for a format that
names results in another way, as the Typst provider does:

```python
ProviderInfo(
    title="Typst",
    summary="Renders a Typst document to PDF with live notebook values.",
    snippets=Snippets(
        variable='#marimo_value("$name")',
        cell='#marimo_cell("$name")',
    ),
)
```

## Create starting files

`starters()` returns `ProviderStarter` records, each with a starter key, a
title and summary for the **New view** dialog, and `documents`, the Source
documents a new view starts with. Studio prefixes the starter key with the
provider key to form the starter ID: starter key `default` from
`acme-views/report` becomes `acme-views/report:default`.

`create()` returns a `StarterPlan`. `StarterPlan.files` holds every file the
provider writes and must include each path in `ProviderStarter.documents`.
Studio writes `view.toml` itself. Starter files cannot claim Studio paths such
as `view.toml`, `.artifacts/`, `.locks/`, or `.gitignore`. A starter may ship
`AGENTS.md` and `DESIGN.md` for coding agents, and Studio shows them in Code
when they exist.

Use `StarterContext.notebook` to inspect a `NotebookSpec` built from the saved source before any cells run.
Its ordered cells include source, kind, name, literal Markdown, configuration,
definitions, references, and dependency edges. `create()` receives saved
notebook code, so install a provider only when its package is trusted with that
source.

`StarterContext.cell_targets` maps each named cell’s `CellRef` to a `StarterCellTarget`
whose `target` is the cell's marimo name. `StarterContext.output_cells`
returns, in notebook order, the targets for named cells that marimo runs and
that may display output. It skips disabled cells and cells downstream of a
disabled cell.

Generated source uses `target.target` and returns the targets it used in
`StarterPlan.cell_targets`:

```python
import html
from pathlib import PurePosixPath

from marimo_studio.view_providers import StarterPlan

ENTRY = PurePosixPath("index.html")

def create(starter, context):
    selected = context.output_cells
    cells = "\n".join(
        f'<marimo-cell name="{html.escape(item.target, quote=True)}"></marimo-cell>'
        for item in selected
    )
    document = f'''<!doctype html>
<html lang="en">
  <head><meta charset="utf-8"><title>Notebook view</title></head>
  <body><main id="app-shell">{cells}</main></body>
</html>
'''
    return StarterPlan(
        files={ENTRY: document.encode()},
        cell_targets=selected,
    )
```

Studio validates `StarterPlan.cell_targets` against the context, then writes
the project files. A notebook change before that commit rejects the whole
creation. When creating the view changes the notebook's script metadata, such
as adding `[tool.marimo-studio]`, Studio calls `create()` again with the
notebook as it will be saved. Return the same `cell_targets` from both calls.

### Present a starter in the New view dialog

The dialog lists each starter with a mark and a short format, and shows the
selected starter's preview, summary, website, and documents:

```python
from importlib import resources
from pathlib import PurePosixPath

from marimo_studio.view_providers import ProviderStarter

STARTER = ProviderStarter(
    key="default",
    title="Report",
    summary="A report that displays a Python variable.",
    documents=(PurePosixPath("main.typ"),),
    format="PDF",
    icon=resources.files(__name__).joinpath("icon.svg").read_text("utf-8"),
    preview=resources.files(__name__).joinpath("preview.webp").read_bytes(),
    homepage="https://acme.example/report",
)
```

| Field      | Contract                                                                                                      |
| ---------- | ------------------------------------------------------------------------------------------------------------- |
| `format`   | One line of at most 40 characters that names what the starter makes, such as `"Web app"`, `"Slides"`, `"PDF"` |
| `icon`     | SVG markup of at most 16 KiB with an `<svg>` root and no document type declaration                            |
| `preview`  | PNG, JPEG, or WebP bytes of at most 1 MiB, and 6 MiB across a provider's starters                             |
| `homepage` | An `https` URL for the technology the starter builds with                                                     |

Studio paints the icon's shapes as a mask in the theme's text color, so a
single-color square mark reads in light and dark themes. A starter without an
icon shows its preview, then its initial. Make the preview a 1280 by 800
screenshot of the view the starter creates. Studio serves it with an immutable
cache header keyed by its SHA-256 digest. A starter without a preview shows the
folder and documents it creates. Studio reads all four fields once per provider
and process, and carries them across the provider process boundary.

### Offer starter settings

`ProviderStarter.settings` lists values a person can change in the **New view**
dialog, with `marimo-studio view create --setting KEY=VALUE`, or with
`create_view(settings=...)` in the [Python API](python-api.md). Each `StarterSetting` has a key, a
label, help text the dialog shows beside the control, and a default:

```python
from marimo_studio.view_providers import SettingChoice, StarterSetting

SETTINGS = (
    StarterSetting(
        key="paper",
        label="Paper size",
        help="The page size of the PDF. main.typ sets it in its page rule.",
        default="a4",
        choices=(SettingChoice("a4", "A4"), SettingChoice("us-letter", "US Letter")),
    ),
    StarterSetting(
        key="toc",
        label="Table of contents",
        help="Lists the document's headings beside its text.",
        default=False,
    ),
)
```

A `bool` default makes a switch. `choices` make a choice whose default names one
of their values. Any other one-line `str` default makes a text field. Keys
match `[a-z][a-z0-9_]{0,63}`, and a starter declares at most 32 settings.

`create()` reads `StarterContext.settings`, which holds a value for every
declared setting: the person's choice or the default. Studio rejects an
undeclared key or a value that does not fit its setting before it calls
`create()`. `StarterContext.title` holds the title the starter writes into the view, which a
person can set in the dialog, with `--title`, or with `create_view(title=...)`.
Without one, Studio makes a title from the view name, so `quarterly-report`
becomes `Quarterly Report`.

### Ship starter files as package data

`PackagedStarter` keeps a starter's files in a package directory and fills
their `STARTER_*` markers when a view is created. Put the files in
`acme_views/starters/default/files/`, then return them from `create()`:

```python
import html
from pathlib import PurePosixPath

from marimo_studio.view_providers import (
    PackagedStarter,
    ProviderStarter,
    StarterContext,
    StarterMarkers,
    create_starter,
)

def markers(context: StarterContext) -> StarterMarkers:
    elements = "\n".join(
        f'<marimo-cell name="{html.escape(item.target)}"></marimo-cell>'
        for item in context.output_cells
    )
    return StarterMarkers(
        values={"STARTER_CELLS": elements},
        cell_targets=context.output_cells,
    )

STARTERS = (
    PackagedStarter(
        ProviderStarter(
            key="default",
            title="Report",
            summary="Start from one HTML report.",
            documents=(PurePosixPath("index.html"),),
        ),
        package="acme_views.starters.default",
        markers=markers,
    ),
)

class ReportProvider:
    def starters(self):
        return tuple(starter.info for starter in STARTERS)

    def create(self, starter, context):
        return create_starter(STARTERS, starter, context)
```

`create_starter()` reads the files beneath `files/`, which needs no
`__init__.py`, and replaces each marker with its value. Every starter can also
use `STARTER_NOTEBOOK_LABEL_HTML`, `STARTER_VIEW_TITLE_HTML`,
`STARTER_NOTEBOOK_LABEL_JSON`, and `STARTER_VIEW_TITLE_JSON`, where the title is
`StarterContext.title`. The `_JSON` markers
produce a JSON string literal that is safe inside a `<script>` element, and
`script_json()` produces the same form for your own markers. Include the
`files/` directories in the package build so they ship in the wheel.

## Inspect the project

`inspect()` returns a `ProjectInspection`:

| Field         | Holds                                                         |
| ------------- | ------------------------------------------------------------- |
| `documents`   | The Source documents, in tab order                            |
| `inputs`      | The build inputs: exact files and bounded directories         |
| `sites`       | One projection site per element                               |
| `diagnostics` | Problems found in the project                                 |
| `renders`     | The renders the view declares, each with the results it reads |

Studio watches the Source documents and the build inputs. The build inputs
also decide the project revision and the contents of the build copy.
Studio adds `view.toml` and `states.yaml` to the build inputs and lists
`AGENTS.md` and `DESIGN.md` in Code when they exist. Leave a Source document
out of the build inputs when editing it should skip a rebuild.

For a project whose build inputs follow its directory layout,
`project_files(project, roots=..., exclude=...)` lists the files a build can
read.

`inspect()` must leave the project unchanged. Keep downloaded or generated data
beneath `request.cache_root`.

### Provider caches

Each provider has its own persistent cache directory at `request.cache_root`,
shared across processes and across inspections and builds of every view that
uses it.
The caches live in `providers/` beneath the absolute path in
`MARIMO_STUDIO_CACHE_DIR` when it is set, and otherwise in:

- macOS: `~/Library/Caches/marimo-studio/providers`
- Linux: `$XDG_CACHE_HOME/marimo-studio/providers`, defaulting to
  `~/.cache/marimo-studio/providers`
- Windows: `%LOCALAPPDATA%\marimo-studio\Cache\providers`

On POSIX systems, Studio creates private cache directories with mode `0700`
and rejects an existing `MARIMO_STUDIO_CACHE_DIR` that other users can open,
so create it with `mkdir -m 700` or `mktemp -d`. When the user cache directory is unusable, Studio logs a warning and keeps a
temporary provider cache for the current process.
Concurrent inspections and builds of different views share the cache, and
every version of the provider reads what earlier versions wrote. Providers must
coordinate concurrent access, key cached data by what produced it, and validate cached dependencies against their project inputs. Keep
`cache_root` out of the write grants of commands that run project code, so one
project cannot change the dependencies that another project's build reads. The
built-in providers for JavaScript views use
[Deno](https://docs.deno.com/runtime/packages/), a JavaScript runtime, to share
dependencies across views by runtime version. Deno verifies downloaded npm
packages against the project's frozen lockfile. To reclaim space, delete the `providers` directory while Studio commands and
servers are stopped. The next inspection or build downloads the dependencies it
needs.

### Read provider options

`request.project.options` holds the `[options]` table of `view.toml`:

```toml
schema = 2
provider = "acme-views/report"
capabilities = ["run", "values"]

[options]
entrypoint = "pages/index.html"
```

Declare each option in `ProviderInfo.options`. Studio reports
`provider-options-invalid` for any other option before it calls the provider.
`ViewProject.path_option()` reads a project-relative path:

```python
info = ProviderInfo(
    title="Acme report",
    summary="Publishes one HTML report.",
    options=frozenset({"entrypoint"}),
)

def inspect(self, request):
    entry = request.project.path_option(
        "entrypoint", default="index.html", suffix=".html"
    )
```

An invalid value raises `ProviderError` located at `view.toml`, which Studio
shows as a diagnostic.

### Report projection sites

`html_sites()` finds the projection site of every element in an HTML document:

```python
from pathlib import PurePosixPath

from marimo_studio.view_providers import (
    BuildInput,
    ProjectInspection,
    SourceDocument,
    html_sites,
)

ENTRY = PurePosixPath("index.html")

def inspect(self, request):
    source = (request.project.root / ENTRY).read_bytes()
    sites, diagnostics = html_sites(ENTRY, source)
    return ProjectInspection(
        documents=(SourceDocument(ENTRY, "html", "edit"),),
        inputs=(BuildInput(ENTRY, "file"),),
        sites=sites,
        diagnostics=diagnostics,
    )
```

For an `index.html` that contains this line:

```html
<marimo-cell name="summary"></marimo-cell>
```

`html_sites()` returns one site:

```text
ProjectionSite(
    kind="cell",
    targets=("summary",),
    source=SourceLocation(PurePosixPath("index.html"), line=1, column=1),
    offset=27,
)
```

Before Studio calls `build()`, it derives a stable site ID and inserts it at
`offset` in the build copy. The provider builds the copied files as they
are, so the built page contains:

```html
<marimo-cell name="summary" data-marimo-studio-site="site-…"></marimo-cell>
```

Keep each element and its `data-marimo-studio-site` attribute in the built output.
A build that drops an element publishes with a `projection-site-missing` warning,
and the element stays empty. Studio reserves
`data-marimo-studio-site`, and `html_sites()` reports `projection-site-reserved`
when authored source contains it.

A provider for another source format finds each element start tag with its own
parser and passes it to `host_site()`, which applies the same element rules as
`html_sites()`. A template language whose parser accepts markup that HTML
rejects, such as a self-closing `<marimo-cell name="summary" />`, reports
sites this way:

```python
from pathlib import PurePosixPath

from marimo_studio.view_providers import SourceLocation, host_site

result = host_site(
    "marimo-cell",
    {"name": "summary"},
    SourceLocation(PurePosixPath("report.tmpl"), 4, 5),
    offset=118,
)
```

`result` is `ProjectionSite(kind="cell", targets=("summary",), ...)`. A host
Studio cannot project returns a `ProjectDiagnostic` at the same location, and
an ordinary element returns `None`.

A provider whose analyzer resolves targets itself, such as a conditional
expression with two literal targets, builds the records directly:

| Field     | Contract                                                                                                                                        |
| --------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| `kind`    | `cell` for `marimo-cell`, `output` for `marimo-output`, and `value` for an element with `mo-value`                                              |
| `targets` | The targets the element may show, as the author wrote them, or the text of `data-marimo-allow` for an element whose page script sets its target |
| `source`  | One-based line and column of the element in a Source document                                                                                   |
| `offset`  | UTF-8 byte offset inside the element start tag, usually just before `>`, in the file as stored                                                  |
| `accept`  | The image types an output element lists in its `accept` attribute, read with `parse_accept()`                                                   |

The file that contains a site must be a build input, and each offset must be
unique within its file. The byte at `offset` must be whitespace, `/`, or `>`
inside the element's start tag.

## Build browser files

`BuildRequest` holds the build copy as `request.project`, its inspection,
the build input paths, the project revision, the build profile, four working
directories, a cancellation owner, a command budget, and a supervised runner.

Write the output beneath `request.staging_root` and return the entry document
in `BuildResult`. A build that copies its sources is two lines:

```python
def build(self, request):
    copy_inputs(request, request.staging_root)
    return BuildResult(ENTRY)
```

Run frontend tools in `request.work_root`, an empty directory Studio deletes
after the build, and copy their output to `request.staging_root`:

```python
def build(self, request):
    work = request.work_root.resolve()
    copy_inputs(request, work)
    result = request.runner.run(["deno", "task", "build"], cwd=work)
    if result.returncode != 0:
        raise ProviderError(
            f"deno task build failed: {result.stderr.strip()[-2000:]}",
            hint="Fix the error in the view's source, then build again.",
        )
    shutil.copytree(work / "dist", request.staging_root, dirs_exist_ok=True)
    return BuildResult(ENTRY)
```

`BuildResult.document` names the page, an `.html` file beneath
`request.staging_root`. The `development` profile builds Studio Preview, and
the `production` profile builds `serve` and `export`. Each profile keeps
its own build state and publication.

An HTML entry document needs one `head`, one `body`, and one `#app-shell`.
Studio validates paths, symlinks, file limits, reserved routes, projection
sites, render elements, and the complete output before publication.

Page code imports Studio's page runtime by the bare specifier
`RUNTIME_MODULE`, `"marimo-studio"`, which an import map in the served entry
document resolves. A provider that bundles JavaScript marks it external, so
the built output keeps the import as written:

```python
arguments = ["bundle", f"--external={RUNTIME_MODULE}", "src/main.ts"]
```

### Page environment

Studio serves the built page as its own document at the view's address,
`/<view>/`. Under `open` each view has an origin of its own, and under `serve`
every view shares the address readers open. The Studio shell shows the page in
a frame, and `export` writes it as the folder's `index.html`. The same
build runs in each:

| Property         | Behavior                                                                                                                                         | Consequence for the page                                                                |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------- |
| Base path        | The page lives below `/<view>/`, below a `serve --base-url` prefix, or in any export folder                                                      | Reference assets with relative URLs, for example with Vite's `--base ./`                |
| Content security | `default-src 'self'`, with `https:` allowed for scripts, styles, images, fonts, media, workers, and connections, and `'unsafe-eval'` for scripts | Load libraries from your view or an `https:` origin. Plain `http:` origins are blocked  |
| Inline scripts   | Allowed by hash when the build publishes them                                                                                                    | Generate inline scripts at build time, not at runtime                                   |
| Storage          | The browser's own storage, shared by every page on the same origin, such as every view under `serve`                                             | Prefix keys with the view's name                                                        |
| Secure context   | A loopback address or HTTPS                                                                                                                      | `crypto.subtle` and `navigator.clipboard` are undefined over plain HTTP on another host |

Under `marimo-studio open`, a view's page that is open on its own reloads when
the view publishes a new revision. A page in the shell's Preview frame is
replaced by Preview instead. Either way the new page opens at the reader's
place: the element at the top of the viewport, at the same distance into it.
The page holds that element there while outputs above it render, until the
reader scrolls. Studio finds the element again by its `id`, or else by its
position among its parent's elements, so an `id` on each long section keeps
the place when an edit adds elements before it.

## Render files with Python data {#render-files-from-notebook-results}

Use `render()` to generate a PDF, video, or other file using Python variables
and cell outputs. Refer to the source file in your HTML. For example, if
your provider compiles `main.typ` to PDF, display the PDF with this element.

```html
<marimo-output render="main.typ"></marimo-output>
```

In a live view, Studio regenerates the file when an input changes. A recorded
export saves the file for each distinct state. See the
[render element contract](../guide/view-pages.md#show-a-rendered-file) or
[build a provider for an SVG card](../guide/view-providers.md#publish-a-rendered-file).

1. In `inspect()`, declare a `Render` with its source file and inputs.
   Use `RenderValue` for JSON data, `RenderOutput` for a variable to convert
   to media, and `RenderCell` for a named cell’s displayed output. Supply
   each target and its source location. For media, list accepted types in
   order of preference.
2. In `build()`, write the page to `request.staging_root` and copy the
   files needed by `render()` to `request.template_root`. Studio stores
   the template privately with the artifact. If you compile the template
   during the build, return the dimensions reserved for each figure in
   `BuildResult.output_sizes`.
3. Studio reads the declared inputs and calls `render()` with the source
   file and a writable copy of the template. Studio publishes the files you
   return.

Check that the template compiles before any values are available. If it
fails, report a build error so readers keep seeing the last working
version. Both the Typst and LaTeX providers run this check.

`render()` must depend only on the template and the request's `values`,
`outputs`, and `cells`. Studio stores the files of each render by artifact
revision and inputs and shares them among readers with the same results.
Studio may run two renders of one view at once, each with its own template
copy and output directory. Treat the request's results as untrusted data from
the notebook a reader is viewing.

When the results a render reads change while it runs, Studio renders the new
results and stops the outdated render a few seconds later, unless a reader asks
for the same results again first. Studio ends an installed provider's process.
A provider running in Studio's process, such as one passed to
`check_provider()`, stops at its next `request.runner` command or
`request.cancellation` check.

Return every file the reader receives in `RenderResult.files`, each with its
media type, and name the file a reader opens and downloads in `main`. Name a
companion that a page shows in its place, such as a video's poster image or a
PDF of a Word document, in `preview`. Studio keeps the files' relative paths,
so an HTML file loads its relative assets.

Return all versions of a document in one call. For example, a Typst provider
can return `report.pdf`, a thumbnail called `thumbnail.png`, and a slide
image called `slides/cover.png`. The default viewer shows the main file.
To display a thumbnail, read its URL from the element’s
[render record](page-api.md#render-records). When the template cannot
render with the supplied results, raise `ProviderError` or return error
diagnostics, and the page keeps showing the last rendered files with the
diagnostics beside them.

Studio supplies data in [JSON form](projections.md#value-codecs). For example, a dataframe arrives as a list of row objects, a date as ISO 8601 text,
and a step through `None` as `null`. A target without a current result is
absent. Give `null` the same default as an absent target.

Report each target exactly as the author wrote it. Studio checks it, finds the
notebook it names, and supplies its result under the same text in `values`,
`outputs`, and `cells`. A target may start with a source name and a colon, as
in `lab:summary.total`, when the view reads several notebooks.

Each render reads its targets on its own, so a page element and a render, or two
renders, can read one figure in different media types and sizes. Studio
captures what a render reads from a notebook between two of its runs, so one
render never mixes results from different runs of a notebook.

### Locate parts of rendered files

Use `RenderResult.regions` to link parts of a file to the cells that
produced them. Each `RenderRegion` marks a rectangle on an image, a PDF
page, or a range of video frames. When you select the region in Lens,
Studio can identify the variables and cells behind it.

```python
from pathlib import PurePosixPath

from marimo_studio.view_providers import Rect, RenderFile, RenderRegion, RenderResult

RenderResult(
    files=(RenderFile(PurePosixPath("report.pdf"), "application/pdf"),),
    main=PurePosixPath("report.pdf"),
    regions=(
        RenderRegion(
            PurePosixPath("report.pdf"),
            Rect(x=0.12, y=0.2, width=0.76, height=0.3),
            reads=("revenue_chart",),
            page=1,
            label="Revenue chart",
        ),
        RenderRegion(
            PurePosixPath("report.pdf"),
            Rect(x=0.12, y=0.55, width=0.1, height=0.02),
            reads=("rows[3].total",),
            page=1,
        ),
    ),
)
```

`Rect` holds fractions of the surface's width and height, measured from its
top left corner. The other fields are keyword arguments:

| Field             | Meaning                                                                                                 | Default                            |
| ----------------- | ------------------------------------------------------------------------------------------------------- | ---------------------------------- |
| `reads`           | Targets the part shows, as declared in `inspect()`, optionally narrowed by `.field` and `[index]` steps | Required, at least one             |
| `page`            | The PDF page, counted from 1. Required for a PDF                                                        | `None`                             |
| `start` and `end` | The seconds of a video during which the part shows                                                      | The whole video                    |
| `source`          | Source location shown when you select this region                                                       | The source line of the first input |
| `label`           | A readable name for the part                                                                            | The first read                     |

`rows[3].total` selects the `total` field in the fourth row. Studio links
the selection to the cell that computed `rows`. For a video, specify the
time interval when the object appears.

```python
RenderRegion(
    PurePosixPath("scene.mp4"),
    Rect(x=0.4, y=0.3, width=0.2, height=0.25),
    reads=("trajectory",),
    start=1.5,
    end=4.0,
)
```

Rendered files publish regardless of what `regions` holds. Studio leaves out a
region whose file the render did not publish,
whose rectangle leaves its surface, or that names no result the render reads.
It removes each read that names a result the render does not read and keeps
the region. One `render-regions-invalid` warning reports both. A region that
is not a `RenderRegion` with a `Rect` fails provider conformance, as any
malformed record does. A render
keeps its first 4,096 regions and warns with `render-regions-limited` about
the rest. Each region keeps its first 64 reads, and Studio shortens a label to
256 characters. The built-in Typst and LaTeX providers return a region for
each placed output and cell, and for each part the document marks with
`marimo_region()` or `\marimoregion`.

## Report problems

Raise `ProviderError` from `inspect()`, `build()`, or `render()` when the
author can fix the problem in the project:

```python
raise ProviderError(
    "main.typ imports missing.typ.",
    hint="Create missing.typ or remove the import.",
    source=SourceLocation(PurePosixPath("main.typ"), 3, 1),
)
```

`hint` names the author's next step. Put tool output, such as a compiler's
error text, in the message. Studio strips surrounding whitespace from both,
shows them beside `source` in Code, and keeps the last published view. When
`inspect()` raises, Studio opens the `source` file in Code for repair. When a
build error's `source` names a file outside Code, Studio puts that location
at the start of the message.

Return diagnostics in `ProjectInspection.diagnostics`,
`BuildResult.diagnostics`, or `RenderResult.diagnostics` to report several
problems at once, or a warning that still publishes. Studio reports any other exception as a provider failure with
the provider key.

## Run commands

`request.runner.run(command, cwd=...)` starts a supervised child command. In
`inspect()` and `build()`, `cwd` must be inside `request.project.root`, which
holds `request.work_root`, `request.staging_root`, and `request.template_root`.
In `render()`, it must be inside `request.template_root`.

- `timeout` is a finite positive number of seconds that limits one command.
  Without it, a command runs until its request's budget runs out.
- `downloads=True` marks a command that fetches dependencies into a cache that
  later requests reuse, such as `deno install`. The download commands of one
  request share a 600 second download limit, and every other command shares
  `request.command_timeout`, 120 seconds for a build, as the build budget.
  While a download command runs, the Studio shell shows the build as
  **Downloading dependencies** and `marimo-studio view build` says so on
  stderr.
- `environment=None` inherits the Studio process environment. A mapping
  replaces the whole environment, so pass `environment={**os.environ, ...}` to
  add variables.

The commands of one request run one at a time. The runner raises
`ProviderCommandError` when a command exceeds its `timeout`, its output limit,
or its request's budget, or when the operation is cancelled. Let it propagate.
`timed_out` is set when time ran out. Once a budget runs out, every later
command of the request raises the same error, and Studio leads the failed
build's diagnostics with `provider-download-limit` or `provider-build-limit`,
which say which budget ran out and what to do next.

Mark only fetching as a download. A download command spends the download
limit for all of its time, so a compile that also downloads and never
finishes runs for 600 seconds before Studio stops it. When a tool fetches as
it compiles, compile from its cache first and compile again with downloads
when that fails, as the built-in LaTeX provider does with Tectonic's
`--only-cached` flag.

`request.cancellation.raise_if_cancelled(action)` stops long filesystem work
that the runner does not own. A callback registered with
`request.cancellation.register()` can interrupt a long library call. Call the
returned function to unregister it when the call completes. Both take effect
when the provider runs in Studio's process, as a built-in provider or a
provider object passed to `check_provider()` does.

Studio runs installed providers in an owned child process. Cancellation, a
deadline, or excessive command output can end that process before the provider
runs cleanup code. Keep temporary files beneath `request.staging_root` and
`request.work_root`, keep reusable state beneath `request.cache_root`, and
leave publication to Studio.

## Check external tools

`availability()` reports whether the provider can run. `probe_tool()` runs a
tool's version command and compares the first dotted version it prints:

```python
def availability(self):
    return probe_tool(
        ["typst", "--version"],
        minimum="0.13",
        install="Install Typst 0.13 or newer from https://typst.app.",
    )
```

Studio shows `reason` and `action` in the **New view** dialog and in
`marimo-studio view starters`. Studio records the `availability()` version with each
build, so a tool upgrade rebuilds the views that use the provider.

`find_tool()` returns the path of the executable a command name runs. It
searches `PATH`. A provider call for a standalone notebook with a
`[tool.pixi]` table in its `# /// script` metadata searches the executable
directories of the notebook's [pixi](https://pixi.prefix.dev/) script
environment first when a `marimo-studio` command targets it. `probe_tool()` finds and runs its command
the same way. `request.runner` puts those directories first on `PATH` for a
command that inherits Studio's environment, and an `environment` mapping
replaces the whole environment. A command that passes its own `environment`
runs the path `find_tool()` returns:

```python
typst = find_tool("typst")
if typst is None:
    raise ProviderError("Studio cannot find the typst command.")
request.runner.run(
    [typst, "compile", "main.typ", str(request.work_root / "main.pdf")],
    cwd=request.project.root,
    environment={**os.environ, "SOURCE_DATE_EPOCH": "0"},
)
```

## Record reference

### Provider records

```text
ProviderInfo(
    title: str,
    summary: str,
    options: frozenset[str] = frozenset(),
    requirement: str | None = None,
)

ProviderAvailability(
    available: bool,
    version: str | None = None,
    reason: str | None = None,
    action: str | None = None,
)

ProviderStarter(
    key: str,
    title: str,
    summary: str,
    documents: tuple[PurePosixPath, ...],
    *,
    format: str | None = None,
    icon: str | None = None,
    preview: bytes | None = None,
    homepage: str | None = None,
    settings: tuple[StarterSetting, ...] = (),
    capabilities: tuple[ViewCapability, ...] = (),
)

StarterSetting(
    key: str,
    label: str,
    help: str,
    default: str | bool,
    choices: tuple[SettingChoice, ...] = (),
)

SettingChoice(value: str, label: str)
```

Studio validates `ProviderInfo` when it discovers the provider. Return `reason`
and an actionable `action` when `available` is false. `ProviderStarter.capabilities`
sets the initial `capabilities` list written into `view.toml` when a view is
created, defaulting to `()` (read-only).

### `ViewProject`

```text
ViewProject(
    name: str,
    root: Path,
    manifest: Path,
    provider: str,
    options: Mapping[str, JsonValue],
)

project.path_option(name: str, *, default: str, suffix: str | None = None) -> PurePosixPath
```

`manifest` is the path of `view.toml`, `provider` is the provider key, and
`options` holds the provider options as detached JSON-compatible data.
`path_option()` returns option `name`, or `default`, as a project-relative
path. It raises `ProviderError` at `view.toml` when the value leaves the
project or lacks `suffix`, compared without case.

### Starter records

```text
StarterContext(
    view_name: str,
    notebook_name: str,
    notebook: NotebookSpec,
    cell_targets: Mapping[CellRef, StarterCellTarget],
    *,
    title: str,
    settings: Mapping[str, str | bool] = {},
)

StarterCellTarget(cell: CellRef, target: str)

StarterPlan(
    files: Mapping[PurePosixPath, bytes],
    cell_targets: tuple[StarterCellTarget, ...],
)

PackagedStarter(
    info: ProviderStarter,
    package: str,
    markers: Callable[[StarterContext], StarterMarkers] = ...,
    shared: Mapping[PurePosixPath, str] = {},
)

StarterMarkers(
    values: Mapping[str, str] = {},
    cell_targets: tuple[StarterCellTarget, ...] = (),
)

create_starter(
    starters: Sequence[PackagedStarter],
    requested: ProviderStarter,
    context: StarterContext,
) -> StarterPlan

script_json(value: str) -> str
```

`StarterContext.app_title` returns the notebook's configured app title or
`None`, and `notebook_label` returns the app title or a readable form of the
notebook filename. See [Create starting files](#create-starting-files) for
`output_cells`.

`create_starter()` reads the files in `<package>/files`, replaces each marker
with its value from `StarterMarkers.values`, and returns the plan with
`StarterMarkers.cell_targets`. `PackagedStarter.shared` holds text files that
several starters place in a new view, by their path in it, and `create_starter()`
writes them as they are. Marker names match `STARTER(_[A-Z0-9]+)+`, such
as `STARTER_CELLS`, and a marker is replaced only where it stands as a whole
word. A marker parses as an identifier in JavaScript, TypeScript, Svelte, and
Typst source, and Markdown formatters keep it as written. It raises
`ValueError` for an unknown starter, a marker name outside that form, a
marker that repeats a shared marker, or a `ProviderStarter.documents` path
missing from the files. `script_json()` returns a JSON string literal that
cannot close a `<script>` element.

### Inspection records

```text
ProjectInspection(
    documents: tuple[SourceDocument, ...],
    inputs: tuple[BuildInput, ...],
    sites: tuple[ProjectionSite, ...] = (),
    diagnostics: tuple[ProjectDiagnostic, ...] = (),
    renders: tuple[Render, ...] = (),
)

SourceDocument(
    path: PurePosixPath,
    language: str,
    access: DocumentAccess,
    label: str | None = None,
)

BuildInput(path: PurePosixPath, kind: BuildInputKind)

ProjectionSite(
    kind: ProjectionKind,
    targets: tuple[str, ...] | Literal["*"],
    source: SourceLocation,
    offset: int,
    accept: tuple[str, ...] = (),
    notebook: str | None = None,
)

Render(
    source: PurePosixPath,
    values: tuple[RenderValue, ...] = (),
    outputs: tuple[RenderOutput, ...] = (),
    cells: tuple[RenderCell, ...] = (),
)

RenderValue(target: str, source: SourceLocation, notebook: str | None = None)

RenderOutput(target: str, source: SourceLocation, accept: tuple[str, ...], notebook: str | None = None)

RenderCell(target: str, source: SourceLocation, accept: tuple[str, ...], notebook: str | None = None)

SourceLocation(path: PurePosixPath, line: int, column: int)
```

`SourceDocument.path` is a contained, project-relative POSIX path, `language`
is the editor language ID, and `label` is an optional tab name. A directory
`BuildInput` covers every file beneath it, within Studio's input limits.
`ProjectionSite.targets` must be non-empty and unique, and text that ends in
`*` permits any valid target of `kind`. `Render.source` is a project-relative POSIX path
covered by the build inputs, such as `main.typ`, and a view declares each
source once. A `RenderCell` target is a cell name. Several reads
of one kind in a render may share a target. `SourceLocation` lines and columns
are one-based.

`accept` lists lowercase `type/subtype` media types in order of preference,
such as `("application/pdf", "image/svg+xml", "image/png")`. An output site, a
`RenderOutput`, and a `RenderCell` take one. Studio passes a cell's output as
marimo shows it, in the first listed type the output carries, and renders an
output's value in the first type the value supports through marimo-export's
[`represent()`](https://marimo-team.github.io/marimo-export/reference/python/values),
whatever output settings the notebook uses. An output site without `accept`
shows marimo's native output. An output site lists image types a page shows:
`image/svg+xml`, `image/png`, `image/jpeg`, or `image/gif`. A `"*"` output site
declares no `accept` and shows each target in the form its literal sites
declare. Every page element of one output target uses the same accept list, and
every read of one output or cell target in one render does too. A different
list reports `output-accept-conflict`. A render and a page element may read one
target in different forms.

Each artifact revision records the provider distribution's version and the
`availability()` version, so an upgrade never reuses output built by the
earlier version. For a provider installed from a local directory, such as
with `uv add --editable ./acme-views`, the revision also covers the metadata
of each file in the installed provider package. An editable install rebuilds
its views after each edit, and `marimo-studio open` rebuilds an open view as
soon as the file is saved. A non-editable directory install rebuilds them when it is
reinstalled. Studio reads `info`, the starters, and whether the provider
defines `render()` once per process, so restart Studio after changing them.

### Diagnostics

```text
ProjectDiagnostic(
    code: str,
    severity: Literal["warning", "error"],
    message: str,
    hint: str = "",
    source: SourceLocation | None = None,
)

ProviderError(
    message: str,
    *,
    hint: str = "",
    source: SourceLocation | None = None,
    code: str = "provider-error",
)
```

An error diagnostic blocks publication. Use a kebab-case `code` and a
non-empty `message`, and add `source` and `hint` when a Code edit can repair
the problem. `ProviderError.diagnostic` holds the error diagnostic Studio
shows.

### Requests and results

```text
InspectionRequest(
    project: ViewProject,
    runner: ProviderRunner,
    cancellation: ProviderCancellation,
    cache_root: Path,
    command_timeout: float,
)

BuildRequest(
    project: ViewProject,
    inspection: ProjectInspection,
    inputs: tuple[PurePosixPath, ...],
    project_revision: str,
    profile: BuildProfile,
    staging_root: Path,
    template_root: Path,
    work_root: Path,
    cache_root: Path,
    cancellation: ProviderCancellation,
    runner: ProviderRunner,
    command_timeout: float,
)

BuildResult(
    document: PurePosixPath | None,
    diagnostics: tuple[ProjectDiagnostic, ...] = (),
    output_sizes: Mapping[PurePosixPath, Mapping[str, Size]] = {},
)

Size(width: float | None = None, height: float | None = None)

RenderRequest(
    source: PurePosixPath,
    template_root: Path,
    values: Mapping[str, JsonValue],
    outputs: Mapping[str, Representation],
    cells: Mapping[str, Representation],
    output_root: Path,
    cancellation: ProviderCancellation,
    runner: ProviderRunner,
    command_timeout: float,
)

RenderResult(
    files: tuple[RenderFile, ...] = (),
    main: PurePosixPath | None = None,
    preview: PurePosixPath | None = None,
    diagnostics: tuple[ProjectDiagnostic, ...] = (),
    regions: tuple[RenderRegion, ...] = (),
)

RenderFile(path: PurePosixPath, media_type: str)

RenderRegion(
    file: PurePosixPath,
    rect: Rect,
    *,
    reads: tuple[str, ...],
    page: int | None = None,
    start: float | None = None,
    end: float | None = None,
    source: SourceLocation | None = None,
    label: str | None = None,
)

Rect(x: float, y: float, width: float, height: float)
```

`BuildRequest.inputs` lists every build input file, with directories expanded.
`staging_root` receives the page and its assets, `template_root` receives the
private files renders start from, `work_root` is an empty directory for
intermediate files, and `cache_root` is the
[provider cache](#provider-caches). Return
`document=None` when diagnostics prevent publication.

In `BuildResult.output_sizes`, map each render source and output target
to the [`Size`](https://marimo-team.github.io/marimo-export/reference/python/values#size)
your template reserves for the figure. Specify width, height, or both in points. A
size with only a height keeps the figure's aspect ratio, as an image placed by
height does. Studio then draws a matplotlib figure or a Vega-Lite chart
at that size for every render, so its text keeps the point size the notebook
set. A target without a size arrives at the size the notebook drew it. A size
for a target the render does not read fails provider conformance. The LaTeX
provider reads the sizes `marimo.sty` logs during the build compile, and the
Typst provider queries the records `marimo_output()` places.

`RenderRequest.source` is the `Render.source` to render, and `template_root`
is a private, writable copy of everything `build()` wrote beneath
`BuildRequest.template_root`, so a build that copies the project there finds
the source at `template_root / source`. A build writes anything else its
renders need into the template, such as settings read from provider options or
from `BuildRequest.profile`, so every render of one artifact sees the same
inputs. `values` holds the JSON form of each available `RenderValue` target.
`outputs` and `cells` hold a marimo-export
[`Representation`](https://marimo-team.github.io/marimo-export/reference/python/values#representation)
for each available `RenderOutput` and `RenderCell` target, in one of the media
types its `accept` lists, such as
`Representation("application/pdf", b"%PDF-...")`. Text media types hold UTF-8
bytes. A PNG figure also carries its display `width` and `height` in CSS
pixels. A target without a current result, or whose result has no accepted
media type, is absent, and the template shows its default. Write files the
renderer reads, such as images, into `template_root`. `output_root` starts
empty.

`RenderResult.files` lists every file beneath `output_root` that Studio
publishes, each with a lowercase `type/subtype` media type such as
`"video/mp4"`. Files left out of the list stay private to the render. `main`
and `preview` name listed files, and `preview` differs from `main`. Return no
`main`, with an error diagnostic, when the render fails. Warning diagnostics
publish with the files.

See [Locate parts of rendered files](#locate-parts-of-rendered-files) for the
`RenderResult.regions` contract.

### Commands and cancellation

```text
runner.run(
    command: Sequence[str],
    *,
    cwd: Path,
    timeout: float | None = None,
    environment: Mapping[str, str] | None = None,
    downloads: bool = False,
) -> ProviderCommandResult

cancellation.cancelled -> bool
cancellation.raise_if_cancelled(action: str = "The provider operation") -> None
cancellation.register(callback: Callable[[], None]) -> Callable[[], None]
```

`request.runner` is a `ProviderRunner`, and `request.cancellation` is a
`ProviderCancellation`. `ProviderCommandResult` holds `returncode`, bounded
`stdout`, and bounded `stderr`. `raise_if_cancelled()` also raises
`ProviderCommandError`.

### Type aliases

| Name             | Type                                                                                  |
| ---------------- | ------------------------------------------------------------------------------------- |
| `BuildProfile`   | `Literal["development", "production"]`                                                |
| `BuildInputKind` | `Literal["file", "directory"]`                                                        |
| `DocumentAccess` | `Literal["edit", "read"]`                                                             |
| `ProjectionKind` | `Literal["cell", "output", "value"]`                                                  |
| `CellKind`       | `Literal["cell", "setup", "function", "class", "unparsable"]`                         |
| `ViewCapability` | `Literal["values", "controls", "run", "edit", "execute"]`                             |
| `SettingValue`   | `str \| bool`                                                                         |
| `JsonValue`      | A JSON-compatible scalar, list, or string-keyed dictionary, such as a provider option |

### Helpers

```text
project_files(
    project: ViewProject,
    *,
    roots: Collection[str] | None = None,
    exclude: Collection[str] = (),
) -> tuple[PurePosixPath, ...]

copy_inputs(
    request: BuildRequest,
    destination: Path,
    *,
    include: Callable[[PurePosixPath], bool] | None = None,
) -> None

render_page(request: BuildRequest, source: PurePosixPath, *, title: str | None = None) -> PurePosixPath

project_path(value: object, *, field: str = "Project path") -> PurePosixPath

html_sites(
    path: PurePosixPath,
    source: bytes,
) -> tuple[tuple[ProjectionSite, ...], tuple[ProjectDiagnostic, ...]]

host_site(
    tag: str,
    attributes: Mapping[str, str | None],
    source: SourceLocation,
    offset: int,
    *,
    nested: bool = False,
) -> ProjectionSite | ProjectDiagnostic | None

parse_accept(kind: ProjectionKind, text: str | None) -> tuple[str, ...]

find_tool(command: str) -> str | None

probe_tool(
    command: Sequence[str],
    *,
    minimum: str,
    install: str,
    environment: Mapping[str, str] | None = None,
) -> ProviderAvailability
```

`project_files()` returns the sorted regular files under `project.root`.
`roots` keeps only these top-level entries, and `exclude` skips top-level
directories by name. It skips hidden top-level entries, such as `.env`, and
the files Studio owns, such as `view.toml`, `AGENTS.md`, and `DESIGN.md`. It
raises
`ProviderError` for a symlink or a project over the
[input limits](limits.md#provider-records).

`copy_inputs()` copies each path in `request.inputs` except `view.toml` to the
same relative path beneath `destination`. `include` selects the paths to copy,
so a build that serves a page beside a render copies page files and `public/`
assets into `request.staging_root` and render sources into
`request.template_root`:

```python
def page(path):
    return path.parts[0] == "public" or path.suffix in {".html", ".css", ".js"}

copy_inputs(request, request.staging_root, include=page)
copy_inputs(request, request.template_root, include=lambda path: not page(path))
```

`render_page()` writes `index.html` beneath `request.staging_root` with one
render element for `source` that fills the view, and returns
`PurePosixPath("index.html")`. `title` sets the page title and defaults to the
view's name. A provider whose view shows one rendered document returns this
page from `build()`:

```python
def build(self, request):
    copy_inputs(request, request.template_root)
    return BuildResult(render_page(request, PurePosixPath("card.svg")))
```

`project_path()` normalizes a project-relative POSIX path. It raises
`ValueError` for absolute paths, `..` segments, backslashes, and names that are
not portable across operating systems.

`html_sites()` parses `source` as HTML, passes each element start tag to
`host_site()`, and returns the sites and diagnostics in source order. `source`
holds the file bytes as stored, so each `offset` points into the same bytes
Studio marks. HTML rules come first: a duplicate attribute or a self-closing
custom element such as `<marimo-cell name="summary" />` reports
`source-document-invalid`, and the result keeps the sites found before it.

`host_site()` turns one element start tag into the projection site it declares.
It compares tag and attribute names exactly as lowercase names, which HTML
parsers produce, so a parser for a case-insensitive language lowercases them
first. `attributes` maps each attribute to its value, or to
`None` for an attribute written without one, such as `data-marimo-allow`.
`source` locates the start tag, and `offset` is the UTF-8 byte offset inside
the start tag where Studio inserts the site attribute. Pass `nested=True` when
the tag opens inside a `marimo-cell`, `marimo-output`, or `mo-value` element.

It returns `None` for an element that declares no site, which includes a
valid `<marimo-output render="...">` element. An element that breaks a rule returns a
`ProjectDiagnostic` located at `source`:

| Code                          | Element                                                                                                        |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `projection-site-reserved`    | Any element that sets `data-marimo-studio-site`                                                                |
| `projection-kind-conflict`    | One element that declares two kinds, such as `<marimo-cell mo-value="...">`                                    |
| `projection-element-nested`   | An element inside another element                                                                              |
| `projection-render-invalid`   | A render element that also sets `value`, `accept`, or `data-marimo-allow`, or names a path outside the project |
| `projection-target-missing`   | An element whose `name`, `value`, or `mo-value` is absent or blank                                             |
| `projection-target-invalid`   | A cell name or selector that does not parse                                                                    |
| `projection-wildcard-invalid` | A `data-marimo-allow` other than `"*"`, or a source and `*` such as `"lab:*"`                                  |
| `projection-accept-invalid`   | An `accept` that `parse_accept()` rejects                                                                      |

`parse_accept()` reads an element's `accept` attribute text, such as
`"image/svg+xml, image/png"`, into lowercase media types in preference order.
`None`, for an element without the attribute, returns an empty tuple. Spaces or
commas separate the types, and each must be `image/svg+xml`, `image/png`,
`image/jpeg`, or `image/gif`. It raises `ValueError` for an `accept` on a cell
or value element, an empty list, a malformed or repeated type, or another media
type. Report the message as a `projection-accept-invalid` diagnostic at the
element, and keep reporting the file's other elements.

`probe_tool()` finds `command[0]` on `PATH` unless it is a path, runs it with a
30 second deadline, and compares the first dotted version in its output with
`minimum`. It reads standard error when standard output has none, and a
prerelease such as `2.9.5-rc.1` compares below its release. An unavailable
result carries a `reason`, such as a timeout, an exit status, or an old
version, and `install` as its `action`. The process remembers a reported
version until the executable changes, and checks again after a failed or
cancelled check. It raises `ProviderCommandError` when the operation is
cancelled.

### `check_provider()`

```text
from marimo_studio.view_providers.testing import check_provider

check_provider(
    provider: ViewProvider | str,
    *,
    key: str = "local-provider/provider",
    notebook: str | Path | None = None,
    values: Mapping[str, JsonValue] | None = None,
    outputs: Mapping[str, Representation] | None = None,
    cells: Mapping[str, Representation] | None = None,
    options: Mapping[str, JsonValue] | None = None,
    sources: Collection[str] = (),
    files: Mapping[str, str] | None = None,
) -> tuple[CheckedView, ...]

CheckedView(
    starter: str,
    documents: tuple[PurePosixPath, ...],
    published: Mapping[PurePosixPath, bytes],
    warnings: tuple[str, ...],
    renders: Mapping[PurePosixPath, CheckedRender] = {},
)

CheckedRender(
    main: PurePosixPath,
    preview: PurePosixPath | None,
    files: Mapping[PurePosixPath, bytes],
    media_types: Mapping[PurePosixPath, str],
    regions: tuple[RenderRegion, ...] = (),
    warnings: tuple[str, ...] = (),
)
```

`check_provider()` runs each starter through the same steps as Studio. It
creates a view next to a sample notebook, inspects it twice, builds and
publishes it, and runs every render the view declares:

```python
from marimo_studio.view_providers.testing import check_provider

from acme_views import provider

def test_report_provider() -> None:
    (view,) = check_provider(provider)
    assert "index.html" in {path.as_posix() for path in view.published}
```

Pass a provider object to test it in the current process under `key`,
or an installed provider key to load it as Studio does. The default
`notebook` defines `metric` and `report`. Set `options` to test your
provider’s view settings.

Supply the inputs for `render()` in `values`, `outputs`, and `cells`.
The check uses these inputs without starting a kernel. For each output
or cell, supply a `Representation` in an accepted media type. Look up
the returned files, regions, and warnings by source file in `renders`.
`CheckedView.starter` is the starter ID, `documents` lists the view's Source
documents, and `warnings` lists the build's warning diagnostics.

`files` replaces files of each view by path before the check inspects it, and
`sources` names other notebooks the view reads beside its own. Give both
notebooks a result of the same name to check that the provider keeps targets
as written:

```python
def test_report_reads_two_notebooks() -> None:
    (view,) = check_provider(
        provider,
        sources=["lab"],
        files={"report.txt": "{{ report.total }} {{ lab:report.total }}"},
        values={"report.total": 7, "lab:report.total": 8},
    )
```

It raises `ProviderCheckError`, an `AssertionError`, with the message, hint,
and location Studio would show for the first problem found. It blocks until
the check finishes, and inside a running event loop, such as an async test or
a notebook cell, it runs the check on a worker thread. The check also fails
when `inspect()` changes the project, when two inspections differ, when
inspection reports an error, and when the package that defines the provider
imports Studio modules outside `marimo_studio.view_providers` and
`marimo_studio.view_providers.testing`. A provider object checked under a
`key` in the `marimo-studio` distribution, such as `marimo-studio/report`,
fails before the check starts, because those keys belong to the built-in
providers. Pass the distribution that ships the provider, such as
`key="acme-views/report"`.

The check's inspections and builds receive the
[provider cache](#provider-caches) for the checked key, so later checks reuse
the dependencies the first one downloads. Set `MARIMO_STUDIO_CACHE_DIR` to an
absolute path to keep a test run's checks out of the user cache:

```bash
MARIMO_STUDIO_CACHE_DIR="$(mktemp -d)" pytest
```

### Notebook records

`StarterContext.notebook` is a `NotebookSpec`:

```text
NotebookSpec(
    path: Path,
    revision: str,
    cells: tuple[CellSpec, ...],
    app_config: dict[str, Any],
)

CellRef(fingerprint: str, layout_fingerprint: str, occurrence: int = 0)

SourceSpan(start_line: int, end_line: int, start_column: int = 0, end_column: int = 0)

CellConfigSpec(column: int | None, disabled: bool, hide_code: bool)
```

`NotebookSpec.cells` stays in document order, and `app_config` is detached
JSON-compatible configuration. `by_ref()` indexes cells by `CellRef`, and
`named_cells()` indexes them by marimo name. The revision changes when any
field a provider can see changes.

`CellRef` identifies one saved cell. Treat it as opaque: `str(ref)` returns its
`cell:v1:` form and `CellRef.parse(value)` restores it. `SourceSpan` locates a
cell in the saved notebook in the coordinates of marimo's static compiler.
`CellConfigSpec` holds the cell's layout column, disabled state, and code
visibility.

`CellSpec` holds one saved cell:

| Field                          | Contract                                                           |
| ------------------------------ | ------------------------------------------------------------------ |
| `ref`                          | `CellRef` used by cell targets and dependency edges                |
| `index`                        | Zero-based document position                                       |
| `kind`                         | One `CellKind` value                                               |
| `name`                         | marimo cell name, or `None` for an unnamed cell                    |
| `source`                       | `SourceSpan` in the saved notebook                                 |
| `code_sha256` and `preview`    | Source digest and bounded preview text                             |
| `definitions` and `references` | Variable names the cell defines and reads                          |
| `upstream` and `downstream`    | Ordered `CellRef` dependencies                                     |
| `config`                       | Saved `CellConfigSpec`                                             |
| `may_display_output`           | Whether the cell may display output                                |
| `markdown`                     | Literal Markdown text when static inspection can recover it        |
| `code`                         | Complete source when the inspection requested it, otherwise `None` |

`may_display_output` is `True` in two cases:

- The cell ends in an expression other than `None`, with no trailing semicolon.
- The cell calls `mo.output.append`, `mo.output.replace`,
  `mo.output.replace_at_index`, or `mo.sql` by that name or with `marimo` in
  place of `mo`. `mo.sql(..., output=False)` does not count.

It is `False` for cells of kind `function` and `class`.

Studio reads the source and runs nothing, so the answer can differ from what
the cell shows. A final call that returns `None` counts, and so does an output
call inside a function the cell defines. An output call made through another
name, such as `show = mo.output.append`, does not count. End the cell with an
expression to have starters include it.

### Limits and built-in examples

See [Limits](limits.md#provider-records) for provider record and file budgets,
and [Built-in view providers](built-in-providers.md) for the built-in provider
keys, starters, and provider options.
