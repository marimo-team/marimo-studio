# Lens dock

[Lens](https://github.com/marimo-team/marimo-lens) is a marimo widget that
hands a selected part of a rendered result to a coding agent. A notebook's
runtime holds Lens widgets the way it holds any widget model. The **Lens
dock** is the display of the oldest open Lens in the runtime: the media a cell
shows for it, which a renderer of the runtime's outputs mounts.

    LensDock { runtime_id, media, installed }

`studio.lens.read` returns the dock, so a page that shows the notebook's
results can mount the same Lens the notebook shows. Selections made on that
page then reach the same Lens, and the same agent, as selections made in the
notebook.

The [Effect module](../../../packages/protocol/src/experimental/Lens.ts)
defines the message format. The [examples](fixtures/) show a dock, a runtime
without a Lens, a runtime without marimo-lens, and the problems.

## Reading the dock

```http
GET /notebooks/{notebook_id}/studio/lens
Authorization: Bearer <token>

HTTP/1.1 200 OK
Content-Type: application/json

{ "runtime_id": "rt-123",
  "media": { "mimetype": "text/html",
             "data": "<marimo-ui-element object-id='Hbol-0' ...><marimo-anywidget data-model-id='&quot;672fcbe1&quot;' ...></marimo-anywidget></marimo-ui-element>" },
  "installed": true }
```

`media` is the runtime's own rendering of the Lens, as a cell's `output`
carries it. Hosts pass it through unchanged. The widget models it names belong
to `runtime_id`, and a client drops the media when that runtime is replaced.
`media` is null while the runtime holds no open Lens.

`installed` says whether the runtime can import marimo-lens. A runtime that
cannot answers `{ "runtime_id": "rt-123", "media": null, "installed": false }`,
and a client treats it as showing no Lens until the runtime is replaced.

The read is a `GET`, takes no `Idempotency-Key`, changes no notebook state,
and publishes no events: a host that obtains the dock by running code in the
runtime keeps that run's events off every stream it serves.

A client SHOULD read the dock when it starts following a notebook, after every
`reset`, and when the runtime changes. While it shows no dock and the last read
answered `installed: true`, it SHOULD also read after a run completes, since a
cell that imports marimo-lens can open a Lens later.

## Mounting the dock

The dock is a widget. A renderer reaches its model through
`studio.widget.send` and `studio.widget.read` and follows its widget messages,
as the [widgets feature](../widgets/spec.md) describes. A host therefore lists
`studio.lens.read` for a client only when it also permits that client both
widget operations.

## Authorization

`studio.lens.read` is listed in `operations` on its own. A host answers
`501 unsupported-operation` when it does not offer the operation and
`403 forbidden` when the notebook does not permit it for this client.

## Problems

| Condition                                                  | Response                    |
| ---------------------------------------------------------- | --------------------------- |
| The notebook has no runtime                                | `404 not-found`             |
| An unknown notebook                                        | `404 not-found`             |
| The notebook does not permit the operation for this client | `403 forbidden`             |
| The host does not offer the operation                      | `501 unsupported-operation` |
