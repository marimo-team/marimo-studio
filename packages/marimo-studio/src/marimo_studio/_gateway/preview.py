"""The stream that tells a view's page its view has a new revision.

`GET /<view>/_studio/events` on the view's origin, with the view session,
answers with server-sent events in the workspace stream's format, narrowed
to the page's own view:

```text
event: view
data: {"view":{"name":"report","revision":"sha256:5d2e…","etag":"…",…}}

event: ready
id: 1f3a9c0e-12
data: {}

event: view
id: 1f3a9c0e-15
data: {"view":{"name":"report","revision":"sha256:81bc…",…},"time":"…"}
```

The snapshot is the view's `view` record, the workspace API's `View`, and
`ready` ends it. Each later `view` event replaces the record. A page reads
the revision it loaded from its entry document,
`document.documentElement.dataset.marimoStudioRevision`, which the gateway
sets from `data-marimo-studio-revision` on `<html>`. It compares that with
each record's `revision` and reloads when they differ: the gateway already
serves the new revision's files at the page's URLs, and the previous
revision's page keeps working until it reloads. `revision` is null while
the view has no publication. `view.removed` with `{"id": "<view>"}` means
the view was renamed or deleted, and its page no longer serves.

While a page follows the stream, the gateway renders the renders of the
revision its view serves, and the stream carries one `render` event per
render, in the snapshot and on every change:

```text
event: render
id: 1f3a9c0e-16
data: {"render":{"source":"main.typ","state":{"status":"ready"},"bundle":{…}}}
```

`Render` in `packages/protocol/src/Render.ts` describes the record.

A page that also shows recorded notebooks names the state it shows of each in
the query, as `?state=<source>:<state>`, and the renders combine those states
with the running notebooks. The page opens the stream again when it shows
another state.

The stream follows the workspace stream's rules: a page that reconnects
sends its last `id` as `Last-Event-ID` and receives `ready` alone when
nothing changed, or `reset` and a fresh snapshot otherwise. It receives a
`: ping` comment every fifteen seconds of silence, and the gateway ends a
stream that falls behind, so the page reconnects. The Effect schema of its
events is `ViewStreamEvent` in `packages/protocol/src/Workspace.ts`.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager, nullcontext

from marimo_studio._gateway.streams import send_subscription
from marimo_studio._host.capability import Receive, Scope, Send, header
from marimo_studio._protocol import workspace
from marimo_studio._renders.service import Renders, Session, States
from marimo_studio._workspace_api.feed import Change, Record, Removed
from marimo_studio._workspace_api.port import Views

EVENTS_PATH = "/_studio/events"
"""The stream's path below a view's root."""


async def send_view_events(
    views: Views,
    renders: Renders | None,
    name: str,
    states: States,
    scope: Scope,
    receive: Receive,
    send: Send,
    *,
    ping: float,
) -> None:
    """Stream view `name`'s record, and the records of its renders while
    the stream is open, to its page. The renders show the recorded `states`
    of its notebooks that have a recording."""
    acquired: AbstractAsyncContextManager[Session | None] = (
        nullcontext() if renders is None else renders.acquire(name, states)
    )
    async with acquired as session:

        def accepts(change: Change) -> bool:
            if isinstance(change, Removed):
                return change.kind == "view" and change.id == name
            if isinstance(change, workspace.View):
                return change.name == name
            return session is not None and session.carries(change)

        def snapshot() -> list[Record]:
            record = views.view(name)
            records: list[Record] = [] if record is None else [record]
            if session is not None:
                records.extend(session.records())
            return records

        async with views.feed.subscribe(
            header(scope, b"last-event-id"), snapshot, accepts
        ) as subscription:
            await send_subscription(subscription, receive, send, ping=ping)
