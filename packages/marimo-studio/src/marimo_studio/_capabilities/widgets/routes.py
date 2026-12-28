"""`studio.widget.send` and `studio.widget.read` on the gateway.

The gateway has already authorized each route's operation for the caller's
surface. The send handler parses the `Idempotency-Key` and the strict request
body, and both handlers answer with the channel's records. A send reaches, and
a read answers, only the widgets the caller's page shows.
"""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import parse_qs

import msgspec

from marimo_studio._capabilities.widgets.port import WidgetChannel
from marimo_studio._host import operations
from marimo_studio._host.capability import (
    Caller,
    Disconnected,
    Handler,
    Receive,
    Scope,
    Send,
    header,
    read_body,
)
from marimo_studio._host.errors import Forbidden, Invalid
from marimo_studio._host.keys import RequestKey
from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import Route

BODY_LIMIT = 32 * 1024 * 1024
"""The largest request body a send accepts, buffers included."""


def routes(channel: WidgetChannel) -> Mapping[Route, Handler]:
    """The handlers of the send and read routes, served by `channel`."""

    async def send_request(
        caller: Caller, scope: Scope, receive: Receive, send: Send
    ) -> None:
        notebook_id = protocol.NotebookId(scope["path_params"]["notebook_id"])
        key = header(scope, b"idempotency-key")
        if not key:
            raise Invalid("Idempotency-Key is required")
        try:
            body = await read_body(receive, limit=BODY_LIMIT)
        except Disconnected:
            return
        except ValueError as error:
            raise Invalid(str(error)) from error
        try:
            request = msgspec.json.decode(body, type=protocol.WidgetRequest)
        except (msgspec.DecodeError, msgspec.ValidationError) as error:
            raise Invalid(f"The request is not a WidgetRequest: {error}") from error
        query = parse_qs(
            scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True
        )
        ids = query.get("runtime_id", [])
        if len(ids) > 1 or ids == [""]:
            raise Invalid("Supply one nonempty runtime_id.")
        if isinstance(request, protocol.SetControls):
            request = await _by_id(channel, caller, notebook_id, request, key)
        else:
            await caller.shown.admit(request, RequestKey(key))
        runtime = await channel.send(
            notebook_id,
            request,
            RequestKey(key),
            runtime_id=protocol.RuntimeId(ids[0]) if ids else None,
        )
        await _answer(send, 202, msgspec.json.encode(runtime))

    async def read(caller: Caller, scope: Scope, _receive: Receive, send: Send) -> None:
        notebook_id = protocol.NotebookId(scope["path_params"]["notebook_id"])
        state = await caller.shown.state(await channel.read(notebook_id))
        await _answer(send, 200, msgspec.json.encode(state))

    return {
        operations.ROUTE_BY_OPERATION[operations.WIDGET_SEND]: send_request,
        operations.ROUTE_BY_OPERATION[operations.WIDGET_READ]: read,
    }


async def _by_id(
    channel: WidgetChannel,
    caller: Caller,
    notebook_id: protocol.NotebookId,
    request: protocol.SetControls,
    key: str,
) -> protocol.SetValues:
    """`request` as the values of the controls its variables hold.

    A variable without a control answers as a control the page does not show,
    so an answer tells a page nothing about a variable it does not show.
    """
    settings = await channel.resolve(notebook_id, request.controls)
    names = " or ".join(request.controls)
    unshown = Forbidden(f"This view shows no control named {names}")
    if len(settings) < len(request.controls):
        raise unshown
    by_id = protocol.SetValues(
        values={setting.control: setting.value for setting in settings.values()}
    )
    try:
        await caller.shown.admit(by_id, RequestKey(key))
    except Forbidden:
        raise unshown from None
    for name, setting in settings.items():
        if not setting.accepted:
            raise Invalid(f"The control {name} does not take this value")
    return by_id


async def _answer(send: Send, status: int, body: bytes) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
