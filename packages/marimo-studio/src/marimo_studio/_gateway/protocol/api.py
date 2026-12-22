"""The Studio API on one surface, in front of one upstream host.

`Upstream` bundles what the gateway serves from one host: the connection,
the operations it offers, the capabilities composed in front of it, and,
for a view surface, the opened notebook's id there and its renders.
`answer` runs one API request against it: routing against the generated
route table (`404`, `405`), the surface's notebook (`404`), authorization of
the route's operation against the surface's grant (`501`, then `403`), and
then a capability's handler, or forwarding, with event streams relayed
frame by frame. A widget state read passes `disclosure.widget_state` unless
the grant is whole.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass, field, replace

import anyio
import msgspec

from marimo_studio._gateway.problems import send_problem
from marimo_studio._gateway.protocol.disclosure import (
    SEEDED,
    AnsweredWidgets,
    Results,
    widget_state,
)
from marimo_studio._gateway.protocol.forwarding import (
    pass_through,
    request_of,
    stream_query,
)
from marimo_studio._gateway.protocol.frames import (
    CatalogScope,
    OwnAttachments,
    follows_widgets,
    is_widget_message,
)
from marimo_studio._gateway.protocol.grants import (
    STREAMS,
    Access,
    NotebookPermissions,
    NotebookPermissionsMessage,
    operation_of,
)
from marimo_studio._gateway.protocol.relay import relay
from marimo_studio._gateway.protocol.surface import Surface
from marimo_studio._gateway.routing import WrongMethod, match, route_table
from marimo_studio._host import operations
from marimo_studio._host.capability import (
    BodyTooLarge,
    Caller,
    Capability,
    Disconnected,
    Handler,
    Message,
    Receive,
    Scope,
    Send,
    read_body,
)
from marimo_studio._host.errors import HostError, Unreachable
from marimo_studio._host.grant import Grant
from marimo_studio._host.operations import Operation
from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import ROUTES, Route
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.port import Frame, Reply, UpstreamHost

_ROUTES = route_table(ROUTES)
_BODY_LIMIT = 16 * 1024 * 1024


@dataclass(frozen=True)
class Upstream:
    """One upstream host as the gateway serves it.

    `offered` is the host's advertised `operations`, and `capabilities` the
    capabilities composed in front of it. `notebook`, for a view surface, is
    the host's id of the opened notebook, and `renders` renders its views'
    renders from that notebook's results. `own` holds the ids of Studio's
    own attachments on this host, and `answered` the widgets that answers to
    reads showed.
    """

    host: UpstreamHost
    offered: frozenset[str]
    capabilities: Sequence[Capability] = ()
    notebook: str | None = None
    renders: Renders | None = None
    own: OwnAttachments = field(default_factory=OwnAttachments, compare=False)
    answered: AnsweredWidgets = field(default_factory=AnsweredWidgets, compare=False)
    handlers: Mapping[Route, Handler] = field(init=False, repr=False)
    view_paths: Mapping[str, Handler] = field(init=False, repr=False)
    extended: frozenset[Operation] = field(init=False)

    def __post_init__(self) -> None:
        handlers: dict[Route, Handler] = {}
        view_paths: dict[str, Handler] = {}
        for capability in self.capabilities:
            for route, handler in capability.handlers.items():
                if route in handlers:
                    raise ValueError(f"Two capabilities serve {route.path}")
                handlers[route] = handler
            for prefix, handler in capability.view_paths.items():
                if prefix in view_paths:
                    raise ValueError(f"Two capabilities serve {prefix}")
                view_paths[prefix] = handler
        object.__setattr__(self, "handlers", handlers)
        object.__setattr__(self, "view_paths", view_paths)
        object.__setattr__(
            self,
            "extended",
            frozenset(
                operation
                for capability in self.capabilities
                for operation in capability.operations
            ),
        )

    def access(self, grant: Grant) -> Access:
        """What a client with `grant` reaches on this host."""
        return Access.of(
            self.offered,
            self.extended,
            grant,
        )

    def surface(self, name: str, grant: Grant) -> Surface:
        """The surface `name` of a client with `grant`, limited to the opened
        notebook when there is one."""
        return Surface(name, self.access(grant), self.notebook, self.own)


def _permissions_after(
    frame: Frame, notebook_id: str, current: NotebookPermissions | None
) -> NotebookPermissions | None:
    """The permissions of `notebook_id` after one frame of a catalog stream."""
    try:
        match frame.event:
            case "reset":
                return None
            case "notebook":
                record = frame.decode(NotebookPermissionsMessage).notebook
                return record if record.id == notebook_id else current
            case "notebook.removed":
                removed = frame.decode(protocol.RemovedMessage).id
                return None if removed == notebook_id else current
    except msgspec.DecodeError as error:
        raise Unreachable("The catalog sent an invalid notebook event") from error
    return current


async def _notebook_permissions(
    host: UpstreamHost, notebook_id: str
) -> NotebookPermissions | None:
    # Probe the catalog so checking permissions does not attach to the notebook.
    current: NotebookPermissions | None = None
    async with host.events(kinds=("notebook",)) as frames:
        async for frame in frames:
            if frame.event == "ready":
                return current
            current = _permissions_after(frame, notebook_id, current)
    raise Unreachable("The host ended the catalog before `ready`")


@dataclass(frozen=True)
class _Reading:
    ready: anyio.Event = field(default_factory=anyio.Event)


@dataclass(frozen=True)
class _Following:
    notebook: NotebookPermissions | None


class _NotebookWatch:
    """The permissions of one notebook, followed on the host's catalog for
    as long as one stream relays its widget messages.

    `state` is `_Reading` until the catalog reaches `ready`, and again from a
    `reset` until the next `ready`. When the catalog ends or breaks, the watch
    ends the relayed stream, and its client resumes by cursor.
    """

    def __init__(self, host: UpstreamHost, notebook_id: str) -> None:
        self.host = host
        self.notebook_id = notebook_id
        self.state: _Reading | _Following = _Reading()

    async def current(self) -> NotebookPermissions | None:
        while isinstance(state := self.state, _Reading):
            await state.ready.wait()
        return state.notebook

    @asynccontextmanager
    async def following(self) -> AsyncGenerator[None]:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(self._follow, tasks.cancel_scope)
            yield
            tasks.cancel_scope.cancel()

    async def _follow(self, relayed: anyio.CancelScope) -> None:
        current: NotebookPermissions | None = None
        try:
            async with self.host.events(kinds=("notebook",)) as frames:
                async for frame in frames:
                    if frame.event != "ready":
                        current = _permissions_after(frame, self.notebook_id, current)
                    match self.state, frame.event:
                        case _Reading() as reading, "ready":
                            self.state = _Following(current)
                            reading.ready.set()
                        case _Following(), "reset":
                            self.state = _Reading()
                        case _Following(), _:
                            self.state = _Following(current)
        except HostError:
            pass
        relayed.cancel()


async def _catalog_scope(host: UpstreamHost, notebook_id: str) -> CatalogScope:
    """The records a view's catalog may show, read before its stream opens."""
    return CatalogScope(notebook_id, (await host.catalog()).frames)


