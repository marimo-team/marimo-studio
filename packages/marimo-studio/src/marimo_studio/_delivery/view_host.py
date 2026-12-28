"""The attached host as one view's page sees it, for marimo-export's recorder.

The recorder reads a notebook through a `HostClient` and its drivers. Here
each of them passes the view's grant, as the page's own requests do:

- `ViewHost` serves the notebook's event streams alone. Each frame passes
  the rule the gateway relays the view's streams by.
- `ViewWidgets` reads and sends widget state as the grant allows, and reads
  the models of the widgets in what the page receives.
- `ViewValues` names a failed read's problem as the gateway names it, which
  is how a page tells one failure from another.

The attached client keeps the credentials. Work the recorder causes there,
such as value reads, carries Studio's own request keys, so neither the
recording nor the view's renders take it for the author's.
"""

from __future__ import annotations

import json
import re
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import replace
from functools import partial
from typing import Any
from urllib.parse import unquote, urlencode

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
from marimo_studio._host.values import NO_VALUES, Values
from marimo_studio._upstream.port import Forward, Frame, UpstreamHost, parse_frames

Decide = Callable[[Frame], Awaitable[Frame | None]]
"""The frame a view's page receives in place of an upstream frame, or None."""

Rule = Callable[[str | None], Awaitable[Decide]]
"""What a view's page receives of the stream of the notebook with an ID, or of
the catalog without one."""

_ATTACHMENT = "Marimo-Attachment-Identity"
_NOTEBOOK = re.compile(r"notebooks/([^/]+)/events")


class ViewHost(HostClient):
    """The event streams of `host` as `rule` relays them to a page.

    It holds no credential, and refuses every other request.
    """

    def __init__(self, host: UpstreamHost, rule: Rule) -> None:
        super().__init__(
            "http://127.0.0.1/api/marimo/v1", "none", key_factory=new_shared_key
        )
        self._host = host
        self._rule = rule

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
        path = path.lstrip("/")
        notebook = _NOTEBOOK.fullmatch(path)
        sent = httpx.Headers(headers or {})
        sent[_ATTACHMENT] = IDENTITY
        request = Forward(
            method,
            f"/{path}",
            urlencode(params or ()),
            tuple(sent.multi_items()),
        )
        try:
            async with self._host.forward(request) as reply:
                stream = reply.body
                if reply.status == 200:
                    decide = await self._rule(notebook and unquote(notebook[1]))
                    stream = _relayed(reply.body, decide)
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


async def _relayed(body: AsyncIterator[bytes], decide: Decide) -> AsyncIterator[bytes]:
    async for frame in parse_frames(body):
        relayed = await decide(frame)
        if relayed is not None:
            yield relayed.raw


class _Body(httpx.AsyncByteStream):
    def __init__(self, chunks: AsyncIterator[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._chunks:
            yield chunk


async def view_drivers(
    client: HostClient,
    page: ViewHost,
    notebook: str,
    grant: Grant,
    reads: Values = NO_VALUES,
) -> HostDrivers:
    """The drivers `client` binds for `notebook`, as far as `grant` reaches.
    Widget state holds the models of the widgets the view shows: those in what
    `page` receives, and in the values `reads` displays.

    A host without widget access, such as one Studio attached to, gets a
    closed input driver, so the recorder records the page without widget
    state.
    """
    bound = await resolve_drivers(client, notebook)
    values = bound.values or UnsupportedDriver("value reads")
    if not grant.allows(operations.VALUE_READ):
        values = DeniedDriver(operations.VALUE_READ)
    elif not isinstance(values, ClosedDriver):
        values = ViewValues(values)
    inputs = bound.inputs or UnsupportedDriver("widget access")
    if not grant.allows(operations.WIDGET_READ):
        inputs = DeniedDriver(operations.WIDGET_READ)
    elif isinstance(inputs, MarimoWidgetDriver):
        shown = partial(_shown, page, values, reads)
        inputs = MarimoWidgetDriver(
            inputs.context, ViewWidgets(inputs.channel, grant, shown)
        )
    return HostDrivers(
        inputs=inputs,
        overrides=DeniedDriver(operations.NOTEBOOK_EDIT),
        values=values,
        resources=bound.resources,
    )


async def _shown(
    page: ViewHost, values: ValueReader, reads: Values, notebook: str
) -> str:
    """The text of the outputs and displayed values a page shows, which name
    the models of the widgets in them."""
    variables: dict[str, Any] = {}
    found: list[str] = []
    for event in await page.snapshot(
        notebook, kinds=("variable", "execution", "output", "console")
    ):
        if event.kind == "variable":
            variables[event.data["variable"]["name"]] = event.data["variable"]
        elif event.kind in {"output", "console"}:
            record = event.data[event.kind]
            display = record["content"] if event.kind == "console" else record
            if display.get("media") is not None:
                found.append(display["media"]["data"])
    for declared in reads.declared.values():
        read = declared.read
        variable = variables.get(read.variable)
        if variable is None or "*/*" not in read.accept:
            continue
        try:
            value = await values.read(
                notebook,
                variable["id"],
                variable_name=read.variable,
                pointer=read.pointer,
                transform=read.transform,
                accept=read.accept,
                rules=reads.rules,
            )
            data = (
                await values.read_media(notebook, value.content)
                if isinstance(value.content, MediaHandle)
                else value.content.decoded()
            )
        except HostError:
            # The recording holds the problem the read answers, and no widget.
            continue
        found.append(data.decode("utf-8", errors="ignore"))
    return "\n".join(found)


def _referenced(models: Sequence[Any], text: str) -> tuple[Any, ...]:
    """The `models` that `text` names by id, and those they name in turn, in
    their order. A model's id is its only member Studio reads."""
    left = list(models)
    while True:
        named = [
            model
            for model in left
            if isinstance(model, dict)
            and isinstance(model.get("model_id"), str)
            and model["model_id"] in text
        ]
        if not named:
            return tuple(model for model in models if model not in left)
        left = [model for model in left if model not in named]
        text += json.dumps(named)


class ViewWidgets:
    """A `WidgetChannel` over `channel` for a client with `grant`.

    `shown` reads the text of what the page shows. Anyone who opens an export
    can read it, so the state of a widget the page does not show stays out.
    """

    def __init__(
        self,
        channel: WidgetChannel,
        grant: Grant,
        shown: Callable[[str], Awaitable[str]],
    ) -> None:
        self._channel = channel
        self._grant = grant
        self._shown = shown

    async def read(self, notebook_id: str) -> WidgetState:
        self._require(operations.WIDGET_READ)
        state = await self._channel.read(notebook_id)
        if not state.models:
            return state
        text = await self._shown(notebook_id)
        return replace(state, models=_referenced(state.models, text))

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
