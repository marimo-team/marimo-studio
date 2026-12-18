"""`Feed`: the workspace's records as server-sent events, for every subscriber.

A subscriber receives a snapshot of the current records, a `ready` event that
carries the feed's position, then each change as it is published. Positions
are `<epoch>-<sequence>`, with an epoch drawn per process, so a cursor from
another process never matches. The feed keeps no history: a subscriber that
resumes from the current position receives `ready` alone, and any other
cursor receives `reset` and a fresh snapshot.

Each subscriber has a bounded buffer. One that falls behind loses its stream,
and its client reconnects with its cursor.

The same feed carries the `render` records of each view's pages, as
`Rendered` changes that name the view and revision whose pages receive them.
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator, Callable, Generator, Iterable, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TypeAlias

import anyio
import msgspec
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

from marimo_studio._protocol import workspace


@dataclass(frozen=True)
class Rendered:
    """The record of one render of view `view` at revision `revision`. Only
    the pages of that view and revision follow it, as a `render` event."""

    view: str
    revision: str
    render: workspace.Render


Record: TypeAlias = (
    workspace.Workspace
    | workspace.View
    | workspace.Document
    | workspace.Build
    | Rendered
)

BUFFER = 256
"""Frames a subscriber may fall behind before the feed ends its stream."""


@dataclass(frozen=True)
class Removed:
    """The removal of the record of `kind` whose identity is `id`."""

    kind: str
    id: str


Change: TypeAlias = Record | Removed
Accepts: TypeAlias = Callable[[Change], bool]

_KINDS: dict[type[object], str] = {
    workspace.Workspace: "workspace",
    workspace.View: "view",
    workspace.Document: "document",
    workspace.Build: "build",
    Rendered: "render",
}


def frame(change: Change, *, cursor: str | None, time: datetime | None) -> bytes:
    """One event of the workspace stream, as server-sent event bytes."""
    data: dict[str, object] = {}
    if isinstance(change, Removed):
        event = f"{change.kind}.removed"
        data["id"] = change.id
    else:
        event = _KINDS[type(change)]
        data[event] = change.render if isinstance(change, Rendered) else change
    if time is not None:
        data["time"] = time
    head = f"event: {event}\n" + ("" if cursor is None else f"id: {cursor}\n")
    return head.encode() + b"data: " + msgspec.json.encode(data) + b"\n\n"


def _control(event: str, cursor: str | None) -> bytes:
    head = f"event: {event}\n" + ("" if cursor is None else f"id: {cursor}\n")
    return head.encode() + b"data: {}\n\n"


@dataclass(frozen=True)
class Subscription:
    """What one subscriber receives: the `opening` frames, then each frame
    `live` yields until the feed ends the subscription."""

    opening: tuple[bytes, ...]
    live: MemoryObjectReceiveStream[bytes]


class Feed:
    """The live changes of one workspace.

    Owner: the development loop, which publishes every change it makes to its
    records, on the event loop. Subscribers are owned by the requests that
    open them.
    """

    def __init__(
        self,
        *,
        buffer: int = BUFFER,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._epoch = secrets.token_hex(4)
        self._sequence = 0
        self._buffer = buffer
        self._now = now
        self._subscribers: dict[MemoryObjectSendStream[bytes], Accepts] = {}
        self._observers: set[Callable[[Change], None]] = set()

    @property
    def position(self) -> str:
        """The cursor of the latest change."""
        return f"{self._epoch}-{self._sequence}"

    def publish(self, changes: Iterable[Change]) -> None:
        """Send `changes`, in order, to every subscriber that accepts them."""
        time = self._now()
        for change in changes:
            self._sequence += 1
            for observe in tuple(self._observers):
                observe(change)
            encoded = frame(change, cursor=self.position, time=time)
            for subscriber, accepts in tuple(self._subscribers.items()):
                if not accepts(change):
                    continue
                try:
                    subscriber.send_nowait(encoded)
                except anyio.WouldBlock:
                    # Its client resumes by cursor and receives a fresh snapshot.
                    self._subscribers.pop(subscriber, None)
                    subscriber.close()

    @contextmanager
    def observe(self, receive: Callable[[Change], None]) -> Generator[None]:
        """Call `receive` synchronously when a change is published."""
        self._observers.add(receive)
        try:
            yield
        finally:
            self._observers.remove(receive)

    @asynccontextmanager
    async def subscribe(
        self,
        cursor: str | None,
        snapshot: Callable[[], Sequence[Record]],
        accepts: Accepts = lambda _change: True,
    ) -> AsyncGenerator[Subscription]:
        """Follow the feed from `cursor`, the last id the client received.

        The subscription starts and the snapshot is taken in one step of the
        event loop, so no change falls between them. Leaving the context
        ends the subscription.
        """
        sender, receiver = anyio.create_memory_object_stream[bytes](self._buffer)
        opening: list[bytes] = []
        if cursor != self.position:
            if cursor is not None:
                opening.append(_control("reset", None))
            opening += [
                frame(record, cursor=None, time=None)
                for record in snapshot()
                if accepts(record)
            ]
        opening.append(_control("ready", self.position))
        self._subscribers[sender] = accepts
        try:
            yield Subscription(tuple(opening), receiver)
        finally:
            self._subscribers.pop(sender, None)
            sender.close()
            receiver.close()
