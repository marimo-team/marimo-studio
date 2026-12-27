# Studio extensions to the marimo host protocol

A view can display a cell’s output through
[marimo’s host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host).
Studio adds operations for reading individual variables, interacting with
widgets, and displaying the [Lens](https://github.com/marimo-team/marimo-lens)
selection tool.

Check the notebook’s `operations` list to see what the host and the view’s
permissions allow. For example, a view can read a slider’s position even
when it can’t change it.

| Feature                    | Operation            | What the view can do                                                     |
| -------------------------- | -------------------- | ------------------------------------------------------------------------ |
| [Values](values/spec.md)   | `studio.value.read`  | Read a declared value as inline data or a handle for fetching its bytes. |
| [Widgets](widgets/spec.md) | `studio.widget.read` | Get the current control values and widget models.                        |
| [Widgets](widgets/spec.md) | `studio.widget.send` | Change control values or send a message to a widget.                     |
| [Lens](lens/spec.md)       | `studio.lens.read`   | Get the Lens display for the current runtime.                            |

Widget updates arrive on the notebook stream as `custom` events of type
`studio.widget-message`. Each feature directory contains its specification, example
messages, and conformance tests.

## How Studio extends the protocol

[Studio.ts](../../packages/protocol/src/Studio.ts) combines the stable host
API with [experimental features](../../packages/protocol/src/experimental/)
defined using marimo’s [`defineFeature`](https://github.com/marimo-team/marimo/tree/main/protocols/host/experimental).
When marimo adopts a feature, follow the
[upstream integration guide](../../development_docs/upstream.md#forward-a-feature-marimo-ships).

## Naming

- Use `studio.<record>.<verb>` for both the operation name and its
  [OpenAPI](https://spec.openapis.org/oas/latest.html) `operationId`.
- Put notebook routes under `/notebooks/{notebook_id}/studio/` and runtime
  routes under `/notebooks/{notebook_id}/runtime/studio/`.
- Use `studio.<name>` for custom event types and
  `urn:marimo-studio:problem:<slug>` for Studio errors. Keep marimo’s
  `urn:marimo:problem:<slug>` for errors defined by the host protocol.
- Use `kind` to distinguish variants, `snake_case` for its values, and
  `_id` for identifier suffixes.

## Check a protocol change

After [setting up the workspace](../../development_docs/README.md#install-the-workspace),
run these commands at the repository root to compare the OpenAPI definitions
with and without Studio’s extensions.

```sh
node packages/protocol/scripts/openapi.ts
node packages/protocol/scripts/openapi.ts --experimental
```

Regenerate the Python bindings and run the conformance tests.

```sh
pnpm protocol:generate
node scripts/test-python.ts -- protocols/studio
```
