---
title: Configuration
description: The [tool.marimo-studio] table, view.toml schema 2, the states.yaml recording plan, file locations, and environment variables.
---

# Configuration

Choose where to save a setting according to what it affects.

| Setting or file        | What you configure                                             | Location                                            |
| ---------------------- | -------------------------------------------------------------- | --------------------------------------------------- |
| `[tool.marimo-studio]` | The notebook's default view, result hosts, and directory paths | Notebook PEP 723 metadata block or `pyproject.toml` |
| `studio.toml`          | Named notebooks, delivery settings and pages                   | Site root                                           |
| `view.toml`            | One view's provider, capabilities, options, values, and rules  | Root of each view project                           |
| `states.yaml`          | Recording plan of control values for static export             | Root of a view project (optional)                   |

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

| Field                   | Type                                           | Default                                         | Behavior                                                                                                      |
| ----------------------- | ---------------------------------------------- | ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `default`               | View name                                      | Required with views                             | View that `open` selects first and `serve` redirects `/` to                                                   |
| `host`                  | `"server"` or `"browser"`                      | `"server"`                                      | Default result host. `"browser"` runs the notebook in [Pyodide](https://pyodide.org/) in the reader's browser |
| `hosts`                 | Array of `"server"`, `"browser"`, `"snapshot"` | `[host]`                                        | Result hosts the views target. Must contain `host` once, and `"snapshot"` is valid only in `hosts`            |
| `view_root`             | Relative path                                  | `studio/<stem>/`                                | Directory holding the notebook's view projects                                                                |
| `state_dir`             | Relative path                                  | See [Files Studio writes](#files-studio-writes) | Directory for build state, organized by notebook path hash                                                    |
| `provider_dependencies` | Array of PEP 508 requirements                  | Omitted                                         | Third-party provider requirements Studio added to script `dependencies`. Rejected in `pyproject.toml`         |
| `notebook`              | Relative path                                  | Required in `pyproject.toml`                    | Notebook `.py` file inside the project directory. Valid only in `pyproject.toml`                              |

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

`--target PATH` names a notebook `.py` file, a project directory, or a
`pyproject.toml`. Without `--target`, Studio walks from the current directory
up through parent directories until it finds either a `pyproject.toml` or a
`*.py` notebook holding `[tool.marimo-studio]`. Two configured notebooks in the
same directory fail with `configuration-error` (`Pass a notebook path.`).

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

## `studio.toml` {#site}

A [site](../guide/sites.md) has a `title`, a `default` page, and named
`[sources.NAME]` tables. Use lowercase names beginning with a letter
and containing letters, digits, or hyphens. Each `[pages.NAME]` table
sets the navigation `title` for the project in `views/NAME/`.
Studio reserves `sources/` in each page's build output for the notebook
connections and recordings. Put page assets in a different directory.

| Source field  | Meaning                                                                                                                                                                                            |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `notebook`    | Path to a notebook inside the site directory. Omit it when you supply a running notebook with `host` and `notebook_id` or with `open --bind`. Serving and exporting require the file.              |
| `host`        | Name of a `[hosts.NAME]` table. Requires `notebook_id`, and excludes `notebook`.                                                                                                                   |
| `notebook_id` | The host's ID for the notebook, compared as an opaque string. `marimo-studio site targets SITE` lists it.                                                                                          |
| `observe`     | Set to `true` to follow a running notebook during authoring. Studio reads its streams and native read operations. The host controls execution. Values that need scratch execution are unavailable. |
| `delivery`    | `"private"` gives each reader a private runtime on demand. `"recorded"` serves saved results. Static export records every source.                                                                  |

A `[hosts.NAME]` table names a host that serves marimo's host protocol at a
URL. Host names follow the source name rule. See
[Build views over another host](../guide/other-hosts.md).

| Host field   | Meaning                                                                                                                                                           |
| ------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `url`        | The host API URL, including its base path, such as `http://127.0.0.1:4200/api/host/v1`. marimo-export's host client decides which addresses it accepts.           |
| `token_env`  | Name of the environment variable that holds the bearer token                                                                                                      |
| `token_file` | Path of a file that holds the bearer token, outside the site directory. `~` expands, and a relative path resolves from the site directory. Set exactly one field. |

```toml
[hosts.hub]
url = "http://127.0.0.1:4200/api/host/v1"
token_env = "HUB_TOKEN"

[sources.coins]
host = "hub"
notebook_id = "proj-vy3520knwts9dkne:nb-ts5q3espzb61mewp"
```

## `view.toml` {#view-toml}

Every view project contains `view.toml` using schema 2:

```toml
schema = 2
provider = "marimo-studio/react"
capabilities = ["run", "controls", "values"]
rules = ["rules.py"]

[options]
main = "src/main.tsx"

[values.order-counts]
variable = "orders"
pointer = "/rows"
transform = "transforms.py:count_by_region"
accept = ["application/json"]
```

### Top-level fields

| Field          | Type                 | Required   | Behavior                                                                                                                                           |
| -------------- | -------------------- | ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema`       | `2`                  | Yes        | Manifest schema version                                                                                                                            |
| `provider`     | `"<package>/<name>"` | Yes        | Provider key that inspects and builds the view                                                                                                     |
| `sources`      | Table of tables      | Site pages | Each `[sources.NAME]` declares its own `capabilities`, optional `values` and `rules`. Put these fields at the top level for a standalone notebook. |
| `capabilities` | Array of strings     | Per source | Distinct words from `values`, `controls`, `run`, `edit`, `execute`. `[]` makes a read-only view                                                    |
| `options`      | Table                | No         | Provider options containing JSON scalars, finite numbers, arrays, or tables. Unknown keys fail validation                                          |
| `values`       | Table of tables      | No         | Up to 256 declared values. Each name matches `[A-Za-z_][A-Za-z0-9_-]{0,127}`                                                                       |
| `rules`        | Array of paths       | No         | Project-relative `.py` files (at most 1 MiB UTF-8 each) defining top-level `register(rules)` for value reads                                       |

Studio rejects unknown top-level fields with `view-manifest-invalid` (or
`configuration-error` during CLI loading).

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
| `view-manifest-invalid`    | Missing required key, wrong `schema`, unknown top-level field, or invalid `capabilities`                                                                                     |
| `provider-options-invalid` | Key in `[options]` not declared in `ProviderInfo.options`, or invalid option value                                                                                           |
| `view-values-invalid`      | Unknown key in `[values.NAME]`, invalid name or variable, empty `accept`, missing or unparsable `transform`/`rules` file, missing function or `register`, or over 256 values |
| `value-undeclared`         | Host or render references a name that is neither a `[values.NAME]` entry nor a valid selector                                                                                |
| `value-not-acceptable`     | Host or render accept list shares no entry with a declared value's `accept`. Names both lists and the type to add (such as `"*/*"` or an image type on `<marimo-output>`)    |

See [Built-in view providers](built-in-providers.md) for each built-in
provider's `[options]` keys, and
[Grants and capabilities](../concepts/grants-and-capabilities.md) to configure
capabilities and declared values.

## `states.yaml` {#states-yaml}

An optional `states.yaml` beside `view.toml` supplies the
[marimo-export recording plan](https://marimo-team.github.io/marimo-export/reference/recording-plan)
that [`view export`](cli.md#view-export) follows:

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

| Key             | Type                                            | Default                                   | Behavior                                                                                              |
| --------------- | ----------------------------------------------- | ----------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `default_state` | String                                          | Required with `states` or `matrix`        | State name the exported page opens on                                                                 |
| `states`        | Mapping of state name to `{control: value}`     | Omitted                                   | Named control combinations. Controls omitted from a state keep their notebook default                 |
| `matrix`        | Mapping of control name to list of values       | Omitted                                   | Cartesian product of combinations, named `matrix-000000`, `matrix-000001`, and so on with sorted keys |
| `widgets`       | Boolean                                         | Recorded when the view reads widget state | `true` requires widget state in the recording. `false` omits it                                       |
| `include_code`  | Boolean                                         | `false`                                   | Include cell source code in the recording                                                             |
| `limits`        | `manifest_bytes`, `member_bytes`, `total_bytes` | `16 MiB`, `64 MiB`, `512 MiB`             | Byte budgets enforced by the recorder                                                                 |

For a [site](../guide/sites.md), put `states.NAME.yaml` beside `studio.toml`
for each source you want to control in a recording. For example,
`states.lab.yaml` records the lab's settings on pages that use it. Studio
records each source independently. Pages that use a plan with controls
need the `controls` capability for that source. Site recordings exclude
cell code, so leave `include_code` at its default.

Name the cells and values a recorded page can show. A wildcard
(`data-marimo-allow="*"`) leaves the set of results open, so Studio refuses
the recording. Some widgets, including [AnyWidget](https://anywidget.dev/)
components, store model data for the whole kernel. If the recorder cannot
isolate that data for the page, use a private kernel or set `widgets: false`
in the source plan when the page can work with static output.

Use the variable that holds the control as the key. For a slider, supply
a number. For a dropdown, supply a one-item list.

Studio rejects `states.yaml` keys owned elsewhere in a view project (`ordinary`,
`reads`, `outputs`, `rules`) with `prepared-states-invalid` at that key's line.
Declare value rules in `view.toml` under `rules = ["rules.py"]` so live pages
and exports share them.

Studio checks the plan’s structure at build time and validates the settings
against the controls in the running kernel at export time.
See [Record states for an export](../guide/recorded-states.md) for the
recording workflow.

## Environment variables

| Variable                  | Effect                                                                                                                     |
| ------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `MARIMO_STUDIO_STATE_DIR` | Build state directory for every notebook the process opens                                                                 |
| `MARIMO_STUDIO_ORIGINS`   | Where Studio serves its pages inside `marimo edit`: `loopback` or `editor` ([layouts](../guide/hosted-editors.md#layouts)) |
| `MARIMO_STUDIO_CACHE_DIR` | Absolute path to the per-user provider cache (mode `0700` on POSIX)                                                        |
| `XDG_STATE_HOME`          | Base directory for marimo and Studio host discovery records under `marimo/hosts-v1/`                                       |
