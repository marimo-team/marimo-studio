---
title: Configuration
description: The [tool.marimo-studio] table, studio.toml, view.toml schema 2, the states.yaml recording plan, file locations, and environment variables.
---

# Configuration

Choose where to save a setting according to what it affects.

| Setting or file        | What you configure                                                   | Location                                            |
| ---------------------- | -------------------------------------------------------------------- | --------------------------------------------------- |
| `[tool.marimo-studio]` | The notebook's default view, result hosts, and directory paths       | Notebook PEP 723 metadata block or `pyproject.toml` |
| `studio.toml`          | Named notebooks, delivery settings and pages                         | Site root                                           |
| `view.toml`            | One view's provider, capabilities, cells, options, values, and rules | Root of each view project                           |
| `states.yaml`          | Recording plan of control values for static export                   | Root of a view project (optional)                   |

## `[tool.marimo-studio]` {#tool-marimo-studio}

A standalone notebook stores `[tool.marimo-studio]` in its
[PEP 723](https://peps.python.org/pep-0723/) `# /// script` TOML block.
You can declare the minimum Studio version alongside the default view.

```python
# /// script
# requires-python = ">=3.10,<3.15"
# dependencies = ["marimo-studio>=0.4.1"]
#
# [tool.marimo-studio]
# default = "dashboard"
# ///
```

| Field                   | Type                          | Default                                         | Behavior                                                                                                                 |
| ----------------------- | ----------------------------- | ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `default`               | View name                     | Required with views                             | View that `open` selects first and `serve` redirects `/` to. `view create` writes it with the first view                 |
| `title`                 | String                        | Omitted                                         | Adds a bar with this name to every page, which links the views                                                           |
| `views`                 | Array of view names           | Omitted                                         | Order of the views in that bar. Others follow by name. It can name a view that has no folder yet, which `check` warns of |
| `host`                  | `"server"` or `"browser"`     | `"server"`                                      | Default result host. `"browser"` runs the notebook in [Pyodide](https://pyodide.org/) in the reader's browser            |
| `view_root`             | Relative path                 | `studio/<stem>/`                                | Directory holding the notebook's view projects                                                                           |
| `state_dir`             | Relative path                 | See [Files Studio writes](#files-studio-writes) | Directory for build state, organized by notebook path hash                                                               |
| `provider_dependencies` | Array of PEP 508 requirements | Omitted                                         | Third-party provider requirements Studio added to script `dependencies`. Rejected in `pyproject.toml`                    |
| `notebook`              | Relative path                 | Required in `pyproject.toml`                    | Notebook `.py` file inside the project directory. Valid only in `pyproject.toml`                                         |

[Other notebooks](#other-notebooks) go in `sources` tables, and the servers they
run on in [`hosts`](#hosts) tables.

Studio rejects unknown fields with `configuration-error`. Paths resolve from
the file holding the table, must stay relative, and cannot start with `~`.

[`view create`](cli.md#view-create) adds the block if needed and records
the installed Studio version in `dependencies`. It adds the
`deno` extra for React, Svelte, and Notebook Kit views and the `typst` extra
for Typst views. Third-party providers record their exact version in both
`dependencies` and `provider_dependencies`.

### In `pyproject.toml`

A Python project stores the table in `pyproject.toml` and names its notebook:

```toml
[project]
name = "analysis"
version = "0.1.0"
dependencies = ["marimo-studio"]

[tool.marimo-studio]
notebook = "analysis.py"
default = "dashboard"
```

`notebook` must stay inside the project directory. `provider_dependencies` is
rejected in `pyproject.toml`: manage provider packages through the project's
own dependency list. Configuring the same notebook in both its script block and
`pyproject.toml` fails with `configuration-error` (`Keep one configuration
source.`).

### Where Studio finds configuration {#where-studio-finds-configuration}

A command takes a notebook, or a folder with a `studio.toml` or
`pyproject.toml`. Without one, Studio walks from the current directory up through parent directories until it finds a `studio.toml`, a
`pyproject.toml`, or a `*.py` notebook holding `[tool.marimo-studio]`. Two
configured notebooks in the same directory fail with `configuration-error`
(`Pass a notebook path.`).

## Other notebooks {#other-notebooks}

A `sources.NAME` table adds a notebook views read by name.
[Use another notebook](../guide/several-notebooks.md) shows the workflow. Write it
as `[tool.marimo-studio.sources.NAME]` in a script block or `pyproject.toml`,
and as `[sources.NAME]` in `studio.toml`:

| Field      | Type                        | Default     | Behavior                                                                                             |
| ---------- | --------------------------- | ----------- | ---------------------------------------------------------------------------------------------------- |
| `notebook` | Relative path               | Omitted     | Notebook `.py` file below the configuration's folder. Without it, `--attach` names a running one     |
| `attach`   | `"HOST/NOTEBOOK_ID"`        | Omitted     | The notebook on a server that [`hosts`](#hosts) names, by the server's ID of it. Excludes `notebook` |
| `delivery` | `"private"` or `"recorded"` | `"private"` | Under `serve`, `"private"` gives each reader a copy, and `"recorded"` shares one recording           |

A name starts with a lowercase letter and holds lowercase letters, digits, and
dashes.

### Servers {#hosts}

A `hosts.NAME` table gives the address of a server that offers marimo's host
protocol. [Use a notebook on another server](../guide/other-hosts.md) shows the
workflow. Names follow the rule above. Set `url` and one of the other two:

| Field        | Type   | Behavior                                                                                                                               |
| ------------ | ------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| `url`        | String | Address of the server's API with its base path, such as `https://hub.example.com/api/host/v1`. `http` works for your own machine alone |
| `token_env`  | String | Environment variable that holds the bearer token                                                                                       |
| `token_file` | Path   | File that holds the bearer token, outside the configuration's folder. `~` expands                                                      |

### `studio.toml` {#studio-toml}

A folder can hold the fields of `[tool.marimo-studio]` at the top level of a
`studio.toml` instead. Views live in `views/` unless `view_root` names another
folder. `notebook` is optional here. When it is set, names without a prefix mean
that notebook.

## Files Studio writes {#files-studio-writes}

```text
analysis.py
studio/analysis/              view_root (commit this directory)
  dashboard/                  view project containing view.toml
  .owners/dashboard.toml      random view generation, ignored via .gitignore
  .locks/                     filesystem locks, ignored via .gitignore
__marimo__/studio/analysis/   replaceable build state
  dashboard/.artifacts/
```

Studio writes an owner generation record when loading a view without one so
`view write --view-generation` and the Studio shell detect when a view is
replaced under the same name. `.owners/` and `.locks/` each contain a
`.gitignore` so fresh checkouts generate their own records.

Studio selects the build state directory from the first match:

1. `MARIMO_STUDIO_STATE_DIR` (one subdirectory per notebook, named by a hash of
   the notebook's path)
2. `state_dir` in `[tool.marimo-studio]` (same hashed layout)
3. `__marimo__/studio/<stem>/` beside the notebook, or under
   `PYTHONPYCACHEPREFIX` when Python sets it

`view_root` cannot sit inside the build state directory.

## `view.toml` {#view-toml}

Every view project contains `view.toml` using schema 2:

```toml
schema = 2
provider = "marimo-studio/react"
capabilities = ["run", "controls", "values"]
cells = ["regions"]
rules = ["rules.py"]

[options]
main = "src/main.tsx"

[values.order-counts]
variable = "orders"
transform = "transforms.py:count_by_region"
accept = ["application/json"]
```

### Top-level fields

| Field          | Type                 | Required | Behavior                                                                                                                                                                                                                              |
| -------------- | -------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema`       | `2`                  | Yes      | Manifest schema version                                                                                                                                                                                                               |
| `provider`     | `"<package>/<name>"` | Yes      | Provider key that inspects and builds the view                                                                                                                                                                                        |
| `capabilities` | Array of strings     | Yes      | Distinct words from `values`, `controls`, `run`, `edit`, `execute`, `code`. `[]` makes a read-only view                                                                                                                               |
| `cells`        | Array of strings     | No       | Names of up to 256 cells whose output, console, and error the page's scripts read. They join the cells the page's `<marimo-cell>` hosts show. See [What a page receives](../concepts/grants-and-capabilities.md#what-a-page-receives) |
| `title`        | String               | No       | Name of the view in navigation. Defaults to one made from its folder name                                                                                                                                                             |
| `options`      | Table                | No       | Provider options containing JSON scalars, finite numbers, arrays, or tables. Unknown keys fail validation                                                                                                                             |
| `values`       | Table of tables      | No       | Up to 256 declared values. Each name matches `[A-Za-z_][A-Za-z0-9_-]{0,127}`                                                                                                                                                          |
| `rules`        | Array of paths       | No       | Project-relative `.py` files (at most 1 MiB UTF-8 each) defining top-level `register(rules)` for value reads                                                                                                                          |

Studio rejects unknown top-level fields with `view-manifest-invalid` (or
`configuration-error` during CLI loading).

### `[sources.NAME]`

`capabilities`, `values`, and `rules` at the top level belong to the project's own
notebook. A `[sources.NAME]` table holds the same three for
[another notebook](#other-notebooks), with values in
`[sources.NAME.values.VALUE]`. A view that reads only named notebooks leaves the
top-level fields out.

### `[values.NAME]`

Use `[values.NAME]` to expose a Python variable or one of its fields under
a name your view can read. Each entry defines a
[marimo-export value read](https://marimo-team.github.io/marimo-export/reference/python-api#read-a-live-value).

| Key         | Type             | Required | Default | Behavior                                                                                                                                                                         |
| ----------- | ---------------- | -------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `variable`  | String           | Yes      |         | Python variable name (`[A-Za-z_][A-Za-z0-9_]*`)                                                                                                                                  |
| `pointer`   | String           | No       | `""`    | [RFC 6901 JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901) into the variable, such as `/rows/0`. Empty reads the whole variable                                             |
| `transform` | String           | No       | Omitted | `"FILE.py:FUNCTION"` naming a top-level callable in a project-relative `.py` file (at most 1 MiB UTF-8), or one Python expression evaluating to a callable                       |
| `accept`    | Array of strings | No       | Omitted | Non-empty list of allowed media types. Hosts receive the intersection of their accept list and `accept`, in the host's order. Entries match exactly, so `*/*` matches only `*/*` |

When `accept` is omitted, the declared value answers in whatever media types
the requesting host asks for:

- `mo-value` hosts request `application/vnd.apache.arrow.stream`, then
  `application/json`.
- Render values request `application/json`.
- `<marimo-output>` hosts request their `accept` attribute, or `*/*` (the
  runtime's display rendering) when `accept` is omitted.

### Manifest errors

| Diagnostic code            | Trigger                                                                                                                                                                      |
| -------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `view-manifest-invalid`    | Missing required key, wrong `schema`, unknown top-level field, or invalid `capabilities` or `cells`                                                                          |
| `provider-options-invalid` | Key in `[options]` not declared in `ProviderInfo.options`, or invalid option value                                                                                           |
| `view-values-invalid`      | Unknown key in `[values.NAME]`, invalid name or variable, empty `accept`, missing or unparsable `transform`/`rules` file, missing function or `register`, or over 256 values |
| `value-undeclared`         | Host or render references a name that is neither a `[values.NAME]` entry nor a valid selector                                                                                |
| `value-not-acceptable`     | Host or render accept list shares no entry with a declared value's `accept`. Names both lists and the type to add (such as `"*/*"` or an image type on `<marimo-output>`)    |

See [Built-in view providers](built-in-providers.md) for each built-in
provider's `[options]` keys, and
[Grants and capabilities](../concepts/grants-and-capabilities.md) to configure
capabilities and declared values.

## `states.yaml` {#states-yaml}

An optional `states.yaml` beside `view.toml`, or `states.NAME.yaml` for a named
notebook, supplies the
[marimo-export recording plan](https://marimo-team.github.io/marimo-export/reference/recording-plan)
that [`export`](cli.md#export) follows:

```yaml
default_state: default
states:
  default: {}
  overview:
    threshold: 0.5
matrix:
  threshold: [0.25, 0.5, 0.75]
  region:
    - [North]
    - [South]
```

| Key             | Type                                            | Default                                   | Behavior                                                                                                                   |
| --------------- | ----------------------------------------------- | ----------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `default_state` | String                                          | Required with `states` or `matrix`        | State name the exported page opens on                                                                                      |
| `states`        | Mapping of state name to `{control: value}`     | Omitted                                   | Named control combinations. Controls omitted from a state keep their notebook default                                      |
| `matrix`        | Mapping of control name to list of values       | Omitted                                   | Cartesian product of combinations, named `matrix-000000`, `matrix-000001`, and so on with sorted keys                      |
| `widgets`       | Boolean                                         | Recorded when the view reads widget state | `true` requires widget state in the recording. `false` omits it. A recording holds the state of the widgets the page shows |
| `limits`        | `manifest_bytes`, `member_bytes`, `total_bytes` | `16 MiB`, `64 MiB`, `512 MiB`             | Byte budgets enforced by the recorder                                                                                      |

A view that [uses another notebook](../guide/several-notebooks.md) records it as
`states.NAME.yaml` says, in the same folder as `states.yaml`. Studio records each
notebook on its own.

Name the values a recorded page can show. A wildcard
(`data-marimo-allow="*"`) on a value or output host leaves the set of results
open, so Studio refuses the recording. On a `<marimo-cell>` it records every
cell's output. A recording holds the state of the controls and
[AnyWidget](https://anywidget.dev/) models the page shows and of the controls
the plan sets. Set `widgets: false` in the plan when the page can work with
static output.

Use the variable that holds the control as the key. For a slider, supply
a number. For a dropdown, supply a one-item list.

Studio rejects `states.yaml` keys owned elsewhere in a view project (`ordinary`,
`reads`, `outputs`, `rules`, `include_code`) with `prepared-states-invalid` at that key's line.
A recording holds cell source when `capabilities` lists `code`. Declare value rules in `view.toml` under `rules = ["rules.py"]` so live pages
and exports share them.

Studio checks the plan’s structure at build time and validates the settings
against the controls in the running kernel at export time. A `states.NAME.yaml`
for a notebook the view does not read fails the build with
`prepared-states-invalid`.
See [Record states for an export](../guide/recorded-states.md) for the
recording workflow.

## Environment variables

| Variable                  | Effect                                                                                                                    |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `MARIMO_STUDIO_STATE_DIR` | Build state directory for every notebook the process opens                                                                |
| `MARIMO_STUDIO_CACHE_DIR` | Absolute path to the per-user provider cache (mode `0700` on POSIX)                                                       |
| `XDG_STATE_HOME`          | Base directory for the host records that marimo keeps under `marimo/hosts-v1/` and Studio under `marimo-studio/hosts-v1/` |
