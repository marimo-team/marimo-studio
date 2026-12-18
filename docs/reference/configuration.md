---
title: Configuration
description: The [tool.marimo-studio] table, view.toml schema 2, the states.yaml recording plan, file locations, and environment variables.
---

# Configuration

Studio reads three configuration files:

| File                   | Owns                                                           | Location                                            |
| ---------------------- | -------------------------------------------------------------- | --------------------------------------------------- |
| `[tool.marimo-studio]` | The notebook's default view, result hosts, and directory paths | Notebook PEP 723 metadata block or `pyproject.toml` |
| `view.toml`            | One view's provider, capabilities, options, values, and rules  | Root of each view project                           |
| `states.yaml`          | Recording plan of control values for static export             | Root of a view project (optional)                   |

## `[tool.marimo-studio]` {#tool-marimo-studio}

A standalone notebook stores `[tool.marimo-studio]` in its
[PEP 723](https://peps.python.org/pep-0723/) `# /// script` TOML block.
[`view create`](cli.md#view-create) adds this block when absent:

```python
# /// script
# requires-python = ">=3.10,<3.15"
# dependencies = ["marimo-studio==0.4.1"]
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

`view create` pins the installed Studio version in `dependencies`, adding the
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

| Field          | Type                 | Required | Behavior                                                                                                     |
| -------------- | -------------------- | -------- | ------------------------------------------------------------------------------------------------------------ |
| `schema`       | `2`                  | Yes      | Manifest schema version                                                                                      |
| `provider`     | `"<package>/<name>"` | Yes      | Provider key that inspects and builds the view                                                               |
| `capabilities` | Array of strings     | Yes      | Distinct words from `values`, `controls`, `run`, `edit`, `execute`. `[]` makes a read-only view              |
| `options`      | Table                | No       | Provider options containing JSON scalars, finite numbers, arrays, or tables. Unknown keys fail validation    |
| `values`       | Table of tables      | No       | Up to 256 declared values. Each name matches `[A-Za-z_][A-Za-z0-9_-]{0,127}`                                 |
| `rules`        | Array of paths       | No       | Project-relative `.py` files (at most 1 MiB UTF-8 each) defining top-level `register(rules)` for value reads |

Studio rejects unknown top-level fields with `view-manifest-invalid` (or
`configuration-error` during CLI loading).

### `[values.NAME]`

Each `[values.NAME]` table declares a named read using the fields of a
marimo-export
[value read](https://marimo-team.github.io/marimo-export/reference/python-api#read-a-live-value):

| Key         | Type             | Required | Default | Behavior                                                                                                                                                                         |
| ----------- | ---------------- | -------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `variable`  | String           | Yes      |         | Notebook variable identifier (`[A-Za-z_][A-Za-z0-9_]*`)                                                                                                                          |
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

Each built-in provider's `[options]` keys are listed in
[Built-in view providers](built-in-providers.md).
[Grants and capabilities](../concepts/grants-and-capabilities.md) walks through granting
capabilities and declaring values.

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

Each control name is a Python identifier naming a notebook variable bound to a
marimo control, and each value matches what the control's frontend sends (such
as a number for a slider or a one-item list for a dropdown).

Studio rejects `states.yaml` keys owned elsewhere in a view project (`ordinary`,
`reads`, `outputs`, `rules`) with `prepared-states-invalid` at that key's line.
Declare value rules in `view.toml` under `rules = ["rules.py"]` so live pages
and exports share them.

Every build validates `states.yaml` with `prepared-states-invalid`, and export
checks control names and values against the live notebook.
[Record states for an export](../guide/recorded-states.md) shows the workflow.

## Environment variables

| Variable                  | Effect                                                                               |
| ------------------------- | ------------------------------------------------------------------------------------ |
| `MARIMO_STUDIO_STATE_DIR` | Build state directory for every notebook the process opens                           |
| `MARIMO_STUDIO_CACHE_DIR` | Absolute path to the per-user provider cache (mode `0700` on POSIX)                  |
| `XDG_STATE_HOME`          | Base directory for marimo and Studio host discovery records under `marimo/hosts-v1/` |
