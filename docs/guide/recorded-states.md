---
title: Record states for an export
description: Declare control combinations in a view's states.yaml recording plan so an exported view stays interactive without running Python.
---

# Record states for an export

Add a `states.yaml` file beside `view.toml` to record specific control
combinations during `marimo-studio view export`, keeping those controls
interactive on a static page with no Python running:

```yaml
default_state: default
states:
  default: {}
matrix:
  minimum_magnitude: [2.5, 3.0, 4.0]
  review_status:
    - [All statuses]
    - [reviewed]
```

This plan records the notebook's initial state (`default`) plus six control
combinations. During `marimo-studio view export`, Studio sets the controls for
each state, waits for marimo to rerun dependent cells, and records every host
output and declared value. On the exported page, moving a recorded control
loads the matching state so every host updates together:

<llm-exclude>

<StudioPreparedStates />

</llm-exclude>

`states.yaml` follows the
[marimo-export recording plan](https://marimo-team.github.io/marimo-export/reference/recording-plan)
format.

## Name the controls

Each key names the notebook variable holding a control (such as
`minimum_magnitude` for `minimum_magnitude = mo.ui.slider(2.5, 7.0, 0.5)`), and
each value matches the wire format sent by that control's frontend:

| Control                          | Value in `states.yaml`             |
| -------------------------------- | ---------------------------------- |
| `mo.ui.slider`, `mo.ui.number`   | A number, such as `3.0`            |
| `mo.ui.dropdown`                 | A one-item list, such as `[North]` |
| `mo.ui.radio`, `mo.ui.text`      | A string                           |
| `mo.ui.checkbox`, `mo.ui.switch` | `true` or `false`                  |

Export validates every control name and value against the live notebook. An
unknown control or invalid value fails with `export-error`, naming the cause in
`details.code`.

## Combine `matrix` and `states`

`matrix` records the Cartesian product of the listed values. `states` records
explicit named combinations, leaving omitted controls at the notebook's default
value. `default_state` sets the state shown on initial load:

```yaml
default_state: overview
states:
  overview:
    minimum_magnitude: 2.5
    review_status: [All statuses]
  reviewed:
    minimum_magnitude: 4.0
    review_status: [reviewed]
```

One plan can include both `matrix` and `states` (`default: {}` captures the
notebook's defaults). Duplicate combinations share one recorded state under
both names. A plan can declare up to 10,000 states including matrix
combinations. See [Configuration](../reference/configuration.md#states-yaml)
for all fields.

## Grant the `controls` capability

Recording drives controls through the view's capabilities, so `view.toml` must
include `"controls"` (Quarto, Typst, and LaTeX starters omit it by default):

```toml
schema = 2
provider = "marimo-studio/quarto"
capabilities = ["run", "controls", "values"]
```

Without `"controls"`, export fails with `export-error` and `details.code`
`unsupported-operation`.

## What readers experience

- Controls listed in `states.yaml` stay interactive. Moving one to a recorded
  value switches every host atomically, never mixing results from two states.
- Controls omitted from `states.yaml` stay disabled.
- Moving a control to an unrecorded value (such as an unlisted slider step)
  keeps the previous state visible and sets `data-marimo-studio-unrecorded` on
  `<html>`. Export warns about slider gaps with
  `prepared-states-skip-control-values`.

Filter or sort data already loaded on the page in JavaScript instead of adding
recorded states for client-side interactions.

## Size and timing budgets

Identical recorded media bytes across states are deduplicated by SHA-256.
`--record-timeout` (30 seconds by default) limits how long each state may take
to rerun and record:

```console
marimo-studio view export overview --target athletes.py --output dist/overview --record-timeout 120
```

A Typst or LaTeX view renders one PDF for each recorded state once recording
finishes. A page renders at most 10,000. On a page whose document reads
several sources, Studio renders every combination of their states, and an
export over the limit names the plans to shorten. The rendered files of a page
may take `limits.total_bytes`, 512 MiB by default.

By default, the recorder caps a single state document or recorded file at
64 MiB, the manifest at 16 MiB, and the full recording at 512 MiB. Raise a
budget under `limits` in `states.yaml`:

```yaml
limits:
  member_bytes: 134217728
```

[`marimo-studio serve`](serve.md) gives each reader a live notebook, which needs
no plan. A notebook with `delivery = "recorded"` is recorded in the states of its
plan before Studio listens, and readers switch between those
([Read several notebooks](several-notebooks.md#publish-the-views-together)).
