---
title: Read and transform values
description: Show a Python variable or part of it in a view, and transform data in the kernel before the page receives it.
---

# Read and transform values

To put a Python result in a sentence, add `mo-value` to the element
where it belongs. For example, suppose your [kernel](../reference/glossary.md#kernel)
holds this dictionary.

```python
summary = {"region": "South", "orders": 430}
```

In your HTML, use the field names where you want the region and count to appear.

```html
<p>
  Orders in <span mo-value="summary.region"></span>:
  <strong mo-value="summary.orders"></strong>
</p>
```

The page reads **Orders in South: 430**. When Python updates `summary`,
Studio updates the region and the count.

`summary.orders` is a [selector](../reference/projections.md#selectors): a
variable, then `.name`, `[index]`, or `["key"]` for the part you want, as in
`report.rows[0]["total"]`.

A page may read the selectors in its HTML and the values you name in
`view.toml`. Reading `summary.orders` gives it neither `summary` nor
`summary.region`. For a value that only a script reads, add a `hidden` element
with its selector.

## Transform a value {#declare-named-values-in-view-toml}

To send your page a count for each region while the rows stay in the kernel,
give the result a name in `view.toml` and write the function that makes it. This
example reads the `orders` table from the notebook in
[Display outputs and variables](view-pages.md#use-cells-and-variables-on-a-page).

```toml
[values.order-counts]
variable = "orders"
transform = "transforms.py:count_by_region"
```

```python
# transforms.py
def count_by_region(orders):
    counts = orders["region"].value_counts()
    return {region: int(count) for region, count in counts.items()}
```

```html
<span mo-value="order-counts"></span>
```

The page receives `{"North":534,"South":430}`. `transforms.py` sits beside
`view.toml`. For a short transform, write a Python expression instead, such as
`"lambda orders: orders[:10]"`.

To show one field of a transformed value, declare a second name whose transform
returns that field. [Configuration](../reference/configuration.md#values-name)
lists every key.

## Dataframes and images {#media-types-and-dataframes}

Try reading `summary.orders` as JSON, then as an SVG image. The number has no
image representation, so the image request returns `406 Not Acceptable`.

<llm-exclude>

<StudioValueReadFigure />

</llm-exclude>

A dataframe from pandas, Polars, or PyArrow, or a list of records such as
`[{"day": "Mon", "events": 41}, ...]`, reaches
[`notebook.follow()`](../reference/page-api.md#follow) as a
[Flechette](https://github.com/uwdata/flechette) `Table`. Call `table.toArray()`
for an array of rows. To receive a list as JSON, say so in `view.toml`:

```toml
[values.sweep]
variable = "sweep"
accept = ["application/json"]
```

Other values arrive as JSON. See
[Value codecs](../reference/projections.md#value-codecs) for each type and its
size limit.

## Convert a type of your own

When Studio cannot turn a Python type into JSON, tell it how in a rules file.
This complete `view.toml` names one:

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["run", "controls", "values"]
rules = ["rules.py"]
```

```python
# rules.py
def register(rules):
    rules.data("fractions:Fraction", float)
```

The rules apply to every value of the view. See
[marimo-export's value rules](https://marimo-team.github.io/marimo-export/reference/python/values)
for what a rule can do.

## Let a script choose the variable {#dynamic-selectors-with-data-marimo-allow}

When a reader picks which variable to inspect, mark one element with
`data-marimo-allow="*"`:

```html
<span id="picked" hidden mo-value="summary" data-marimo-allow="*"></span>
```

The page may then read any variable of the notebook. A view with such an element
cannot be [exported](export.md), because a recording needs to know what to save.
