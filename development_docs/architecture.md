# Architecture

Studio connects custom views to a marimo kernel through the
[host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host).
The gateway uses HTTP operations and server-sent events at `/api/marimo/v1`
to read cell outputs, follow changes, and request runs. Each view receives
the operations its grant allows, including Studio’s experimental Values,
Widgets, and Lens features. Studio imports nothing from marimo.

```text
browser                         Studio (Python)                     marimo
-------                         ---------------                     ------
Studio shell -- Studio origin -> workspace API, development loop
view page    -- its origin   --> gateway: grants, relay, features -> host API
                                 capabilities: values, media,        /api/marimo/v1
                                 widgets, lens (via marimo-export)
                                 renders, builds, artifacts          editor routes
```

## Ownership

| State                                                        | Owner                                         |
| ------------------------------------------------------------ | --------------------------------------------- |
| Notebook file, document, runtime, runs, results, sessions    | The marimo host                               |
| Host protocol records, operations, cursors, problems         | marimo's `@marimo-team/host-protocol`         |
| View projects (`view.toml`, source), workspace configuration | Studio: `_workspace`, `_views`                |
| Builds, artifacts, publications, leases                      | Studio: `_views`, `_artifacts`                |
| Grants, the relay, experimental features, media handles      | Studio: `_gateway`, `_host`, `_capabilities`  |
| Value read, media, and widget emulation, widget receipts     | marimo-export's `marimo_export.host`          |
| Rendered files of Typst and LaTeX renders                    | Studio: `_renders`                            |
| Page state: the notebook stream, result hosts, the page API  | `packages/notebook`, `packages/presentation`  |
| Studio shell state: chosen view, layout, documents, previews | `packages/studio`                             |
| Exported recordings                                          | Studio: `_delivery`, read by `packages/hosts` |

A record that marimo owns is never copied into Studio state. The gateway
forwards it, rewrites it one for one, or drops it.

## Invariants

1. **Forward, rewrite one for one, or drop.** The relay never inserts or
   reorders events, so upstream cursors stay valid and the gateway keeps no
   event log. Recoverable state is a read: `studio.widget.read` serves widget
   state after `reset`.
2. **A view sees only what its manifest grants.** `view.toml` `capabilities`
   map to operations. The gateway rewrites `operations` on `host`, `project`,
   and `notebook` records and checks every request in order: `501` for an
   operation Studio does not serve, then `403` for one the grant leaves out.
3. **Emulation does not leak.** Runs the gateway starts for emulation carry
   request keys with a private per-process prefix, and the relay drops their
   events.
4. **Opaque means opaque.** Ids, etags, cursors, revisions, and media ids are
   compared for equality and never parsed.
5. **One owner per piece of state**, and every resource has an owner that
   releases it on every exit path and refuses acquisitions after close begins.
6. **Dependencies point inward.** Contracts and the host domain import
   nothing outward. Only a composition root names adapters.
7. **Probe, forward, emulate, omit.** Each capability forwards when the
   upstream host offers its operation, emulates when it can, and otherwise
   stays out of `operations`.
8. **Zero legacy.** Replace a contract directly. Keep no aliases, shims, or
   old shapes.

## Packages

| Package                                                                            | Area pages                                                                                                                                                                                                                                                                                              |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `packages/protocol`                                                                | [Contract and generated bindings](architecture/contract.md), [References](architecture/references.md)                                                                                                                                                                                                   |
| `packages/marimo-studio`                                                           | [Upstream host](architecture/upstream-host.md), [Gateway](architecture/gateway.md), [Capabilities](architecture/capabilities.md), [Renders](architecture/renders.md), [Views and builds](architecture/views-and-builds.md), [Export](architecture/export.md), [Reader serving](architecture/serving.md) |
| `packages/notebook`, `packages/hosts`, `packages/outputs`, `packages/presentation` | [Page runtime](architecture/page-runtime.md), [Browser host](architecture/browser-host.md)                                                                                                                                                                                                              |
| `packages/studio`                                                                  | [Studio shell](architecture/shell.md)                                                                                                                                                                                                                                                                   |
| `apps/browser`                                                                     | [Frontend workflow](frontend.md)                                                                                                                                                                                                                                                                        |
| `apps/e2e`                                                                         | [Tests](testing.md)                                                                                                                                                                                                                                                                                     |

[Upstream relationship](upstream.md) lists how `StudioAdapter` and
`MarimoAdapter` split emulation and how the pins go away once marimo ships
these operations.

## Python packages

The Python source lives in `packages/marimo-studio/src/marimo_studio`.

