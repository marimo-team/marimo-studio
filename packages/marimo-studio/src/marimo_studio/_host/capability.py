"""How a capability unit adds Studio's own operations to the gateway.

A capability serves routes of the generated route table, such as
`studio.value.read`, with handlers the gateway calls after it has
authenticated the client and authorized the route. Handlers are ASGI
applications that also receive the `Caller`, so this module names no web
framework.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeAlias

from marimo_studio._host.grant import Grant
from marimo_studio._host.operations import Operation
from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import Route

VIRTUAL_FILES = "/@file/"
PUBLIC_FILES = "/public/"

Scope: TypeAlias = MutableMapping[str, Any]
Message: TypeAlias = MutableMapping[str, Any]
Receive: TypeAlias = Callable[[], Awaitable[Message]]
Send: TypeAlias = Callable[[Message], Awaitable[None]]


def header(scope: Scope, name: bytes) -> str | None:
    """The first value of request header `name`, given in lower case."""
    for key, value in scope["headers"]:
        if key.lower() == name:
            return value.decode("latin-1")
    return None


class Disconnected(Exception):
    """The client went away before it finished sending its request."""


class BodyTooLarge(ValueError):
    """The request body passed the route's byte limit."""


async def read_body(receive: Receive, *, limit: int) -> bytes:
    """The request body, read to its end.

    Raises `BodyTooLarge` once the body grows past `limit` bytes.
    """
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise Disconnected
        chunk = message.get("body", b"")
        if len(body) + len(chunk) > limit:
            raise BodyTooLarge(f"The request body exceeds {limit} bytes")
        body += chunk
        if not message.get("more_body", False):
            return bytes(body)


class Answered(Protocol):
    """Where a handler reports an answer that shows a widget outside a
    cell's output, before it sends the answer. The gateway then lets the
    clients whose grant covers the answer read that widget's state."""

    def control(
        self,
        notebook_id: protocol.NotebookId,
        variable: str,
        execution_id: protocol.ExecutionId,
        media: protocol.Media,
    ) -> None:
        """A read answered `media` for the control that `execution_id` bound
        to `variable`."""
        ...

    def lens(
        self, notebook_id: protocol.NotebookId, media: protocol.Media | None
    ) -> None:
        """A read answered `media` as the notebook's Lens dock, or None for no
        open Lens."""
        ...


@dataclass(frozen=True)
class Caller:
    """The client a handler answers.

    `surface` names the surface that admitted the request, such as `host` or
    the view surface of `report`, so state a capability keeps for a client,
    such as a media handle, stays on that surface. `grant` is what the
    surface's client may do. `answered` hears the widgets an answer shows.
    """

    surface: str
    grant: Grant
    answered: Answered


Handler: TypeAlias = Callable[[Caller, Scope, Receive, Send], Awaitable[None]]


@dataclass(frozen=True)
class Capability:
    """One Studio capability composed in front of an upstream host.

    `handlers` maps each route the capability serves to its handler. The
    gateway calls a handler with the route's decoded path parameters in
    `scope["path_params"]` and the path below the API base in `scope["path"]`.
    `view_paths` maps a path prefix below each view, such as `/@file/`, to the
    handler of the paths it starts, which the gateway calls with the path
    below the view in `scope["path"]` once the browser session is admitted.
    `scope["path_params"]["notebook_id"]` holds the id of that view's notebook.
    Handlers answer every outcome themselves or raise a `HostError` the
    gateway answers as a problem.
    """

    handlers: Mapping[Route, Handler]
    view_paths: Mapping[str, Handler] = field(default_factory=dict)

    @property
    def operations(self) -> frozenset[Operation]:
        """The operations of the routes this capability serves."""
        return frozenset(
            Operation(route.operation) for route in self.handlers if route.operation
        )
