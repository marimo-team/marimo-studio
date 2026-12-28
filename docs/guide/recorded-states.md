---
title: Record states for an export
description: List the control settings an exported view keeps working with, without Python.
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

<StudioRecordedStates />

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

The export stops when a control does not exist or does not take the value.

## Combine `matrix` and `states`

`matrix` records every combination of the listed settings. `states` records the
combinations you name, and leaves other controls at the notebook's own setting.
`default_state` is the one the page opens with:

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

One file can use both. `default: {}` records the notebook as it is. See
[Configuration](../reference/configuration.md#states-yaml) for every field.

## Grant the `controls` capability

To record settings, `view.toml` must include `"controls"`. The Quarto, Typst, and
LaTeX starters leave it out:

```toml
schema = 2
provider = "marimo-studio/quarto"
capabilities = ["run", "controls", "values"]
```

## What readers experience

- When you select a recorded setting, the view updates all its outputs
  and values together.
- Controls omitted from `states.yaml` stay disabled.
- Moving a control to a setting you did not record keeps the last results and
  tells the reader: **This combination of settings was not recorded. The results
  show the last recorded one.** You can
  [place and style the notice](../reference/projections.md#notice).

To filter or sort data the page already has, use JavaScript. It needs no recorded
settings.

## Time and size {#size-and-timing-budgets}

Each combination may take 30 seconds. Run this example beside
[`athletes.py`](../examples/athletes.md) to allow two minutes.

```sh
# uvx               Install the notebook’s dependencies
# -o                Write the site here
# --record-timeout  Seconds to wait for each combination

uvx --with-requirements athletes.py marimo-studio export athletes.py overview \
  -o dist/overview \
  --record-timeout 120
```

A Typst or LaTeX view gets one PDF for each combination.
[Limits](../reference/limits.md#recorded-states) lists how many combinations and
bytes an export may hold.
