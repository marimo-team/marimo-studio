# Gateway

`marimo_studio._gateway` holds the ASGI applications that serve the Studio
API in front of one upstream host. It admits browsers on loopback origins,
narrows the host protocol to each client's grant, relays upstream streams,
serves the experimental routes that capabilities contribute, and serves view pages,
the shell, and the workspace API. Only `_composition.py` constructs it.

## Origins

`marimo-studio open` binds loopback ports the operating system picks, each
with its own application:

| Port          | Application                                              | Paths                                                                                                                                                                                                                                 |
| ------------- | -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Host surface  | `Gateway` in `app.py`                                    | `/api/marimo/v1`, for bearer clients                                                                                                                                                                                                  |
| A view origin | `LoopbackView` in `app.py`, `ViewOrigin` in `viewing.py` | `/_studio/open?view=<view>`, `/_studio/assets/`, and below the view: `/<view>/` files, `/<view>/api/marimo/v1/`, `/<view>/_studio/events`, `/<view>/_studio/renders/`, `/<view>/_studio/browser/configuration.json`, `/<view>/@file/` |
| Studio origin | `Studio` in `studio.py`                                  | `/` (shell), `/open`, `/assets/`, `/api` (workspace API in `workspace.py`)                                                                                                                                                            |

Each view has an origin of its own, so a script on one view's page reaches
no other view's API under that view's grant. A view origin answers `404`
below another view's name, except a browser navigation that carries its
session, such as a link to `../<other view>/`, which it redirects with `303`
to a fresh launch link of the other view. Scripts cannot send a navigation.

`ViewListeners` in `listeners.py` owns the view origins. It follows the
workspace feed's view records: a new view gets a socket bound on a worker
thread, a `LoopbackView`, and a server, and a removed view's listener ends
its origin's requests, then stops its server and closes its socket. A rename
removes one name and adds another, so the new name gets a fresh origin.
`serving` in `_serving.py` runs each server, and `view.launch` waits for
the view's listener before it answers a link on that origin. At shutdown
`compose_host` closes the Studio origin, then every view origin, then the
host surface, each ending its requests before its server stops.

The host surface keeps a port of its own, apart from every view origin. Its
URL is the discovery record's for the life of the process, while view
origins open and close with their views, and a directory target serves the
host surface with no views at all.

A notebook file gets every origin. A directory target gets only the host
surface. `serve` and export use other applications over the same pieces:
`ServingGateway` in `serving.py`, which serves every view on one public
origin, and one `LoopbackView` with no listener, described in
[Reader serving](serving.md) and [Export](export.md).

`origin.py` checks every browser request: a loopback client, a `Host` header
naming the listening port, `Sec-Fetch-Site`, and an `Origin` header that
mutations require. `pages.py` writes the content security policy of
Studio's own pages. The shell's `frame-src` admits `http://127.0.0.1:*` and
`http://localhost:*`: a view created after the shell loaded gets a new port,
and a loaded document's policy stays fixed. The shell runs only its own
scripts and frames only links `view.launch` answers. `_delivery/pages/policy.py`
writes the policy of view entry documents, which allows `'self'`,
`'unsafe-eval'`, and `https:` sources so views can load libraries from a CDN,
and names the frames around the page, the origins of `ViewSite.framing`, as
its only other frame ancestors. A view page cannot reach the Studio origin or
another view's origin. WebSocket requests close with code 1008.

`127.0.0.1` and `localhost` are two sites, and a browser withholds a
`SameSite=Strict` session from a frame of the other site. A launch link
therefore uses the loopback name its request reached Studio at,
`loopback_name` in `origin.py`: `view.launch` answers a link at the shell's
name, and the dock in marimo's editor asks for a shell link at the editor
page's name. A browser checks every frame around a page against its
`frame-ancestors`, so inside marimo's editor the shell names the editor's
origin, and each view page names both the shell's and the editor's.

## The editor's origin

Inside `marimo edit`, `open_dock` in `_marimo_server/compose.py` picks one of
two layouts for every notebook of the server. Loopback origins, as above,
when `Editor.at_loopback` holds: marimo listens at `localhost` or `127.0.0.1`,
the names `loopback_name` links Studio's origins at, with no base URL.
Otherwise, or under `MARIMO_STUDIO_ORIGINS=editor`, the browser can
reach only marimo's address, and `compose_attached` takes an `EditorOrigin`.
It binds no socket. `Gateway.mounted` returns a `Mounted` in `mounted.py`,
which serves the shell through `Studio.answer_below` and every view through
`ViewOrigin`:

