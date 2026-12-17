"""Drive an ASGI application through httpx without sockets, streaming.

httpx's `ASGITransport` returns a response only once the application has
finished, so it cannot carry an event stream. `StreamingASGI` runs each
request in a task group its owner holds, returns as soon as the application
starts its response, and tells the application the client disconnected when
the response is closed. `PageRequests` lets a marimo-export `HostClient`
reach a view's origin over it with the view's session.
"""

from __future__ import annotations

import math
from collections.abc import AsyncGenerator, AsyncIterator, Callable, MutableMapping
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx
from anyio.abc import TaskGroup
from anyio.streams.memory import MemoryObjectReceiveStream

Message = MutableMapping[str, Any]
App = Callable[..., Any]


class _Body(httpx.AsyncByteStream):
    def __init__(
        self, chunks: MemoryObjectReceiveStream[bytes], disconnected: anyio.Event
    ) -> None:
        self._chunks = chunks
        self._disconnected = disconnected

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self._disconnected.set()
        self._chunks.close()


class StreamingASGI(httpx.AsyncBaseTransport):
    def __init__(self, app: App, tasks: TaskGroup, *, client: tuple[str, int]) -> None:
        self._app = app
        self._tasks = tasks
        self._client = client
        self.finished: list[anyio.Event] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert isinstance(request.stream, httpx.AsyncByteStream)
        body = b"".join([chunk async for chunk in request.stream])
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": request.method,
            "headers": [(k.lower(), v) for k, v in request.headers.raw],
            "scheme": request.url.scheme,
            "path": request.url.path,
            "raw_path": request.url.raw_path.split(b"?")[0],
            "query_string": request.url.query,
            "server": (request.url.host, request.url.port),
            "client": self._client,
            "root_path": "",
        }
        started = anyio.Event()
        finished = anyio.Event()
        disconnected = anyio.Event()
        self.finished.append(finished)
        chunks, received = anyio.create_memory_object_stream[bytes](math.inf)
        head: dict[str, Any] = {}
        requested = False

        async def receive() -> Message:
            nonlocal requested
            if not requested:
                requested = True
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message: Message) -> None:
            if message["type"] == "http.response.start":
                head.update(message)
                started.set()
            elif message["type"] == "http.response.body":
                if message.get("body") and not disconnected.is_set():
                    chunks.send_nowait(message["body"])
                if not message.get("more_body", False):
                    chunks.close()

        async def run() -> None:
            try:
                await self._app(scope, receive, send)
            finally:
                chunks.close()
                started.set()
                finished.set()

        self._tasks.start_soon(run)
        await started.wait()
        if not head:
            raise RuntimeError("The application ended without a response")
        return httpx.Response(
            head["status"],
            headers=head.get("headers", []),
            stream=_Body(received, disconnected),
        )


@asynccontextmanager
async def client_for(
    app: App, *, port: int, client: tuple[str, int] = ("127.0.0.1", 50000)
) -> AsyncGenerator[tuple[httpx.AsyncClient, StreamingASGI]]:
    """An httpx client whose requests reach `app` as if it listened on
    loopback `port`. A failure of the body reaches the caller as raised,
    outside the task group that runs the requests."""
    failure: Exception | None = None
    async with anyio.create_task_group() as tasks:
        transport = StreamingASGI(app, tasks, client=client)
        async with httpx.AsyncClient(
            transport=transport, base_url=f"http://127.0.0.1:{port}"
        ) as http:
            try:
                yield http, transport
            except Exception as error:
                failure = error
        tasks.cancel_scope.cancel()
    if failure is not None:
        raise failure


class PageRequests(httpx.AsyncBaseTransport):
    """Send a host client's requests through `transport` as a page of
    `origin` that holds the view session `cookie` sends them: with the
    session cookie in place of the client's bearer token, from the origin's
    own pages.

    The transport stays open after the client closes, for its owner."""

    def __init__(
        self, transport: httpx.AsyncBaseTransport, origin: str, cookie: str
    ) -> None:
        self._transport = transport
        self._origin = origin
        self._cookie = cookie

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.headers.pop("authorization", None)
        request.headers["cookie"] = self._cookie
        request.headers["origin"] = self._origin
        request.headers["sec-fetch-site"] = "same-origin"
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        return None
