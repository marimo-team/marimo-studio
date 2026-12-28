---
title: Record states for an export
description: Declare control combinations in a view's states.yaml recording plan so an exported view stays interactive without running Python.
---

# Record states for an export

Choose which settings readers can try in a static export. List the settings
in `states.yaml` beside `view.toml`. Readers can switch between them even
when there’s no kernel running.

Set the minimum earthquake magnitude to **3.0**, then **3.5**.
The chart stays at **3.0** because the export skips **3.5**.
Switch to **Served view** to see the count a live kernel would compute
at **3.5**.

<llm-exclude>

<StudioPreparedStates />

</llm-exclude>

To include **3.5**, add it to the list of magnitudes and
[export the view again](export.md).

```yaml
default_state: default
states:
  default: {}
matrix:
  minimum_magnitude: [2.5, 3.0, 3.5, 4.0]
  review_status:
    - [All statuses]
    - [reviewed]
```

This plan records the initial state and eight combinations of
magnitude and review status. For each one, Studio sets the controls,
waits for the kernel to rerun dependent cells, and saves the results.

`states.yaml` follows the
[marimo-export recording plan](https://marimo-team.github.io/marimo-export/reference/recording-plan)
format.

## Name the controls

Use the Python variable that holds the control as the key. For example, if
you defined `minimum_magnitude = mo.ui.slider(2.5, 7.0, 0.5)`, list the
slider settings under `minimum_magnitude`.

| Control                          | Value in `states.yaml`             |
| -------------------------------- | ---------------------------------- |
| `mo.ui.slider`, `mo.ui.number`   | A number, such as `3.0`            |
| `mo.ui.dropdown`                 | A one-item list, such as `[North]` |
| `mo.ui.radio`, `mo.ui.text`      | A string                           |
| `mo.ui.checkbox`, `mo.ui.switch` | `true` or `false`                  |

During export, Studio checks each setting against the controls in the kernel. An
unknown control or invalid value fails with `export-error`, naming the cause in
`details.code`.

## Combine `matrix` and `states`

Use `matrix` to record every combination of the listed settings. `states` records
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

- When you select a recorded setting, the view updates all its outputs
  and values together.
- Controls omitted from `states.yaml` stay disabled.
- Moving a control to an unrecorded value (such as an unlisted slider step)
  keeps the previous state visible, sets `data-marimo-studio-unrecorded` on
  `<html>`, and tells the reader: **This combination of settings was not
  recorded. The results show the last recorded one.** Export warns about
  slider gaps with `prepared-states-skip-control-values`. You can
  [place and style the notice](../reference/projections.md#notice).

Filter or sort data already loaded on the page in JavaScript instead of adding
recorded states for client-side interactions.

## Size and timing budgets

Studio deduplicates identical recorded media bytes across states by SHA-256.
`--record-timeout` (30 seconds by default) limits how long each state may take
to rerun and record. Run this example beside
[`athletes.py`](../examples/athletes.md) to allow two minutes per state.

```sh
# uvx               Install the notebook’s dependencies
# overview          View in the athletes example
# --target          Notebook to run
# --output          Write the site here
# --record-timeout  Seconds to wait for each state

uvx --with-requirements athletes.py \
  marimo-studio view export \
  overview \
  --target athletes.py \
  --output dist/overview \
  --record-timeout 120
```

A Typst or LaTeX view renders one PDF for each recorded state once recording
finishes, and at most 10,000 for one page. A document that
[uses another notebook](several-notebooks.md#share-the-views) needs one for each
combination of their states. An export over the limit names the plans to shorten.
The rendered files of a page may take `limits.total_bytes`, 512 MiB by default.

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
([Use another notebook](several-notebooks.md#share-the-views)).
