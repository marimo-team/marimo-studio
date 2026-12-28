---
title: CLI
description: Every marimo-studio command, argument, option, default, output, and exit status.
---

# CLI

Use [uv](https://docs.astral.sh/uv/) to run a command on demand, for example
`uvx marimo-studio demo`. The command signatures use `marimo-studio` directly.
For commands that start a kernel, [include marimo and your notebook’s dependencies](../guide/work-in-studio.md#open-a-notebook).

```console
marimo-studio [--version] [-h] COMMAND [ARGS]...
```

| Command                                 | Does                                                               |
| --------------------------------------- | ------------------------------------------------------------------ |
| [`demo`](#demo)                         | Create a project to try and open it                                |
| [`open`](#open)                         | Serve the Studio shell and the views of a notebook on this machine |
| [`serve`](#serve)                       | Serve the views of a notebook to readers                           |
| [`status`](#status)                     | Describe Studio configuration and views                            |
| [`starters`](#starters)                 | List installed starters                                            |
| [`validate`](#validate)                 | Validate every view or one view                                    |
| [`doctor`](#doctor)                     | Check view providers or a notebook's dependencies                  |
| [`notebook inspect`](#notebook-inspect) | List a notebook's cells                                            |
| [`notebook list`](#notebook-list)       | List the running notebooks `--attach` can name                     |
| [`notebook results`](#notebook-results) | List what the notebooks show now                                   |
| [`view create`](#view-create)           | Create a view                                                      |
| [`view build`](#view-build)             | Build a view                                                       |
| [`view inspect`](#view-inspect)         | Show a view's documents, diagnostics, and build state              |
| [`view read`](#view-read)               | Read one source document with its revision                         |
| [`view write`](#view-write)             | Replace one source document when it is unchanged                   |
| [`view hold`](#view-hold)               | Keep the published view while source changes                       |
| [`view release`](#view-release)         | Release a publication hold                                         |
| [`view default`](#view-default)         | Serve a view at the notebook's main route                          |
| [`view rename`](#view-rename)           | Rename a view                                                      |
| [`view remove`](#view-remove)           | Remove a view and its files                                        |
| [`view export`](#view-export)           | Export one view, or every view, as static files                    |

## Shared options

Pass the notebook path as `NOTEBOOK` to `open` and `serve`. For commands
that list `--target`, use that option to select the Studio configuration.

| Option          | Default         | Behavior                                                                                                                                                                                                              |
| --------------- | --------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--target PATH` | Auto-discovered | Selects a notebook, its folder, a `pyproject.toml`, or a `studio.toml`. Without it, Studio searches the current directory and parents as [Configuration](configuration.md#where-studio-finds-configuration) describes |
| `--json`        | Off             | Writes the result to stdout as one JSON document and diagnostics to stderr as JSON Lines. [Errors and JSON](errors-and-json.md) defines both                                                                          |
| `--marimo TEXT` | `marimo`        | Shell-style command string that starts marimo, such as `"uv run --no-project --with marimo>=0.26.0 marimo"`. Accepted by `open`, `serve`, `validate`, `notebook inspect`, and `view export`                           |
| `-h`, `--help`  |                 | Prints command help and exits with status 0                                                                                                                                                                           |

When Studio starts a marimo host with `--marimo`, it appends
`edit NOTEBOOK --headless --skip-update-check` followed by any arguments after
`--`, and runs the command in the notebook's directory. Give paths inside
`--marimo` as absolute paths. Studio assigns a loopback address, port, and
access token to each host it starts.

`--attach NOTEBOOK_ID` selects a notebook that already runs, by the `id` that
`marimo pair list` prints. Write `--attach NAME=NOTEBOOK_ID` for a notebook
[the configuration names](configuration.md#other-notebooks), and
`HOST/NOTEBOOK_ID` for one on a [server it names](configuration.md#hosts).

`status`, `validate`, `view create`, `view build`, `view inspect`, `view read`,
`view write`, and `view export` rerun through [uv](https://docs.astral.sh/uv/)
when the target's views or script metadata declare requirements missing from
the active environment, such as `marimo-studio[deno]`. Reading or writing
`view.toml` with `view read` or `view write` stays in the active environment so
a broken manifest can be repaired directly.

## `demo` {#demo}

```console
marimo-studio demo [--multi-notebook] [--json]
```

Creates `studio-demo/` in the current directory and opens
[the dashboard](../guide/getting-started.md) beside its notebook, `analysis.py`.
The command starts marimo with `uvx`. Follow the link in the terminal.

With `--multi-notebook`, Studio creates `studio-coin-lab/` instead, whose views
[use two notebooks](../guide/several-notebooks.md#the-coin-lab).

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> to stop Studio and the hosts it started.
The files remain on disk. If the project folder exists, the command exits
before writing. Use [`open`](#open) to resume work.

With `--json`, the command prints what [`open --json`](#open) prints.

## `open` {#open}

```console
marimo-studio open [OPTIONS] NOTEBOOK [-- MARIMO_ARGS]...
```

Serves the Studio shell, each view of `NOTEBOOK`, and the host API on loopback
ports until interrupted with <kbd>Ctrl</kbd>+<kbd>C</kbd>, or until the marimo
host serving `NOTEBOOK` stops.

| Argument / Option      | Type / Default | Behavior                                                           |
| ---------------------- | -------------- | ------------------------------------------------------------------ |
| `NOTEBOOK`             | Required path  | Existing notebook file or directory                                |
| `--attach NOTEBOOK_ID` | Repeatable     | Shows the results of this running notebook                         |
| `--marimo TEXT`        | `marimo`       | Command that starts marimo when no running host serves `NOTEBOOK`  |
| `--json`               | Flag           | Prints origins, launch URLs, API URL, and host record path as JSON |

Studio attaches to a running [marimo host](glossary.md#marimo-host) serving
`NOTEBOOK` through marimo's discovery records, or starts one with `--marimo`.
On a host it started, Studio runs every cell once. On a host that was already
running, views show the results the notebook has, and you run it in marimo.
When that notebook has no results, `open` prints a warning
(`notebook-without-results` on stderr with `--json`). When its runtime has
ended, pages show its saved cell outputs while values, renders, and controls
cannot work, and `open` warns with `notebook-without-runtime`. Views fill in as
marimo runs the cells.

A marimo Studio found gives it no access as an editor, so controls are read-only
and files that outputs link to are missing. `open` warns of that once for each
notebook (`notebook-limited`).

When several running hosts serve `NOTEBOOK`, `open` exits with
`configuration-error` and lists an `--attach NOTEBOOK_ID` for each. Studio's own
host API is passed over.

`--attach` is refused when the host lists that notebook at another file of this
machine. A path this machine does not have, such as one inside a container, is
accepted.

`NOTEBOOK` can also be a `studio.toml` or its folder. `open` then reads each
notebook the views use, and a notebook file that a `studio.toml` lists opens that
workspace. See [Use another notebook](../guide/several-notebooks.md).

Studio opens loopback ports chosen by the operating system:

- The Studio origin serves the [Studio shell](glossary.md#studio-shell) at `/`.
- Each view gets its own origin serving `/<view>/` and its narrowed host API.
  Views created while Studio runs get new origins, and renamed or removed views
  close theirs.
- One port serves the full host API at `/api/marimo/v1`, published in a
  discovery record under `~/.local/state/marimo/hosts-v1/`.

Studio builds any view without a published build before serving and rebuilds on
build-input edits. When the notebook sets `host = "browser"`, each view's page
runs the notebook in [Pyodide](https://pyodide.org/) from the saved source when
the page loads.

When `NOTEBOOK` is a directory without `studio.toml`, `open` starts a marimo
host for it and serves only the host API, with `studio` set to `null` and no
views. `--attach` needs a notebook file.

**Example:**

```sh
# analysis.py  Notebook to open
# --marimo     Command to start marimo

marimo-studio open \
  analysis.py \
  --marimo \
    "uv run --no-project --with marimo>=0.26.0 marimo"
```

```text
Open Studio at http://127.0.0.1:54197/open#key=...
  view dashboard http://127.0.0.1:54198/_studio/open?view=dashboard#key=...
  notebook http://127.0.0.1:54195/?access_token=...
  attach nb-tzrx0a93kr9ctcpb
Serving the Studio API at http://127.0.0.1:54196/api/marimo/v1
  record /home/you/.local/state/marimo/hosts-v1/9c6f6591-2568-4f7c-bd84-edb06d05aee6.json
Press Ctrl+C to stop.
```

Each launch link signs one browser in once on its origin. The `notebook` link
opens the same editor as the Notebook pane. By default, the editor and
your views share a kernel. With `host = "browser"` each view has its own
kernel. When Studio attaches to an existing marimo host, it omits the
`notebook` link in terminal output and returns `null` in JSON.

The `attach` line holds what `--attach` takes for this notebook, for example to
`view export` the results it shows.

A notebook [the configuration names](configuration.md#other-notebooks) has a
`notebook` and an `attach` line of its own, each with its name. In JSON, both are
under its name in `sources`.

With `--json`:

```json
{
  "api": "http://127.0.0.1:54196/api/marimo/v1",
  "attach": "nb-tzrx0a93kr9ctcpb",
  "notebook": "http://127.0.0.1:54195/?access_token=...",
  "origins": { "studio": "http://127.0.0.1:54197" },
  "record": "/home/you/.local/state/marimo/hosts-v1/9c6f6591-2568-4f7c-bd84-edb06d05aee6.json",
  "studio": "http://127.0.0.1:54197/open#key=...",
  "views": [
    {
      "origin": "http://127.0.0.1:54198",
      "url": "http://127.0.0.1:54198/_studio/open?view=dashboard#key=...",
      "view": "dashboard"
    }
  ]
}
```

When the marimo host's process stops, `open` reports `host-stopped`, closes
its origins, removes its discovery records, and exits with status 3. Open
pages report that they lost their connection. Run `open` again to start a new
host.

```text
Error: The marimo host serving analysis.py stopped.
Hint: Run marimo-studio open again to start a new host.
```

**Errors:** `configuration-error`, `no-host-record`, `host-startup-error`,
`host-stopped`, `view-project-error`, `protocol-error`.

## `serve` {#serve}

```console
marimo-studio serve [OPTIONS] NOTEBOOK [-- MARIMO_ARGS]...
```

Builds each view for `production` unless its publication is current, then
serves every view of `NOTEBOOK` on one origin with a separate marimo host
process per reader until interrupted. See
[Serve views to readers](../guide/serve.md) for deployment.

| Argument / Option            | Type / Default    | Behavior                                                                                  |
| ---------------------------- | ----------------- | ----------------------------------------------------------------------------------------- |
| `NOTEBOOK`                   | Required path     | Notebook `.py` file, or a `studio.toml` or its folder                                     |
| `--host TEXT`                | `127.0.0.1`       | Listen address. `0.0.0.0`, `::`, or empty requires `--origin`                             |
| `--port INTEGER`             | `0` (`0..65535`)  | Listen port. With `0`, the operating system chooses a port                                |
| `--origin TEXT`              | Listening address | Public `http` or `https` origin readers open, such as `https://notebooks.example.com`     |
| `--base-url TEXT`            | `/`               | Path prefix kept by a reverse proxy, such as `/occupancy`                                 |
| `--token-password-file FILE` | Optional file     | File holding the password readers enter once to sign in                                   |
| `--no-token`                 | Flag              | Serve without reader sign-in                                                              |
| `--max-readers INTEGER`      | `4` (`>= 1`)      | Maximum concurrent reader marimo processes                                                |
| `--idle-timeout FLOAT`       | `600.0` (`> 0`)   | Seconds a reader's process stays running with no page open                                |
| `--max-copy-size INTEGER`    | `1000` (`>= 0`)   | Megabyte budget for files copied into each reader's private folder when cloning is absent |
| `--attach NOTEBOOK_ID`       | Repeatable        | Records the results of this running notebook, for a notebook readers share                |
| `--marimo TEXT`              | `marimo`          | Command that starts each reader's marimo host                                             |
| `--json`                     | Flag              | Prints listening address, public URLs, and reader settings as JSON                        |

Pass exactly one of `--token-password-file` and `--no-token`. A notebook with
`host = "browser"` requires [`view export`](#view-export) instead of `serve`.
Before listening, `serve` checks that files requiring a copy fit within
`--max-copy-size`. `GET <base-url>/health` returns `{"status":"healthy"}`.

With `delivery = "recorded"` in the configuration, readers share the results of a
notebook, which Studio records before it listens. `--attach` records them from a
running notebook in the state it has, without running its cells.

**Example:**

```sh
# analysis.py            Private copy per reader
# --token-password-file  Reader password file
# --marimo               Command to start marimo

marimo-studio serve \
  analysis.py \
  --token-password-file ../readers.txt \
  --marimo \
    "uv run --no-project --with marimo>=0.26.0 marimo"
```

```text
Serving the views to readers at http://127.0.0.1:58026/
  view dashboard http://127.0.0.1:58026/dashboard/
  listening 127.0.0.1:58026
  sign in the password in ../readers.txt
  readers at most 4, each reclaimed after 600 s without a page open
Press Ctrl+C to stop.
```

With `--json` (`authentication` is `"password"` or `"none"`):

```json
{
  "authentication": "password",
  "health": "http://127.0.0.1:58026/health",
  "idle_timeout": 600.0,
  "listening": "127.0.0.1:58026",
  "max_readers": 4,
  "url": "http://127.0.0.1:58026/",
  "views": [{ "url": "http://127.0.0.1:58026/dashboard/", "view": "dashboard" }]
}
```

**Errors:** `usage-error`, `configuration-error`, `view-project-error`,
`no-host-record`, `host-startup-error`.

## `status` {#status}

```console
marimo-studio status [--target PATH] [--json]
```

Reports the target notebook's configuration source, view folder, build state
folder, configured result hosts, and discovered views.

**Example:**

```sh
# --target  List the views for this notebook

marimo-studio status \
  --target analysis.py
```

```text
/home/you/analysis.py · ready
  config notebook /home/you/analysis.py
  views /home/you/studio/analysis
  build state /home/you/__marimo__/studio/analysis
  host server
  dashboard (default)
    /home/you/studio/analysis/dashboard
```

When the notebook is `unconfigured` or `needs-view`, stderr also prints a
`next-command` hint to create the first view.

**Errors:** `configuration-error`, `dependency-error`.

## `starters` {#starters}

```console
marimo-studio starters [--target PATH] [--json]
```

Lists every installed starter with availability, provider version, summary,
provider key, and declared settings. With `--target`, tool checks include tools
declared in the target notebook's pixi metadata.

**Example:**

```console
marimo-studio starters
```

```text
available 1.11.9 marimo-studio/quarto:default
  A Quarto document with every notebook output in place, rendered with Quarto's typography, callouts, and layout.
  provider marimo-studio/quarto
  setting toc=true|false (default false)  Lists the document's headings beside its text. The toc field in index.qmd turns it on or off later.
```

An unavailable starter prints a `recover` line naming what to install.

**Errors:** `configuration-error`, `protocol-error`.

## `validate` {#validate}

```console
marimo-studio validate [OPTIONS] [VIEW] [-- MARIMO_ARGS]...
```

Validates every configured view of the target notebook, or only `VIEW`.

| Argument / Option         | Type / Default            | Behavior                                                            |
| ------------------------- | ------------------------- | ------------------------------------------------------------------- |
| `VIEW`                    | Optional view name        | Restrict validation to one view                                     |
| `--target PATH`           | Auto-discovered           | Notebook, folder, `pyproject.toml`, or `studio.toml`                |
| `--level static\|runtime` | `static`                  | Check saved source, or also check every host against a notebook run |
| `--runtime-timeout FLOAT` | `60.0` (`0 < x <= 300.0`) | Seconds the notebook run and its value reads may take               |
| `--attach NOTEBOOK_ID`    | Repeatable                | Check the results of this running notebook. Needs `--level runtime` |
| `--marimo TEXT`           | `marimo`                  | Command that starts marimo for `--level runtime`                    |
| `--json`                  | Flag                      | Writes the validation report to stdout and issues to stderr         |

Use `--level static` to check cell names and variable definitions in the
saved source. Use `--level runtime` to check that the kernel produces the
outputs and values your view requests.

The `runtime` level checks the results of a running marimo host serving the
notebook as they are. When its cells have not run in a live runtime, Studio runs
them on a private copy of the notebook's folder. When no host serves the
notebook, Studio starts one in place with `--marimo` and runs every cell once.
Other commands never attach to that host, so checks can run beside each other.
When several running hosts serve the notebook, pass one with `--attach`. A
notebook that `--attach` names must have run in its live runtime.

The command exits with status 0 if all checks pass and 1 if any check fails.

**Example:**

```sh
# --target  Check every view for this notebook

marimo-studio validate \
  --target analysis.py
```

```text
READY /home/you/analysis.py
  level static
PASS notebook: Parsed 4 cells from /home/you/analysis.py
PASS view:dashboard: Validated 2 cell, 0 output, and 1 value projection sites
PASS runtime-assets: The Studio shell, page runtime, and output renderer are available
```

**Errors:** Exit status 1 for failed checks, or `configuration-error`,
`view-not-found`, `runtime-timeout`, `no-host-record`, `host-startup-error`.

## `doctor` {#doctor}

```console
marimo-studio doctor [PROVIDER] [--target PATH] [--json]
marimo-studio doctor --dependencies [--target PATH] [--json]
```

Checks installed view providers and tool availability, or compares declared and
installed Python dependencies when `--dependencies` is passed.

| Argument / Option | Type / Default | Behavior                                                                                    |
| ----------------- | -------------- | ------------------------------------------------------------------------------------------- |
| `PROVIDER`        | Optional key   | Check one provider key, such as `marimo-studio/react`. Cannot combine with `--dependencies` |
| `--dependencies`  | Flag           | Compare notebook, project, provider, and runtime dependencies                               |
| `--target PATH`   | Optional path  | Include pixi tools for provider checks, or select the target for `--dependencies`           |
| `--json`          | Flag           | Writes the provider or dependency report as JSON                                            |

Exits with status 1 when `--dependencies` reports any issue, or when a named
`PROVIDER` fails to load or is unavailable.

**Example:**

```sh
marimo-studio doctor marimo-studio/react  # Check the React provider
marimo-studio doctor --dependencies \
  --target analysis.py  # Compare installed and required packages
```

**Errors:** `usage-error` (exit 2) when combining `PROVIDER` and
`--dependencies`, `provider-not-found`, `configuration-error`.

## `notebook inspect` {#notebook-inspect}

```console
marimo-studio notebook inspect [OPTIONS] [-- MARIMO_ARGS]...
```

Lists saved cells of the target notebook with index, kind, line number, cell
name, opaque `CellRef`, and defined variables. The kind is `output` when the
cell [may display output](provider-api.md#notebook-records), and `compute`
otherwise. With `--json`, each cell carries the same answer as
`may_display_output`.

| Option                         | Type / Default            | Behavior                                                           |
| ------------------------------ | ------------------------- | ------------------------------------------------------------------ |
| `--target PATH`                | Auto-discovered           | Notebook, folder, `pyproject.toml`, or `studio.toml`               |
| `--cell TEXT`                  | Repeatable                | Select a cell by reference, name, or zero-based index              |
| `--context selected\|upstream` | `selected`                | Return selected cells only, or include every cell they depend on   |
| `--include-code`               | Flag                      | Include complete cell source                                       |
| `--may-display-output`         | Flag                      | Return only cells that may display output                          |
| `--limit INTEGER`              | `>= 1`                    | Return at most this many cells                                     |
| `--runtime`                    | Flag                      | Add latest execution status and bound variables from a marimo host |
| `--runtime-timeout FLOAT`      | `60.0` (`0 < x <= 300.0`) | Seconds the runtime inspection may take                            |
| `--attach NOTEBOOK_ID`         | Repeatable                | Read the results of this running notebook. Needs `--runtime`       |
| `--marimo TEXT`                | `marimo`                  | Command that starts marimo when `--runtime` needs a host           |
| `--json`                       | Flag                      | Writes the `InspectionResult` document to stdout                   |

Add `--runtime` to see which cells ran and which variables the kernel
currently holds, including types and short previews when available. Studio finds
results as [`validate --level runtime`](#validate) does.

**Example:**

```sh
# --target              Notebook to inspect
# --may-display-output  Cells that may display output

marimo-studio notebook inspect \
  --target analysis.py \
  --may-display-output
```

**Errors:** `invalid-inspection-request` (exit 2), `configuration-error`,
`notebook-source-error`, `runtime-timeout`, `no-host-record`.

## `notebook list` {#notebook-list}

```console
marimo-studio notebook list [--json]
```

Lists each notebook the running marimo hosts serve, as `--attach` takes it.

## `notebook results` {#notebook-results}

```console
marimo-studio notebook results [--target PATH] [--attach NOTEBOOK_ID] [--json]
```

Lists the named cells and variables of a running notebook with their status and
a preview. The command runs nothing.

With `--json`, each entry of `notebooks[].results` has the `reference` a page
writes, its `kind` (`cell` or `variable`), its `status`, and a `preview`.
`notebooks[].status` is `connected`, `offline`, `ambiguous` when several hosts
serve the file, or `unavailable`. `notebooks[].shows` tells whether its results
are `live`, `saved` from an earlier runtime, still `running`, or `none`.

## `view create` {#view-create}

```console
marimo-studio view create VIEW [OPTIONS]
```

Creates a view project from a starter and writes `[tool.marimo-studio]` to the
notebook when absent. The first view becomes the default view. View names match
`[a-z][a-z0-9-]*`.

| Argument / Option     | Type / Default                  | Behavior                                                               |
| --------------------- | ------------------------------- | ---------------------------------------------------------------------- |
| `VIEW`                | Required view name              | Name of the new view and its directory                                 |
| `--target PATH`       | Auto-discovered                 | Notebook, folder, `pyproject.toml`, or `studio.toml`                   |
| `--starter ID`        | `marimo-studio/vanilla:default` | Starter ID, such as `marimo-studio/react:reveal`                       |
| `--title TEXT`        | Derived from `VIEW`             | Title written by the starter                                           |
| `--setting KEY=VALUE` | Repeatable                      | Starter setting override. Write `true` or `false` for boolean switches |
| `--make-default`      | Flag                            | Serve the new view at the notebook's main route                        |
| `--dry-run`           | Flag                            | Report files that would be created or updated without writing          |
| `--json`              | Flag                            | Writes the setup result to stdout                                      |

**Example:**

```sh
# dashboard  New view name
# --target   Notebook for this view
# --starter  React app starter

marimo-studio view create \
  dashboard \
  --target analysis.py \
  --starter marimo-studio/react:default
```

```text
Created view dashboard at /home/you/studio/analysis/dashboard
  create /home/you/studio/analysis/.owners/.gitignore
  create /home/you/studio/analysis/.owners/dashboard.toml
  create /home/you/studio/analysis/dashboard/AGENTS.md
  create /home/you/studio/analysis/dashboard/deno.json
  create /home/you/studio/analysis/dashboard/deno.lock
  create /home/you/studio/analysis/dashboard/src/App.tsx
  create /home/you/studio/analysis/dashboard/src/index.html
  create /home/you/studio/analysis/dashboard/src/lib/use-notebook-value.ts
  create /home/you/studio/analysis/dashboard/src/main.tsx
  create /home/you/studio/analysis/dashboard/src/marimo-studio.d.ts
  create /home/you/studio/analysis/dashboard/src/page-api.d.ts
  create /home/you/studio/analysis/dashboard/src/style.css
  create /home/you/studio/analysis/dashboard/view.toml
  update /home/you/analysis.py
```

**Errors:** `invalid-view-name`, `view-exists`, `starter-not-found`,
`configuration-error`, `view-project-error`, `dependency-error`.

## `view build` {#view-build}

```console
marimo-studio view build VIEW [--profile development|production] [--target PATH] [--json]
```

Builds `VIEW` and publishes the result as a new revision.

| Argument / Option                   | Type / Default     | Behavior                                                    |
| ----------------------------------- | ------------------ | ----------------------------------------------------------- |
| `VIEW`                              | Required view name | View to build                                               |
| `--profile development\|production` | `development`      | Build profile. `serve` and `view export` build `production` |
| `--target PATH`                     | Auto-discovered    | Notebook, folder, `pyproject.toml`, or `studio.toml`        |
| `--json`                            | Flag               | Writes the `ViewBuild` result to stdout                     |

**Example:**

```sh
# dashboard  Existing view name
# --target   Notebook for this view

marimo-studio view build \
  dashboard \
  --target analysis.py
```

```text
Built dashboard for development use (sha256:fdb6a2d58e0fd685b6132fbabab32f7731c01606b21bcf12eed266a0b35c3126)
```

Warning diagnostics print as `  warning <code>: <message>`.

**Errors:** `view-not-found`, `view-project-error` (carries the first error
diagnostic), `publication-held`, `configuration-error`, `dependency-error`.

## `view inspect` {#view-inspect}

```console
marimo-studio view inspect VIEW [--target PATH] [--json]
```

Prints the view's provider, directory, source revision, build freshness, active
publication hold, source documents, diagnostics, published revision, and latest
build attempt.

**Example:**

```sh
# dashboard  Existing view name
# --target   Notebook for this view

marimo-studio view inspect \
  dashboard \
  --target analysis.py
```

```text
dashboard
  provider marimo-studio/vanilla
  root /home/you/studio/analysis/dashboard
  source sha256:971ddc8e43f3d9cb55371081cea86cba01a6df3344e28475876e8403378858ba
  build current
  documents
    edit toml               view.toml
    edit html               index.html
    edit markdown           AGENTS.md
  diagnostics
    none
  published development sha256:fdb6a2d58e0fd685b6132fbabab32f7731c01606b21bcf12eed266a0b35c3126
    source sha256:971ddc8e43f3d9cb55371081cea86cba01a6df3344e28475876e8403378858ba
  latest attempt published
```

With `--json`, the output also includes `files`, `generation`,
`catalog_generation`, and `publication_hold`.

**Errors:** `view-not-found`, `configuration-error`.

## `view read` {#view-read}

```console
marimo-studio view read VIEW PATH [--target PATH] [--json]
```

Reads one allowed source document of `VIEW`. `PATH` is a project-relative POSIX
path, such as `src/App.tsx` or `view.toml`.

In human mode, prints `<path> · <revision>` followed by the file text. With
`--json`, outputs `content`, `revision`, `catalog_generation`, and
`view_generation`, which [`view write`](#view-write) requires.

**Example:**

```sh
# report    Existing Typst view
# main.typ  File inside the view folder
# --target  Notebook for this view
# --json    Include IDs for view write

marimo-studio view read \
  report \
  main.typ \
  --target analysis.py \
  --json
```

**Errors:** `view-not-found`, `source-not-found`, `invalid-source-encoding`,
`source-too-large`.

## `view write` {#view-write}

```console
marimo-studio view write VIEW PATH \
  --expected-revision REVISION \
  --catalog-generation GENERATION \
  --view-generation GENERATION \
  --from FILE|- [--target PATH] [--json]
```

Conditionally replaces one editable source document with UTF-8 content when the
document revision, catalog generation, and view generation still match.

| Argument / Option                 | Type     | Behavior                                                              |
| --------------------------------- | -------- | --------------------------------------------------------------------- |
| `VIEW`                            | Required | View name                                                             |
| `PATH`                            | Required | Project-relative POSIX path of an editable source document            |
| `--expected-revision REVISION`    | Required | Content revision from `view read --json`                              |
| `--catalog-generation GENERATION` | Required | 64-character lowercase hex catalog generation from `view read --json` |
| `--view-generation GENERATION`    | Required | 64-character lowercase hex view generation from `view read --json`    |
| `--from FILE\|-`                  | Required | Replacement UTF-8 file path, or `-` to read from standard input       |
| `--target PATH`                   | Optional | Notebook, folder, `pyproject.toml`, or `studio.toml`                  |
| `--json`                          | Flag     | Writes the updated document record to stdout                          |

Replace the three abbreviated identifiers with the full values returned by
[`view read --json`](#view-read).

```sh
# report                Existing Typst view
# main.typ              File inside the view folder
# --target              Notebook for this view
# --expected-revision   revision from view read --json
# --catalog-generation  catalog_generation from the same read
# --view-generation     view_generation from the same read
# --from                Local file with your edits

marimo-studio view write \
  report \
  main.typ \
  --target analysis.py \
  --expected-revision sha256:... \
  --catalog-generation 0123... \
  --view-generation abcd... \
  --from main.typ
```

```text
Updated main.typ
  revision sha256:c6e265c3d7363f952b18fce4560c1a7628fde12a4a24bdf25046b87fb94086db
```

**Errors:** `source-conflict`, `view-generation-conflict`,
`workspace-generation-conflict`, `source-not-found`, `source-read-only`,
`invalid-source-encoding`, `invalid-source-content`, `source-too-large`.

## `view hold` {#view-hold}

```console
marimo-studio view hold VIEW --owner TEXT [--ttl FLOAT] [--target PATH] [--json]
```

Holds the published revision of `VIEW` while source files change. Builds fail
with `publication-held` until the hold is released with
[`view release`](#view-release) or expires.

| Argument / Option | Type / Default              | Behavior                                             |
| ----------------- | --------------------------- | ---------------------------------------------------- |
| `VIEW`            | Required view name          | View to hold                                         |
| `--owner TEXT`    | Required (1..256 chars)     | Non-blank label identifying the holder               |
| `--ttl FLOAT`     | `300.0` (`0 < x <= 3600.0`) | Seconds before the hold expires automatically        |
| `--target PATH`   | Auto-discovered             | Notebook, folder, `pyproject.toml`, or `studio.toml` |
| `--json`          | Flag                        | Writes the hold record and release token to stdout   |

**Example:**

```sh
# dashboard  Existing view name
# --target   Notebook for this view
# --owner    Who requested the hold
# --ttl      Seconds before automatic release

marimo-studio view hold \
  dashboard \
  --target analysis.py \
  --owner agent \
  --ttl 600
```

```text
Publication held by agent until 2026-11-24 09:45:37 UTC
Release token: 7e5eabb2159f973e04fa86d4e8a32aedb5c07285eb3d03426c9db12f0cb88fdc
```

**Errors:** `usage-error`, `view-not-found`, `publication-held`.

## `view release` {#view-release}

```console
marimo-studio view release VIEW --token TEXT [--target PATH] [--json]
```

Releases the active publication hold on `VIEW` whose token matches `--token` so
current source builds again. Prints `Publication released for <VIEW>`, or
`View <VIEW> has no publication hold to release` when no hold is active.

**Example:**

```sh
# dashboard  Existing view name
# --target   Notebook for this view
# --token    Paste the full token from view hold

marimo-studio view release \
  dashboard \
  --target analysis.py \
  --token 7e5eabb2...
```

**Errors:** `view-not-found`, `publication-held` (mismatched token).

## `view default` {#view-default}

```console
marimo-studio view default VIEW [--target PATH] [--json]
```

Sets `VIEW` as the default view served at the notebook's main route and updates
`default` in `[tool.marimo-studio]`.

**Example:**

```sh
# report    View to open by default
# --target  Notebook for this view

marimo-studio view default \
  report \
  --target analysis.py
```

**Errors:** `view-not-found`, `configuration-error`.

## `view rename` {#view-rename}

```console
marimo-studio view rename VIEW NEW_NAME [--target PATH] [--json]
```

Moves the view project directory, owner record, and route from `VIEW` to
`NEW_NAME`. Updates `default` if `VIEW` was the default view.

**Example:**

```sh
# dashboard  Existing view name
# overview   New name for the view and its folder
# --target   Notebook for this view

marimo-studio view rename \
  dashboard \
  overview \
  --target analysis.py
```

**Errors:** `view-not-found`, `invalid-view-name`, `view-exists`,
`view-in-use`, `view-rename-error`.

## `view remove` {#view-remove}

```console
marimo-studio view remove VIEW [--yes] [--target PATH] [--json]
```

Removes `VIEW` and its view project directory. Prompts for confirmation unless
`--yes` is passed. With `--json` or non-interactive stdin, `--yes` is required.
A notebook keeps at least one view.

**Example:**

```sh
# draft     View whose files will be deleted
# --target  Notebook for this view
# --yes     Delete the view without prompting

marimo-studio view remove \
  draft \
  --target analysis.py \
  --yes
```

**Errors:** `usage-error` (exit 2 when `--yes` is omitted in non-interactive or
`--json` mode), `view-not-found`, `last-view`, `view-in-use`,
`view-deletion-error`.

## `view export` {#view-export}

```console
marimo-studio view export [VIEW] --output DIRECTORY [OPTIONS] [-- MARIMO_ARGS]...
```

Builds `VIEW` for `production` and writes a folder of static files to
`DIRECTORY`. Without `VIEW`, the folder holds every view below its name and opens
on the default one. See [Export a view](../guide/export.md) for `snapshot` and
`browser` exports.

| Argument / Option          | Type / Default  | Behavior                                                                |
| -------------------------- | --------------- | ----------------------------------------------------------------------- |
| `VIEW`                     | Every view      | View to export                                                          |
| `-o`, `--output DIRECTORY` | Required        | Destination directory. Must be empty unless `--force` is set            |
| `--force`                  | Flag            | Replace an existing non-empty output directory once the export succeeds |
| `--record-timeout SECONDS` | `30.0` (`> 0`)  | Fail when recording one state exceeds this duration                     |
| `--attach NOTEBOOK_ID`     | Repeatable      | Record the state this running notebook has, and run none of its cells   |
| `--marimo TEXT`            | `marimo`        | Command that starts marimo for recording                                |
| `--target PATH`            | Auto-discovered | Notebook, folder, `pyproject.toml`, or `studio.toml`                    |
| `--json`                   | Flag            | Writes the export summary to stdout and progress events to stderr       |

For a `snapshot` export, Studio starts a private marimo host on a copy of the
notebook's folder, runs the cells, records the values and cell outputs the
view's hosts show (plus every state in `states.yaml`), and writes a
marimo-export recording beside the built page. With `--attach`, it records a
running notebook instead, as [Record a running
notebook](../guide/export.md#record-a-running-notebook) describes. Open
exported folders over HTTPS or `localhost` so Web Crypto can verify recorded
file digests.

**Example:**

```sh
# dashboard  Name chosen with view create
# --target   Read results from this notebook
# --output   Write the site here
# --marimo   Command to start marimo

marimo-studio view export \
  dashboard \
  --target analysis.py \
  --output dist/dashboard \
  --marimo \
    "uv run --no-project --with marimo>=0.26.0 marimo"
```

```text
Exported dashboard to /home/you/dist/dashboard (370 files, 20,773,546 bytes)
Serve the folder over HTTP to open it, for example with `python -m http.server --directory /home/you/dist/dashboard`.
```

With `--json`:

```json
{
  "bytes": 20773546,
  "entrypoint": "/home/you/dist/dashboard/index.html",
  "files": 370,
  "notebook": "/home/you/analysis.py",
  "output": "/home/you/dist/dashboard",
  "revision": "sha256:fdb6a2d58e0fd685b6132fbabab32f7731c01606b21bcf12eed266a0b35c3126",
  "schema": 1,
  "view": "dashboard",
  "warnings": []
}
```

stderr carries one `progress` event per step (see
[Progress events](errors-and-json.md#progress-events)).

**Errors:** `view-not-found`, `view-project-error`, `prepared-states-invalid`,
`export-error`, `browser-configuration-too-large`, `no-host-record`,
`host-startup-error`.
