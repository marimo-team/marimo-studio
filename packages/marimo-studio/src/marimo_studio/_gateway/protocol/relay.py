"""Relay an upstream event stream to one client, frame by frame."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager

import anyio
from anyio.streams.memory import MemoryObjectSendStream

from marimo_studio._gateway.protocol.forwarding import response_headers
from marimo_studio._gateway.streams import PING as _PING
from marimo_studio._gateway.streams import until_disconnect
from marimo_studio._host.capability import Receive, Send
from marimo_studio._host.errors import HostError
from marimo_studio._upstream.port import Frame, Reply, parse_frames

PING_INTERVAL = 15.0
"""Seconds of silence after which the relay sends a `: ping` comment."""


async def relay(
    reply: Reply,
    receive: Receive,
    send: Send,
    decide: Callable[[Frame], Awaitable[Frame | None]],
    *,
    ping: float = PING_INTERVAL,
    guard: Callable[[], AbstractAsyncContextManager[None]],
) -> None:
    """Send the reply's frames as `decide` maps them until either side ends.

    The response ends when the upstream stream ends or breaks, when the
    client disconnects, or when the caller cancels. Leaving releases the
    upstream stream with the reply's owner. A client resumes by cursor.
    """
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": response_headers(reply, dropped=frozenset({b"content-length"})),
        }
    )
    try:
        async with guard(), anyio.create_task_group() as tasks:
            # No buffer: the relay reads upstream only as fast as the client
            # takes frames, so a slow client holds back its own stream alone.
            frames, received = anyio.create_memory_object_stream[Frame](0)
            tasks.start_soon(_read, reply.body, frames)
            tasks.start_soon(until_disconnect, receive, tasks.cancel_scope)
            async with received:
                quiet_until = anyio.current_time() + ping
                while True:
                    frame: Frame | None = None
                    with anyio.move_on_after(quiet_until - anyio.current_time()):
                        try:
                            frame = await received.receive()
                        except anyio.EndOfStream:
                            break
                    if frame is None:
                        out = _PING
                    else:
                        relayed = await decide(frame)
                        if relayed is None:
                            continue
                        out = relayed.raw
                    await send(
                        {"type": "http.response.body", "body": out, "more_body": True}
                    )
                    quiet_until = anyio.current_time() + ping
            tasks.cancel_scope.cancel()
    finally:
        with anyio.CancelScope(shield=True):
            await send({"type": "http.response.body", "body": b""})


async def _read(
    body: AsyncIterator[bytes], frames: MemoryObjectSendStream[Frame]
) -> None:
    async with frames:
        try:
            async for frame in parse_frames(body):
                await frames.send(frame)
        except HostError:
            # The upstream stream broke. Ending the relay lets the client
            # reconnect with its cursor.
            return
