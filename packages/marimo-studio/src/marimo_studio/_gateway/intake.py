"""The requests in progress on every origin of one gateway, and its shutdown."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

import anyio

from marimo_studio._gateway.problems import problem_for, send_problem
from marimo_studio._host.capability import Message, Receive, Scope, Send
from marimo_studio._host.errors import HostError, Problem
from marimo_studio._protocol import protocol

Answer = Callable[[Scope, Receive, Send], Awaitable[None]]

_CLOSING = protocol.InternalProblem(detail="Studio is shutting down")
_LOGGER = logging.getLogger(__name__)


class Intake:
    """Runs each request of the gateway's origins and ends them at shutdown.

    A `HostError` an answer raises before it responds answers as its
    problem, and any other failure as `internal`.

    Owner: the gateway. `aclose` stops intake and cancels every request in
    progress, relays included, and returns once they have ended. A request
    that arrives after `aclose` begins is refused.
    """

    def __init__(self) -> None:
        self._closing = False
        self._requests: set[anyio.CancelScope] = set()
        self._drained: anyio.Event | None = None

    async def run(
        self, answer: Answer, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        if self._closing:
            await send_problem(send, _CLOSING)
            return
        started = False

        async def tracked(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        failure: Problem | None = None
        with anyio.CancelScope() as request:
            self._requests.add(request)
            try:
                await answer(scope, receive, tracked)
            except HostError as error:
                failure = problem_for(error)
            except Exception:
                if started:
                    raise
                _LOGGER.exception("Studio failed on %s", scope["path"])
                failure = protocol.InternalProblem(detail="Studio failed")
            finally:
                self._requests.discard(request)
                if self._drained is not None and not self._requests:
                    self._drained.set()
        if started:
            return
        with anyio.CancelScope(shield=True):
            if request.cancelled_caught:
                await send_problem(send, _CLOSING)
            elif failure is not None:
                await send_problem(send, failure)

    async def aclose(self) -> None:
        """Stop intake, cancel requests in progress, and wait for them to end."""
        self._closing = True
        if self._drained is None:
            self._drained = anyio.Event()
        for request in tuple(self._requests):
            request.cancel()
        with anyio.CancelScope(shield=True):
            if self._requests:
                await self._drained.wait()
