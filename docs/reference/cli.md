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
| [`demo`](#demo)                         | Create and run a dashboard or a multi-notebook site                |
| [`open`](#open)                         | Serve the Studio shell and the views of a notebook on this machine |
| [`serve`](#serve)                       | Serve the views of a notebook to readers                           |
| [`site sources`](#site)                 | Inspect variables and named cells grouped by notebook              |
| [`site targets`](#site)                 | List notebooks available on local hosts                            |
| [`site export`](#site)                  | Publish a site with recorded results                               |
| [`status`](#status)                     | Describe Studio configuration and views                            |
| [`starters`](#starters)                 | List installed starters                                            |
| [`validate`](#validate)                 | Validate every view or one view                                    |
| [`doctor`](#doctor)                     | Check view providers or a notebook's dependencies                  |
| [`notebook inspect`](#notebook-inspect) | List a notebook's cells                                            |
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
| [`view export`](#view-export)           | Export a view as static files                                      |

## Shared options

Pass the notebook path as `NOTEBOOK` to `open` and `serve`. For commands
that list `--target`, use that option to select the Studio configuration.

| Option                       | Default         | Behavior                                                                                                                                                                                                   |
| ---------------------------- | --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--target PATH`              | Auto-discovered | Selects a notebook, project directory, or `pyproject.toml`. Without it, Studio searches the current directory and parents (see [Configuration](configuration.md#where-studio-finds-configuration))         |
| `--json`                     | Off             | Writes the result to stdout as one JSON document and diagnostics to stderr as JSON Lines (see [Errors and JSON](errors-and-json.md))                                                                       |
| `--marimo TEXT`              | See below       | Shell-style command string that starts marimo, such as `"uv run --no-project --with marimo>=0.26.0 marimo"`. Accepted by `open`, `serve`, `validate`, `notebook inspect`, `view export`, and `site export` |
| `--studio declared\|invoked` | `declared`      | Selects [which Studio runs the command](#which-studio-runs). Accepted by `status`, `validate`, `doctor`, `view create`, `view build`, `view inspect`, `view read`, `view write`, and `view export`         |
| `-h`, `--help`               |                 | Prints command help and exits with status 0                                                                                                                                                                |

`open`, `validate --level runtime`, and `notebook inspect --runtime` reach a
marimo host the same way. Studio reads marimo's discovery records and
attaches to the one running host whose catalog lists the notebook file. A
record that a running `marimo-studio open` publishes for its own gateway
relays that host's notebook, so Studio passes over it when it selects by
path, and `site targets` marks it as a gateway. When no running host serves
the notebook, Studio starts one with `--marimo`. When several do, the
command fails with `configuration-error` and a hint for each candidate.
Select one with `--attach HOST_ID NOTEBOOK_ID`, using the IDs that
[`site targets`](#site) lists. The command then uses the results of the
notebook you name, whichever path its host lists it under, such as a path
inside a container. `--attach` never starts a host.

Without `--marimo`, Studio starts marimo in the notebook's own environment
when the notebook's [PEP 723](https://peps.python.org/pep-0723/) script
block lists `marimo`. It runs
`uv run --isolated --no-project --with REQUIREMENT... -- marimo` with each
dependency of the block except `marimo-studio`, under the block's
`requires-python` and `[tool.uv]` indexes, so a notebook installed with
`uvx` or `uv tool` needs no flag. For any other notebook, and for a site,
the command is `marimo` from `PATH`.

When Studio starts a marimo host, it appends
`edit NOTEBOOK --headless --skip-update-check` followed by any arguments after
`--`, and runs the command in the notebook's directory. Give paths inside
`--marimo` as absolute paths. Studio assigns a loopback address, port, and
access token to each host it starts.

### Which Studio runs a command {#which-studio-runs}

`status`, `validate`, `doctor`, `view create`, `view build`, `view inspect`,
`view read`, `view write`, and `view export` run the Studio that the target
declares. The notebook's PEP 723 script block and its
[uv](https://docs.astral.sh/uv/) project, a `pyproject.toml` with a
`[project]` table, hold the declaration. A declared Studio is what makes the
notebook reproducible, and it is what a sandboxed marimo kernel installs.
`open`, `serve`, `site`, `notebook`, and `starters` run the invoked Studio.

| The target declares                                           | Studio that runs                      | How it runs                                                                            |
| ------------------------------------------------------------- | ------------------------------------- | -------------------------------------------------------------------------------------- |
| No `marimo-studio`, or `marimo-studio` without a version      | The invoked Studio                    | In place, or through `uv run` to add extras the views need                             |
| A version range that includes the invoked version             | The invoked Studio                    | In place, or through `uv run` to add extras the views need                             |
| A version range that excludes the invoked version             | The version uv resolves in that range | Through `uv run`                                                                       |
| An exact version                                              | That version                          | In place when it is the invoked version, otherwise `uv run`                            |
| A direct URL in `dependencies` or a `[tool.uv.sources]` entry | The build that reference names        | In place when the invoked Studio came from it, otherwise `uv run`                      |
| A [pixi](https://pixi.sh/) workspace                          | The workspace's Studio                | In place inside `pixi run`. Elsewhere the command prints the `pixi run` command to use |

A direct URL decides first, then an exact version, then a `[tool.uv.sources]`
entry, then a range, across the script block and the uv project. A uv
project's `uv.lock` sets what `uv run --frozen` installs when the declared
Studio runs. A range that includes the invoked version keeps the invoked
Studio, whatever version the lock records. Invoked from a source checkout,
Studio adds the checkout with `--with-editable` when the declaration admits
its version.

When a command runs through uv, Studio says so on stderr before the work
starts. With `--json`, the line is a `studio-environment` diagnostic (see
[Errors and JSON](errors-and-json.md#studio-environment)). A command that
keeps the invoked Studio prints one line:

```console
marimo-studio 0.4.3 runs this command through uv, which adds marimo-studio[deno]==0.4.3.
```

When the declaration selects another Studio, uv prepares it first, and the
message names both versions and the entry that decided:

```console
$ uvx marimo-studio==0.4.3 view export site --target pid.py --output _site
marimo-studio 0.4.2 runs this command instead of the invoked 0.4.3, because pyproject.toml declares it with marimo-studio = {url = "https://example.com/marimo_studio-0.4.2-py3-none-any.whl"} in [tool.uv.sources].
Pass --studio invoked to run the invoked marimo-studio 0.4.3 in its own environment instead. To declare the invoked Studio, run `uv remove marimo-studio && uv add marimo-studio==0.4.3`.
Error: Unsupported [tool.marimo-studio] field 'host': pid.py
marimo-studio 0.4.2, which pyproject.toml declares, reported the error above. Pass --studio invoked to run the invoked marimo-studio 0.4.3 in its own environment instead.
```

The last line follows any error the declared Studio reports. With `--json`,
each of its errors carries `details.studio` with its `version` and the
`declared_by` file.

Pass `--studio invoked` to run the invoked Studio in the Python environment
it was installed in, without uv. Use it to try a build against a project
without changing the project's pins. That environment must hold the extras
and view providers the target's views use. marimo still starts as
`--marimo` or the notebook's script block selects.

To make the invoked Studio the declared one, run the command the message
prints, such as `uv remove --script pid.py marimo-studio && uv add --script
pid.py "marimo-studio @ URL"` for a script block. For a uv project it leaves
out `--script` and also updates `uv.lock`. `uv add` writes the requirement,
and for a URL the `[tool.uv.sources]` entry. `uv remove` goes first because
`uv add` keeps an earlier version beside a new URL.

`view read` and `view write` on `view.toml` stay in the invoked Studio so a
broken manifest can be repaired directly. To pin Studio for an export in CI,
see [Export in CI with a pinned Studio](../guide/export.md#export-in-ci).

## `demo` {#demo}

```console
marimo-studio demo [--multi-notebook] [--json]
```

Creates an editable project in the current directory and uses `uvx` to start
marimo. Follow the link in the terminal to open the project.

By default, Studio creates `studio-demo/` and opens
[the dashboard](../guide/getting-started.md) beside `analysis.py`.

With `--multi-notebook`, Studio creates `studio-coin-lab/` and runs `theory.py`
and `lab.py` on separate marimo hosts. The link opens
[The Coin Lab](../guide/sites.md#try-the-coin-lab), where you can compare
both notebooks’ results.

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> to stop Studio and the hosts it started.
The files remain on disk. If the project folder exists, the command exits
before writing. Use [`open`](#open) to resume work.

With `--json`, the dashboard prints the same startup summary as
`open NOTEBOOK --json`. The multi-notebook demo prints the
[site summary](#site) with the editor link in `studio`, the default page in `url`, and a `views` list.

## Sites {#site}

```console
marimo-studio site sources [PATH] [--bind NAME HOST_ID NOTEBOOK_ID]... [--json]
marimo-studio site targets [SITE] [--json]
marimo-studio open SITE [--bind NAME HOST_ID NOTEBOOK_ID]... [--decide NAME DECISION OPTION]...
marimo-studio serve SITE [OPTIONS]
marimo-studio site export SITE --output DIR [--force] [--marimo TEXT] [--json]
```

`SITE` names a [site directory or its studio.toml](configuration.md#site).
`open SITE` opens the page editor. With `--json`, use `studio` for the editor
and `url` for the standalone default page.

`site sources` inspects a site or notebook file. It defaults to the current
site directory. The JSON result groups variables and named cells in
`sources[].items` with `name`, `kind`, `status`, and a short text `preview`.
An offline notebook stays stopped. `available` lists other running notebooks.

Use `site targets` to find the host and notebook IDs for an existing session.
It lists the notebooks of local marimo hosts and, with `SITE`, of the hosts
under `[hosts.NAME]` in that site's `studio.toml`, read without the site's
pages, so it works while a page folder is incomplete. Text output starts
with a `NAME HOST_ID NOTEBOOK_ID PATH` header. Each configured host that
refuses appears on standard error with its status, `unauthorized`,
`forbidden`, or `unavailable`, and a `cause` that names its URL and what
happened there, such as a `404` problem for a wrong path or no answer for a
wrong port. It also appears in the JSON `refused` list, and the command
then exits with status 1:

```json
{
  "schema": 1,
  "targets": [
    {
      "host_id": "hub",
      "notebook_id": "proj-vy3520knwts9dkne:nb-ts5q3espzb61mewp",
      "name": "Coin flips",
      "path": null,
      "gateway": false
    }
  ],
  "refused": []
}
```

`gateway` is `true` for a notebook that a running `marimo-studio open`
relays from the host that runs it. Bind the host that runs the notebook.

Each `--bind` selects a running notebook for a source in this invocation.
`HOST_ID` is a local host's ID or a configured host's name. Studio starts
nothing on a running host, except for a source named in `--decide`: it
starts that source's runtime with the answers and runs every cell once. See
[Build views over another host](../guide/other-hosts.md#host-questions).
`serve` uses the site's delivery settings and [reader options](#serve).
`site export` writes the pages and their recordings together into an
output directory outside the site folder. With `--json` it returns
`schema`, `site`, `output`, `entrypoint`, `pages` (each `page` with its
artifact `revision`), `files`, `bytes`, and `warnings`, the fields
[`view export`](#view-export) returns where they mean the same thing. See
[Combine notebooks in a site](../guide/sites.md).

## `open` {#open}

```console
marimo-studio open [OPTIONS] NOTEBOOK [-- MARIMO_ARGS]...
```

Serves the Studio shell, each view of `NOTEBOOK`, and the host API on loopback
ports until interrupted with <kbd>Ctrl</kbd>+<kbd>C</kbd>, or until the marimo
host serving `NOTEBOOK` stops.

| Argument / Option              | Type / Default | Behavior                                                                |
| ------------------------------ | -------------- | ----------------------------------------------------------------------- |
| `NOTEBOOK`                     | Required path  | Existing notebook file or directory                                     |
| `--marimo TEXT`                | `marimo`       | Command that starts marimo when no running host serves `NOTEBOOK`       |
| `--attach HOST_ID NOTEBOOK_ID` | Optional       | Attach to this running notebook (see [Shared options](#shared-options)) |
| `--json`                       | Flag           | Prints origins, launch URLs, API URL, and host record path as JSON      |

Studio attaches to a running [marimo host](glossary.md#marimo-host) serving
`NOTEBOOK` through marimo's discovery records, or starts one with `--marimo`.
It opens loopback ports chosen by the operating system:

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

When `NOTEBOOK` is a directory without `studio.toml`, `open` serves the host API, with `studio`
set to `null` and no views.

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
Serving the Studio API at http://127.0.0.1:54196/api/marimo/v1
  record /home/you/.local/state/marimo/hosts-v1/9c6f6591-2568-4f7c-bd84-edb06d05aee6.json
Press Ctrl+C to stop.
```

Each launch link signs one browser in once on its origin. The `notebook` link
opens the same editor as the Notebook pane. By default, the editor and
your views share a kernel. With `host = "browser"` each view has its own
kernel. When Studio attaches to an existing marimo host, it omits the
`notebook` link in terminal output and returns `null` in JSON.

With `--json`:

```json
{
  "api": "http://127.0.0.1:54196/api/marimo/v1",
  "controls": true,
  "controls_reason": null,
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

`controls` is `false` when the views' controls are read-only, and
`controls_reason` then says why with a `code` and a `message`:
`attached-host` when Studio attached to a marimo host it did not start,
whose discovery record grants no widget access, and `host-without-widgets`
when the host offers no operation that reads or sends widget state.
With `--json`, `open` also writes a `warning` diagnostic with the same
`code` to stderr, and without it prints the message once.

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
| `NOTEBOOK`                   | Required file     | Existing notebook `.py` file                                                              |
| `--host TEXT`                | `127.0.0.1`       | Listen address. `0.0.0.0`, `::`, or empty requires `--origin`                             |
| `--port INTEGER`             | `0` (`0..65535`)  | Listen port. With `0`, the operating system chooses a port                                |
| `--origin TEXT`              | Listening address | Public `http` or `https` origin readers open, such as `https://notebooks.example.com`     |
| `--base-url TEXT`            | `/`               | Path prefix kept by a reverse proxy, such as `/occupancy`                                 |
| `--token-password-file FILE` | Optional file     | File holding the password readers enter once to sign in                                   |
| `--no-token`                 | Flag              | Serve without reader sign-in                                                              |
| `--max-readers INTEGER`      | `4` (`>= 1`)      | Maximum concurrent reader marimo processes                                                |
| `--idle-timeout FLOAT`       | `600.0` (`> 0`)   | Seconds a reader's process stays running with no page open                                |
| `--max-copy-size INTEGER`    | `1000` (`>= 0`)   | Megabyte budget for files copied into each reader's private folder when cloning is absent |
| `--marimo TEXT`              | `marimo`          | Command that starts each reader's marimo host                                             |
| `--json`                     | Flag              | Prints listening address, public URLs, and reader settings as JSON                        |

Pass exactly one of `--token-password-file` and `--no-token`. A notebook with
`host = "browser"` requires [`view export`](#view-export) instead of `serve`.
Before listening, `serve` checks that files requiring a copy fit within
`--max-copy-size`. `GET <base-url>/health` returns `{"status":"healthy"}`.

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
  sign in with the password in ../readers.txt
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
  hosts server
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

| Argument / Option              | Type / Default            | Behavior                                                            |
| ------------------------------ | ------------------------- | ------------------------------------------------------------------- |
| `VIEW`                         | Optional view name        | Restrict validation to one view                                     |
| `--target PATH`                | Auto-discovered           | Notebook, project directory, or `pyproject.toml`                    |
| `--level static\|runtime`      | `static`                  | Check saved source, or also check every host against a notebook run |
| `--runtime-timeout FLOAT`      | `60.0` (`0 < x <= 300.0`) | Seconds the notebook run and its value reads may take               |
| `--marimo TEXT`                | `marimo`                  | Command that starts marimo for `--level runtime`                    |
| `--attach HOST_ID NOTEBOOK_ID` | Optional                  | Check this running notebook (see [Shared options](#shared-options)) |
| `--json`                       | Flag                      | Writes the validation report to stdout and issues to stderr         |

Use `--level static` to check cell names and variable definitions in the
saved source. Use `--level runtime` to check that the kernel produces the
outputs and values your view requests. Studio attaches to a running marimo
host for the notebook or starts one with `--marimo`. The command exits
with status 0 if all checks pass and 1 if any check fails.

Validation checks the page that the current sources build. A view whose
published development build is stale or missing is built and published
first, and the static evidence then holds a `view-build:VIEW` check that
names the revision it published.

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
marimo-studio doctor [PROVIDER] [--target PATH] [--studio declared|invoked] [--json]
marimo-studio doctor --dependencies [--target PATH] [--studio declared|invoked] [--json]
```

Checks installed view providers and tool availability, or compares declared and
installed Python dependencies when `--dependencies` is passed.

`--dependencies` checks the environment in which `open` starts the
notebook's kernel (see [Shared options](#shared-options)). For a notebook
whose PEP 723 script block lists `marimo`, Studio reruns the check through
uv in the environment it builds from that block. Packages that only the uv
project around the notebook declares are missing there, as they are for the
kernel. For other notebooks it checks the Python that runs Studio. The JSON
report's `environment` is `script` or `current`, and `missing-distribution`
and `missing-import` issues carry a `hint` for that environment.

| Argument / Option | Type / Default | Behavior                                                                                    |
| ----------------- | -------------- | ------------------------------------------------------------------------------------------- |
| `PROVIDER`        | Optional key   | Check one provider key, such as `marimo-studio/react`. Cannot combine with `--dependencies` |
| `--dependencies`  | Flag           | Compare notebook, project, provider, and runtime dependencies                               |
| `--target PATH`   | Optional path  | Include pixi tools for provider checks, or select the target for `--dependencies`           |
| `--json`          | Flag           | Writes the provider or dependency report as JSON                                            |

Without `--dependencies`, the report ends with a Studio section: the
invoked Studio, the Studio the target declares, and which one runs commands
for the target and why (see [Which Studio runs a command](#which-studio-runs)).
`--json` adds it as `studio`, with `invoked` (`version`, optional `source`),
`declared` (`path` and `entry`, or `null`), `runs` (`invoked` or
`declared`), `reenters`, `reason`, and `adds`. `reason` is `installed`,
`requirements`, `declared`, `invoked` for `--studio invoked`, or
`environment` inside a pixi workspace.

```console
$ marimo-studio doctor --target pid.py
...
Studio
  invoked   marimo-studio 0.4.3
  declared  pyproject.toml: marimo-studio = {url = "https://example.com/marimo_studio-0.4.2-py3-none-any.whl"} in [tool.uv.sources]
  runs      The declared Studio runs through uv, because the invoked Studio does not satisfy the declaration. Pass --studio invoked to run the invoked marimo-studio 0.4.3 in its own environment instead.
```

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

Lists saved cells of the target notebook with index, kind (`output` or
`compute`), line number, cell name, opaque `CellRef`, and defined variables.

| Option                         | Type / Default            | Behavior                                                           |
| ------------------------------ | ------------------------- | ------------------------------------------------------------------ |
| `--target PATH`                | Auto-discovered           | Notebook, project directory, or `pyproject.toml`                   |
| `--cell TEXT`                  | Repeatable                | Select a cell by reference, name, or zero-based index              |
| `--context selected\|upstream` | `selected`                | Return selected cells only, or include every cell they depend on   |
| `--include-code`               | Flag                      | Include complete cell source                                       |
| `--output-expressions`         | Flag                      | Return only cells that end with an output expression               |
| `--limit INTEGER`              | `>= 1`                    | Return at most this many cells                                     |
| `--runtime`                    | Flag                      | Add latest execution status and bound variables from a marimo host |
| `--runtime-timeout FLOAT`      | `60.0` (`0 < x <= 300.0`) | Seconds the runtime inspection may take                            |
| `--marimo TEXT`                | `marimo`                  | Command that starts marimo when `--runtime` finds no running host  |
| `--attach HOST_ID NOTEBOOK_ID` | Optional                  | Read this running notebook (see [Shared options](#shared-options)) |
| `--json`                       | Flag                      | Writes the `InspectionResult` document to stdout                   |

Add `--runtime` to see which cells ran and which variables the kernel
currently holds, including types and short previews when available. Studio
reads the existing session or starts marimo with `--marimo` and runs
every cell once.

**Example:**

```sh
# --target              Notebook to inspect
# --output-expressions  Cells that end in an expression

marimo-studio notebook inspect \
  --target analysis.py \
  --output-expressions
```

**Errors:** `invalid-inspection-request` (exit 2), `configuration-error`,
`notebook-source-error`, `runtime-timeout`, `no-host-record`.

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
| `--target PATH`       | Auto-discovered                 | Notebook, project directory, or `pyproject.toml`                       |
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
  create /home/you/studio/analysis/dashboard/src/lib/use-marimo-value.ts
  create /home/you/studio/analysis/dashboard/src/main.tsx
  create /home/you/studio/analysis/dashboard/src/marimo-studio.d.ts
  create /home/you/studio/analysis/dashboard/src/style.css
  create /home/you/studio/analysis/dashboard/view.toml
  update /home/you/analysis.py
    tool.marimo-studio.default: None -> 'dashboard'
```

When the command changes the notebook's PEP 723 script block, each changed
setting follows the `update` line, and `--json` lists it in
`header_changes` as `key`, `before`, and `after`. The first view of a
standalone notebook adds the requirement that installs the invoked Studio
again, narrows `requires-python` to the versions Studio supports, and sets
`tool.marimo-studio.default`. The requirement is `marimo-studio==VERSION`,
or `marimo-studio @ URL` for a Studio installed from a URL, such as a
preview wheel, so uv and sandboxed kernels can install it. `--dry-run` reports the same changes without
writing.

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
| `--target PATH`                     | Auto-discovered    | Notebook, project directory, or `pyproject.toml`            |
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

With `--json`, the output also includes `files`, `view_generation`,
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

| Argument / Option                 | Type     | Behavior                                                                                                           |
| --------------------------------- | -------- | ------------------------------------------------------------------------------------------------------------------ |
| `VIEW`                            | Required | View name                                                                                                          |
| `PATH`                            | Required | Project-relative POSIX path of an editable source document                                                         |
| `--expected-revision REVISION`    | Required | Content revision from `view read --json`                                                                           |
| `--catalog-generation GENERATION` | Required | 64-character lowercase hex catalog generation from `view read --json`                                              |
| `--view-generation GENERATION`    | Required | 64-character lowercase hex view generation from `view read --json`                                                 |
| `--from FILE\|-`                  | Required | Replacement UTF-8 file path, or `-` to read from standard input                                                    |
| `--target PATH`                   | Optional | Notebook, project directory, or `pyproject.toml`                                                                   |
| `--json`                          | Flag     | Writes `path`, the new `revision`, `catalog_generation`, and `view_generation` to stdout, ready for the next write |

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

| Argument / Option | Type / Default              | Behavior                                           |
| ----------------- | --------------------------- | -------------------------------------------------- |
| `VIEW`            | Required view name          | View to hold                                       |
| `--owner TEXT`    | Required (1..256 chars)     | Non-blank label identifying the holder             |
| `--ttl FLOAT`     | `300.0` (`0 < x <= 3600.0`) | Seconds before the hold expires automatically      |
| `--target PATH`   | Auto-discovered             | Notebook, project directory, or `pyproject.toml`   |
| `--json`          | Flag                        | Writes the hold record and release token to stdout |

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
marimo-studio view export VIEW --output DIRECTORY [OPTIONS] [-- MARIMO_ARGS]...
```

Builds `VIEW` for `production` and writes a folder of static files to
`DIRECTORY`. See [Export a view](../guide/export.md) for `snapshot` and
`browser` exports.

| Argument / Option          | Type / Default  | Behavior                                                                |
| -------------------------- | --------------- | ----------------------------------------------------------------------- |
| `VIEW`                     | Required        | View to export                                                          |
| `-o`, `--output DIRECTORY` | Required        | Destination directory. Must be empty unless `--force` is set            |
| `--force`                  | Flag            | Replace an existing non-empty output directory once the export succeeds |
| `--record-timeout SECONDS` | `30.0` (`> 0`)  | Fail when recording one state exceeds this duration                     |
| `--marimo TEXT`            | `marimo`        | Command that starts marimo for recording                                |
| `--target PATH`            | Auto-discovered | Notebook, project directory, or `pyproject.toml`                        |
| `--json`                   | Flag            | Writes the export summary to stdout and progress events to stderr       |

For a `snapshot` export, Studio starts a private marimo host on a copy of the
notebook's folder, runs the cells, records the values and cell outputs the
view's hosts show (plus every state in `states.yaml`), and writes a
marimo-export recording beside the built page. Open exported folders over HTTPS
or `localhost` so Web Crypto can verify recorded file digests.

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
Serve the folder over HTTP to open it, for example with `python -m http.server --bind 127.0.0.1 --directory /home/you/dist/dashboard`.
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
