"""A stand-in for marimo's server, with Studio's entry points installed.

`marimo_app` answers like marimo's Starlette application: its editor
document at `/` with an `ETag`, a stream, and JSON, and its state names the
session mode it serves. `serving` runs Studio's `lifespan` and `middleware`
around it, with the dock that `open_dock` assembles replaced by one over
fakes of the host record, the catalog, and the composition.
"""

from __future__ import annotations

import enum
import hashlib
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx
import pytest
from marimo_export.host import HostRecord
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Route

import marimo_studio._marimo_server.compose as compose_module
from marimo_studio._composition import Attached
from marimo_studio._delivery.asgi_client import client_for
from marimo_studio._gateway.files import Assets
from marimo_studio._marimo_server.dock import Dock
from marimo_studio._marimo_server.extension import lifespan, middleware
from marimo_studio._marimo_server.runtime import EditorStudio
from marimo_studio._marimo_server.server import Editor

PORT = 2718
DOCUMENT = (
    "<!doctype html><html><head><title>marimo</title></head>"
    '<body><div id="root"></div></body></html>'
)
RECORD = HostRecord(
    id="record",
    name="marimo",
    url=f"http://127.0.0.1:{PORT}/api/marimo/v1",
    token="host-token",
    pid=1,
    started_at=datetime(2026, 11, 30, tzinfo=timezone.utc),
)


class SessionMode(str, enum.Enum):
    """marimo's session mode type, whose members equal their values."""

    EDIT = "edit"
    RUN = "run"


class SessionManager:
    """marimo's session manager, as far as Studio reads it."""

    def __init__(self, mode: object = SessionMode.EDIT, auth_token: object = None):
        self.mode = mode
        self.auth_token = auth_token


class Stream:
    """The stream route's second chunk waits for `release`."""

    def __init__(self) -> None:
        self.release = anyio.Event()

    async def chunks(self) -> AsyncIterator[bytes]:
        yield b"data: first\n\n"
        await self.release.wait()
        yield b"data: second\n\n"


ETAG = f'"{hashlib.sha256(DOCUMENT.encode()).hexdigest()}"'


def marimo_app(stream: Stream, mode: SessionMode = SessionMode.EDIT) -> Starlette:
    """marimo's server as Studio meets it: routes, state, and middleware,
    serving sessions in `mode`. Like marimo, the editor redirects a request
    with an `access_token` to the same page without it, and answers a
    matching `If-None-Match` with `304`."""
    etag = ETAG

    async def editor(request: Request) -> Response:
        if "access_token" in request.query_params:
            return RedirectResponse("/", status_code=303)
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return HTMLResponse(
            DOCUMENT, headers={"ETag": etag, "Cache-Control": "private, no-cache"}
        )

    async def login(_request: Request) -> Response:
        return HTMLResponse(DOCUMENT)

    async def events(_request: Request) -> Response:
        return StreamingResponse(stream.chunks(), media_type="text/event-stream")

    async def data(_request: Request) -> Response:
        return JSONResponse({"answer": 42})

    app = Starlette(
        routes=[
            Route("/", editor),
            Route("/auth/login", login),
            Route("/events", events),
            Route("/api/data", data),
        ],
        middleware=[middleware],
    )
    app.state.port = PORT
    app.state.base_url = ""
    app.state.session_manager = SessionManager(mode)
    return app