| Path below marimo's `<base>/_studio/` | Serves                                          |
| ------------------------------------- | ----------------------------------------------- |
| `s/<shell token>/...`                 | The shell and the workspace API                 |
| `v/<views token>/<view>/...`          | Each view's pages, files, API, and event stream |

`Dock` routes each request below `_studio/` to the composition whose token
the path names, after `admitted` in `_marimo_server/server.py` reads marimo's
authentication verdict from the request's `auth` scope. The tokens are the
session, so the layout needs no cookie, `Origin`, or `Host` check, and a page
on another site cannot learn one. marimo's skew protection refuses every
request that changes state without `Marimo-Server-Token`, so `Editor.headers`
carries it, and the shell's and the views' documents name it in
`data-marimo-studio-headers` for `Session` to send. Every URL Studio writes
there is relative: the dock's script tag, the exchange's shell link, the
shell's assets and API, and `view.launch` links, so a prefix the proxy strips
works.

The views share one token and one origin with the shell and marimo's editor.
A view page's script can reach anything the editor page can, and grants keep
narrowing what Studio's page runtime calls. The shell's `frame-src` is
`'self'`, and the shell's and the views' pages carry no `frame-ancestors`
rule. They hold no authority the editor page lacks and are reachable only
through a token that page hands out, so they follow whatever framing rule
the server or its proxy applies to the editor's origin.

## Surfaces and sessions

A surface, in `protocol/surface.py`, is one entry point into the Studio API with its
own grant. The host surface at `/api/marimo/v1` requires the bearer token
that the gateway's discovery record publishes, and `auth.py` compares it in
constant time. A view surface at `/<view>/api/marimo/v1/` on the view's
origin serves the opened notebook alone and authenticates by that origin's
session cookie.

`session.py` turns a launch key into a session. A link carries the key in
its URL fragment, the launch page posts it once, and the gateway answers with
an `HttpOnly`, `SameSite=Strict` cookie named `studio_<16 hex>`, one per
origin. A key opens one session for one view, on the origin that issued it,
and a removed view's session ends with its origin. The shell gets fresh keys for
preview frames through the workspace operation `view.launch`.

## Grants

`_host/grant.py` maps `view.toml` capability words to operations in
`GRANTED_BY`:

| Word       | Operations                                             |
| ---------- | ------------------------------------------------------ |
| `values`   | `studio.value.read`                                    |
| `controls` | `studio.widget.send`                                   |
| `run`      | Runtime start, run, interrupt, cancel, and input reply |
| `edit`     | Notebook edit and save                                 |
| `execute`  | `runtime.execute`                                      |
| `code`     | None: the notebook stream carries cell source          |

Every view also holds `VIEW_BASE`: the stream operations and
`studio.widget.read`, so a control in a cell the page shows renders at the
value the runtime holds. `disclosure.py` cuts the read and the widget
messages to the controls and widget models that outputs of shown cells
render: `Results` records what each output mounts, and `answer`
seeds one from the notebook for each read. `protocol/rendered.py` finds what an
output mounts by the media types, elements, and attributes marimo's renderer
reads, down to the controls `mo.ui.array` nests as HTML inside JSON inside an
attribute. Text that only looks like a control mounts none.

An export also reads the controls its plan sets, wherever they are defined.
marimo-export resolves each one by reading its variable as HTML, so the values
route reports that HTML to the `answered` of its `Caller`, and
`AnsweredWidgets` in `disclosure.py` keeps the ids it mounts. They count while
the execution that was read still binds the variable. Other widgets of the same
cell stay out of the recording.

A grant with `controls` also holds `studio.lens.read`, the notebook's Lens
dock, whose output can belong to a cell the page does not show or to Studio's
own scratch run. The Lens route reports the dock the same way, and a client
that may read it follows the widget model it mounts. The dock's `object-id`
counts for nothing, since marimo gives the controls of every scratch run the
same ids. `grant_for` in `_delivery/published.py` builds a view's `Grant` from its artifact. `ViewOrigin` can cap
it with an operation set: export grants only reads, plus `studio.widget.send`
when the view records states, and `serve` withholds `edit` and `execute`. The host surface
grants every operation the gateway serves.

`Access` in `protocol/grants.py` decides each request in order:

1. An unknown route or notebook answers `404`.
2. An operation the gateway does not serve answers `501 unsupported-operation`.
3. An operation the client's grant leaves out answers `403 forbidden`.

`runtime.interrupt` and `runtime.cancel` are implied by `run` or `execute`.
The media route has no operation of its own and is authorized as
`studio.value.read`. `Access.narrow` rewrites `operations` on `host`,
`project`, and `notebook` records: stable operations stay in advertised order
when forwarded and permitted, and composed capability operations follow on
`host` and `notebook` records (never on `project` records).

