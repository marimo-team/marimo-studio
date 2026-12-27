"""The attached host as one view's page sees it, for marimo-export's recorder.

The recorder reads a notebook through a `HostClient` and its drivers. Here
each of them passes the view's grant, as the page's own requests do:

- `ViewHost` serves the notebook's event streams alone. Each frame passes
  the rule the gateway relays the view's streams by.
- `ViewWidgets` reads and sends widget state as the grant allows.
- `ViewValues` names a failed read's problem as the gateway names it, which
  is how a page tells one failure from another.

The attached client keeps the credentials. Work the recorder causes there,
such as value reads, carries Studio's own request keys, so neither the
recording nor the view's renders take it for the author's.
"""

from __future__ import annotations

from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlencode

import httpx
from marimo_export import ReadSpec, Rules, Transform
from marimo_export.host import (
    HostClient,
    HostError,
    MediaHandle,
    Revision,
    ValueRead,
    WidgetState,
)
from marimo_export.host.experimental import (
    ClosedDriver,
    DeniedDriver,
    HostDrivers,
    MarimoWidgetDriver,
    UnsupportedDriver,
    ValueReader,
    WidgetChannel,
    deny_operation,
    resolve_drivers,
)
from marimo_export.values import Size

from marimo_studio._host import errors, operations
from marimo_studio._host.adapter import MEDIA_BYTES
from marimo_studio._host.grant import Grant
from marimo_studio._host.keys import IDENTITY, new_shared_key
from marimo_studio._upstream.port import Forward, Frame, UpstreamHost, parse_frames

Decide = Callable[[Frame], Frame | None]
"""The frame a view's page receives in place of an upstream frame, or None."""

_ATTACHMENT = "Marimo-Attachment-Identity"


class ViewHost(HostClient):
    """The event streams of `host` as `decide` relays them to a page.

    It holds no credential, and refuses every other request.
    """

    def __init__(self, host: UpstreamHost, decide: Decide) -> None:
        super().__init__(
            "http://127.0.0.1/api/marimo/v1", "none", key_factory=new_shared_key
        )
        self._host = host
        self._decide = decide

    @asynccontextmanager
    async def forward(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
        body: bytes | None = None,
        editor: bool = False,
        headers: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    ) -> AsyncGenerator[httpx.Response]:
        if method != "GET" or editor or path.rpartition("/")[2] != "events":
            raise HostError("forbidden", "A recording reads the view's streams alone.")
        sent = httpx.Headers(headers or {})
        sent[_ATTACHMENT] = IDENTITY
        request = Forward(
            method,
            f"/{path.lstrip('/')}",
            urlencode(params or ()),
            tuple(sent.multi_items()),
        )
        try:
            async with self._host.forward(request) as reply:
                stream = reply.body
                if reply.status == 200:
                    stream = self._relayed(reply.body)
                response = httpx.Response(
                    reply.status, headers=reply.headers, stream=_Body(stream)
                )
                try:
                    yield response
                finally:
                    await response.aclose()
        except errors.TimedOut as error:
            raise HostError("timeout", str(error)) from error
        except errors.Closed as error:
            raise HostError("closed", str(error)) from error
        except errors.HostError as error:
            raise HostError("connection-failed", str(error)) from error

    async def _relayed(self, body: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        async for frame in parse_frames(body):
            relayed = self._decide(frame)
            if relayed is not None:
                yield relayed.raw


class _Body(httpx.AsyncByteStream):
    def __init__(self, chunks: AsyncIterator[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._chunks:
            yield chunk


async def view_drivers(client: HostClient, notebook: str, grant: Grant) -> HostDrivers:
    """The drivers `client` binds for `notebook`, as far as `grant` reaches.

    A host without widget access, such as one Studio attached to, gets a
    closed input driver, so the recorder records the page without widget
    state.
    """
    bound = await resolve_drivers(client, notebook)
    inputs = bound.inputs or UnsupportedDriver("widget access")
    if not grant.allows(operations.WIDGET_READ):
        inputs = DeniedDriver(operations.WIDGET_READ)
    elif isinstance(inputs, MarimoWidgetDriver):
        inputs = MarimoWidgetDriver(inputs.context, ViewWidgets(inputs.channel, grant))
    values = bound.values or UnsupportedDriver("value reads")
    if not grant.allows(operations.VALUE_READ):
        values = DeniedDriver(operations.VALUE_READ)
    elif not isinstance(values, ClosedDriver):
        values = ViewValues(values)
    return HostDrivers(
        inputs=inputs,
        overrides=DeniedDriver(operations.NOTEBOOK_EDIT),
        values=values,
        resources=bound.resources,
    )


class ViewWidgets:
    """A `WidgetChannel` over `channel` for a client with `grant`."""

    def __init__(self, channel: WidgetChannel, grant: Grant) -> None:
        self._channel = channel
        self._grant = grant

    async def read(self, notebook_id: str) -> WidgetState:
        self._require(operations.WIDGET_READ)
        return await self._channel.read(notebook_id)

    async def send(
        self,
        notebook_id: str,
        request: dict[str, Any],
        *,
        key: str,
        runtime_id: str | None = None,
        submitted: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        self._require(operations.WIDGET_SEND)
        return await self._channel.send(
            notebook_id, request, key=key, runtime_id=runtime_id, submitted=submitted
        )

    def _require(self, operation: operations.Operation) -> None:
        if not self._grant.allows(operation):
            deny_operation(operation)


class ViewValues:
    """A `ValueReader` over `reader` whose failures carry Studio's problem
    types."""

    def __init__(self, reader: ValueReader) -> None:
        self._reader = reader

    def check(self, reads: Mapping[str, ReadSpec], rules: Sequence[Rules]) -> None:
        self._reader.check(reads, rules)

    async def read(
        self,
        notebook_id: str,
        variable_id: str,
        *,
        variable_name: str | None = None,
        revision: Revision | None = None,
        pointer: str = "",
        transform: Transform | None = None,
        accept: Iterable[str] = (),
        size: Size | None = None,
        rules: Sequence[Rules] = (),
        max_bytes: int = MEDIA_BYTES,
    ) -> ValueRead:
        try:
            return await self._reader.read(
                notebook_id,
                variable_id,
                variable_name=variable_name,
                revision=revision,
                pointer=pointer,
                transform=transform,
                accept=accept,
                size=size,
                rules=rules,
                max_bytes=max_bytes,
            )
        except HostError as error:
            named = errors.value_failure(error.code)
            if named is None or error.problem is None:
                raise
            problem = {**error.problem, "type": named}
            raise HostError(error.code, str(error), problem=problem) from error

    async def read_media(
        self, notebook_id: str, handle: MediaHandle, *, max_bytes: int = MEDIA_BYTES
    ) -> bytes:
        return await self._reader.read_media(notebook_id, handle, max_bytes=max_bytes)
