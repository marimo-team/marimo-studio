---
title: Errors and JSON
description: CLI JSON output, JSON Lines diagnostics and progress events, exit statuses, error codes, build diagnostics, export codes, and HTTP problem types.
---

# Errors and JSON

Every `marimo-studio` command accepts `--json`. On success, stdout receives one
sorted-key JSON document and stderr receives JSON Lines diagnostics and
progress events:

```sh
marimo-studio view build analysis.py dashboard --json
```

```json
{
  "issues": [],
  "profile": "development",
  "revision": "sha256:fdb6a2d58e0fd685b6132fbabab32f7731c01606b21bcf12eed266a0b35c3126",
  "schema": 1,
  "view": "dashboard"
}
```

Results carry `"schema": 1`, except the startup summaries printed by `demo`,
`open`, and `serve` (see [CLI](cli.md)).

## Failures

A failing command writes nothing to stdout, emits one diagnostic object to
stderr, and exits with the error's status code. `check`, `export`, and
`results` print their result also when they exit with status 1:

```json
{
  "code": "view-not-found",
  "command": "view build",
  "details": { "available_views": ["dashboard"], "view": "report" },
  "event": "diagnostic",
  "exit_code": 3,
  "message": "View 'report' does not exist. Available views: dashboard.",
  "schema": 1,
  "severity": "error"
}
```

| Field       | Value                                                                                              |
| ----------- | -------------------------------------------------------------------------------------------------- |
| `schema`    | `1`                                                                                                |
| `event`     | `"diagnostic"`                                                                                     |
| `command`   | Command path, such as `"view build"`                                                               |
| `severity`  | `"error"`, `"warning"`, or `"info"`                                                                |
| `code`      | Stable code from the tables below                                                                  |
| `message`   | Human-readable failure description                                                                 |
| `exit_code` | Present on the terminal diagnostic                                                                 |
| `status`    | `"fail"` or `"warn"` on the issues `check` finds and export warnings                               |
| `details`   | Structured error context, `hint` when a fix is known, and `transient: true` when retry may succeed |

Without `--json`, the same diagnostic prints to stderr as `Error: <message>`
followed by `Hint: <hint>`.

### Progress events {#progress-events}

Long-running commands emit `heartbeat` diagnostics every 5 seconds with `phase`
and `elapsed_seconds` in `details`. `export` emits one
`progress` event per step. `view` is `null` while Studio writes a folder of every
view:

```json
{
  "command": "export",
  "event": "progress",
  "progress": {
    "event": {
      "completed": 28,
      "elapsed_seconds": 1.59,
      "kind": "state_recorded",
      "message": "84fb2df679e0b8c2",
      "total": 29
    },
    "host": "snapshot",
    "source": "marimo-studio",
    "view": "overview"
  },
  "schema": 1
}
```