A grant also names what of the notebook's content its client's streams
carry. `cells` holds the names of the cells the page's `<marimo-cell>`
hosts show, or None when a host picks its cell at runtime, and `code` says
whether cell source reaches the page. `view_cells` in
`_artifacts/records.py` derives `cells` from the artifact's sites, per
source. A grant that holds `notebook.edit` or `runtime.execute`
(`WHOLE`) can change or run the notebook's code, so `Grant.whole` holds and
its streams carry what the host sends. The host surface's grant holds both.

A grant also holds the values its client reads by name, `Values` in
`_host/values.py`. A view's values are those its `view.toml` declares, with
their transforms and its rules, and one per target and accept list of its
page's hosts, built from its artifact by `view_values` in
`_artifacts/records.py`.

`host_name` in `_host/values.py` names a host's value, and
`protocols/studio/values/conformance/cases/host-names.json` pins the rule for
the page runtime, which requests the name that matches each host:

| Host                                   | Reads                       | Name                            |
| -------------------------------------- | --------------------------- | ------------------------------- |
| `mo-value="summary"`                   | Arrow, then JSON            | `summary`                       |
| `<marimo-output value="summary">`      | `*/*`                       | `summary@display`               |
| `<marimo-output value="chart" accept>` | its `accept` list, in order | `chart@image/svg+xml,image/png` |

`@` appears in no `[values.NAME]` name and never ends a selector, so a host's
name never collides with a declared one, and a data host and a display host of
one selector are two values in the grant and two reads in a recording. A host
that shows a declared value, such as `order-counts@display`, reads that value
in `shared_types` of the host's types: all of them, or for a declaration that
lists `accept`, the host's types it also lists, in the host's order. Entries
match by equality, so `*/*` matches only `*/*`. A build that finds none fails
with `value-not-acceptable`, whose fix names both remedies, so a read that
works live replays after export. The
values route resolves the requested name through the grant: a name the grant
does not hold answers `403 forbidden`, so a page cannot read a variable it
did not declare. A host with `data-marimo-allow="*"` lets its view read any
selector, and so does the host surface. An export also reads every selector
of the controls its plan sets, `Values.reading`, which marimo-export's input
driver reads. Those selectors resolve ahead of a declared value of the same
name, so a value named `size` leaves the `size@text/html` read of a control
alone.

## Relay

`protocol/relay.py` relays one upstream stream to one client, and `protocol/frames.py` decides
each frame:

| Frame                                                                            | Decision                                                                                                                                                       |
| -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `host`, `project`, `notebook` records                                            | Rewritten one for one: `operations` narrowed to the client's grant while every other member keeps its raw bytes                                                |
| A frame whose `request_id` carries Studio's private prefix                       | Dropped                                                                                                                                                        |
| An `attachment` of Studio's own streams, and its removal                         | Dropped (`OwnAttachments` tracks ids shared across relays so `attachment.removed` drops for every client)                                                      |
| A `marimo` event with a widget notification                                      | Rewritten one for one to a `custom` event of type `studio.widget-message`, for clients that reach widget operations (`function-call-result` sets `request_id`) |
| Any other `marimo` event                                                         | Dropped                                                                                                                                                        |
| Another notebook's records, on a view surface                                    | Dropped                                                                                                                                                        |
| Unrelated projects and unrecognized catalog records on a notebook-scoped surface | Dropped                                                                                                                                                        |
| A `custom` event of another type, for a grant that is not whole                  | Dropped                                                                                                                                                        |
| Content outside the grant, for a grant that is not whole                         | Rewritten one for one or dropped by `protocol/disclosure.py`, below                                                                                            |
| `ready`, `reset`, and everything else                                            | Forwarded untouched with its upstream `id`                                                                                                                     |

`disclosure.disclose` gives a client whose grant is not whole the notebook's
shape and only the content its grant names. A `cell` carries `code: null`
without `code`, which the host protocol defines as withheld source, so etags,
fingerprints, and versions stay the host's and pages compare them as
before. `output`, `console`, and `input` items reach the client for
executions of cells `Grant.shows`, and a console traceback
(`application/vnd.marimo+traceback`) only with `code`. An execution of
another cell keeps its outcome's kind and error name with an empty message
and no traceback, range, or related cells. A shown cell's error keeps its
message, and its traceback only with `code`. Scratch runs, their
executions, and their items are dropped. A `variable` carries no `preview`
or `type`, an `analysis` no diagnostics without `code`, a `project` no
`root`, and a `notebook` no `path`. Rewrites keep every other member's
bytes and the frame's `id`.

