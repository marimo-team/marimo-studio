"""Drive async owners from Hypothesis state machines.

A `RuleBasedStateMachine` runs its rules synchronously. `PortalMachine`
keeps one event loop alive in a blocking portal for the whole run, so an
owner entered in `setup` sees every rule as one more caller, and `settle`
lets every task the last rule woke run until each one waits again. A model
step then matches one step of the code between two awaits.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, ExitStack
from typing import Any, TypeVar

from anyio.from_thread import BlockingPortal, start_blocking_portal
from hypothesis.stateful import RuleBasedStateMachine

T = TypeVar("T")


class PortalMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self._stack = ExitStack()
        self.portal: BlockingPortal = self._stack.enter_context(start_blocking_portal())

    def enter(self, context: AbstractAsyncContextManager[T]) -> T:
        """Enter `context` on the portal's loop until the run ends."""
        return self._stack.enter_context(
            self.portal.wrap_async_context_manager(context)
        )

    def call(self, function: Callable[..., Awaitable[T]], *args: Any) -> T:
        result = self.portal.call(function, *args)
        self.settle()
        return result

    def soon(self, function: Callable[..., Awaitable[object]], *args: Any) -> None:
        self.portal.start_task_soon(function, *args)
        self.settle()

    def settle(self) -> None:
        self.portal.call(_settled)

    def teardown(self) -> None:
        self._stack.close()


async def _settled() -> None:
    """Return once every other task waits on a future.

    `anyio.wait_all_tasks_blocked` sleeps a tenth of a second whenever a
    task can still run, which a state machine pays at every step. This
    yields instead, and reads the same private asyncio field it does.

    A task group hears that a task ended from a callback one pass of the loop
    later, when every task left may already wait. So the tasks must wait on
    two passes in a row."""
    current = asyncio.current_task()
    waiting = 0
    while waiting < 2:
        await asyncio.sleep(0)
        waiters = [
            getattr(task, "_fut_waiter", None)
            for task in asyncio.all_tasks()
            if task is not current
        ]
        blocked = all(waiter is not None and not waiter.done() for waiter in waiters)
        waiting = waiting + 1 if blocked else 0