@dataclass
class Fakes:
    """What the dock's runtime reaches: `files` lists each `file` value a
    page resolved, `opening` holds every composition's start until set, and
    `failure`, when set, is what a composition raises. A composition that
    starts while `crash` is an event ends its server when the event is set,
    and one that starts while `closing` is an event holds its exit until
    that event is set."""

    notebooks: dict[str | None, Path]
    found: bool = True
    files: list[str | None] = field(default_factory=list)
    opening: anyio.Event | None = None
    failure: Exception | None = None
    crash: anyio.Event | None = None
    closing: anyio.Event | None = None
    composed: list[Path] = field(default_factory=list)

    async def find(self) -> HostRecord | None:
        return RECORD if self.found else None

    async def resolve(self, _record: HostRecord, file: str | None) -> Path | None:
        self.files.append(file)
        return self.notebooks.get(file)

    @asynccontextmanager
    async def compose(
        self, _record: HostRecord, notebook: Path
    ) -> AsyncGenerator[Attached]:
        self.composed.append(notebook)
        if self.opening is not None:
            await self.opening.wait()
        if self.failure is not None:
            raise self.failure
        count = len(self.composed)
        crash, closing = self.crash, self.closing
        try:
            async with anyio.create_task_group() as tasks:
                if crash is not None:
                    tasks.start_soon(_server_until, crash)
                yield Attached(lambda at: f"http://{at}:4100/open#key=shell-{count}")
                tasks.cancel_scope.cancel()
        finally:
            if closing is not None:
                with anyio.CancelScope(shield=True):
                    await closing.wait()


async def _server_until(crash: anyio.Event) -> None:
    await crash.wait()
    raise OSError("the Studio origin's server stopped")


OpenDock = Callable[[Starlette], AbstractAsyncContextManager["Dock | None"]]


def dock_over(fakes: Fakes, assets: Path, reports: list[str]) -> OpenDock:
    """`open_dock` with the runtime over `fakes`."""

    @asynccontextmanager
    async def open_dock(_app: Starlette) -> AsyncGenerator[Dock | None]:
        studio = EditorStudio(
            find=fakes.find,
            resolve=fakes.resolve,
            compose=fakes.compose,
            report=reports.append,
            deadline=0.2,
            poll=0.01,
        )
        async with studio:
            yield Dock(Editor(PORT, ""), studio, Assets(assets))

    return open_dock


@asynccontextmanager
async def serving(
    monkeypatch: pytest.MonkeyPatch,
    open_dock: OpenDock,
    stream: Stream | None = None,
    mode: SessionMode = SessionMode.EDIT,
) -> AsyncGenerator[httpx.AsyncClient]:
    """A client of marimo's server in `mode` with Studio's entry points,
    while the lifespan holds."""
    monkeypatch.setattr(compose_module, "open_dock", open_dock)
    app = marimo_app(stream or Stream(), mode)
    async with lifespan(app), client_for(app, port=PORT) as (http, _):
        yield http


def dock_key(document: str) -> str:
    """The dock key in an editor document's dock script."""
    marker = 'data-key="'
    start = document.index(marker) + len(marker)
    return document[start : document.index('"', start)]


async def exchange(
    http: httpx.AsyncClient,
    key: str,
    *,
    wait: float = 1.0,
    host: str = f"127.0.0.1:{PORT}",
) -> httpx.Response:
    """What the dock sends to learn where Studio stands for its page."""
    return await http.get(
        f"/_studio/dock?wait={wait}",
        headers={
            "Marimo-Studio-Dock": key,
            "Sec-Fetch-Site": "same-origin",
            "Host": host,
        },
    )


async def redeem(http: httpx.AsyncClient, link: str) -> httpx.Response:
    """Open a launch link as a frame does: the launch page, then its key."""
    parts = urlsplit(link)
    target = f"{parts.path}?{parts.query}" if parts.query else parts.path
    page = await http.get(
        target, headers={"Sec-Fetch-Site": "same-site", "Sec-Fetch-Dest": "iframe"}
    )
    assert page.status_code == 200, page.text
    key = parse_qs(parts.fragment)["key"][0]
    redeemed = await http.post(
        target,
        json={"key": key},
        headers={
            "Origin": f"{parts.scheme}://{parts.netloc}",
            "Sec-Fetch-Site": "same-origin",
        },
    )
    assert redeemed.status_code == 204, redeemed.text
    return page
