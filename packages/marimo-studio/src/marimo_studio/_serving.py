"""The HTTP server that runs one of Studio's ASGI apps on a bound socket."""

from __future__ import annotations

import socket
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Generator,
)
from contextlib import asynccontextmanager, contextmanager

import anyio
import uvicorn


class Server(uvicorn.Server):
    """A server for one ASGI app that reports when it listens. Its owner
    handles signals, the command or marimo's server Studio runs in, so that
    shutdown follows the gateway's order.

    The server reads no forwarded header: the app sees each request as the
    socket received it.
    """

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        super().__init__(
            uvicorn.Config(
                app,
                interface="asgi3",
                lifespan="off",
                log_config=None,
                access_log=False,
                proxy_headers=False,
            )
        )
        self.listening = anyio.Event()

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        self.listening.set()

    @contextmanager
    def capture_signals(self) -> Generator[None]:
        yield


@asynccontextmanager
async def serving(
    app: Callable[..., Awaitable[None]], sock: socket.socket
) -> AsyncGenerator[None]:
    """Serve `app` on the listening socket `sock` while the context is open.

    Entering returns once the server listens. Leaving stops accepting,
    closes `sock`, and returns once every connection has ended.
    """
    server = Server(app)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(server.serve, [sock])
        await server.listening.wait()
        try:
            yield
        finally:
            server.should_exit = True
