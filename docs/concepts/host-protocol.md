---
title: The host protocol and Studio
description: How Studio acts as a client of a marimo host and a host for each view, relaying event streams one for one and adding experimental operations.
---

# The host protocol and Studio

When you change a control in a live view, Studio sends the new value to
[marimo](https://marimo.io/) and receives updates as the kernel reruns cells.
The [host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host)
carries these requests and updates over HTTP operations and
[server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events)
(SSE) at `/api/marimo/v1`.

- **A [client](../reference/glossary.md#client) of the marimo host.** Studio
  connects to `marimo edit`, follows the notebook's
  [event stream](../reference/glossary.md#event-stream), and requests
  [operations](../reference/glossary.md#operation) over HTTP.
- **A host for each view.** Studio's [gateway](../reference/glossary.md#gateway)
  exposes the same protocol at `/<view>/api/marimo/v1` on each view's origin,
  narrowed to that view's [grant](../reference/glossary.md#grant), plus
  [experimental operations](../reference/glossary.md#experimental-operation) for
  values, widgets, and [Lens](../reference/glossary.md#lens).

```text
marimo host (owns the notebook, document, runtime, runs, and outputs)
    ▲
    │ HTTP operations and SSE event streams at /api/marimo/v1
    ▼
Studio gateway (client of marimo, host for each view, narrows by grant)
    ▲
    │ narrowed /<view>/api/marimo/v1 per view origin
    ▼
view page (displays cell outputs and reads variables)
```

On a [site](../guide/sites.md), each notebook has its own address under
the page. For example, `/compare/sources/lab/api/marimo/v1` serves the lab
notebook. The theory notebook has a separate stream and cursor. If the
lab reconnects, the page can keep showing the theory results.

## The notebook model

A notebook combines the source you edit with the results the host retains.
Its [kernel](../reference/glossary.md#kernel) runs the cells and holds the
variables they define. In the protocol, `runtime` describes the attached
kernel.

```text
notebook
|-- document
|   `-- cells in document order (each with an etag)
|-- runtime (at most one attached at a time)
|-- attachments (one per open notebook stream)
`-- runs
    `-- executions (cell or scratch code)
        `-- output, console entries, input prompts, bound variables
```

- A **[notebook](../reference/glossary.md#notebook)** joins its editable
  **[document](../reference/glossary.md#document)** with its retained results.
  It keeps its identity when its **[runtime](../reference/glossary.md#runtime)**
  restarts.
- A **[run](../reference/glossary.md#run)** groups one cycle of reactive work,
  such as changing a control or calling `runtime.run`. Each cell evaluated in that
  run has its own **[execution](../reference/glossary.md#execution)** with its
  own **[output](../reference/glossary.md#output)**, console entries, and bound
  variables.
- Each cell and document carries an **[etag](../reference/glossary.md#etag)**
  identifying its current contents, so an edit sent against a stale version is
  rejected instead of overwriting newer work.

## Records, event streams, and cursors

When a view page opens its notebook event stream, the host sends an immutable
**[record](../reference/glossary.md#record)** for every matching object. Those
initial records form a **[snapshot](../reference/glossary.md#snapshot)**, and
the **[`ready`](../reference/glossary.md#ready)** event marks the end of the
snapshot with a **[cursor](../reference/glossary.md#cursor)** (`id: 95`). The
stream stays open for live changes:

```text
event: cell
data: {"cell":{"id":"c3","code":"x = 21","etag":"e1"}}

id: 95
event: ready
data: {}

id: 96
event: cell
data: {"cell":{"id":"c3","code":"x = 22","etag":"e2"}}
```

Whenever a cell changes, the host sends the complete replacement record with the
same ID (`c3`), and the view replaces its local copy. If the connection drops,
the view reopens the stream with `Last-Event-ID: 96`. If the host cannot resume
from that cursor, it sends `reset`, and the view discards its local records and
reads a fresh snapshot.

Compare **Resume** and **Reset**. Both recover the same cell, but the host
sends a fresh snapshot when the cursor has expired.

<llm-exclude>

<StudioStreamFigure />

</llm-exclude>

## One-for-one stream relay

Studio's gateway forwards each upstream frame as is, rewrites it one event for
one, or drops it:

- The gateway rewrites `host` and `notebook` records in place so their
  `operations` lists reflect only what the view's grant allows.
- The gateway never inserts synthetic events and never reorders frames. Because
  event order matches the upstream stream, marimo's cursors stay valid and
  Studio keeps no event log of its own.
- Any scratch execution the gateway starts to emulate an experimental operation
  carries a private per-process request key prefix. The relay drops those events
  so views never observe Studio's internal work.
- State that a stream does not carry (such as open widget models) is recovered
  after `reset` through a read operation (`studio.widget.read`).

## Operations and one request

Clients ask the host to act by calling named
**[operations](../reference/glossary.md#operation)** over HTTP. Every `host` and
`notebook` record lists the operations a client may request in `operations`.

For example, when a page with the `values` capability reads a declared value
named `order-counts`, the browser sends one `GET` request carrying only the
value name and its `accept` preferences:

```http
GET /dashboard/api/marimo/v1/notebooks/nb-1/studio/values/order-counts?accept=application/json
```

```json
{
  "variable_id": "v-orders",
  "revision": { "execution_id": "exec-12", "update": 0 },
  "accepted": "application/json",
  "value": {
    "kind": "media",
    "media": { "mimetype": "application/json", "data": "{\"North\": 534, \"South\": 430}" }
  }
}
```

The browser never sends Python code, variable pointers, or transforms. The
gateway resolves `order-counts` against the view's `view.toml`, checks the
grant, and returns the revision-stamped value or a media handle.

## Experimental operations

Studio's Values, Widgets, and Lens features add these experimental operations.
The `studio.value.read` grant also authorizes the media handle route.

| Operation            | Purpose                                                                 |
| -------------------- | ----------------------------------------------------------------------- |
| `studio.value.read`  | Read a declared value or selector as JSON, Arrow IPC, or rendered media |
| `studio.widget.send` | Update a control value, send an anywidget message, or invoke a hook     |
| `studio.widget.read` | Read current control values and open widget models after `reset`        |
| `studio.lens.read`   | Read the notebook's Lens dock during local authoring                    |

When Studio connects to a marimo host, it reads the upstream `operations` list
and serves each operation one of three ways:

1. **Forward** when the upstream marimo host offers the operation directly.
2. **Emulate** when the upstream host lacks it and Studio can satisfy it through
   [marimo-export](https://marimo-team.github.io/marimo-export/)'s host client
   (for example, reading declared values through `runtime.execute`, or driving
   controls when Studio holds editor credentials).
3. **Omit** otherwise, leaving the operation out of `operations` so pages
   adapt, for example by rendering controls as disabled.

When marimo ships one of these operations, Studio forwards it and view pages
keep working unchanged. See [Studio API](../reference/studio-api.md) for the
exact endpoints.
