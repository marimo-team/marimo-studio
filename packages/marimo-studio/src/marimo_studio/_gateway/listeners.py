"""`ViewListeners`: a loopback listener for each view of the opened notebook.

Each view gets its own origin, `http://127.0.0.1:<port>` on a port the
operating system picks. Browsers attach a page's origin to every request it
makes, and a view's origin admits only its own pages and serves only its own
view, so a script on one view's page reaches no other view's API.

Views appear, are renamed, and are removed while Studio serves. The
listeners follow the workspace's view records: a new view gets a listener,
and a removed view's listener closes, which ends its requests in progress
and drops its session. A rename removes one name and adds another, so the
new name gets a fresh origin and the old origin stops answering.

A view whose origin fails, because its socket cannot be bound or its server
fails, has no origin. The failure ends that view's listener alone. Studio
reports it once and opens the origin again only when the view's record
changes.
"""

from __future__ import annotations

import logging
import socket
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from dataclasses import dataclass, field
from typing import TypeAlias

import anyio

from marimo_studio._gateway.app import Gateway, LoopbackView
from marimo_studio._gateway.origin import LOOPBACK
from marimo_studio._host.capability import Receive, Scope, Send
from marimo_studio._protocol import workspace
from marimo_studio._workspace_api.feed import Change, Removed
from marimo_studio._workspace_api.port import Workspace

App: TypeAlias = Callable[[Scope, Receive, Send], Awaitable[None]]

Serve: TypeAlias = Callable[[App, socket.socket], AbstractAsyncContextManager[None]]
"""Serve an ASGI app on a listening socket while the context is open.
Entering returns once the server accepts connections. Leaving stops
accepting, closes the socket, and returns once every connection has ended,
so the app ends its own requests in progress before the context exits."""

_LOGGER = logging.getLogger(__name__)


def loopback_socket() -> socket.socket:
    """A listening socket on a loopback port the operating system picks."""
    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
    except BaseException:
        listener.close()
        raise
    return listener


def _view_change(change: Change) -> bool:
    return isinstance(change, workspace.View) or (
        isinstance(change, Removed) and change.kind == "view"
    )


@dataclass(eq=False)
class _Listener:
    """One view's listener, opened for the view record `view`. `settled` is
    set once it serves or has ended, `app` is the view's origin while it
    serves, and `failed` marks a listener whose origin failed."""

    view: workspace.View
    stop: anyio.Event = field(default_factory=anyio.Event)
    settled: anyio.Event = field(default_factory=anyio.Event)
    app: LoopbackView | None = None
    failed: bool = False


class ViewListeners:
    """A listener for each view `workspace` lists, each serving the view's
    origin that `gateway` makes, through `serve`.

    Entering opens a listener for each view and returns once each one
    serves. The listeners then follow the workspace's feed until the context
    closes. Sockets are bound on a worker thread.

    Owner: the composition that serves the notebook. Each listener's task
    owns its socket, its server, and its view's origin, and ends them in
    that order of closing: the origin's requests, then the server and its
    socket. Leaving stops following, closes every listener, and returns
    once each one has ended. `serving` and `launch` answer None once leaving
    has begun.
    """

    def __init__(self, gateway: Gateway, workspace: Workspace, serve: Serve) -> None:
        self._gateway = gateway
        self._workspace = workspace
        self._serve = serve
        self._listeners: dict[str, _Listener] = {}
        self._stack = AsyncExitStack()
        self._tasks: anyio.abc.TaskGroup | None = None
        self._following = anyio.CancelScope()
        self._closing = False

    async def __aenter__(self) -> ViewListeners:
        try:
            self._tasks = await self._stack.enter_async_context(
                anyio.create_task_group()
            )
            self._tasks.start_soon(self._follow)
            self._reconcile()
            for listener in tuple(self._listeners.values()):
                await listener.settled.wait()
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self._closing = True
        for listener in self._listeners.values():
            listener.stop.set()
        self._listeners.clear()
        self._following.cancel()
        # The task group in the stack must exit in the scope that entered it,
        # and it waits for every listener's task to end.
        await self._stack.aclose()

    async def serving(self, name: str) -> LoopbackView | None:
        """The origin of view `name` once its listener serves, or None when
        the workspace lists no view `name` or its listener ended."""
        self._reconcile()
        listener = self._listeners.get(name)
        if listener is None:
            return None
        await listener.settled.wait()
        return listener.app

    async def launch(self, name: str, at: str = LOOPBACK) -> str | None:
        """A link that opens view `name` on its origin at loopback name `at`
        and establishes the view session once, or None as `serving`
        answers."""
        app = await self.serving(name)
        return None if app is None else app.launch_link(at)

    async def _follow(self) -> None:
        with self._following:
            while True:
                async with self._workspace.feed.subscribe(
                    None, lambda: (), _view_change
                ) as subscription:
                    self._reconcile()
                    async for _frame in subscription.live:
                        self._reconcile()
                # The feed ended a subscription that fell behind. The next
                # one starts with a reconciliation.

    def _reconcile(self) -> None:
        """Open a listener for each listed view without one, close each
        listener whose view the workspace no longer lists, and replace each
        failed listener whose view record changed."""
        if self._closing or self._tasks is None:
            return
        views: dict[str, workspace.View] = {
            view.name: view for view in self._workspace.views()
        }
        for name, listener in tuple(self._listeners.items()):
            if name not in views or (listener.failed and listener.view != views[name]):
                del self._listeners[name]
                listener.stop.set()
        for name in sorted(views.keys() - self._listeners.keys()):
            listener = _Listener(views[name])
            self._listeners[name] = listener
            self._tasks.start_soon(self._run, listener)

    async def _run(self, listener: _Listener) -> None:
        try:
            await self._open(listener)
        except Exception as error:
            _LOGGER.warning(
                "Studio could not serve view %s on its origin: %s",
                listener.view.name,
                error,
                exc_info=not isinstance(error, OSError),
            )
            # The listener stays listed, so the view opens again only when
            # its record changes.
            listener.failed = True
        finally:
            listener.app = None
            listener.settled.set()
            if not listener.failed:
                self._forget(listener)

    async def _open(self, listener: _Listener) -> None:
        """Serve the view's origin until `stop` is set."""
        name = listener.view.name
        sock = await anyio.to_thread.run_sync(loopback_socket)
        try:
            if listener.stop.is_set():
                return
            app = self._gateway.view(name, sock.getsockname()[1], elsewhere=self.launch)
            try:
                async with self._serve(app, sock):
                    listener.app = app
                    listener.settled.set()
                    try:
                        await listener.stop.wait()
                    finally:
                        listener.app = None
                        with anyio.CancelScope(shield=True):
                            await app.aclose()
            finally:
                # Closing again is a no-op unless the server failed to start.
                with anyio.CancelScope(shield=True):
                    await app.aclose()
        finally:
            sock.close()

    def _forget(self, listener: _Listener) -> None:
        if self._listeners.get(listener.view.name) is listener:
            del self._listeners[listener.view.name]
