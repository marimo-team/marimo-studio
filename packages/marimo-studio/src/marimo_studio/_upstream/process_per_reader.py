"""Acquire one runtime per key and release it after the last claim goes idle."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from functools import partial
from typing import Generic, Literal, Protocol, TypeVar, cast

import anyio
from anyio.abc import TaskGroup

from marimo_studio._host.errors import Closed, Full

T = TypeVar("T")

State = Literal["starting", "ready", "stopping", "released", "failed"]
_EXIT_POLL = 0.25


class Clock(Protocol):
    """Time as the idle timeout measures it, in seconds."""

    def now(self) -> float: ...

    async def sleep_until(self, deadline: float) -> None: ...


class _EventLoopClock:
    def now(self) -> float:
        return anyio.current_time()

    async def sleep_until(self, deadline: float) -> None:
        await anyio.sleep_until(deadline)


class _Runtime(Generic[T]):
    """The lifecycle and active claims of one runtime.

    `state` moves `starting` to `ready` to `stopping` to `released`, or ends
    in `failed` when its context raised. `stopped` is set once the runtime
    has released everything it acquired.
    """

    def __init__(self, key: str, since: float) -> None:
        self.key = key
        self.state: State = "starting"
        self.claims = 0
        self.idle_since = since
        self.value: T | None = None
        self.error: BaseException | None = None
        self.ready = anyio.Event()
        self.stop = anyio.Event()
        self.stopped = anyio.Event()
        self.scope = anyio.CancelScope()

    def opened(self, value: T) -> None:
        self.value = value
        self.state = "ready"

    def retire(self) -> None:
        """Stop the runtime: cancel its start, or end its hold so that what
        it acquired closes in order."""
        if self.state == "starting":
            self.scope.cancel()
        if self.state in {"starting", "ready"}:
            self.state = "stopping"
        self.stop.set()

    def finished(self, error: BaseException | None) -> None:
        self.error = error
        self.state = "failed" if error is not None else "released"
        # A failed start wakes claims once its resources are released.
        self.ready.set()
        self.stopped.set()


class RuntimePool(Generic[T]):
    """Share a runtime across claims for the same key.

    At most `limit` keys hold a runtime. A new key reclaims the runtime
    idle the longest. When every runtime is claimed, admission raises `Full`.
    At most `limit` runtimes are open at once, stopping ones included: a
    runtime opens once it holds one of `limit` slots and gives the slot back
    after its context has exited. Leaving the pool closes every runtime,
    including starts in progress.

    The pool checks `alive` before admitting a claim to an existing runtime
    and periodically while it holds one. A runtime that exits is retired
    even while claimed.
    """

    def __init__(
        self,
        open_runtime: Callable[[str], AbstractAsyncContextManager[T]],
        *,
        limit: int,
        idle: float,
        clock: Clock | None = None,
        alive: Callable[[T], bool] | None = None,
    ) -> None:
        if limit < 1:
            raise ValueError("A pool needs at least one slot")
        self._open_runtime = open_runtime
        self._limit = limit
        self._idle = idle
        self._clock = clock or _EventLoopClock()
        self._alive = alive
        self._runtimes: dict[str, _Runtime[T]] = {}
        self._running: set[_Runtime[T]] = set()
        self._closing = False
        self._changed = anyio.Event()
        self._stack = AsyncExitStack()
        self._tasks: TaskGroup | None = None
        self._slots = anyio.Semaphore(limit)

    async def __aenter__(self) -> RuntimePool[T]:
        tasks = await self._stack.enter_async_context(anyio.create_task_group())
        self._stack.callback(tasks.cancel_scope.cancel)
        self._tasks = tasks
        tasks.start_soon(self._reap)
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()
        await self._stack.aclose()

    @property
    def running(self) -> int:
        """How many runtimes hold resources, stopping ones included."""
        return len(self._running)

    async def start(self, key: str) -> None:
        self._admit(key)

    @asynccontextmanager
    async def claim(self, key: str) -> AsyncGenerator[T]:
        runtime = self._admit(key)
        runtime.claims += 1
        self._wake()
        try:
            await runtime.ready.wait()
            if runtime.error is not None:
                raise runtime.error
            if runtime.state != "ready":
                raise Closed("The requested runtime was reclaimed")
            # A ready runtime holds the value its context yielded.
            yield cast(T, runtime.value)
        finally:
            runtime.claims -= 1
            if runtime.claims == 0:
                runtime.idle_since = self._clock.now()
            self._wake()

    async def reclaim(self) -> None:
        """Stop each runtime that has held no claim for the idle timeout,
        and return once they have stopped."""
        now = self._clock.now()
        due = [
            runtime
            for runtime in self._runtimes.values()
            if runtime.claims == 0 and runtime.idle_since + self._idle <= now
        ]
        for runtime in due:
            self._retire(runtime)
        for runtime in due:
            await runtime.stopped.wait()

    async def aclose(self) -> None:
        self._closing = True
        with anyio.CancelScope(shield=True):
            stopping = [*self._running]
            for runtime in stopping:
                self._retire(runtime)
            for runtime in stopping:
                await runtime.stopped.wait()

    def reserve(self, capacity: int) -> None:
        """Grow the pool to hold at least `capacity` concurrent runtimes."""
        if self._closing or self._tasks is None:
            raise Closed("Studio stopped serving readers")
        while self._limit < capacity:
            self._limit += 1
            self._slots.release()

    def _admit(self, key: str) -> _Runtime[T]:
        """The live runtime for this key, or a new one starting. Synchronous, so
        no claim can arrive between choosing a runtime to evict and
        retiring it."""
        if self._closing or self._tasks is None:
            raise Closed("Studio stopped serving readers")
        runtime = self._runtimes.get(key)
        if runtime is not None and not self._retire_exited(runtime):
            return runtime
        if len(self._runtimes) >= self._limit:
            for candidate in tuple(self._runtimes.values()):
                self._retire_exited(candidate)
        if len(self._runtimes) >= self._limit:
            idle = [item for item in self._runtimes.values() if item.claims == 0]
            if not idle:
                raise Full(
                    f"Studio serves {self._limit} readers, and each is using its "
                    "notebook. Try again once one leaves."
                )
            self._retire(min(idle, key=lambda item: item.idle_since))
        runtime = _Runtime[T](key, self._clock.now())
        self._runtimes[key] = runtime
        self._running.add(runtime)
        self._tasks.start_soon(self._run, runtime)
        self._wake()
        return runtime

    def _retire(self, runtime: _Runtime[T]) -> None:
        if self._runtimes.get(runtime.key) is runtime:
            del self._runtimes[runtime.key]
        runtime.retire()
        self._wake()

    def _retire_exited(self, runtime: _Runtime[T]) -> bool:
        if (
            self._alive is not None
            and runtime.state == "ready"
            and not self._alive(cast(T, runtime.value))
        ):
            self._retire(runtime)
            return True
        return False

    async def _run(self, runtime: _Runtime[T]) -> None:
        """Start `runtime` once a slot is free, hold it until it is retired,
        then release it and its slot."""
        failure: Exception | None = None
        try:
            # Cancel a start in progress. A ready runtime leaves its context
            # normally so its resources can close in order.
            with runtime.scope:
                async with self._slots, self._open_runtime(runtime.key) as value:
                    if runtime.state == "starting":
                        runtime.opened(value)
                        if not self._retire_exited(runtime):
                            runtime.ready.set()
                        interval = None if self._alive is None else _EXIT_POLL
                        while runtime.state == "ready":
                            with anyio.move_on_after(interval):
                                await runtime.stop.wait()
                            self._retire_exited(runtime)
        except Exception as error:
            failure = error
        finally:
            if self._runtimes.get(runtime.key) is runtime:
                del self._runtimes[runtime.key]
            self._running.discard(runtime)
            runtime.finished(failure)
            self._wake()

    def _wake(self) -> None:
        self._changed.set()

    async def _reap(self) -> None:
        """Reclaim each runtime once it has been idle for the timeout."""
        while True:
            self._changed = anyio.Event()
            idle = [
                runtime.idle_since + self._idle
                for runtime in self._runtimes.values()
                if runtime.claims == 0
            ]
            if idle and min(idle) <= self._clock.now():
                await self.reclaim()
                continue
            waits: list[Callable[[], Awaitable[None]]] = [self._changed.wait]
            if idle:
                waits.append(partial(self._clock.sleep_until, min(idle)))
            await _first(waits)


async def _first(waits: list[Callable[[], Awaitable[None]]]) -> None:
    """Return once the first of `waits` returns."""
    async with anyio.create_task_group() as tasks:

        async def wait(until: Callable[[], Awaitable[None]]) -> None:
            await until()
            tasks.cancel_scope.cancel()

        for until in waits:
            tasks.start_soon(wait, until)
