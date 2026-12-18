"""What the clients of one entry point into the Studio API reach.

The gateway serves the API on two kinds of surface. The host surface at
`/api/marimo/v1` admits bearer clients and reaches every notebook. Each
view surface at `/<view>/api/marimo/v1` admits the browser session and
reaches the opened notebook alone, narrowed to the view's grant. Both run
the same routing, authorization, forwarding, and relay with their own
`Surface`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from marimo_studio._gateway.protocol import frames
from marimo_studio._gateway.protocol.disclosure import Results
from marimo_studio._gateway.protocol.frames import OwnAttachments
from marimo_studio._gateway.protocol.grants import WIDGETS, Access
from marimo_studio._upstream.port import Frame

HOST = "host"
"""The name of the host surface."""


@dataclass(frozen=True)
class Surface:
    """`name` is `host` or `view:<view>`. `access` bounds the operations a
    client reaches. `notebook`, when set, is the only notebook it may address
    or see in a stream. `own` holds the ids of Studio's own attachments, shared
    by every surface of one gateway."""

    name: str
    access: Access
    notebook: str | None = None
    own: OwnAttachments = field(default_factory=OwnAttachments, compare=False)

    def sees(self, notebook_id: str) -> bool:
        return self.notebook is None or notebook_id == self.notebook

    def decide(
        self,
        frame: Frame,
        catalog: frames.CatalogScope | None = None,
        results: Results | None = None,
    ) -> Frame | None:
        """The frame a client of this surface receives in place of `frame`.

        `catalog` is the per-stream scope of a view's catalog route, and
        `results` the cells and executions a notebook stream has shown.
        """
        return frames.relay(
            frame, self.access, self.notebook, self.own, catalog, results
        )

    @property
    def translates_widgets(self) -> bool:
        """Whether a widget operation may need marimo's raw notifications."""
        return any(
            self.access.check(operation) is None
            for operation in WIDGETS - self.access.offered
        )
