---
title: Read and transform values
description: Read Python variables and nested fields in a view, transform data in the kernel, and choose the format your page receives.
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
Studio updates the region and the count. The
[selector](../reference/projections.md#selectors) `summary.orders` reads
`summary["orders"]`.

## Read a part of a variable with a selector

A selector can be a Python variable on its own. Add `.name`, `[index]`, or
`["key"]` to read a field or item. Studio reads the root variable
at an [RFC 6901 JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901):
`summary.orders` reads `summary` at `/orders`, and `report.rows[0]["total"]`
reads `report` at `/rows/0/total`.

Each selector authorizes only that exact read: declaring `summary.orders` does
not grant `summary` or `summary.region`. When page code reads a value through
`notebook.value("summary.orders")` or `notebook.follow("summary.orders")`, keep
a matching `mo-value` host or a `[values.NAME]` entry in `view.toml`. Other
reads fail with `forbidden`. For a variable picker, see
[dynamic selectors](#dynamic-selectors-with-data-marimo-allow).

## Declare named values in `view.toml`

Use `[values.NAME]` to give a view access to part of a variable under a
different name. For example, you can send your page the order count for
each region while keeping individual rows in the kernel. This example reads
the `orders` table from the notebook in
[Display outputs and variables](view-pages.md#use-cells-and-variables-on-a-page).

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["run", "controls", "values"]
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
transform = "transforms.py:count_by_region"
accept = ["application/json"]
```

```python
# transforms.py
def count_by_region(orders):
    counts = orders["region"].value_counts()
    return {region: int(count) for region, count in counts.items()}
```

```python
# rules.py
def register(rules):
    rules.data("fractions:Fraction", float)
```

```html
<span mo-value="order-counts"></span>
```

When the page requests `order-counts`, the kernel passes the `orders`
dataframe to `count_by_region`. Your page receives a JSON object with a count
for each region, `{"North":534,"South":430}`. The variable `orders` keeps its
original name and value.

Studio applies your conversion rules in `rules.py` before the default rules
from [marimo-export](https://marimo-team.github.io/marimo-export/), the
library Studio uses to read Python values.

Options for `[values.NAME]`:

- `variable` (required): the Python variable to read.
- `pointer` (optional): an RFC 6901 JSON Pointer into that variable, such as
  `"/rows/0"`.
- `transform` (optional): `"FILE.py:FUNCTION"` naming a Python file inside the
  view project, or a single Python expression such as
  `"lambda orders: orders[:10]"`.
- `accept` (optional): allowed media types for this value.
- `rules` (top-level list in `view.toml`): Python files in the view project
  whose `register(rules)` function registers custom data or media rules. See
  [marimo-export's value rules reference](https://marimo-team.github.io/marimo-export/reference/python/values).

A declared name starts with a letter or `_`, continues with letters, digits,
`_`, or `-` (up to 128 characters), and takes precedence over a selector with
the same text. [Typst](https://typst.app/) and
[LaTeX](https://www.latex-project.org/) renders read declared values by the
same names.

A selector reaches into variables directly. To expose one field of a
transformed value without reading the full object in JavaScript, declare a
second `[values.NAME]` entry whose transform returns that field.

## Media types and dataframes

Try reading `summary.orders` as JSON, then as an SVG image. Studio returns
the number **430** as JSON. The number has no image representation, so
the image request returns `406 Not Acceptable`.

<llm-exclude>

<StudioValueReadFigure />

</llm-exclude>

By default, `mo-value` hosts request `application/vnd.apache.arrow.stream`
first and `application/json` second, as `notebook.follow()` does, while
`notebook.value()` defaults to
`application/json` (pass `{ codec: "arrow-ipc-v1" }` for Arrow). On `mo-value`
hosts, dataframes from pandas, Polars, or PyArrow and lists of records such as
`[{"day": "Mon", "events": 41}, ...]` arrive as Arrow IPC and decode into a
[Flechette](https://github.com/uwdata/flechette) `Table`. Other values arrive
as JSON. Call `table.toArray()` for an array of row objects, or set
`accept = ["application/json"]` in `view.toml` to receive the list as JSON:

```toml
[values.sweep]
variable = "sweep"
accept = ["application/json"]
```

`<marimo-output value="...">` without an `accept` attribute requests `*/*`
(marimo's own rendered output). With an `accept` attribute such as
`accept="image/svg+xml image/png"`, it asks for those image types in order.

When a `[values.NAME]` declaration sets `accept`, Studio intersects the host's
requested types with the declaration's `accept` list in the host's order.
Entries match by exact equality, so `*/*` matches only `*/*`. A `<marimo-output>`
host without an `accept` attribute requires `"*/*"` in the declaration's
`accept` list. If a host and a declared value share no media type, the build
fails with `value-not-acceptable`.

Large values return as a media handle, and the page runtime fetches their bytes.

## Dynamic selectors with `data-marimo-allow="*"` {#dynamic-selectors-with-data-marimo-allow}

When page code picks selectors at runtime (for example, when a reader picks a
variable name to inspect), mark one host with `data-marimo-allow="*"`:

```html
<span id="picked" hidden mo-value="summary" data-marimo-allow="*"></span>
```

That attribute widens the view's value access to any valid selector. Because an
export records only statically declared reads, `marimo-studio view export`
refuses views that contain a `data-marimo-allow="*"` host.

## Live reads and exported recordings

In a live view, a read returns the current value from the kernel. A recorded
export saves the declared values for each state at export time. Changing a
control selects the corresponding data in the recording. Studio stores each
declaration’s name, media type, transform hash, and rules in the manifest.

See [Hosts, states, and events](../reference/projections.md#value-names) for
selector grammar limits and codecs, and
[Configuration](../reference/configuration.md#view-toml) for the full
`view.toml` schema.
