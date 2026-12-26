# Studio workspace API

The Studio editor uses the [workspace API](../../packages/protocol/src/Workspace.ts)
to create views, edit their files, and follow builds. Open the Studio link
printed by `marimo-studio open` to start a session. The API lives under
`/api` on the editor’s origin.

## See notebook results

`GET /api/sources` lists the workspace's notebooks with their named cells and
variables, and the other running notebooks an author could add. It reads the
latest snapshot of each host and runs nothing. `name` is null for the
workspace's default notebook.

`POST /api/sources` takes the `name` to give a running notebook and its
`attach`, as `GET` lists it, with the workspace revision in `If-Match` and an
`Idempotency-Key`. Studio writes a `[sources.NAME]` table to the workspace's
configuration. Each view still grants itself the notebook in its `view.toml`.

`POST /api/sources/open` takes the `name` of a notebook, or `null` for the
default one, and asks its host to show it in marimo's editor. It answers with a
`url` once the host accepted, and `409` for a notebook that no host serves.
marimo on this machine opens the author's browser itself, and `url` is null. For
a host the workspace names, open `url`. `editor` in `GET /api/sources` tells
whether the editor is around the shell or already open elsewhere, and whether the
host offers to open it.

## Edit a view

Read a file with `document.read`. To save your changes, call `document.write`
with the file’s revision in `If-Match`. If another edit reached the server
first, Studio returns HTTP 412 and the current document. Review that version
before saving again.

Every mutation requires `If-Match` and an `Idempotency-Key`. Reuse the key
when retrying the same request. For example, retrying `view.launch` returns
the same single-use link to the view on its own origin.

## Follow builds and renders

The editor follows `/api/events` for changes to views, documents, and builds.
Each view follows `_studio/events` relative to its own root for changes to
that view and its rendered files. Both streams send an initial snapshot,
then `ready`, then live updates. Reconnect with the last event ID in
`Last-Event-ID`. On `reset`, discard the old records and read the new snapshot.

While Studio renders `main.typ` for the first time, the
[render event](../../packages/protocol/src/Render.ts) reports `bundle: null`.

```text
event: render
id: e1f3-9
data: {"render":{"source":"main.typ","state":{"status":"rendering"},"bundle":null}}
```

After the first successful render, `bundle` keeps the last working files
available while a new render runs or if it fails.

## Check the API

The Python and TypeScript tests share [example messages](fixtures/) and
[validation cases](cases/). To inspect the HTTP routes and schemas, print
the [OpenAPI](https://spec.openapis.org/oas/latest.html) document at the
repository root after [setup](../../development_docs/README.md#install-the-workspace).

```sh
node packages/protocol/scripts/workspace-openapi.ts
```

Run `pnpm protocol:generate` to update the Python models and route table.
`pnpm lint` checks that they match the TypeScript definitions.