async def _results(upstream: Upstream, notebook_id: protocol.NotebookId) -> Results:
    """The cells and executions of `notebook_id`, read before a client's
    stream of it opens, so that items a resumed stream replays find their
    cell."""
    async with upstream.host.events(notebook_id, kinds=SEEDED) as frames:
        seen: list[Frame] = []
        async for frame in frames:
            if frame.event == "ready":
                return Results(seen, upstream.answered.of(notebook_id))
            seen.append(frame)
    raise Unreachable("The host ended the notebook stream before `ready`")


def _disclosed_widgets(
    upstream: Upstream, notebook_id: protocol.NotebookId, grant: Grant, send: Send
) -> Send:
    """`send` for a widget state read, cutting a successful answer to the
    widgets `grant` reaches as the notebook holds them once the state is
    read."""
    started: list[Message] = []

    async def disclosed(message: Message) -> None:
        if message["type"] == "http.response.start":
            if message["status"] != 200:
                await send(message)
                return
            started.append(message)
            return
        if not started:
            await send(message)
            return
        widgets = (await _results(upstream, notebook_id)).widgets(grant)
        body = (
            message["body"]
            if widgets is None
            else widget_state(message["body"], widgets)
        )
        start = started.pop()
        headers = [
            (name, value)
            for name, value in start["headers"]
            if name.lower() != b"content-length"
        ]
        headers.append((b"content-length", str(len(body)).encode()))
        await send({**start, "headers": headers})
        await send({**message, "body": body})

    return disclosed


