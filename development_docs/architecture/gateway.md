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

A workspace gets the Studio origin and an origin per view, and the host surface
when it has a default notebook, whose host the surface relays. A folder without
a `studio.toml` gets the host surface alone. `serve` and export use other applications over the same pieces:
`ServingGateway` in `serving.py`, which serves every view on one public
origin, and `Surface.decide` for the frames an export records, described in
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
Otherwise the browser can reach only marimo's address, and `compose_attached`
takes an `EditorOrigin`. It binds no socket. `Gateway.mounted` returns a
`Mounted` in `mounted.py`, which serves the shell through
`Studio.answer_below` and every view through `ViewOrigin`:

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
`studio.widget.read`, so a control the page [shows](#what-a-page-shows)
renders at the value the runtime holds. A grant with `controls` also holds
`studio.lens.read`, the notebook's Lens dock. `grant_for` in
`_delivery/published.py` builds a view's `Grant` from its artifact, and
`serve` and an export withhold `edit` and `execute`. The host surface grants
every operation the gateway serves.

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

A grant also names what of the notebook's content its client receives.
`cells` holds the names of the cells the page's `<marimo-cell>` hosts show and
those `cells` in `view.toml` lists, or None when a host picks its cell at
runtime, and `code` says whether cell source reaches the page. `view_cells` in
`_artifacts/records.py` derives `cells` from the artifact, per source. The
entry document names both for the
[page runtime](page-runtime.md#what-a-page-shows).
A grant that holds `notebook.edit` or `runtime.execute`
(`WHOLE`) can change or run the notebook's code, so `Grant.whole` holds and
its client receives what the host sends. The host surface's grant holds both.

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
selector, and so does the host surface.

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
| Any frame, for a grant that is not whole                                         | Forwarded, rewritten one for one, or dropped by `protocol/disclosure.py`, as described in [Disclosure](#disclosure)                                            |
| `ready`, `reset`, and everything else, for a whole grant                         | Forwarded untouched with its upstream `id`                                                                                                                     |

The relay adds only `: ping` comments. A client that asks for the `marimo`
kind gets `400`. The relay holds no buffer: it reads upstream only as fast as
the client reads, so each client paces its own upstream stream. A
reconnecting client resumes by the upstream cursor, and `reset` passes through for consumers to
handle.

## Disclosure

`protocol/disclosure.py` is the one rule for what a client whose grant is not
whole receives, on streams and in answers. It is the boundary for a page that
bypasses Studio's page runtime. The runtime
[cuts what it shows](page-runtime.md#what-a-page-shows) to the same grant on
every host.

`disclosure.disclose` names the event kinds such a client receives and drops
every other kind, so an event marimo adds stays out of pages until the rule
names it. It gives a client whose grant is not whole the notebook's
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
`root`, a `notebook` no `path`, a `document` no `app_config`, which names files
beside the notebook, and a failed run or runtime no message. Rewrites keep
every other member's bytes and the frame's `id`.

Items name only their execution, so each notebook stream of a redacted
client keeps a `Results`: each cell's name and each execution's cell, as the
stream shows them. `Surface.rule` seeds it from a read of the notebook's
`SEEDED` kinds before the stream starts, as it seeds the
`CatalogScope` of a view's catalog, because a stream resumed from a
cursor replays items whose execution came before the cursor. A `reset`
clears it and the relay reads it again. An item whose execution it has not
seen is dropped. The gateway and [an export](export.md#the-views-grant) read a
view's streams through the same `Surface.rule`. Value reads answer from the grant's values, so `reset`
recovery needs nothing more.

`disclosure.disclose_answer` applies the rule to the host's answer to a
forwarded request. `ANSWERS` names the record that answers each operation a
narrowed grant can forward. The answer is decoded as that record, or as a
problem of the protocol, and encoded again, so a member this protocol version
does not define stays behind. The cell of a `412 precondition-failed` carries
its source only with `code`, and its document no `app_config`. An answered run carries no scratch code and an
answered input no prompt, since a client can name a run or an input its stream
left out. Any other body becomes a problem without its content. The gateway
asks the host for these answers without a content encoding, because it reads
them.

### Widgets the page shows {#what-a-page-shows}

A page reaches a control by its `object-id` and a widget model by its model
id, and `Results.widgets` says which ones it shows:

- those in the outputs and console of shown cells
- those in the values its hosts display, while the execution that was read
  still binds the variable, since marimo gives the controls of a cell that
  runs again the same ids
- the models of the Lens dock, for a client that may read it, whose output can
  belong to a cell the page does not show or to Studio's own scratch run
- the models that a shown model names in its state as `anywidget:<id>` or
  `IPY_MODEL_<id>`
- those in the result of a function the view called on one of these controls,
  such as what `mo.lazy` loads or the next page of a table

A cell that runs again keeps what it last showed until the run completes. The
host drops the cell's output when the run starts, while the page still shows
it and a reader may be dragging a control in it.

`_host/rendered.py` finds the controls and models marimo's renderer mounts for
a medium, by the media types, elements, and attributes it reads, down to the
controls `mo.ui.array` nests as HTML inside JSON inside an attribute. Text that
only quotes a control's markup mounts none.

`Results` follows the outputs on the stream. `Answered` in `protocol/shown.py`
holds what one surface's pages still show that a read of the notebook does not
hold: what each cell last showed, and what answers to the surface's requests
showed, which each handler reports to the `shown` of its `Caller`.

One rule then covers every route. The relay passes a widget message about a
shown widget, the widget read answers their state, and `Shown.admit` refuses a
send to any other with `403`, before it reaches the kernel. A model update may
name only shown models, since a name in a shown model's state would count as
showing the model it names. The result of a function call reaches the view
that made the call. An export asks the same `Shown` for the widget models it
records.

## Experimental features and capabilities

A capability unit contributes a `Capability` (`_host/capability.py`): its
operation names and the routes that serve them. `protocol/api.py` matches each
request to an operation through the generated route table, authorizes it,
then forwards stable operations through `protocol/forwarding.py`, answering a
whole grant with the host's bytes and any other through
[disclosure](#disclosure), or hands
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

## Record

`record.py` writes the host surface's API URL and a fresh token to a file below
`marimo-studio/hosts-v1/` in the state directory, atomically with mode 0600 in a
0700 directory once every listener serves, and removes it on exit and at
interpreter exit. It has the shape of marimo's host record, so marimo's
conformance suite and `@marimo-team/client` read it from the path that
`open --json` prints. It stays out of marimo's own folder because the gateway
relays a notebook another host runs, and `marimo pair` refuses a notebook that
two hosts list.

## Opening a notebook

`startup.py` `OpenRun` starts the notebook's runtime unless one is live, waits
until it is ready, and runs every cell once with shared request keys, so every
view sees the run. `compose_host` runs it on a host Studio started. On a host
that was already running, the views show the results the notebook has, and
`Assembly.lacking` tells the CLI to warn when it has none, or none in a live
runtime.

When marimo answers the start with `decision-required`, the run ends in `Failed`
with marimo's question, and the author answers it by running the notebook in
marimo's editor.

Inside marimo's editor, the author starts the runtime and runs the cells, and
`compose_attached` runs nothing. A page's hosts stay `missing` until their
cells run.

## Tests

| Invariant                                         | Test in `packages/marimo-studio/tests/gateway/`                                                                                     |
| ------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Admission, origins, and session cookies           | `test_auth.py`, `test_origin.py`, `test_origins.py`, `test_views.py`                                                                |
| View origins follow views and close on shutdown   | `test_workspace.py`, `../cli/test_open.py` (live profile)                                                                           |
| The editor's origin: tokens and relative links    | `test_mounted.py`, `../marimo_server/test_dock.py`                                                                                  |
| `501` before `403`, words to operations           | `test_grants.py`, `../host/test_host_domain.py`                                                                                     |
| Relay decisions and kept cursors                  | `test_frames.py`, `test_gateway.py`                                                                                                 |
| A page receives only the content its grant names  | `test_disclosure.py`, `test_disclosure_cases.py`, `test_disclosure_properties.py`                                                   |
| A page reaches every widget it shows and no other | `test_widget_scope_live.py`, `test_shown.py`, `test_widgets.py`, `test_widgets_live.py`, `test_lens.py`, `../host/test_rendered.py` |
| Problem mapping                                   | `test_problems.py`                                                                                                                  |
| Record privacy                                    | `test_record.py`                                                                                                                    |
| Open run                                          | `test_startup.py`, `../test_attach.py`                                                                                              |
| Shutdown releases everything                      | `../cli/test_open.py`                                                                                                               |
