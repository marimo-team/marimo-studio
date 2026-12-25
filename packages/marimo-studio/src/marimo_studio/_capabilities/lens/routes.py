"""`studio.lens.read` on the gateway.

The gateway has already authorized the operation for the caller's surface.
The handler answers with the reader's `LensDock`, and reports its media so
that the page can follow the Lens it mounts.
"""

from __future__ import annotations

from collections.abc import Mapping

import msgspec

from marimo_studio._capabilities.lens.port import LensReader
from marimo_studio._host import operations
from marimo_studio._host.capability import Caller, Handler, Receive, Scope, Send
from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import Route


def routes(reader: LensReader) -> Mapping[Route, Handler]:
    """The handler of the read route, served by `reader`."""

    async def read(caller: Caller, scope: Scope, _receive: Receive, send: Send) -> None:
        notebook_id = protocol.NotebookId(scope["path_params"]["notebook_id"])
        dock = await reader.read(notebook_id)
        caller.answered.lens(notebook_id, dock.media)
        body = msgspec.json.encode(dock)
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    return {operations.ROUTE_BY_OPERATION[operations.LENS_READ]: read}
