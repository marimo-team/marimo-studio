# Studio experimental features

Studio serves marimo's host protocol to each view and adds experimental
features in its own `studio.` namespace.

| Feature | Contract                                                                                                                                            | Specification              |
| ------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------- |
| Values  | `studio.value.read` returns a declared value as embedded media or a handle. The same grant authorizes fetching the handle's bytes.                  | [Values](values/spec.md)   |
| Widgets | `studio.widget.send` updates controls or widgets. `studio.widget.read` reads their state. The stream carries `studio.widget-message` custom events. | [Widgets](widgets/spec.md) |
| Lens    | `studio.lens.read` reads the runtime's Lens display.                                                                                                | [Lens](lens/spec.md)       |

## Feature placement

- The **host protocol** is the shared contract for independent hosts and clients.
  Changes to that contract go through a request for comments (RFC). [marimo host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host)
- An **experimental protocol feature** lets hosts and clients try a candidate
  for the shared contract. Studio declares Values, Widgets, and Lens with marimo's
  `defineFeature` in [Effect](https://effect.website/), the TypeScript library
  used to define the HTTP API. [Studio feature modules](../../packages/protocol/src/experimental/)
  and [marimo experimental features](https://github.com/marimo-team/marimo/tree/main/protocols/host/experimental)
- A **host API extension** serves marimo's own web client and server, which ship
  together. marimo's `main` branch provides `defineHostExtension` for these
  APIs. Studio's marimo 0.26.0 pin predates it. [marimo extension API](https://github.com/marimo-team/marimo/blob/main/packages/host-protocol/src/marimo/defineHostExtension.ts)

[`Studio.ts`](../../packages/protocol/src/Studio.ts) composes the three
features with the stable API. Each directory under `protocols/studio/` holds
one feature's spec, example messages, and conformance tests.

## Naming

- Operations use `studio.<record>.<verb>`, such as `studio.value.read`.
  The name appears in `operations`, authorizes the route, and serves as the
  route's OpenAPI `operationId`.
- Routes use `/notebooks/{notebook_id}/studio/...` for notebook data and
  `/notebooks/{notebook_id}/runtime/studio/...` for the runtime.
- Custom event types use `studio.<name>`, such as `studio.widget-message`.
- Studio-defined problems use `urn:marimo-studio:problem:<slug>`, the same
  namespace as the workspace API. Host protocol problems keep marimo's
  `urn:marimo:problem:<slug>` types.
- Unions tag on `kind` with `snake_case` values, and ids end in `_id`.

## Print the OpenAPI document

OpenAPI describes the HTTP routes, payloads, and responses. After
`pnpm bootstrap`, run these commands from the repository root.

```sh
node packages/protocol/scripts/openapi.ts                 # the stable protocol
node packages/protocol/scripts/openapi.ts --experimental  # with Studio's features
```

## Check a change

```sh
pnpm protocol:generate          # regenerate the Python models in marimo_studio._protocol
node scripts/protocol.ts check  # verify models are current and run conformance tests
```

## Move a feature upstream

Each feature moves into marimo as files. Its Effect module moves to
`packages/host-protocol/src/experimental/`, its directory moves to
`protocols/host/experimental/<feature>/`, and its operation names drop the
`studio.` prefix and `/studio/` route segment in review. Once marimo's host
serves the feature, Studio forwards it. [Upstream relationship](../../development_docs/upstream.md#forward-a-feature-marimo-ships)
