# Contract and generated bindings

`packages/protocol` is the source of truth for every wire shape Studio serves
or reads. Written in [Effect](https://effect.website/) Schema and `HttpApi`,
it composes marimo's stable host protocol from `@marimo-team/host-protocol`
and prints OpenAPI documents. The Python package reads the same shapes as
generated [msgspec](https://jcristharif.com/msgspec/) models in
`marimo_studio._protocol`.

```console
node packages/protocol/scripts/openapi.ts --experimental   # the Studio API
pnpm protocol:generate                                      # regenerate _protocol
node scripts/protocol.ts check                              # check freshness, run conformance
```

## Modules

| Module                                                | Contract                                                                             |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `src/Studio.ts`                                       | The API a view reaches: `makeHostContract` over Studio's three experimental features |
| `src/Operations.ts`                                   | `studio.value.read`, `studio.widget.send`, `studio.widget.read`, `studio.lens.read`  |
| `src/experimental/Values.ts`, `Widgets.ts`, `Lens.ts` | One module per experimental feature, each exporting its `feature`                    |
| `src/experimental/ValueNames.ts`                      | Selectors, the name and accept list each page host reads its value in, and `accept`  |
| `src/Client.ts`                                       | The API as a client decodes it: stream unions end in an `UnknownEvent` member        |
| `src/Workspace.ts`                                    | The workspace API the Studio shell uses at `/api` on the Studio origin               |
| `src/View.ts`, `src/Render.ts`, `src/Diagnostic.ts`   | View records, the view stream at `_studio/events`, render records, diagnostics       |
| `src/Browser.ts`                                      | The configuration a `browser` host runs a notebook from                              |
| `src/Entry.ts`                                        | The attributes on a view's entry document: its host, root, and declared variables    |
| `src/internal/`                                       | Parameter, event, schema, and OpenAPI helpers that host-protocol keeps internal      |

`eslint/no-restricted-imports` in `vite.config.ts` keeps `src/` free of other
workspace packages, Node modules, React, and browser I/O globals.

## Rules

Studio follows marimo's
[experimental feature rules](https://github.com/marimo-team/marimo/tree/main/protocols/host/experimental):
each feature adds routes to the stable protocol. Its module exports one
`feature`, created with marimo's `defineFeature`, that adds its notebook
routes:

```ts
export const feature = defineFeature({ notebook: { endpoints: [Send, Read] } });
```

`src/Studio.ts` passes the Values, Widgets, and Lens features to marimo's `makeHostContract`, which builds the same `Host` and
`Notebook` groups as marimo's stable API with Studio's routes in `Notebook`
behind `HostToken`. `src/Client.ts` adds the same routes to its `Notebook`
group. `protocols/studio/README.md` fixes the naming: operations
`studio.<record>.<verb>`, a `/studio/` route segment, custom event types
`studio.<name>`, Studio-defined `urn:marimo-studio:problem:<slug>` types,
unions tagged on `kind`, and ids ending in `_id`. Endpoints with an operation set
`OpenApi.Identifier` to its name in `operations`. The gateway authorizes
both value reads and media handle fetches under `studio.value.read`.

The workspace API defines its own problem types under
`urn:marimo-studio:problem:` because Studio owns the workspace records.

`tests/host/openapi.test.ts` checks additivity: every stable path, component,
and security scheme appears unchanged in the Studio document, added paths and
components match an exact allowlist, every Studio route requires the host
token, and every experimental request body is closed.

## Generated Python models

`packages/marimo-studio/scripts/generate_protocol.py` runs marimo's `protocols/host/generate.py`
from the pinned checkout against Studio's OpenAPI scripts and writes
`packages/marimo-studio/src/marimo_studio/_protocol/`:

| File                                  | Source                                                  |
| ------------------------------------- | ------------------------------------------------------- |
| `protocol.py`, `protocol_events.py`   | `scripts/openapi.ts --experimental`                     |
| `routes.py`                           | The `(operation, method, path)` table of the Studio API |
| `workspace.py`, `workspace_routes.py` | `scripts/workspace-openapi.ts`                          |
| `browser.py`                          | `scripts/browser-openapi.ts`                            |

Every generated file starts with
`# Do not edit. Regenerate with `pnpm protocol:generate`.` The generator
refuses to run when `.cache/marimo` is not at the pinned revision.
`node scripts/protocol.ts check` regenerates the models, fails on any diff,
then runs the `protocol` test profile over
`packages/marimo-studio/tests/protocol` and `protocols/studio`. `pnpm lint`
runs it. `_host/operations.py` reads operation names and routes from
`routes.py`, so a constant whose route is missing fails at import.

## Specs and conformance

`protocols/` holds the prose specs and fixtures:

| Directory              | Contents                                                                                        |
| ---------------------- | ----------------------------------------------------------------------------------------------- |
| `protocols/studio/`    | One directory per experimental feature with `spec.md`, `fixtures/`, and `conformance/test_*.py` |
| `protocols/workspace/` | The workspace API conventions, `cases/`, and `fixtures/`                                        |

`protocols/studio/conftest.py` puts marimo's conformance helpers from the
pinned checkout on `sys.path` and marks every test `marimo_checkout`. The
conformance tests validate fixtures and route shapes against the printed
OpenAPI document. Behavior against a live gateway runs in the live profile,
described in [Tests](../testing.md).

## Add an experimental operation

1. Add the name to `packages/protocol/src/Operations.ts` and `all`.
2. Declare the endpoint in `src/experimental/<Feature>.ts` with
   `OpenApi.Identifier`, and add it to that module's `feature`. Add a new
   module to `features` in `src/Studio.ts`.
3. Update `tests/host/openapi.test.ts`, `tests/host/fixtures.test.ts`, and
   `tests/host/http.test.ts`.
4. Write `protocols/studio/<feature>/spec.md`, fixtures, and conformance
   tests, and add the feature to `protocols/studio/README.md`.
5. Run `pnpm protocol:generate`, then add the constant to
   `_host/operations.py`, the capability word to `GRANTED_BY` in
   `_host/grant.py`, and the unit under `_capabilities/` with its line in
   `_capabilities()` in `_composition.py`.
6. Extend `packages/marimo-studio/tests/protocol/test_models.py`, then the
   TypeScript consumer in `packages/notebook` or `packages/presentation`.

A recordable operation also needs `_delivery/recording.py` and
`packages/hosts/src/Snapshot.ts`.
