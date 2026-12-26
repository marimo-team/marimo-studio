---
title: Read and transform values
description: Read notebook data by selector or declared value name in view.toml, transform values in Python, add conversion rules, and control accepted media types.
---

# Read and transform values

Read numbers, dictionaries, or dataframes from a notebook into a view by
placing a [selector](../reference/glossary.md#selector) on an element or
declaring a named value in `view.toml`:

```html
<p>
  Orders in <span mo-value="summary.region"></span>:
  <strong mo-value="summary.orders"></strong>
</p>
```

Every name a page may read is declared by a host's selector or by a
`[values.NAME]` entry in `view.toml`. Requests for undeclared names fail with
`403 forbidden`.

Choose a value name and an `accept` list below to see how Studio resolves
declarations, negotiates media types, returns media handles, and rejects
undeclared names:

<llm-exclude>

<StudioValueReadFigure />

</llm-exclude>

## Read a part of a variable with a selector

A selector names a notebook variable followed by `.name`, `[index]`, or
`["key"]` steps. Studio compiles each selector into a read of the root variable
at an [RFC 6901 JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901):
`summary.orders` reads `summary` at `/orders`, and `report.rows[0]["total"]`
reads `report` at `/rows/0/total`.

Each selector authorizes only that exact read: declaring `summary.orders` does
not grant `summary` or `summary.region`. When page code reads a value through
`notebook.value("summary.orders")` or follows it with `notebook.follow()`, keep a matching `mo-value` host or a
`[values.NAME]` entry in `view.toml`.

## Declare named values in `view.toml`

Add a `[values.NAME]` entry to rename a variable, select a nested pointer,
transform the value in Python inside the notebook runtime, or restrict its
media types:

```toml
schema = 2
provider = "marimo-studio/vanilla"
capabilities = ["run", "controls", "values"]
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
pointer = "/rows"
transform = "transforms.py:count_by_region"
accept = ["application/json"]
```

```python
# transforms.py
def count_by_region(rows):
    counts = {}
    for row in rows:
        counts[row["region"]] = counts.get(row["region"], 0) + 1
    return counts
```

```python
# rules.py
def register(rules):
    rules.data("fractions:Fraction", float)
```

```html
<span mo-value="order-counts"></span>
```

The browser requests `order-counts` with its media preferences and sends no
variable name, pointer, transform, or code. Studio resolves `order-counts` on
the server, runs `count_by_region` on the selected part of `orders` inside the
notebook runtime, and serializes the result using `rules.py` ahead of
[marimo-export](https://marimo-team.github.io/marimo-export/)'s default
conversion rules.

Options for `[values.NAME]`:

- `variable` (required): the notebook variable name.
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

Large values return as a media handle, and the page runtime fetches their bytes
automatically.

## Dynamic selectors with `data-marimo-allow="*"`

When page code picks selectors at runtime (for example, letting a user inspect
any variable name), mark one host with `data-marimo-allow="*"`:

```html
<span id="picked" hidden mo-value="summary" data-marimo-allow="*"></span>
```

That attribute widens the view's value access to any valid selector. Because an
export records only statically declared reads, `marimo-studio view export`
refuses views that contain a `data-marimo-allow="*"` host.

## Live reads and exported recordings

Exports record every declared value under the grant a live page has. Each value
keeps its declaration name, media type, transform hash, and rules in the
recording manifest, so live and exported pages produce the same results and
error codes (`404 not-found`, `406 not-acceptable`, `413 too-large`, and
`403 forbidden`).

See [Hosts, states, and events](../reference/projections.md#value-names) for
selector grammar limits and codecs, and
[Configuration](../reference/configuration.md#view-toml) for the full
`view.toml` schema.