Items name only their execution, so each notebook stream of a redacted
client keeps a `Results`: each cell's name and each execution's cell, as the
stream shows them. `answer` in `protocol/api.py` seeds it from a read of the
notebook's `cell` and `execution` records before relaying, as
`CatalogScope` seeds a view's catalog, because a stream resumed from a
cursor replays items whose execution came before the cursor. A `reset`
clears it and the relay reads it again. An item whose execution it has not
seen is dropped. Value reads answer from the grant's values, so `reset`
recovery needs nothing more.

The relay adds only `: ping` comments. A client that asks for the `marimo`
kind gets `400`. The relay holds no buffer: it reads upstream only as fast as
the client reads, so each client paces its own upstream stream. A
reconnecting client resumes by the upstream cursor, and `reset` passes through for consumers to
handle.

## Experimental features and capabilities

A capability unit contributes a `Capability` (`_host/capability.py`): its
operation names and the routes that serve them. `protocol/api.py` matches each
request to an operation through the generated route table, authorizes it,
then forwards stable operations as bytes through `protocol/forwarding.py` or hands
experimental operations to the capability's routes. See
[Capabilities](capabilities.md).

## Problems

Routes raise `HostError` subclasses. `problems.py` maps them once to
`application/problem+json`: `Rejected` passes the host's problem through,
`Unsupported` is 501, `Invalid` 400, `Forbidden` 403, `NotFound` 404,
`NoRuntime` and `Conflict` 409, and Studio's own failures 500. `Unreachable`
carries the host's 5xx problem when it answered one, such as a value read's
`500 read-failed`. Without one, `Unreachable` and `TimedOut` are
`502 host-unavailable`. An upstream `401` concerns Studio's token, never the
client's, so `problem_error` and `MarimoHost.forward` raise `Unauthorized`
for it, which answers `502 host-unauthorized` without the host's text. A
`502` keeps a page's stream client reconnecting, so a host that comes back
needs no reload. Each origin's
`Intake` in `intake.py` owns its requests in progress, maps failures before
a response starts, and stops intake before its listener stops. The workspace API keeps its own
mapper in `workspace.py`.

## Discovery record

`record.py` publishes the gateway as a host: a file in
`<state directory>/hosts-v1/` with the host surface's API URL and a fresh
token, written atomically with mode 0600 in a 0700 directory once every
listener serves, and removed on exit and at interpreter exit. marimo's
conformance suite and `@marimo-team/client` find the gateway through it.

## Opening a notebook

`startup.py` `OpenRun` gives a host without a runtime its results: it starts
the runtime and runs every cell once with shared request keys, so every view
sees the run. A notebook with a live runtime is left as it is. The start
carries the `decisions` its owner passes. A `decision-required` answer ends
the step in `Undecided` without a second request, and a runtime answered
under another notebook ID moves `notebook_id` to that notebook once, which
`located` announces.

Inside marimo's editor, the editor's page owns the runtime, and marimo's
editor resumes a session that another client started with a "Reconnected to
an existing session" notice, so Studio never starts one. `compose_attached`
begins the open step when a launch link first establishes the shell's
session, which the dock does when the author opens Studio's panel.
`OpenRun` with `in_editor` then waits until the editor's runtime is ready
and no other client's run is in progress, and runs the cells without an
execution in that runtime, the cells marimo's editor shows as not run.

## Tests

| Invariant                                                   | Test in `packages/marimo-studio/tests/gateway/`                      |
| ----------------------------------------------------------- | -------------------------------------------------------------------- |
| Admission, origins, and session cookies                     | `test_auth.py`, `test_origin.py`, `test_origins.py`, `test_views.py` |
| The editor's origin: tokens, relative links, held notebooks | `test_mounted.py`, `../marimo_server/test_dock.py`                   |
| View origins follow views and close on shutdown             | `test_workspace.py`, `../cli/test_open.py` (live profile)            |
| `501` before `403`, words to operations                     | `test_grants.py`, `../host/test_host_domain.py`                      |
| Relay decisions and kept cursors                            | `test_frames.py`, `test_gateway.py`                                  |
| A page receives only the content its grant names            | `test_disclosure.py`, `test_disclosure_properties.py`                |
| A page reads every control its outputs mount and no other   | `test_rendered.py`, `test_widgets.py`, `test_widgets_live.py`        |
| Problem mapping                                             | `test_problems.py`                                                   |
| Record privacy                                              | `test_record.py`                                                     |
| Open run                                                    | `test_startup.py`, `../marimo_server/test_open_machine.py`           |
| Conformance parity with marimo's reference host             | `test_live.py`, live profile                                         |
| Shutdown releases everything                                | `../cli/test_open.py`                                                |
