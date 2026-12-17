"""The objects marimo's server loads from Studio's entry points.

The lifespan opens Studio's dock for the server's life, and the middleware
hands each request to the dock, which adds itself to marimo's editor page
and passes every other request to marimo. Studio never stops marimo: a
failure to open the dock is logged once, and marimo serves on without it.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TYPE_CHECKING

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Receive, Scope, Send

if TYPE_CHECKING:
    from marimo_studio._marimo_server.dock import Dock

_STATE = "marimo_studio_dock"
_LOGGER = logging.getLogger("marimo_studio")


@asynccontextmanager
async def lifespan(app: Starlette) -> AsyncGenerator[None]:
    """Open Studio's dock for marimo's server `app` while it serves."""
    stack = AsyncExitStack()
    dock: Dock | None = None
    try:
        # marimo imports this package while it builds its server, where an
        # import error would stop marimo. Studio's runtime loads here, where
        # a failure is contained.
        from marimo_studio._marimo_server.compose import open_dock

        dock = await stack.enter_async_context(open_dock(app))
    except Exception:
        _LOGGER.warning("Studio could not start inside marimo's editor", exc_info=True)
    if dock is not None:
        setattr(app.state, _STATE, dock)
    try:
        yield
    finally:
        if dock is not None:
            delattr(app.state, _STATE)
        try:
            await stack.aclose()
        except Exception:
            _LOGGER.warning("Studio did not stop cleanly", exc_info=True)


class _Middleware:
    """Hand each request to the dock the lifespan opened, or to marimo."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        state = getattr(scope.get("app"), "state", None)
        dock = getattr(state, _STATE, None)
        if dock is None:
            await self.app(scope, receive, send)
        else:
            await dock.answer(scope, receive, send, self.app)


middleware = Middleware(_Middleware)
