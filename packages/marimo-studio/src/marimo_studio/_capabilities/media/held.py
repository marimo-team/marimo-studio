"""`HeldMedia`: handles held in the gateway's memory."""

from __future__ import annotations

import secrets

from marimo_studio._host.errors import Conflict
from marimo_studio._host.media import Held, Origin
from marimo_studio._protocol import protocol

BUDGET = 256 * 1024 * 1024
"""Bytes the gateway holds across every handle."""

COUNT = 1024
"""Handles the gateway holds at once."""


class HeldMedia:
    """A `MediaStore` in memory. The oldest handles are evicted first.

    Nothing touches the filesystem, so `clear` leaves nothing behind.
    """

    def __init__(self, *, budget: int = BUDGET, count: int = COUNT) -> None:
        self._budget = budget
        self._count = count
        # Insertion order is age order.
        self._held: dict[protocol.MediaId, Held] = {}
        self._size = 0

    @property
    def size(self) -> int:
        """The bytes held across every handle."""
        return self._size

    def put(self, origin: Origin, mimetype: str, data: bytes) -> protocol.MediaId:
        if len(data) > self._budget:
            raise Conflict(
                f"The value has {len(data):,} bytes, more than Studio holds for "
                f"all values together ({self._budget:,} bytes)"
            )
        for held in tuple(self._held.values()):
            if (
                held.origin.surface,
                held.origin.notebook_id,
                held.origin.variable_id,
            ) == (
                origin.surface,
                origin.notebook_id,
                origin.variable_id,
            ) and held.origin.revision != origin.revision:
                self.release(held.media_id)
        while self._held and (
            self._size + len(data) > self._budget or len(self._held) >= self._count
        ):
            self.release(next(iter(self._held)))
        media_id = protocol.MediaId(f"m-{secrets.token_urlsafe(16)}")
        self._held[media_id] = Held(media_id, origin, mimetype, data)
        self._size += len(data)
        return media_id

    def get(self, media_id: protocol.MediaId) -> Held | None:
        return self._held.get(media_id)

    def release(self, media_id: protocol.MediaId) -> None:
        held = self._held.pop(media_id, None)
        if held is not None:
            self._size -= held.size

    def clear(self) -> None:
        """Release every handle."""
        self._held.clear()
        self._size = 0
