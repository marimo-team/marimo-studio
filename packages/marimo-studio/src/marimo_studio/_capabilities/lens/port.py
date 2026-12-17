"""`LensReader`: read the display of the Lens a notebook's runtime holds.

The display is the media a cell shows for the Lens widget. A page mounts it
with the renderer of the runtime's outputs, which reaches the widget through
the widgets capability.
"""

from __future__ import annotations

from typing import Protocol

from marimo_studio._protocol import protocol


class LensReader(Protocol):
    """Read a notebook's Lens dock.

    Owner: the composition that serves `marimo-studio open`, for as long as
    the gateway serves. Safe for concurrent calls. Raises `NotFound` for an
    unknown notebook and a notebook without a runtime, `Uncertain` when the
    outcome is unknown (`TimedOut` among them), and `Closed`. Cancelling a
    read cancels the upstream run it started.
    """

    async def read(self, notebook_id: protocol.NotebookId) -> protocol.LensDock:
        """The display of the oldest open Lens in the notebook's runtime, or
        None while it holds none, and whether the runtime can import
        marimo-lens."""
        ...
