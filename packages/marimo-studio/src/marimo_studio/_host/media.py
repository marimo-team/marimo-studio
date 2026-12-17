"""`MediaStore`: the bytes behind the handles the gateway issues.

A value read that answers with bytes, such as an Arrow table, leaves them in
the store, and the client fetches them from the media route with the handle's
`media_id`. A handle belongs to the surface that read it and to the variable
revision it was read at.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from marimo_studio._protocol import protocol


@dataclass(frozen=True)
class Origin:
    """The read that produced a handle: the surface it answered, and the
    variable and revision it read."""

    surface: str
    notebook_id: protocol.NotebookId
    variable_id: protocol.ItemId
    revision: protocol.Revision


@dataclass(frozen=True)
class Held:
    """The bytes of one handle."""

    media_id: protocol.MediaId
    origin: Origin
    mimetype: str
    data: bytes = field(repr=False)

    @property
    def size(self) -> int:
        return len(self.data)


class MediaStore(Protocol):
    """Hold bytes for handles, within a byte budget.

    Owner: the composition root, which clears the store when the gateway
    closes. Calls are pure in-memory work and run on the event loop.
    """

    def put(self, origin: Origin, mimetype: str, data: bytes) -> protocol.MediaId:
        """Hold `data` and return its new opaque `media_id`.

        Releases the handles the same surface holds for the variable at other
        revisions, then the oldest handles until the budget holds the new
        bytes. Raises `Conflict` when `data` alone exceeds the budget.
        """
        ...

    def get(self, media_id: protocol.MediaId) -> Held | None:
        """The handle's bytes, or None once it is released."""
        ...

    def release(self, media_id: protocol.MediaId) -> None:
        """Drop the handle, as when its revision is no longer current."""
        ...
