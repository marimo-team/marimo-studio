# Studio's workspace API

The workspace API is how the Studio shell, or any program holding the
Studio session, works with a notebook's views through a Studio gateway. The
gateway serves it at `/api` on its Studio origin to the session that the
Studio link of `marimo-studio open` establishes. Each view's pages live on
an origin of the view's own, and `view.launch` issues the link that opens
one in a frame.

It is Studio's own API, not part of the host protocol, and follows the host
protocol's conventions: operations named `<record>.<verb>`, reads as `GET`
without keys, mutations with an `Idempotency-Key` and an `If-Match`
precondition, stale preconditions answered with `412` and the current state,
and one server-sent event stream of records that a client rebuilds from a
snapshot after `reset`.

The Effect definition is [`packages/protocol/src/Workspace.ts`](../../packages/protocol/src/Workspace.ts).
`fixtures/` holds example messages and `cases/` request validity tables. Both
decode in the TypeScript and Python contract tests.

## View page streams

A view page on its view's origin follows `_studio/events` below its view's
root, with the same snapshot, `ready`, and resume rules as the workspace
stream. It carries the page's own `view` record and one `render` event per
render the page's revision declares, such as `main.typ`. A `Render` record
holds the render's state and the files of its last render that succeeded:

```text
event: render
id: e1f3-9
data: {"render":{"source":"main.typ","state":{"status":"rendering"},"bundle":null}}
```

`render-*.json` in `fixtures/` are complete records, and
`cases/renders.json` lists records a client refuses. The Effect definition is
[`packages/protocol/src/Render.ts`](../../packages/protocol/src/Render.ts).

## Print the OpenAPI document

After `pnpm bootstrap`, run from the repository root:

```sh
node packages/protocol/scripts/workspace-openapi.ts
```

`pnpm protocol:generate` writes the Python models into
`marimo_studio._protocol.workspace` and the route table into
`marimo_studio._protocol.workspace_routes`, and
`node scripts/protocol.ts check` fails when they are stale.
