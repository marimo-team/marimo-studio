"""Own SIGINT and SIGTERM for the whole lifetime of a command that serves."""

from __future__ import annotations

import asyncio
import signal
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Literal

import anyio
import click

_STOPPING = (signal.SIGINT, signal.SIGTERM)


class Interrupt:
    """The first SIGINT or SIGTERM a serving command receives."""

    def __init__(self) -> None:
        self._phase: Literal["starting", "serving", "stopping"] = "starting"
        self._startup = anyio.CancelScope()
        self._received = anyio.Event()

    def _receive(self) -> None:
        if self._phase == "starting":
            self._startup.cancel()
        elif self._phase == "serving":
            self._received.set()
        self._phase = "stopping"

    async def wait(self) -> None:
        """End startup, then wait for SIGINT or SIGTERM."""
        if self._phase == "starting":
            self._phase = "serving"
        await self._received.wait()


@asynccontextmanager
async def until_signal() -> AsyncGenerator[Interrupt]:
    """Receive SIGINT and SIGTERM from before startup until teardown ends.

    A signal before `Interrupt.wait` cancels the body, so whatever startup
    acquired is released, and raises `click.Abort`. During `Interrupt.wait`
    a signal returns from it. Later signals are ignored, so teardown runs to
    the end and releases every process the command started.
    """
    loop = asyncio.get_running_loop()
    interrupt = Interrupt()
    for number in _STOPPING:
        loop.add_signal_handler(number, interrupt._receive)
    try:
        with interrupt._startup:
            yield interrupt
    finally:
        for number in _STOPPING:
            loop.remove_signal_handler(number)
    if interrupt._startup.cancel_called:
        raise click.Abort
