---
title: CLI
description: Every marimo-studio command, argument, option, default, output, and exit status.
---

# CLI

```console
marimo-studio [--version] [-h] COMMAND [ARGS]...
```

| Command                           | Does                                               |
| --------------------------------- | -------------------------------------------------- |
| [`open`](#open)                   | Open a notebook in Studio                          |
| [`check`](#check)                 | Check a notebook's views                           |
| [`export`](#export)               | Export views as static files                       |
| [`serve`](#serve)                 | Serve views to readers                             |
| [`results`](#results)             | List the cells and values a page can show          |
| [`demo`](#demo)                   | Create an example dashboard and open it            |
| [`view list`](#view-list)         | List a notebook's views                            |
| [`view starters`](#view-starters) | List what a new view can start from                |
| [`view create`](#view-create)     | Add a view to a notebook                           |
| [`view build`](#view-build)       | Build a view's page                                |
| [`view inspect`](#view-inspect)   | Show a view's files, problems, and last build      |
| [`view default`](#view-default)   | Show a view first                                  |
| [`view rename`](#view-rename)     | Rename a view                                      |
| [`view remove`](#view-remove)     | Remove a view and its files                        |
| [`view read`](#view-read)         | Print one of a view's files                        |
| [`view write`](#view-write)       | Replace one of a view's files                      |
| [`view hold`](#view-hold)         | Keep the current page while several files change   |
| [`view release`](#view-release)   | End a hold, so the next build includes the changes |

Run a command on demand with [uv](https://docs.astral.sh/uv/), for example
`uvx marimo-studio demo`. A command that runs the notebook also needs
[marimo and the packages it imports](../guide/work-in-studio.md#open-a-notebook).

## Name the notebook {#name-the-notebook}

A command takes the notebook first, as marimo's commands do, then the view:

```console
marimo-studio view build analysis.py dashboard
```

Leave the notebook out in a folder whose
[configuration](configuration.md#where-studio-finds-configuration) names it. For
[several notebooks](../guide/several-notebooks.md), pass the folder that holds
`studio.toml`.

## Shared options

| Option                   | Default  | Behavior                                                                                                                                                                                                                                                  |
| ------------------------ | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--json`                 | Off      | Prints one JSON document to stdout and diagnostics to stderr as JSON Lines. [Errors and JSON](errors-and-json.md) defines both                                                                                                                            |
| `--marimo TEXT`          | `marimo` | Command that runs marimo, such as `"uv run marimo"`. Studio runs it in the notebook's folder, so give absolute paths inside it. On `open`, `check`, `export`, and `serve`                                                                                 |
| `--sandbox/--no-sandbox` | Asks     | Runs the notebook in an isolated environment with the packages its script header lists, as `marimo edit --sandbox` does. Without either, a command that starts marimo asks when marimo would. On `open`, `check`, `export`, and `serve`                   |
| `--attach NOTEBOOK_ID`   |          | Uses the running notebook with this ID in `marimo pair list`. Write `--attach NAME=NOTEBOOK_ID` for a notebook [the configuration names](configuration.md#other-notebooks), and `HOST/NOTEBOOK_ID` for one on a [server it names](configuration.md#hosts) |
| `-- ARGS`                |          | Passes the remaining arguments to the notebook, where [`mo.cli_args()`](https://docs.marimo.io/api/cli_args/) reads them                                                                                                                                  |
| `-h`, `--help`           |          | Prints the command's help                                                                                                                                                                                                                                 |

`--attach` is refused when that notebook runs from another file of this machine.
A path this machine does not have, such as one inside a container, is accepted.

Studio asks about a sandbox when the script header lists packages and a person is
at the terminal. It does not ask with `--json`, inside a sandbox, or about a
notebook that marimo already has open. `--sandbox`, `--watch`, and `-- ARGS` do
nothing for such a notebook, and `open` and `check --runtime` say so
(`options-ignored`).

`check`, `export`, and the `view` commands that read a view run again through
uv when its views or script metadata declare requirements missing from the
active environment, such as `marimo-studio[deno]`. A notebook that asks for
another Studio version runs that version, and the command says so.

## `open` {#open}

```console
marimo-studio open [OPTIONS] [NOTEBOOK] [-- ARGS]...
```

Opens Studio in the browser, on ports of this machine, until you press
<kbd>Ctrl</kbd>+<kbd>C</kbd> or the marimo that serves the notebook stops.

| Option       | Behavior                                                                         |
| ------------ | -------------------------------------------------------------------------------- |
| `--headless` | Prints the link without opening the browser. `--json` implies it                 |
| `--watch`    | Reloads the notebook when another editor saves it, as `marimo edit --watch` does |

```text
        Open analysis.py in Studio

        ➜  URL: http://127.0.0.1:54197/open#key=...
```

The link signs one browser in once.

Studio uses the marimo that already has the notebook open and shows the results
it has. Otherwise it starts one and runs every cell once. When several have the
notebook open, `open` stops and lists an `--attach` option for each. `open` warns
when a running notebook has no results (`notebook-without-results`), has stopped
(`notebook-without-runtime`), or was started outside Studio, which leaves its
controls read-only (`notebook-limited`). When Studio runs the cells and some
fail, `open` names the first one and its error (`cell-execution-error`).

With `--json`, `open` prints a link for each view and Studio's
[host API](studio-api.md#the-host-protocol) for scripts:

```json
{
  "api": "http://127.0.0.1:54196/api/marimo/v1",
  "attach": "nb-tzrx0a93kr9ctcpb",
  "controls": true,
  "notebook": "http://127.0.0.1:54195/?access_token=...",
  "origins": { "studio": "http://127.0.0.1:54197" },
  "record": "/home/you/.local/state/marimo-studio/hosts-v1/9c6f6591-2568-4f7c-bd84-edb06d05aee6.json",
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

`notebook` opens marimo's editor, and is `null` when Studio did not start marimo.
`controls` tells whether readers of a page can move the notebook's controls.
`record` is a private file with the API's address and token. A notebook the
configuration names has its `attach` and `notebook` under its name in `sources`.

**Errors:** `configuration-error`, `no-host-record`, `host-startup-error`,
`host-stopped`, `view-project-error`, `protocol-error`.

## `check` {#check}

```console
marimo-studio check [OPTIONS] [NOTEBOOK] [VIEW] [-- ARGS]...
```

Finds the cells and values a page names that the notebook does not have, and
pages that do not build. Without `VIEW`, checks every view.

| Option                    | Default           | Behavior                                     |
| ------------------------- | ----------------- | -------------------------------------------- |
| `--runtime`               | Off               | Also checks the results the pages read       |
| `--runtime-timeout FLOAT` | `60.0` (to `300`) | Seconds the notebook may take to run         |
| `--strict`                | Off               | Whether warnings return a non-zero exit code |

```text
error[projection-value-variable-not-found]: The notebook has no variable 'revenu': write 'revenue'.
 --> studio/analysis/dashboard/index.html:66:9

Found 1 issue.
```

`--runtime` reads the results of the marimo that has the notebook open. If its
cells have not run there, Studio runs them in a private copy of the notebook's
folder. If the notebook is not open, Studio starts marimo in place, and stops it
again.

When a cell fails, `check` names the cell that failed first, its error, and what
the page needs it for.

Exits with status 1 when it finds an error. See
[Check codes](errors-and-json.md#check-codes).

**Errors:** `configuration-error`, `view-not-found`, `runtime-timeout`,
`no-host-record`, `host-startup-error`.

## `export` {#export}

```console
marimo-studio export [OPTIONS] [NOTEBOOK] [VIEW] -o DIRECTORY [-- ARGS]...
```

Runs the notebook in a private copy of its folder and writes a folder of static
files. Without `VIEW`, the folder holds every view below its name and opens on
the default one. See [Export a view](../guide/export.md).

| Option                     | Default  | Behavior                                                |
| -------------------------- | -------- | ------------------------------------------------------- |
| `-o`, `--output DIRECTORY` | Required | Folder to save the pages to                             |
| `-f`, `--force`            | Off      | Replaces the folder if it already holds files           |
| `--record-timeout FLOAT`   | `30.0`   | Seconds the notebook may take for each recorded setting |

With `--attach`, Studio records the state a running notebook has and runs none of
its cells, as [Record a running notebook](../guide/export.md#record-a-running-notebook)
describes.

```sh
marimo-studio export analysis.py dashboard -o dist/dashboard
```

```text
Exported dashboard to dist/dashboard.
Try it with `python -m http.server --directory dist/dashboard`.
```

When cells fail in the state the page opens with, `export` keeps the folder,
names each cell and its error, and exits with status 1, as `marimo export` does.
With `--json`, `ok` is then `false` and `failures` lists the cells:

```json
{
  "bytes": 20773546,
  "entrypoint": "/home/you/dist/dashboard/index.html",
  "failures": [],
  "files": 370,
  "notebook": "/home/you/analysis.py",
  "ok": true,
  "output": "/home/you/dist/dashboard",
  "revision": "sha256:fdb6a2d58e0fd685b6132fbabab32f7731c01606b21bcf12eed266a0b35c3126",
  "schema": 1,
  "view": "dashboard",
  "warnings": []
}
```

stderr carries one `progress` event per step (see
[Progress events](errors-and-json.md#progress-events)).

**Errors:** `view-not-found`, `view-project-error`, `recorded-states-invalid`,
`export-error`, `browser-configuration-too-large`, `no-host-record`,
`host-startup-error`.

## `serve` {#serve}

```console
marimo-studio serve [OPTIONS] [NOTEBOOK] [-- ARGS]...
```

Builds every view and serves them on one address until you press
<kbd>Ctrl</kbd>+<kbd>C</kbd>. Each reader runs the notebook in a private copy of
its folder. See [Serve views to readers](../guide/serve.md).

| Option                       | Default               | Behavior                                                                           |
| ---------------------------- | --------------------- | ---------------------------------------------------------------------------------- |
| `-p`, `--port INTEGER`       | Any free port         | Port to listen on                                                                  |
| `--host TEXT`                | `127.0.0.1`           | Address to listen on. `0.0.0.0` and `::` need `--proxy`                            |
| `--proxy TEXT`               | The listening address | Address of the reverse proxy readers open, such as `https://notebooks.example.com` |
| `--base-url TEXT`            | `/`                   | Path the reverse proxy keeps, such as `/occupancy`                                 |
| `--headless`                 | Off                   | Prints the link without opening the browser                                        |
| `--token/--no-token`         | `--token`             | Asks readers for a password, or lets every reader in                               |
| `--token-password TEXT`      | A random one          | Password readers sign in with                                                      |
| `--token-password-file TEXT` |                       | File that holds the password, or `-` for stdin                                     |
| `--session-ttl INTEGER`      | `120`                 | Seconds a reader's notebook keeps running with no page open                        |
| `--max-readers INTEGER`      | `4`                   | Readers who can run the notebook at once                                           |
| `--max-copy-size INTEGER`    | `1000`                | Megabytes each reader's copy of the folder may hold                                |

```text
        Serving analysis.py

        ➜  URL: http://127.0.0.1:8080/
        ➜  Password: 41yikF7ElLKXBUDxxtfcdw
```

`serve` refuses a notebook with `runtime = "browser"`. [Export](#export) it instead.
`GET <base-url>/health` answers `{"status":"healthy"}`.

A notebook with `delivery = "recorded"` in the configuration runs once, before
`serve` listens, and every reader sees those results. `--attach` records them from
a running notebook instead.

With `--json` (`authentication` is `"password"` or `"none"`, and `password` is
there when `serve` made it):

```json
{
  "authentication": "password",
  "health": "http://127.0.0.1:8080/health",
  "listening": "127.0.0.1:8080",
  "max_readers": 4,
  "password": "41yikF7ElLKXBUDxxtfcdw",
  "session_ttl": 120,
  "url": "http://127.0.0.1:8080/",
  "views": [{ "url": "http://127.0.0.1:8080/dashboard/", "view": "dashboard" }]
}
```

**Errors:** `usage-error`, `configuration-error`, `view-project-error`,
`no-host-record`, `host-startup-error`.

### Copy size {#copy-size}

Studio creates each reader's copy under `TMPDIR`. Filesystems with copy-on-write
clones, such as APFS on macOS and Btrfs on Linux, store a file once until the
reader changes it. Elsewhere every file is copied, and `serve` stops before it
listens when a copy would exceed `--max-copy-size`. Keep large data that no
reader changes outside the folder and refer to it by its absolute path, or set
`TMPDIR` to a folder on a filesystem that clones.

## `results` {#results}

```console
marimo-studio results [OPTIONS] [NOTEBOOK]
```

Lists the named cells and the variables of a running notebook with their status
and latest value. The command runs nothing. It exits with status 1 when the
notebook is not running, or none of a folder's notebooks is.

```text
total_next_half  variable  ready  964
total            cell      ready  'Total 964'
```

The first column is the name to write on the page.

With `--json`, each entry of `notebooks[].results` has the `reference` a page
writes, its `kind` (`cell` or `variable`), its `status`, and a `preview`.
`notebooks[].status` is `connected`, `offline`, `ambiguous` when several marimos
have the notebook open, or `unavailable`. `notebooks[].shows` tells whether the
results are `live`, `saved` from an earlier runtime, still `running`, or `none`.

## `demo` {#demo}

```console
marimo-studio demo [--multi-notebook] [--headless] [--json]
```

Creates `studio-demo/` in the current directory and opens
[the dashboard](../guide/getting-started.md) beside its notebook, `analysis.py`.
The command starts marimo with `uvx`. The files stay when you stop Studio, and
[`open`](#open) resumes your work. If the folder exists, the command writes
nothing.

`--multi-notebook` creates `studio-coin-lab/`, whose views
[use two notebooks](../guide/several-notebooks.md#the-coin-lab).

## `view list` {#view-list}

```console
marimo-studio view list [NOTEBOOK] [--json]
```

```text
dashboard  marimo-studio/vanilla  default
report     marimo-studio/typst
```

With `--json`, the output also has the configuration, the folders that hold the
views and their build state, and `launch_requirements`, the packages the views
need.

## `view starters` {#view-starters}

```console
marimo-studio view starters [NOTEBOOK] [--json]
```

Lists each [starter](glossary.md#starter) with its settings, and says what to
install for one that is unavailable. With `NOTEBOOK`, Studio also looks for tools
in the environment its pixi metadata declares. A
[view provider](provider-api.md) that could not load is listed with the reason.

## `view create` {#view-create}

```console
marimo-studio view create [OPTIONS] [NOTEBOOK] VIEW
```

Creates a view from a starter, and adds `[tool.marimo-studio]` to the notebook's
script header with the first one. View names match `[a-z][a-z0-9-]*`.

| Option                | Default                         | Behavior                                       |
| --------------------- | ------------------------------- | ---------------------------------------------- |
| `--starter ID`        | `marimo-studio/vanilla:default` | Starter from [`view starters`](#view-starters) |
| `--title TEXT`        | Made from `VIEW`                | Title of the page                              |
| `--setting KEY=VALUE` |                                 | One of the starter's settings. Repeat for more |
| `--make-default`      | Off                             | Shows this view first                          |
| `--dry-run`           | Off                             | Shows what would change                        |

```sh
# --starter  React app starter

marimo-studio view create analysis.py dashboard \
  --starter marimo-studio/react:default
```

**Errors:** `invalid-view-name`, `view-exists`, `starter-not-found`,
`configuration-error`, `view-project-error`, `dependency-error`,
`notebook-unsaved`.

## `view build` {#view-build}

```console
marimo-studio view build [--profile development|production] [NOTEBOOK] VIEW [--json]
```

Builds a view's page. `open` builds the `development` profile as you save, and
`serve` and `export` build `production`.

**Errors:** `view-not-found`, `view-project-error` (carries the first error
diagnostic), `publication-held`, `configuration-error`, `dependency-error`.

## `view inspect` {#view-inspect}

```console
marimo-studio view inspect [NOTEBOOK] VIEW [--json]
```

```text
dashboard  marimo-studio/vanilla
  studio/analysis/dashboard/view.toml
  studio/analysis/dashboard/index.html
  studio/analysis/dashboard/AGENTS.md
  build current
```

`build` is `current`, `stale`, or `unbuilt`. Problems follow, written as `check`
writes them. With `--json`, the output also has the view's revisions, the latest
build, and any publication hold.

**Errors:** `view-not-found`, `configuration-error`.

## `view default` {#view-default}

```console
marimo-studio view default [NOTEBOOK] VIEW [--json]
```

Shows a view first, when a reader opens the notebook's address without a view.

**Errors:** `view-not-found`, `configuration-error`, `notebook-unsaved`.

## `view rename` {#view-rename}

```console
marimo-studio view rename [NOTEBOOK] VIEW NEW_NAME [--json]
```

Renames a view, its folder, and its address.

**Errors:** `view-not-found`, `invalid-view-name`, `view-exists`, `view-in-use`,
`view-rename-error`, `notebook-unsaved`.

## `view remove` {#view-remove}

```console
marimo-studio view remove [-y] [NOTEBOOK] VIEW [--json]
```

Removes a view and its files, after asking. `-y`, or `--yes`, removes without
asking, and is required with `--json` and in a script. A notebook keeps at least
one view.

**Errors:** `usage-error`, `view-not-found`, `last-view`, `view-in-use`,
`view-deletion-error`, `notebook-unsaved`.

## Edit files from a script {#edit-files}

A person edits a view's files in Studio or in any editor. These commands let a
program edit them without overwriting someone else's change.

### `view read` {#view-read}

```console
marimo-studio view read [NOTEBOOK] VIEW PATH [--json]
```

Prints one of a view's files. `PATH` is relative to the view, such as
`src/App.tsx` or `view.toml`. `--json` adds the `revision`,
`catalog_generation`, and `view_generation` that [`view write`](#view-write)
takes.

**Errors:** `view-not-found`, `source-not-found`, `invalid-source-encoding`,
`source-too-large`.

### `view write` {#view-write}

```console
marimo-studio view write [NOTEBOOK] VIEW PATH \
  --expected-revision REVISION \
  --catalog-generation GENERATION \
  --view-generation GENERATION \
  --from FILE|- [--json]
```

Replaces one of a view's files with the text in `FILE`, or from stdin with `-`,
unless the file or the view changed since `view read`. `--json` prints the new
`revision` with both generations for the next write.

**Errors:** `source-conflict`, `view-generation-conflict`,
`workspace-generation-conflict`, `source-not-found`, `source-read-only`,
`invalid-source-encoding`, `invalid-source-content`, `source-too-large`.

### `view hold` {#view-hold}

```console
marimo-studio view hold [NOTEBOOK] VIEW --owner TEXT [--ttl FLOAT] [--json]
```

Keeps the current page while you change several files. Builds fail with
`publication-held` until [`view release`](#view-release), or until `--ttl`
seconds pass (300 by default, at most 3600). Prints the token to release it with.

**Errors:** `usage-error`, `view-not-found`, `publication-held`.

### `view release` {#view-release}

```console
marimo-studio view release [NOTEBOOK] VIEW --token TEXT [--json]
```

Ends a hold, so the next build includes the changes.

**Errors:** `view-not-found`, `publication-held` for another hold's token.
