# Widgets

A **control** is a UI element in a cell's output whose value the runtime
reads, such as a slider. A **widget model** is the state of an interactive
widget, such as an anywidget, kept by the runtime and mirrored by the
renderer that displays it. Together they make up the runtime's **widget
state**. A renderer that displays outputs with controls or widgets sends their
changes to the runtime and receives the runtime's changes in return.

    WidgetRequest  SetValues { kind: "set_values", values }
                 | SetControls { kind: "set_controls", controls }
                 | SendModelMessage { kind: "model", model_id, message, buffers }
                 | InvokeFunction { kind: "invoke", namespace, name, args }
    WidgetState    { runtime_id, values, models }
    WidgetMessage  { message }

`studio.widget.send` hands a request to the runtime. `studio.widget.read`
returns the widget state as it now is. **Widget messages** report changes as
they happen, as `custom` events of type `studio.widget-message` on the
notebook stream.

The bodies in `models` and in each widget message's `message` are the
runtime's own notifications. Hosts pass them through unchanged, and only a
renderer that knows the runtime's outputs interprets them. Element ids in
`values` and namespaces in `invoke` are the ids the runtime gave each control
in its output.

The [Effect module](../../../packages/protocol/src/experimental/Widgets.ts)
defines the message formats. The [examples](fixtures/) show complete messages.

## Sending to the runtime

```http
POST /notebooks/{notebook_id}/runtime/studio/widgets/send?runtime_id=rt-1
Authorization: Bearer <token>
Idempotency-Key: 6f1c2b
Content-Type: application/json

{ "kind": "model", "model_id": "d7126adc",
  "message": { "kind": "update", "state": { "count": 3 }, "buffer_paths": [] },
  "buffers": [] }
```

A page sends the runtime ID it observed as the `runtime_id` query parameter.
The host checks it before submission. A different runtime gives `409 conflict`
and receives no edit. Omit the parameter to address the current runtime.
An empty or repeated ID gives `400 invalid-request`.

- `set_values` gives controls new values, keyed by element id. The runtime
  reruns the cells that read them as a run with origin `runtime`.
- `set_controls` gives controls new values, keyed by the variable that holds
  each one. The host resolves every variable to its control and sends the
  values as one `set_values`. A value is the one the control's frontend sends,
  except that a dropdown takes the label of its option, or `null` for none. A
  variable without a control the client may set answers `403 forbidden`, and a
  value outside the control's range or options `400 invalid-request`. Then no
  value is sent.
- `model` sends one message to a widget model. An `update` message changes
  members of the model's state. `buffer_paths` names where each of `buffers`
  belongs in `state`, and each buffer is base64. A `custom` message carries
  content the widget's own code handles.
- `invoke` calls a function that a control or widget exposes, such as a
  table's search. The result arrives as a widget message whose `request_id`
  is this request's key.

The host answers `202` with the notebook's `Runtime`. The response
acknowledges that the runtime received the request, not its effects. Runs it
causes and widget messages arrive on the notebook stream. Runs that new
control values cause belong to the runtime and need not carry `request_id`.
The runtime ignores values for controls and messages for models it does not
have, and answers an `invoke` of a namespace it does not have with a result
that says so.

`studio.widget.send` requires an `Idempotency-Key` and follows the protocol's
[idempotency rules](https://github.com/marimo-team/marimo/blob/main/protocols/host/spec.md#requests-and-decisions).
Within the host's retry window, which the host documents, repeating an
accepted request with the same key MUST return the original response without
sending the request to the runtime again. The same key with a different
request is `409 conflict`. Error responses do not reserve a key.

## Reading the widget state

```http
GET /notebooks/{notebook_id}/runtime/studio/widgets
Authorization: Bearer <token>

HTTP/1.1 200 OK
Content-Type: application/json

{ "runtime_id": "rt-1",
  "values": { "Xref-0": 55 },
  "models": [ { "op": "model-lifecycle", "model_id": "d7126adc", "message": { "method": "open", ... } } ] }
```

The response holds the current value of every control and every widget model
the runtime has open, in the order the runtime opened them. It belongs to the
runtime named by `runtime_id`, and a client discards it when that runtime is
replaced. The read is a `GET`, takes no `Idempotency-Key`, and publishes no
events.

Widget messages are custom events, so they are absent from snapshots and a
`reset` cannot recover them. The widget state is the recoverable state the
[base specification](https://github.com/marimo-team/marimo/blob/main/protocols/host/spec.md#custom-events)
requires a feature to represent separately. A renderer MUST read it when it
mounts and after every `reset` before it applies widget messages, and SHOULD
open the notebook stream before reading so that no message falls between the
two.

## Widget messages

```text
id: 914
event: custom
data: {"custom":{"type":"studio.widget-message","data":{"message":{"op":"function-call-result","function_call_id":"6f1c2b","return_value":{"total_rows":1},"status":{"code":"ok","title":null,"message":null},"found":true}}},"request_id":"6f1c2b","time":"2026-11-23T12:00:00Z"}
```

Each widget message carries one notification from the runtime's widgets in
`data.message`: a model opened, updated, closed, or sent custom content, a
control received a value, or an `invoke` returned. Hosts MUST publish them in
the order the runtime produced them, MUST include the request's key as
`request_id` on the result of an `invoke`, and MUST NOT publish them in
snapshots. Other widget messages carry no `request_id`, since the runtime does
not report which request caused them. A message does not belong to a run and
is excluded when `run_id` is set. Clients select them with `kinds=custom` and
filter on `type`.

When Studio relays a widget notification, it preserves the upstream cursor and
timestamp. If the notification has no timestamp, Studio emits
`1970-01-01T00:00:00Z` so clients see the same value on replay.

## Authorization

`studio.widget.send` and `studio.widget.read` are separate operations, each
listed in `operations` on its own. Hosts MUST authorize them independently of
`runtime.run`, `runtime.execute`, and `notebook.edit`, so a client can drive
controls without permission to edit or run code. A host answers
`501 unsupported-operation` to an operation it does not offer and
`403 forbidden` to one the notebook does not permit for this client. Widget
messages reach the clients the notebook permits either operation.

Studio serves each view the controls and widget models its page shows. A send
to another one answers `403 forbidden`, the state leaves it out, and its
messages, and the results of functions another view called, stay off the
view's stream.

A view that may send, on a page Studio serves for authoring, also shows the
notebook's [Lens](https://github.com/marimo-team/marimo-lens) and the models
inside it. A Lens is a model that opens with `_display.schema` equal to
`marimo-lens.display/1` in its state, or with the `_lens_id` of Lens 0.2.

## No runtime

Widget state belongs to a runtime. When the notebook has no runtime, or its
runtime has ended, both operations answer `409 no-runtime`, and the stream
carries no widget messages.

## Problems

| Operation            | Condition                                                                       | Response                    |
| -------------------- | ------------------------------------------------------------------------------- | --------------------------- |
| both                 | No runtime, or the runtime has ended                                            | `409 no-runtime`            |
| both                 | The notebook does not permit the operation for this client                      | `403 forbidden`             |
| both                 | The host does not offer the operation                                           | `501 unsupported-operation` |
| both                 | An unknown notebook                                                             | `404 not-found`             |
| `studio.widget.send` | A body with an unrecognized member at any depth, or a missing `Idempotency-Key` | `400 invalid-request`       |
| `studio.widget.send` | A reused key with a different request                                           | `409 conflict`              |
