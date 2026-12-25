# Capabilities

A capability adds routes to the gateway. Its handler checks feature-specific
permissions after the gateway authorizes the operation. Value and widget
routes in `marimo_studio/_capabilities/` call a port so that tests can
exercise the same routes against a fake. The wire contract is in
`packages/protocol/src/experimental/` and `protocols/studio/<feature>/spec.md`.

The adapters call marimo-export's host client, `marimo_export.host.HostClient`.
Native operations take precedence. A notebook can deny a native operation
even when the host could emulate it. See
[Upstream relationship](../upstream.md#which-drivers-serve-the-experimental-features). Studio keeps the gateway layer: grants, view-scoped media handles,
the experimental routes, and the widget messages on the relayed stream.

`_capabilities()` in `_composition.py` reads the operations the upstream
host offers, constructs the adapters, and registers the handlers. The
gateway advertises an experimental operation when its handler is registered and
the client's grant allows it. Only `open` passes `lens=True`, so `serve` and
`view export` compose no Lens dock.

| Unit      | Operations                                           | Composed when                                                                                         | Omit otherwise            |
| --------- | ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------- | ------------------------- |
| `values`  | `studio.value.read`                                  | Native read, or `runtime.execute` on a host whose discovery record names marimo or that has no record | No value reads            |
| `media`   | The media route, `/<view>/@file/`, `/<view>/public/` | Handles with `values`, file routes with editor access                                                 | No handles or file routes |
| `widgets` | `studio.widget.send`, `studio.widget.read`           | Each native operation independently, or editor access                                                 | Controls render read-only |
| `lens`    | `studio.lens.read`                                   | Authoring with both widget operations and a native Lens read or marimo scratch execution              | Pages show no Lens dock   |

An observed site source permits the notebook streams and granted native
reads. The gateway excludes writes and scratch execution for that source.

## Values

`ValueReader` in `values/port.py` answers a marimo-export `ReadSpec`, a
variable, an [RFC 6901 JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901),
a transform, and accepted media types, with the client's rules ahead of the
default rules. It returns the variable ID, revision, accepted type, and
media bytes.

`read_backend` in `_host/adapter.py` decides at composition whether a host
without the native read gets the scratch read, from its operations and the
name of its discovery record. A host named after another engine gets none.
Each read then resolves the driver, and marimo-export binds the scratch
reader to a runtime that reports a marimo version, or on a host whose record
names marimo. A read without a driver answers `501`.

`ClientValueReader` binds the notebook's driver with marimo-export's
`resolve_drivers`. It checks the requested revision against the variable
snapshot, passes that revision to the driver, and checks the ID and
revision again before fetching any media. The default limit is 64 MiB.
A failed read carries the problem from
marimo-export's read problem table: `400 invalid-request` for a transform or
rules source that does not load, `406 not-acceptable` for a value with no
representation, `409 nondeterministic`, `413 too-large`, and
`500 read-failed`. `ClientValueReader` passes each through unchanged, as
`Rejected` below 500 and `Unreachable` from 500, so the route answers the
status and members marimo-export answered, `path`, `value_type`, `accept`,
`available`, and `fix` included. A value that kept changing becomes
`ValueUnavailable`, a `409 conflict`.

The route in `values/routes.py` resolves the requested name through the
caller's grant, `Values.resolve` in `_host/values.py`, and refuses a name the
grant does not hold with `403`. A value whose `view.toml` entry lists `accept`
reads the requested types it also lists, `shared_types` in `_host/values.py`,
in the request's order, and answers `406 not-acceptable` with its types when
none remain. Entries match by equality, so `*/*` matches only `*/*`, as a
recording's replay matches it. Any other value reads
in the requested types, or in its declared ones without `accept`. The route
embeds text up to 1,000,000 bytes, which marimo-export's `is_text` decides,
and holds other bytes behind a handle of the surface that read them.

## Media

`MediaStore` in `_host/media.py` holds the bytes behind handles. `HeldMedia`
(`media/held.py`) keeps up to 256 MiB across 1,024 handles. A new revision of
a variable releases that surface's older handles for it, and a handle
answers only on the surface and notebook that read it, while its revision is
current. `media/routes.py` serves handles in 1 MiB chunks, and serves
`/<view>/@file/` through `read_output_file` for virtual files referenced by
cell outputs. The host client bounds each read and checks the body length
against the size in the file name. `/<view>/public/` reads files from the
view's notebook through `read_public_file` and bounds the response size.

## Widgets

`WidgetChannel` in `widgets/port.py` sends control values, widget model
updates, and function calls, and reads the current control values and open
widget models. Bodies stay opaque. A page sends the `runtime_id` it observed.
The native widget route or marimo's editor adapter checks that ID before
submission. A stale edit returns `409 conflict` even when a replacement
runtime reused the control ID.

`ClientWidgets` (`client.py`) sends and reads through `StudioWidgetChannel`
when the host offers Studio's widget operations, and refuses one the
notebook does not permit. Otherwise it uses marimo-export's
`MarimoWidgetChannel` over marimo's editor routes, which keeps a receipt per
`Idempotency-Key` for 300 seconds: a retry with the same key returns the
first answer, the same key with another body is a conflict, and a refused
send reserves no key. A host that serves Studio's operations keeps its own
receipts.

Live widget messages come from the notebook stream: the relay rewrites
marimo's widget notifications into `studio.widget-message` custom
events, one for one. The gateway, not the capability, decides which views
read which controls: see the [gateway](gateway.md).

## Lens

`LensReader` in `lens/port.py` returns the notebook's Lens dock: the display
of the oldest open [Lens](https://github.com/marimo-team/marimo-lens) in the
runtime or null, the runtime's id, and whether the runtime can import
marimo-lens. `ClientLens` (`client.py`) posts `PROGRAM` to the
`runtime.execute` route with a key from the client's key factory and reads
the scratch execution's outcome and output from the notebook stream. The
program evaluates `marimo_lens.notebook_lens()`. A succeeded execution
answers `installed: true` with its output, which is null while the runtime
holds no open Lens. When the import fails, the program raises an exception
named `StudioLensNotInstalled` in place of the `ImportError`, which marimo
answers by asking every editor of the session to install the package, and
the reader answers `installed: false`. The reader decides on the error's
`name`, and any other failure is `Unreachable`. A notebook without a runtime
is `NotFound`.

`Grant.for_view` in `_host/grant.py` adds `studio.lens.read` to a grant that
holds both widget operations, since a page mounts the dock through them. The
operation is not a `view.toml` word. `serve` narrows grants to
`READER_OPERATIONS` and composes no `lens` unit, and an export keeps only
reads and `studio.widget.send`, so neither shows the dock.

## Keep emulation private

`_host/keys.py` mints request keys with a prefix of the form
`studio-<16 hex>-`, fixed per process. `new_key`, the host client's key
factory, and Studio's stream identity use it, and `_gateway/protocol/frames.py` drops every frame whose `request_id`
carries it, so a value read never appears on another client's stream.
`new_shared_key` mints an unprefixed key for runs every client should see,
such as the open run.

## Add a capability

Define the operations in [the contract](contract.md#add-an-experimental-operation).
Implement the handlers in `_capabilities/<name>/routes.py` and register them
in `_composition.py` when the host offers the prerequisites. Put the
interface the handlers call in `port.py` and the host client calls in an
adapter. Keep fakes and contract tests in `tests/capabilities/`. Each
capability reaches the upstream host through its port. Share domain types
through `_host`. A handler whose answer gives a page a widget to mount outside
a cell's output reports that media to `Caller.answered`, so the page can read
the widget's state.

## Tests

| Invariant                                     | Test in `packages/marimo-studio/tests/`                                                           |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| Every `ValueReader` meets the port            | `ValueReaderContract` in `capabilities/test_values.py` and `capabilities/test_live.py`            |
| A view reads exactly the values it declares   | `gateway/test_values.py`, `host/test_values.py`, `gateway/test_live.py`                           |
| Read problems follow the values protocol      | `gateway/test_values.py`, `packages/hosts/tests/Browser.test.ts`                                  |
| Images, tables, and limits on a live host     | `capabilities/test_live.py`                                                                       |
| Handles end with their revision and surface   | `capabilities/test_media.py`, `gateway/test_values.py`                                            |
| Every `WidgetChannel` meets the port          | `WidgetChannelContract` in `capabilities/test_widgets.py` and `capabilities/test_widgets_live.py` |
| Attached hosts advertise no widget operations | `gateway/test_widgets.py`                                                                         |
| Emulation stays off other clients' streams    | `gateway/test_frames.py`, `gateway/test_widgets_live.py`, `gateway/test_live.py`                  |
| Views with `controls` reach the Lens dock     | `gateway/test_lens.py`                                                                            |
| A page follows the Lens it mounts             | `gateway/test_lens.py`, `gateway/test_lens_live.py`                                               |
| A view reads the controls its cells render    | `gateway/test_widgets.py`, `gateway/test_disclosure.py`, `gateway/test_disclosure_properties.py`  |
| A read says whether marimo-lens imports       | `gateway/test_lens.py`, `gateway/test_lens_live.py`                                               |
| The Lens program raises no `ImportError`      | `capabilities/test_lens.py`                                                                       |
| A live Lens read answers and stays private    | `gateway/test_lens_live.py`                                                                       |
