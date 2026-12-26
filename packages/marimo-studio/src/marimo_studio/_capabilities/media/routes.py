"""The media route, and the files that cells' outputs reference.

`GET /notebooks/{notebook_id}/studio/media/{media_id}` answers with a
handle's bytes. The route has no operation of its own: the gateway
authorizes it as `studio.value.read`, and a handle is served only on the
surface whose read issued it and while the revision it was read at is
current.

`/<view>/@file/<name>` serves a virtual output file. `/<view>/public/<path>`
serves a file from the notebook's public directory. Studio reads these
files through a host connection that holds the host's access token.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from urllib.parse import unquote

from marimo_studio._capabilities.media.port import NotebookFiles
from marimo_studio._host.capability import (
    PUBLIC_FILES,
    VIRTUAL_FILES,
    Caller,
    Handler,
    Receive,
    Scope,
    Send,
)
from marimo_studio._host.errors import NotFound
from marimo_studio._host.media import Held, MediaStore
from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import ROUTES, Route
from marimo_studio._upstream.port import UpstreamHost

MEDIA = next(
    route
    for route in ROUTES
    if route.operation is None and route.path.endswith("/studio/media/{media_id}")
)
"""The media route of the route table."""

FILE_LIMIT = 256 * 1024 * 1024
"""The largest output file the gateway passes through."""

# marimo names a virtual file `<byte length>-<file name>`.
_FILE = re.compile(r"/@file/([0-9]{1,12}-[A-Za-z0-9_][A-Za-z0-9_.-]*)")
_CHUNK = 1024 * 1024


def handles(media: MediaStore, upstream: UpstreamHost) -> Mapping[Route, Handler]:
    """The media route over handles the gateway holds in `media`."""

    async def fetch(
        caller: Caller, scope: Scope, _receive: Receive, send: Send
    ) -> None:
        parameters = scope["path_params"]
        found = media.get(protocol.MediaId(parameters["media_id"]))
        if (
            found is None
            or found.origin.surface != caller.surface
            or found.origin.notebook_id != parameters["notebook_id"]
        ):
            raise NotFound("No such handle")
        if not await _current(upstream, found):
            media.release(found.media_id)
            raise NotFound(
                f"Handle {found.media_id} belongs to a revision that is no longer "
                "current"
            )
        await _send_bytes(send, found.mimetype, found.data)

    return {MEDIA: fetch}


def output_files(files: NotebookFiles) -> Mapping[str, Handler]:
    """The view paths of files served by the notebook's host."""

    async def fetch(
        _caller: Caller, scope: Scope, _receive: Receive, send: Send
    ) -> None:
        path = scope["path"]
        matched = _FILE.fullmatch(path)
        if matched is None:
            raise NotFound(f"No file {path}")
        output = await files.read_output_file(matched[1], max_bytes=FILE_LIMIT)
        if output is None:
            raise NotFound(f"No file {path}")
        mimetype, body = output
        await _send_bytes(send, mimetype, body, head=scope["method"] == "HEAD")

    async def public(
        _caller: Caller, scope: Scope, _receive: Receive, send: Send
    ) -> None:
        path = scope["path"]
        notebook = scope["path_params"]["notebook_id"]
        if notebook is None:
            raise NotFound(f"No file {path}")
        decoded = unquote(path.removeprefix("/"))
        output = await files.read_public_file(
            protocol.NotebookId(notebook), decoded, max_bytes=FILE_LIMIT
        )
        if output is None:
            raise NotFound(f"No file {path}")
        mimetype, body = output
        await _send_bytes(send, mimetype, body, head=scope["method"] == "HEAD")

    return {VIRTUAL_FILES: fetch, PUBLIC_FILES: public}


async def _current(upstream: UpstreamHost, found: Held) -> bool:
    """Whether the variable still holds the revision the handle was read at,
    in a live runtime."""
    runtime: protocol.Runtime | None = None
    revision: protocol.Revision | None = None
    async with upstream.events(
        found.origin.notebook_id, kinds=("runtime", "variable")
    ) as frames:
        async for frame in frames:
            if frame.event == "ready":
                break
            if frame.event == "runtime":
                runtime = frame.decode(protocol.RuntimeMessage).runtime
            elif frame.event == "variable":
                variable = frame.decode(protocol.VariableMessage).variable
                if variable.id == found.origin.variable_id:
                    revision = variable.revision
    live = runtime is not None and not isinstance(runtime.state, protocol.RuntimeEnded)
    return live and revision == found.origin.revision


async def _send_bytes(
    send: Send, mimetype: str, data: bytes, *, head: bool = False
) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", mimetype.encode("latin-1")),
                (b"content-length", str(len(data)).encode()),
                (b"cache-control", b"no-store"),
                (b"x-content-type-options", b"nosniff"),
            ],
        }
    )
    if head:
        await send({"type": "http.response.body", "body": b""})
        return
    view = memoryview(data)
    for start in range(0, len(data), _CHUNK):
        await send(
            {
                "type": "http.response.body",
                "body": bytes(view[start : start + _CHUNK]),
                "more_body": True,
            }
        )
    await send({"type": "http.response.body", "body": b""})
