---
title: Studio API
description: The narrowed host protocol and experimental operations served to view pages, the workspace API, and the recording format of exported views.
---

# Studio API

Use the [host protocol](../concepts/host-protocol.md) to follow cell
updates and request operations. Studio’s [gateway](glossary.md#gateway)
checks your view’s [grant](../concepts/grants-and-capabilities.md) before
it forwards a request. The Studio shell uses the workspace API to edit
view projects. Recorded exports replay saved responses.

| Surface                                   | Route                                                                               | Clients                                      | Specification                                                                                                                                                                             |
| ----------------------------------------- | ----------------------------------------------------------------------------------- | -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Host protocol and experimental operations | `/api/marimo/v1` on the API port, and `/<view>/api/marimo/v1` on each view's origin | Local bearer-token clients and view pages    | [marimo host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host) and [`protocols/studio/`](https://github.com/marimo-team/marimo-studio/tree/main/protocols/studio) |
| Workspace API                             | `/api` on the Studio origin                                                         | The Studio shell                             | [`protocols/workspace/`](https://github.com/marimo-team/marimo-studio/tree/main/protocols/workspace)                                                                                      |
| View revision and render stream           | `/<view>/_studio/events` on each view's origin                                      | View pages                                   | Served by Studio's gateway                                                                                                                                                                |
| Exported view recording                   | Static files beside `index.html`                                                    | Exported view pages (`snapshot` result host) | [marimo-export recording](https://github.com/marimo-team/marimo-export/tree/main/protocols/recording)                                                                                     |

## The host protocol {#the-host-protocol}

marimo's [host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host)
is an HTTP and
[server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events)
(SSE) API. Clients list notebooks, follow cell and run events, and invoke
operations such as `runtime.run`. Studio's gateway stands in front of the
marimo host and narrows the surface per view:

- **Origin and session:** Each view page calls `/<view>/api/marimo/v1/` on its
  view origin using that origin's session cookie. Under `marimo-studio open`,
  local clients reach the full host surface at `/api/marimo/v1` on the API port
  using the bearer token from Studio's discovery record in
  `~/.local/state/marimo/hosts-v1/`.
- **Grant narrowing:** The gateway rewrites every advertised `operations` list
  on `host` and `notebook` records to the intersection of what the gateway
  serves and what the view's `view.toml` `capabilities` grant.
- **501 then 403 authorization order:** After matching the route (`404`, `405`)
  and checking notebook visibility (`404`), the gateway checks whether it
  serves the route's operation. An operation Studio does not serve for the
  attached host answers `501 unsupported-operation`. An operation Studio serves
  that the view's grant leaves out answers `403 forbidden`.
- **Stream relay:** Every upstream SSE frame is forwarded, rewritten one event
  for one, or dropped in arrival order. The gateway never inserts or reorders
  events, so upstream resume cursors remain valid. Emulated runs started by the
  gateway carry a private per-process request-key prefix, and the relay drops
  their events.

### Operations granted by capabilities

Every view receives the catalog stream (`GET /events`, operation `events`) and
its notebook stream (`GET /notebooks/{notebook_id}/events`, operation
`notebook.events`), which never appear in `operations`. Every view also holds
`studio.widget.read` (`GET /notebooks/{notebook_id}/runtime/studio/widgets`),
so a control in a cell the view shows renders at the value the runtime holds.
Each capability word in `view.toml` adds its operations to the view's grant:

| Capability | Granted operations                                                                    | Routes                                                                                                                                                                                                                                                            |
| ---------- | ------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `values`   | `studio.value.read` (and media handles)                                               | `GET /notebooks/{notebook_id}/studio/values/{name}`, `GET /notebooks/{notebook_id}/studio/media/{media_id}`                                                                                                                                                       |
| `controls` | `studio.widget.send` and `studio.lens.read` (under `open` and the `marimo edit` dock) | `POST /notebooks/{notebook_id}/runtime/studio/widgets/send`, `GET /notebooks/{notebook_id}/studio/lens`                                                                                                                                                           |
| `run`      | `runtime.start`, `runtime.run`, `runtime.interrupt`, `runtime.cancel`, `input.reply`  | `PUT /notebooks/{notebook_id}/runtime`, `POST /notebooks/{notebook_id}/runtime/runs`, `POST /notebooks/{notebook_id}/runtime/interrupt`, `DELETE /notebooks/{notebook_id}/runtime/runs/{run_id}`, `POST /notebooks/{notebook_id}/runtime/inputs/{input_id}/reply` |
| `edit`     | `notebook.edit`, `notebook.save`                                                      | `POST /notebooks/{notebook_id}/edits`, `POST /notebooks/{notebook_id}/save`                                                                                                                                                                                       |
| `execute`  | `runtime.execute` (also permits `runtime.interrupt` and `runtime.cancel`)             | `POST /notebooks/{notebook_id}/runtime/execute`                                                                                                                                                                                                                   |

An empty `capabilities = []` list grants the event streams and
`studio.widget.read`.
`marimo-studio serve` withholds `edit` and `execute` even if you grant them in `view.toml`.

## Experimental operations {#experimental-operations}

Studio's Values, Widgets, and Lens features add these routes to the host
protocol. The media handle route shares the `studio.value.read` grant.

| Operation            | Method and route                                            | Behavior                                                                             | Full specification                                                                                                            |
| -------------------- | ----------------------------------------------------------- | ------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------- |
| `studio.value.read`  | `GET /notebooks/{notebook_id}/studio/values/{name}`         | Reads a declared value or host selector by name as embedded media or a media handle  | [`protocols/studio/values/spec.md`](https://github.com/marimo-team/marimo-studio/blob/main/protocols/studio/values/spec.md)   |
| Media handle         | `GET /notebooks/{notebook_id}/studio/media/{media_id}`      | Fetches the raw bytes behind a value handle with `Content-Type` and `Content-Length` | [Values: media handles](https://github.com/marimo-team/marimo-studio/blob/main/protocols/studio/values/spec.md#media-handles) |
| `studio.widget.send` | `POST /notebooks/{notebook_id}/runtime/studio/widgets/send` | Sets control values, sends an anywidget model message, or invokes a widget function  | [`protocols/studio/widgets/spec.md`](https://github.com/marimo-team/marimo-studio/blob/main/protocols/studio/widgets/spec.md) |
| `studio.widget.read` | `GET /notebooks/{notebook_id}/runtime/studio/widgets`       | Reads current control values and open widget models for recovery after `reset`       | [`protocols/studio/widgets/spec.md`](https://github.com/marimo-team/marimo-studio/blob/main/protocols/studio/widgets/spec.md) |
| `studio.lens.read`   | `GET /notebooks/{notebook_id}/studio/lens`                  | Reads the runtime's Lens dock media and whether `marimo-lens` is importable          | [`protocols/studio/lens/spec.md`](https://github.com/marimo-team/marimo-studio/blob/main/protocols/studio/lens/spec.md)       |

### Probe, forward, emulate, omit

Studio decides whether to offer each experimental operation by probing the upstream
marimo host:

- `studio.value.read` (and media handles): forwarded when the marimo host
  offers `studio.value.read`, emulated via `runtime.execute` when the host
  offers `runtime.execute`, and omitted otherwise.
- `studio.widget.send` and `studio.widget.read`: forwarded when the marimo host
  offers both operations, emulated when Studio holds editor credentials (a host
  Studio started or Studio running inside `marimo edit`), and omitted otherwise.
- `studio.lens.read`: offered under `marimo-studio open` and Studio inside
  `marimo edit` whenever widgets and `runtime.execute` are available, and
  listed for views whose grant holds `controls`.
  `serve` and `view export` omit it.

### `studio.value.read` and media handles

**Request:**

```http
GET /report/api/marimo/v1/notebooks/nb-1/studio/values/order-counts?accept=application/json
```

`name` is percent-encoded as one path segment (`/` encoded) and names either a
`[values.NAME]` entry from `view.toml` or a selector declared by a page host.
Page hosts append `@display` for default display reads and `@<types>` for
explicit image `accept` lists (such as `chart@image/svg+xml,image/png`), while
`mo-value` hosts request the bare name. The request carries only the name and
comma-separated `accept` preferences, never variable IDs, pointers, transforms,
or rules.

**Response (`200 OK`):**

```json
{
  "variable_id": "v-orders",
  "revision": { "execution_id": "e12", "update": 0 },
  "accepted": "application/json",
  "value": {
    "kind": "media",
    "media": { "mimetype": "application/json", "data": "{\"north\": 2}" }
  }
}
```

Large or binary values return `value.kind = "handle"` with `media_id`,
`mimetype`, `size`, and optional `metadata` (`width` and `height` in CSS
pixels). Clients fetch the bytes from
`GET /notebooks/{notebook_id}/studio/media/{media_id}` while the variable's
revision remains current. The media route carries no operation name and is
authorized under `studio.value.read` (`403` when denied, `404` when dropped,
expired, or unserved).

**Errors:**

| Problem                 | Status | Condition                                                                                                           |
| ----------------------- | ------ | ------------------------------------------------------------------------------------------------------------------- |
| `invalid-request`       | 400    | Invalid `accept` parameter, or the view's transform or rules fail to load                                           |
| `forbidden`             | 403    | View lacks `values` capability, or the view does not declare `name`                                                 |
| `not-found`             | 404    | Unknown notebook, no cell binds the variable, or the pointer selects nothing                                        |
| `not-acceptable`        | 406    | Request asks for none of a declared value's `accept` types, or the value has no representation in any accepted type |
| `no-runtime`            | 409    | Notebook has no active runtime                                                                                      |
| `conflict`              | 409    | Variable revision kept changing during the read                                                                     |
| `nondeterministic`      | 409    | Transform, rules, or representation produced different bytes for the same revision                                  |
| `too-large`             | 413    | Every acceptable representation exceeds the read byte limit                                                         |
| `read-failed`           | 500    | Transform, rule, or value code raised an exception (`detail` carries the traceback when available)                  |
| `unsupported-operation` | 501    | Gateway does not offer `studio.value.read` for this host                                                            |

Example `406 not-acceptable` response when a dict holds a `Fraction` without a
data rule:

```json
{
  "type": "urn:marimo-studio:problem:not-acceptable",
  "title": "Not acceptable",
  "status": 406,
  "detail": "builtins:dict has no representation as application/json. The item at /rows/0/total is a fractions:Fraction with no data rule. Fix: rules.data(\"fractions:Fraction\", lambda value: {...}).",
  "path": "/rows/0/total",
  "value_type": "fractions:Fraction",
  "accept": ["application/json"],
  "available": ["*/*"],
  "fix": "rules.data(\"fractions:Fraction\", lambda value: {...})"
}
```

`open`, `serve`, and the `browser` result host return the same problem members
from marimo-export's
[read problem table](https://github.com/marimo-team/marimo-export/tree/main/protocols/recording#read-problems).
A recorded export stores `404`, `406`, and `413` inside the state (keeping `type`,
`title`, `status`, and `detail`), while every other read problem fails the
export. Pages map `not-acceptable` and `nondeterministic` to
`value-unavailable` and `too-large` to `value-too-large`.

### `studio.widget.send` and `studio.widget.read`

`POST /notebooks/{notebook_id}/runtime/studio/widgets/send` requires an
`Idempotency-Key` header and accepts one of four JSON request kinds:
`set_values` (control values by element ID), `set_controls` (control values by
the variable that holds each control), `model` ([anywidget](https://anywidget.dev/)
model update or custom message with optional base64 buffers), or `invoke`
(widget function call). It returns `202 Accepted` with the notebook `Runtime`.

```http
POST /dashboard/api/marimo/v1/notebooks/nb-1/runtime/studio/widgets/send
Idempotency-Key: 6f1c2b
Content-Type: application/json

{"kind": "set_values", "values": {"Xref-0": 55}}
```

`GET /notebooks/{notebook_id}/runtime/studio/widgets` returns `200 OK` with
`{ runtime_id, values, models }`, the recoverable state a renderer reads on
mount and after every stream `reset`. Live widget notifications arrive on the
notebook event stream as `custom` events of type `studio.widget-message`
for clients permitted either widget operation. A view reads, hears about, and
sends to the controls and widget models its page shows, and a send to another
one answers `403`. The result of a function call reaches the view that made
it. A view with `edit` or `execute` reaches all of them. The runtime opens a widget model before the output
that shows it, so read the state again when an output, or another model's
state, names a model you do not hold.

Both operations answer `409 no-runtime` when no runtime is active, `404` for an
unknown notebook, `501` when unoffered, and `403` when denied.
`studio.widget.send` also answers `400 invalid-request` for missing
`Idempotency-Key` or unrecognized body members, and `409 conflict` when reusing
an idempotency key with a different body.

### `studio.lens.read`

`GET /notebooks/{notebook_id}/studio/lens` returns `200 OK` with
`{ runtime_id, media, installed }`. `media` holds the runtime's HTML rendering
of the oldest open Lens widget (or `null` when none is open), and `installed`
reports whether `marimo-lens` can be imported. It answers `404 not-found` for
an unknown notebook or a notebook with no runtime, `501 unsupported-operation`
when unoffered, and `403 forbidden` when denied.

## The workspace API

Served at `/api` on the Studio origin, or at `api/` beside the shell's
document when Studio serves on
[the editor's origin](../guide/hosted-editors.md#layouts), the workspace API
lists views, reads and writes source documents with revision preconditions,
creates, renames, and removes views, streams build updates, and issues
Preview launch URLs via `view.launch`. A launch URL on the editor's origin is
relative to the shell's document. Mutations require `Idempotency-Key` and
`If-Match`, returning `412` on stale preconditions.

Each view page also subscribes to `/<view>/_studio/events`, which streams the
view's published revision and render records so standalone pages reload when a
new revision publishes. `?state=<source>:<state>` names the recorded state a page
shows of a recorded notebook, which renders read beside the running ones.

## Exported view recordings

With the default `host = "server"`, `view export` writes a
[marimo-export recording](https://github.com/marimo-team/marimo-export/tree/main/protocols/recording):
`recording.json`, one document per recorded state, and media files addressed by
their SHA-256 digest. Studio adds the manifest extension
`org.marimo.studio.values`: `{"names": [...]}` listing every value name the
view declares. Missing bindings in a state replay as `404 not-found`, and
undeclared names replay as `403 forbidden`.

Rendered files sit beside the recording in
`_studio/renders/<bundle id>/<path>`. `_studio/renders/index.json` lists each
render, the notebooks it reads, and one entry for each combination of their
recorded states, with the position of its `Render` record in `records`:

```json
{
  "schema": 1,
  "renders": [
    {
      "source": "main.typ",
      "sources": [null],
      "entries": [{ "states": ["default"], "record": 0 }]
    }
  ],
  "records": []
}
```

`null` is the notebook the view belongs to. A file's `url` is relative to the
page.

## Problems

Every API returns errors as `application/problem+json`. See
[HTTP problems](errors-and-json.md#http-problems) for every problem type and
status code.
