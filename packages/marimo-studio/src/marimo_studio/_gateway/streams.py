"""Send a feed subscription to one client as a server-sent event stream."""

from __future__ import annotations

import anyio
from anyio import CancelScope

from marimo_studio._host.capability import Receive, Send
from marimo_studio._workspace_api.feed import Subscription

PING = b": ping\n\n"

EVENT_STREAM_HEADERS = [
    (b"content-type", b"text/event-stream; charset=utf-8"),
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
]


async def until_disconnect(receive: Receive, scope: CancelScope) -> None:
    """Cancel `scope` once the client disconnects."""
    while (await receive())["type"] != "http.disconnect":
        pass
    scope.cancel()


async def send_subscription(
    subscription: Subscription, receive: Receive, send: Send, *, ping: float
) -> None:
    """Send the subscription's frames until it ends or the client leaves.

    After `ping` seconds without a frame, the client receives a `: ping`
    comment.
    """
    await send(
        {"type": "http.response.start", "status": 200, "headers": EVENT_STREAM_HEADERS}
    )
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(until_disconnect, receive, tasks.cancel_scope)
            for frame in subscription.opening:
                await send(
                    {"type": "http.response.body", "body": frame, "more_body": True}
                )
            while True:
                frame = PING
                with anyio.move_on_after(ping):
                    try:
                        frame = await subscription.live.receive()
                    except (anyio.EndOfStream, anyio.ClosedResourceError):
                        break
                await send(
                    {"type": "http.response.body", "body": frame, "more_body": True}
                )
            tasks.cancel_scope.cancel()
    finally:
        with anyio.CancelScope(shield=True):
            await send({"type": "http.response.body", "body": b""})