See [Export progress](python-api.md#export-progress) for every `event.kind`
value.

## Exit statuses

| Status | Meaning                                                                                                                                |
| ------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| 0      | Command succeeded                                                                                                                      |
| 1      | `check` found an error, or a warning with `--strict`. `export` wrote the folder, and cells failed. `results` found no notebook running |
| 2      | Invalid arguments or options, or a notebook that does not exist (`usage-error`)                                                        |
| 3      | Any other Studio error                                                                                                                 |
| 6      | `protocol-error`                                                                                                                       |
| 7      | `dependency-error`                                                                                                                     |
| 130    | Interrupted (`interrupted`)                                                                                                            |

When Studio reruns a command inside a notebook's uv environment and that
subprocess exits non-zero without emitting a Studio diagnostic, Studio exits
with that status and emits `notebook-environment-error`.

## Command errors

| Code                              | Exit | Condition                                                                                                                                      |
| --------------------------------- | ---- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `configuration-error`             | 3    | Invalid configuration, `view.toml`, or file budget, or several running marimo servers have the notebook open                                   |
| `notebook-source-error`           | 3    | Notebook is not readable marimo source (`details.source` gives the line)                                                                       |
| `view-project-error`              | 3    | View project or build breaks the view contract. Carries the first diagnostic, with its code in `details.diagnostic`                            |
| `view-not-found`                  | 3    | View does not exist (`details.available_views` lists existing views)                                                                           |
| `notebook-unsaved`                | 3    | marimo's editor holds unsaved changes to a notebook whose script header the change would rewrite (`details.hosts`). Save in marimo, then retry |
| `view-project-missing`            | 3    | A view the notebook names has no project folder (`details.path`). Create the view again or choose another default                              |
| `view-exists`                     | 3    | A view or directory already uses that name                                                                                                     |
| `invalid-view-name`               | 3    | View name breaks [naming rules](limits.md#names-and-files)                                                                                     |
| `last-view`                       | 3    | Removing the view would leave zero views                                                                                                       |
| `view-in-use`                     | 3    | A running `open` or `serve` serves the view (`details.processes` lists PIDs). Rename or remove it in Studio, or stop that process              |
| `view-rename-error`               | 3    | View directory could not move                                                                                                                  |
| `view-deletion-error`             | 3    | View removal failed or left files (`details.recovery` or `details.cleanup` names the path)                                                     |
| `view-generation-conflict`        | 3    | View changed since it was read (`transient: true`)                                                                                             |
| `workspace-generation-conflict`   | 3    | View catalog changed since it was read (`transient: true`)                                                                                     |
| `workspace-mutation-incomplete`   | 3    | Catalog mutation did not finish cleanly (`details.recovery` names the recovery path)                                                           |
| `workspace-not-initialized`       | 3    | Notebook is configured and needs its first view                                                                                                |
| `publication-held`                | 3    | Active publication hold blocks builds (`details` holds `owner` and `expiry`)                                                                   |
| `provider-not-found`              | 3    | No installed provider has that key                                                                                                             |
| `starter-not-found`               | 3    | No installed starter has that ID                                                                                                               |
| `source-not-found`                | 3    | View has no such source document                                                                                                               |
| `source-read-only`                | 3    | Provider marks the document read-only                                                                                                          |
| `source-conflict`                 | 3    | Document changed since it was read (`details.revision` holds the current revision)                                                             |
| `invalid-source-encoding`         | 3    | Document is not valid UTF-8                                                                                                                    |
| `invalid-source-content`          | 3    | Content breaks the document's validation rules                                                                                                 |
| `source-too-large`                | 3    | Document exceeds 64 MiB                                                                                                                        |
| `runtime-timeout`                 | 3    | Notebook run and reads exceeded `--runtime-timeout`                                                                                            |
| `host-startup-error`              | 3    | marimo did not start or list its notebooks (`details.cause`, optional `host_code`, `host_status`)                                              |
| `host-stopped`                    | 3    | The marimo that `open` serves the notebook from stopped (`details.notebook`, `started` says whether `open` started it)                         |
| `no-host-record`                  | 3    | `--marimo` published no host record within 60 seconds (`details.command`, `cause`)                                                             |
| `browser-requirement-conflict`    | 3    | The notebook pins a package version that a reader's browser cannot install (`details.conflicts`)                                               |
| `export-error`                    | 3    | Export failed (`details.code` refines the cause in [Export codes](#export-codes))                                                              |
| `browser-configuration-too-large` | 3    | Browser export configuration exceeds 16 MiB                                                                                                    |
| `artifact-integrity-failed`       | 3    | Published files do not match their recorded digests                                                                                            |
| `recorded-states-invalid`         | 3    | `states.yaml` is invalid or uses view-owned keys                                                                                               |
| `protocol-error`                  | 6    | Record from marimo or a provider violates its contract                                                                                         |
| `dependency-error`                | 7    | Notebook environment could not be built                                                                                                        |
| `usage-error`                     | 2    | Invalid CLI arguments or options                                                                                                               |
| `interrupted`                     | 130  | Command interrupted by signal                                                                                                                  |

Informational diagnostics: `studio-version` names the Studio version the
notebook asks for, which runs the command, `heartbeat` reports ongoing work,
`provider-downloading` says that a view's provider started downloading the
dependencies it keeps for later builds, and
`process-output` relays child process output.

`open` warns with:

- `notebook-without-results` when it attached to a running notebook whose cells
  have not run. Run the notebook in marimo.
- `notebook-without-runtime` when they have not run in a live runtime, so pages
  show saved cell outputs alone. Run the notebook in marimo.
- `notebook-limited` about what pages lack because Studio did not start the
  notebook's marimo, and what to do.
- `notebook-not-run` when Studio could not run the cells.
- `cell-execution-error` when some of the cells it ran failed.
- `options-ignored` about options that do nothing because marimo already has the
  notebook open. `check --runtime` warns of these too.

## Check codes

`check` emits each issue on stderr with `status` set to `"fail"` or
`"warn"`:

| Code                                                                                                                   | Condition                                                                                                                                                                                       |
| ---------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `runtime-assets`                                                                                                       | Studio browser assets are missing from the installation                                                                                                                                         |
| `listed-view-missing`                                                                                                  | Warning: `views` in the configuration lists a view that has no folder yet                                                                                                                       |
| `validation-page-unavailable`                                                                                          | View page could not be built for validation                                                                                                                                                     |
| `validation-source-changed`, `validation-source-unavailable`                                                           | Source changed or disappeared during validation                                                                                                                                                 |
| `projection-cell-not-found`, `projection-cell-ambiguous`                                                               | `<marimo-cell>` name matches zero cells or multiple cells                                                                                                                                       |
| `projection-output-variable-not-found`, `projection-output-variable-ambiguous`                                         | Zero or multiple cells define an output element's variable                                                                                                                                      |
| `projection-value-variable-not-found`, `projection-value-variable-ambiguous`                                           | Zero or multiple cells define a value element's variable                                                                                                                                        |
| `projection-target-empty`, `projection-target-invalid`, `projection-target-too-large`, `projection-unpaired-surrogate` | Selector breaks the [selector grammar](projections.md#selectors)                                                                                                                                |
| `projection-site-invalid`                                                                                              | Element targets are empty, duplicated, or exceed limits                                                                                                                                         |
| `cell-disabled`                                                                                                        | The cell your view references or one of its dependencies is disabled                                                                                                                            |
| `cell-runtime-incomplete`                                                                                              | The cell your view references did not finish running                                                                                                                                            |
| `cell-execution-error`                                                                                                 | A cell the page shows, or one it needs, raised an exception. Each cell that failed first is reported once, as `runtime-cell:CELL`, with its line in the notebook and what the page needs it for |
| `projected-cell-empty`                                                                                                 | The cell ran but displayed no output                                                                                                                                                            |
| `missing-variable`                                                                                                     | The kernel has no current value for the variable                                                                                                                                                |
| `value-path-unavailable`                                                                                               | The selector points to a missing field or item                                                                                                                                                  |
| `value-too-large`, `not-json-serializable`                                                                             | Value exceeds 1,000,000 bytes or has no JSON representation                                                                                                                                     |
| `output-too-large`, `output-format-error`                                                                              | Output exceeds 5,000,000 bytes or failed rendering                                                                                                                                              |
| `runtime-check-failed`                                                                                                 | The check of the running notebook failed                                                                                                                                                        |

## Build diagnostics {#build-diagnostics}

Builds record diagnostics shown in `view inspect` and the Studio shell's Code
pane. A failed `view build` exits with `view-project-error` carrying the first
error diagnostic.

| Code                                                                                            | Condition                                                                                          |
| ----------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `provider-unavailable`                                                                          | Provider is missing a required tool or not installed                                               |
| `provider-inspection-failed`, `provider-snapshot-inspection-failed`, `source-inspection-failed` | Project inspection failed                                                                          |
| `provider-build-failed`                                                                         | Provider build failed                                                                              |
| `provider-download-limit`                                                                       | Download commands ran past the 600 second limit. Studio keeps the downloads, so build again        |
| `provider-build-limit`                                                                          | Build commands ran past the 120 second budget with their dependencies downloaded                   |
| `provider-options-invalid`                                                                      | `[options]` in `view.toml` holds an undeclared or invalid option                                   |
| `provider-error`                                                                                | Provider raised `ProviderError` with default code                                                  |
| `view-manifest-invalid`                                                                         | `view.toml` violates schema 2                                                                      |
| `view-build-failed`, `view-unbuilt`                                                             | View has no successful published build                                                             |
| `build-input-invalid`, `build-input-missing`                                                    | Declared build input is invalid or missing                                                         |
| `source-document-invalid`                                                                       | Source document breaks format rules                                                                |
| `project-changing`                                                                              | Writes kept landing while Studio copied the project. Build again once they stop                    |
| `view-project-missing`                                                                          | The view's project folder was removed. Studio shows the view as **Removed from disk**              |
| `project-snapshot-changed`                                                                      | Inputs changed between `view inspect` and the build of that inspection                             |
| `project-snapshot-failed`                                                                       | Studio could not copy a declared build input                                                       |
| `publication-held`                                                                              | Active publication hold blocks replacement publication                                             |
| `build-cancelled`, `build-interrupted`                                                          | Build cancelled by a newer build or shutdown                                                       |
| `artifact-document-missing`, `artifact-validation-failed`, `artifact-publication-failed`        | Built page failed publication validation                                                           |
| `build-diagnostics-truncated`                                                                   | Warning: build kept the first 512 diagnostics                                                      |
| `projection-site-reserved`                                                                      | Authored source sets reserved `data-marimo-studio-site`                                            |
| `projection-kind-conflict`                                                                      | Single element declares two element kinds                                                          |
| `projection-element-nested`                                                                     | Element nested inside another element                                                              |
| `projection-render-invalid`                                                                     | Render element sets `value`, `accept`, or `data-marimo-allow`, or invalid path                     |
| `projection-target-missing`                                                                     | Element omits or blanks its target attribute                                                       |
| `projection-wildcard-invalid`                                                                   | `data-marimo-allow` is not `*`, or a source and `*` such as `lab:*`                                |
| `source-required`, `unknown-source`                                                             | Element or render names no notebook of a view that reads several, or one the view does not declare |
| `projection-accept-invalid`, `output-accept-conflict`                                           | Invalid `accept` list, or conflicting lists on one output target                                   |
| `projection-site-missing`                                                                       | Warning: site declared during inspection is missing from built HTML                                |
| `projection-element-inline`                                                                     | Quarto `cell` or `output` shortcode placed inside a paragraph                                      |
| `recorded-states-invalid`                                                                       | `states.yaml` is invalid or sets view-owned keys                                                   |
| `view-values-invalid`                                                                           | `view.toml` declares invalid values, transforms, or rules                                          |
| `value-undeclared`                                                                              | Element or render names a value neither declared nor a valid selector                              |
| `value-not-acceptable`                                                                          | Element or render accept list shares no entry with a declared value's `accept`                     |
| `pixi-environment-unavailable`                                                                  | Notebook pixi script environment could not be installed                                            |
| `render-unknown`, `renderer-missing`                                                            | Render element names no declared render, or provider lacks `render()`                              |
| `render-input-unavailable`, `render-value-not-json`, `render-target-not-allowed`                | Render read an unavailable or disallowed result                                                    |
| `render-values-too-large`, `render-outputs-too-large`, `render-too-large`                       | Render inputs or output files exceed budgets                                                       |
| `render-failed`, `render-results-unavailable`                                                   | Render failed or ran without notebook results                                                      |
| `render-regions-invalid`, `render-regions-limited`                                              | Render regions broke validation rules or exceeded 4,096 regions                                    |

Built-in provider codes:

| Provider                                    | Codes                                                                                                                                                                                                                                                                                                                                                                  |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| HTML                                        | `entry-document-invalid`, `local-resource-invalid`, `local-source-dependency`, `script-syntax-invalid`                                                                                                                                                                                                                                                                 |
| React                                       | `react-entry-document-invalid`, `react-config-invalid`, `react-project-boundary-invalid`, `module-path-outside-project`, `module-path-outside-snapshot`, `react-download-failed`, `react-module-graph-failed`, `react-module-graph-invalid`, `react-check-failed`, `react-staging-failed`, `react-build-failed`, `react-output-invalid`, `react-public-assets-invalid` |
| Svelte, Notebook Kit                        | `<prefix>-install-failed`, `<prefix>-native-dependency-invalid`, `<prefix>-staging-failed`, `<prefix>-build-failed`, `<prefix>-dependencies-invalid`, `<prefix>-public-assets-invalid` (`svelte` or `notebook-kit` prefix). Svelte adds `svelte-check-failed` and `svelte-check-<code>`                                                                                |
| React, Svelte, Notebook Kit source analysis | `source-read-failed`, `svelte-parse-failed`, `projection-accept-dynamic`, `projection-target-duplicate`, `projection-target-unbounded`, `projection-target-empty`, `projection-target-missing`, `projection-render-unavailable`, `projection-target-domain-invalid`, `notebook-source-invalid`, `notebook-html-invalid`, `provider-analysis-failed`                    |
| Quarto                                      | `quarto-output-invalid`, `quarto-render-failed`                                                                                                                                                                                                                                                                                                                        |
| Typst                                       | `typst-compile-error`, `typst-compile-warning`, `typst-compile-failed`                                                                                                                                                                                                                                                                                                 |
| LaTeX                                       | `latex-compile-error`, `latex-compile-warning`, `latex-values-too-large`                                                                                                                                                                                                                                                                                               |

## Export codes {#export-codes}

`export-error` sets `details.code` to one of:

| `details.code`                 | Condition                                                                  |
| ------------------------------ | -------------------------------------------------------------------------- |
| `record-timeout`               | Recording one state exceeded `--record-timeout`                            |
| `unsupported-operation`        | View capabilities omit an operation required by the page or recording plan |
| `not-found`                    | Element or plan names a variable the notebook does not define              |
| `invalid-control`              | Plan names a non-control variable or a value rejected by the control       |
| `value-rejected`               | Control did not settle at the value given in the plan                      |
| `too-large`                    | Recorded member exceeds `limits` in `states.yaml`                          |
| `invalid-request`              | View transform or rules failed to load                                     |
| `nondeterministic`             | Transform, rules, or representation produced differing bytes for one value |
| `read-failed`                  | Transform, rule, or value code raised an exception                         |
| `render-results-unavailable`   | View declares renders without readable notebook results                    |
| `render-combinations-too-many` | A page's renders over its recorded states would exceed 10,000 files        |
| Render diagnostic code         | Provider render failed during recording                                    |

marimo-export's recorder emits `unsupported-operation` through `read-failed`
plus host error codes such as `conflict` when the notebook changes during
recording.

Export warnings appear in `warnings` and on stderr: `recorded-state-failed`,
`recorded-states-skip-control-values`, `value-missing` (unbound variable),
`value-unavailable` (`404`, `406`, or `413` state read problem), and
`render-results-unavailable` (a document that reads a notebook which runs in the
page).

## HTTP problems {#http-problems}

Studio's HTTP servers return errors as `application/problem+json` containing
`type`, `status`, `title`, and `detail`:

| `type`                                                    | Status | Condition                                                                                            |
| --------------------------------------------------------- | ------ | ---------------------------------------------------------------------------------------------------- |
| `urn:marimo:problem:invalid-request`                      | 400    | Malformed request, missing `Idempotency-Key` or `If-Match`, or body over limit                       |
| `urn:marimo:problem:unauthorized`                         | 401    | Missing session, or invalid password or bearer token                                                 |
| `urn:marimo:problem:forbidden`                            | 403    | View grant omits the operation or value name, or request came from a disallowed origin               |
| `urn:marimo:problem:not-found`                            | 404    | Unknown route, notebook, view, media handle, or file                                                 |
| `urn:marimo:problem:method-not-allowed`                   | 405    | Route does not accept the HTTP method (valid methods listed in `Allow`)                              |
| `urn:marimo-studio:problem:not-acceptable`                | 406    | Value has no representation in any requested type (`available` lists supported types)                |
| `urn:marimo:problem:conflict`                             | 409    | Request conflicts with current state, reused `Idempotency-Key` with different body, or value changed |
| `urn:marimo-studio:problem:nondeterministic`              | 409    | Value read produced differing bytes for one revision                                                 |
| `urn:marimo:problem:no-runtime`                           | 409    | Notebook has no active runtime                                                                       |
| `urn:marimo:problem:decision-required`                    | 409    | Forwarded from marimo                                                                                |
| `urn:marimo:problem:precondition-failed`                  | 412    | Forwarded from marimo                                                                                |
| `urn:marimo-studio:problem:source-conflict`               | 412    | Source document changed since read                                                                   |
| `urn:marimo-studio:problem:view-generation-conflict`      | 412    | View changed since read                                                                              |
| `urn:marimo-studio:problem:workspace-generation-conflict` | 412    | View catalog changed since read                                                                      |
| `urn:marimo-studio:problem:too-large`                     | 413    | Every acceptable representation of a value exceeds the read limit                                    |
| `urn:marimo-studio:problem:file-too-large`                | 413    | Output file exceeds Studio's size limit                                                              |
| `urn:marimo-studio:problem:too-many-attempts`             | 429    | `serve` rate-limits an address after 10 wrong passwords within 60 seconds (`Retry-After` set)        |
| `urn:marimo:problem:internal`                             | 500    | Studio is stopping, all reader slots are full on an API call, Studio failed, or the host answered it |
| `urn:marimo-studio:problem:read-failed`                   | 500    | Value read transform, rule, or value code raised an exception                                        |
| `urn:marimo:problem:unsupported-operation`                | 501    | Studio does not serve the operation for this host                                                    |
| `urn:marimo-studio:problem:host-unavailable`              | 502    | The notebook's host did not answer, broke the connection, or answered outside the host protocol      |
| `urn:marimo-studio:problem:host-unauthorized`             | 502    | The notebook's host refused Studio's token. The page's own credential is fine                        |

When all `serve` reader slots are occupied, API calls return `500 internal` and
browser page navigations return `503` with `Retry-After: 60`.

See [Studio API](studio-api.md) for route contracts and
[Codes](projections.md#codes) for how page code observes these problems.