| Module or package           | Owns                                                                                        |
| --------------------------- | ------------------------------------------------------------------------------------------- |
| `__init__.py`               | Public static notebook inspection                                                           |
| `authoring.py`              | Public Python workspace and view handles                                                    |
| `errors.py`                 | Public error types                                                                          |
| `view_providers`            | Public provider records and helpers, plus the `testing.check_provider` contract kit         |
| `_providers`                | Provider discovery, subprocess execution, provenance, and built-in provider implementations |
| `_workspace`                | Studio discovery, configuration, the view catalog, and workspace mutation locks             |
| `_views`                    | View project operations, projection resolution, and the checks behind `check`               |
| `_artifacts`                | Immutable publications and retention                                                        |
| `_notebook`                 | Notebook source and runtime inspection                                                      |
| `_workspace_api`            | Studio shell operations and the development loop                                            |
| `_renders`                  | Live renders scoped to a view                                                               |
| `_protocol`, `_host`        | Generated protocol bindings and the host domain shared by adapters                          |
| `_upstream`                 | Connections to marimo                                                                       |
| `_capabilities`             | Value, media, widget, and Lens operations                                                   |
| `_gateway`                  | HTTP routing, streams, grants, and origin admission                                         |
| `_delivery`                 | Export recording and publication, plus assets shared by served and exported pages           |
| `_cli`                      | Command parsing and dependency diagnostics                                                  |
| `_serving`                  | The HTTP server that runs one of Studio's ASGI apps on a bound socket                       |
| `_marimo_server`            | Studio inside marimo's editor: marimo's server entry points, the dock, and its compositions |
| `_filesystem`, `_processes` | Filesystem operations and subprocess ownership                                              |

`view build`, `View.build()`, and the shell's build operation all call
`_views.build`. `_views.projections` resolves page projections against saved
notebook and project records, and `_views.validation` checks provider-declared
targets against saved source and notebook runs.

`_upstream.port` declares the upstream interface. Capabilities use it
independently, and the render service consumes the value reader's port.
`_attach.py` finds or starts a marimo host and composes its capabilities and
renders, and `_composition.py` connects the result to the gateway. Private
contract kits used by host tests live with the Python test suite.

`pnpm lint` runs `packages/marimo-studio/scripts/check_architecture.py`. The checker walks
source imports to detect cycles and boundary violations, confirms that
`_protocol` contains only generated files, and imports each module in a fresh
interpreter. It confines the HTTP server and host client to their owners and
keeps built-in providers on the public SDK and their declared shared
libraries. Ruff also rejects imports from `marimo`.

## Composition roots

| Runtime        | Root                                          | Connects                                                                                                                       |
| -------------- | --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `open`         | `compose_host` in `_composition.py`           | An attachment per source, the development loop, and listeners                                                                  |
| `export`       | `export_views` in `_composition.py`           | Private runs or attached notebooks, recordings per view and source, and publication                                            |
| `serve`        | `compose_readers` in `_composition.py`        | `RuntimePool` over each reader's private attachments, shared recordings, and `ServingGateway`                                  |
| `marimo edit`  | `_marimo_server`, with `compose_attached`     | The host record of marimo's server, the dock, and the workspace of each notebook it shows, on loopback origins or the editor's |
| Runtime checks | `create_notebook_runner` in `_composition.py` | Attachments and a `HostNotebookRunner` for `check --runtime`                                                                   |
| View page      | `packages/presentation/src/composition.ts`    | Transport, notebook, widgets, output renderer, and view stream                                                                 |
| Studio shell   | `packages/studio/src/main.tsx`                | Session transport and the workspace layer                                                                                      |

Every Python root reaches marimo through `_attach.py`. `attach` takes a
notebook file, a folder of notebooks, or a `NotebookRef`, a `Launch` that says how to start
marimo, and an optional `PrivateCopy`, and yields an `Attachment`: the host,
its capabilities, and its renders. `attach_host` does the same for a connected
host, which the dock has. `Attachment.started` tells a host Studio started from
one it found, whose cells Studio runs only when the user asks.

When `marimo-studio` is installed beside marimo, marimo's server loads
`_marimo_server/extension.py` from its `marimo.server.asgi.lifespan` and
`marimo.server.asgi.middleware` entry points. The lifespan calls `open_dock`
in `_marimo_server/compose.py`, waits for marimo's own host record, and
composes Studio on first request for a notebook through `compose_attached`,
which serves views and the shell in front of that host. `Compositions` in
`_marimo_server/registry.py` holds one composition per notebook and closes
them all when marimo's server stops. The middleware adds the dock script to
marimo's editor document and answers the dock on marimo's origin. When
browsers reach marimo elsewhere than at a loopback root, the middleware also
hands each request below `_studio/` to the composition whose path token it
names, as [Gateway](architecture/gateway.md#the-editors-origin) describes. A marimo
host that Studio starts sets `MARIMO_STUDIO_UPSTREAM`, and the extension
stays out of it.

`compose_host` enters its resources on an `AsyncExitStack`. Leaving it stops
the open run, the Studio origin, every view origin, the host surface, the
development loop, renders, capabilities, and the upstream connection with any
process it started, then removes its record and closes sockets.

## Trace a change

```text
user behavior
  -> durable state and its owner
  -> protocol record or port
  -> selected adapter
  -> lifecycle boundary
  -> contract test
  -> live acceptance case
```

[Tests](testing.md) names the suite that protects each boundary.
