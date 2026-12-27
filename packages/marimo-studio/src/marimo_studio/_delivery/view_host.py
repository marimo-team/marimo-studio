"""The attached host as one view's page sees it, for marimo-export's recorder.

The recorder reads a notebook through a `HostClient` and its drivers. Here
each of them passes the view's grant, as the page's own requests do:

- `ViewHost` serves the notebook's event streams alone. Each frame passes
  the rule the gateway relays the view's streams by.
- `ViewWidgets` reads and sends widget state as the grant allows, and reads
  the models of the widgets the page shows.
- `ViewValues` names a failed read's problem as the gateway names it, which
  is how a page tells one failure from another.

The attached client keeps the credentials. Work the recorder causes there,
such as value reads, carries Studio's own request keys, so neither the
recording nor the view's renders take it for the author's.
"""

from __future__ import annotations

import json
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
from dataclasses import dataclass, replace
from functools import partial
from typing import Any
from urllib.parse import urlencode

import httpx
import msgspec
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
_TRACEBACK = "application/vnd.marimo+traceback"
_FAILURE = {
    "kind": "internal",
    "message": "Cell execution failed during recording.",
    "name": None,
    "range": None,
    "related": [],
    "severity": "error",
    "source": None,
    "traceback": None,
}


def published(decide: Decide, *, errors: bool) -> Decide:
    """`decide` for a recording, which anyone who opens the page can read.

    It withholds what no page shows: input prompts, variable previews, the
    app's configuration, tracebacks a cell printed, and the messages of failed
    runs and runtimes. These can hold source, paths, and argument values. A
    page shows a failed cell's exception and its traceback, which stay with
    `errors`.
    """

    def relayed(frame: Frame) -> Frame | None:
        passed = decide(frame)
        if passed is None or (errors and passed.event == "execution"):
            return passed
        return _withheld(passed)

    return relayed


def _withheld(frame: Frame) -> Frame | None:
    kind = frame.event
    if kind == "input":
        return None
    if kind not in {
        "variable",
        "document",
        "execution",
        "run",
        "runtime",
        "output",
        "console",
    }:
        return frame
    data = msgspec.json.decode(frame.data)
    record = data[kind]
    if kind in {"output", "console"}:
        display = record["content"] if kind == "console" else record
        media = display.get("media")
        if media is not None and media["mimetype"] == _TRACEBACK:
            return None
        return frame
    if kind == "variable":
        record["preview"] = None
    elif kind == "document":
        record["app_config"] = {}
    else:
        outcome = record["state"].get("outcome")
        if outcome is None or outcome["kind"] != "failed":
            return frame
        if kind == "execution":
            outcome["error"] = _FAILURE
        else:
            outcome["message"] = None
    return Frame.of(kind, msgspec.json.encode(data), frame.id)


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


@dataclass(frozen=True)
class Shown:
    """What a page shows of a notebook: the cells with these ids, and the
    values it reads as `reads` with `rules`."""

    cells: Sequence[str]
    reads: Sequence[ReadSpec] = ()
    rules: Sequence[Rules] = ()


async def view_drivers(
    client: HostClient, notebook: str, grant: Grant, shown: Shown | None = None
) -> HostDrivers:
    """The drivers `client` binds for `notebook`, as far as `grant` reaches.
    Widget state holds the models of the widgets in `shown`, or every model
    without it, for a page that picks its cells at runtime.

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
        text = None if shown is None else partial(_shown, client, values, shown)
        inputs = MarimoWidgetDriver(
            inputs.context, ViewWidgets(inputs.channel, grant, text)
        )
    return HostDrivers(
        inputs=inputs,
        overrides=DeniedDriver(operations.NOTEBOOK_EDIT),
        values=values,
        resources=bound.resources,
    )


async def _shown(
    client: HostClient, values: ValueReader, shown: Shown, notebook: str
) -> str:
    """The text of the outputs and displayed values a page shows, which name
    the models of the widgets in them."""
    cells = frozenset(shown.cells)
    executions: set[str] = set()
    variables: dict[str, Any] = {}
    media: list[tuple[str, Any]] = []
    for event in await client.snapshot(
        notebook, kinds=("variable", "execution", "output", "console")
    ):
        if event.kind == "variable":
            variables[event.data["variable"]["name"]] = event.data["variable"]
        elif event.kind == "execution":
            if event.data["execution"]["cell_id"] in cells:
                executions.add(event.data["execution"]["id"])
        elif event.kind in {"output", "console"}:
            record = event.data[event.kind]
            display = record["content"] if event.kind == "console" else record
            media.append((record["execution_id"], display.get("media")))
    found = [
        item["data"]
        for execution, item in media
        if execution in executions and item is not None
    ]
    for read in shown.reads:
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
                rules=shown.rules,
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

    `shown`, when given, reads the text of what the page shows. Anyone who
    opens an export can read it, so the state of a widget the page does not
    show stays out.
    """

    def __init__(
        self,
        channel: WidgetChannel,
        grant: Grant,
        shown: Callable[[str], Awaitable[str]] | None = None,
    ) -> None:
        self._channel = channel
        self._grant = grant
        self._shown = shown

    async def read(self, notebook_id: str) -> WidgetState:
        self._require(operations.WIDGET_READ)
        state = await self._channel.read(notebook_id)
        if self._shown is None or not state.models:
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