async def answer(
    upstream: Upstream,
    surface: Surface,
    scope: Scope,
    receive: Receive,
    send: Send,
    relative: str,
    *,
    ping: float,
    stream_guard: Callable[[], AbstractAsyncContextManager[None]] = nullcontext,
) -> None:
    """Answer one request below the API base, at `relative`, for a client of
    `surface`."""
    matched = match(scope["method"], relative, _ROUTES)
    if matched is None:
        await send_problem(
            send, protocol.NotFoundProblem(detail=f"No route {relative}")
        )
        return
    if isinstance(matched, WrongMethod):
        await send_problem(
            send,
            protocol.MethodNotAllowedProblem(
                detail=f"{relative} does not answer {scope['method']}"
            ),
            ((b"allow", ", ".join(matched.allowed).encode()),),
        )
        return
    notebook_id = matched.parameters.get("notebook_id")
    if notebook_id is not None and not surface.sees(notebook_id):
        await send_problem(
            send, protocol.NotFoundProblem(detail=f"No notebook {notebook_id}")
        )
        return
    route = matched.route
    handler = upstream.handlers.get(route)
    if route.operation is None and handler is None:
        # Only a capability issues the ids an unnamed route serves.
        await send_problem(send, protocol.NotFoundProblem(detail="No such item"))
        return
    operation = operation_of(route)
    refused = surface.access.check(operation)
    stream = operation in STREAMS
    if refused is None and notebook_id is not None and not stream:
        notebook = await _notebook_permissions(upstream.host, notebook_id)
        refused = (
            protocol.NotFoundProblem(detail=f"No notebook {notebook_id}")
            if notebook is None
            else surface.access.check(operation, notebook)
        )
    if refused is not None:
        await send_problem(send, refused)
        return
    if handler is not None:
        grant = surface.access.grant
        if (
            operation == operations.WIDGET_READ
            and notebook_id is not None
            and not grant.whole
        ):
            send = _disclosed_widgets(
                upstream, protocol.NotebookId(notebook_id), grant, send
            )
        await handler(
            Caller(surface.name, grant, upstream.answered),
            {**scope, "path": relative, "path_params": matched.parameters},
            receive,
            send,
        )
        return
    try:
        body = await read_body(receive, limit=0 if stream else _BODY_LIMIT)
    except Disconnected:
        return
    except BodyTooLarge as error:
        problem = (
            protocol.InvalidRequestProblem(detail="An event stream takes no body")
            if stream
            else protocol.UnknownProblem(
                status=413,
                title="Content Too Large",
                type="urn:marimo-studio:problem:content-too-large",
                detail=str(error),
            )
        )
        await send_problem(send, problem)
        return
    request = request_of(scope, relative, body)
    if stream:
        query = stream_query(
            request.query,
            widgets=notebook_id is not None and surface.translates_widgets,
        )
        if isinstance(query, protocol.InvalidRequestProblem):
            await send_problem(send, query)
            return
        request = replace(request, query=query)
    async with upstream.host.forward(request) as reply:
        if stream and _is_event_stream(reply):
            catalog = (
                await _catalog_scope(upstream.host, surface.notebook)
                if notebook_id is None
                and surface.notebook is not None
                and operation == operations.EVENTS
                else None
            )

            results = (
                await _results(upstream, protocol.NotebookId(notebook_id))
                if notebook_id is not None and not surface.access.grant.whole
                else None
            )
            watch = (
                _NotebookWatch(upstream.host, notebook_id)
                if notebook_id is not None and follows_widgets(surface.access)
                else None
            )

            async def decide(frame: Frame) -> Frame | None:
                nonlocal catalog, results
                relayed = surface.decide(frame, catalog, results)
                if catalog is not None and frame.event == "reset":
                    catalog = await _catalog_scope(upstream.host, catalog.notebook)
                if (
                    results is not None
                    and notebook_id is not None
                    and (frame.event == "reset")
                ):
                    results = await _results(upstream, protocol.NotebookId(notebook_id))
                if relayed is None or not is_widget_message(relayed):
                    return relayed
                if watch is None:
                    return None
                notebook = await watch.current()
                return (
                    relayed
                    if notebook is not None
                    and follows_widgets(surface.access, notebook)
                    else None
                )

            @asynccontextmanager
            async def guard() -> AsyncGenerator[None]:
                async with (
                    stream_guard(),
                    nullcontext() if watch is None else watch.following(),
                ):
                    yield

            await relay(reply, receive, send, decide, ping=ping, guard=guard)
        else:
            await pass_through(reply, send)


def _is_event_stream(reply: Reply) -> bool:
    return reply.status == 200 and any(
        name.lower() == "content-type"
        and value.split(";")[0].strip().lower() == "text/event-stream"
        for name, value in reply.headers
    )
