"""`Compositions`: one Studio composition per notebook, started on request.

marimo's editor in a folder shows each notebook on a page of its own, and
Studio composes for a notebook when a page of it first asks. A composition
is `Starting` while its context enters, `Ready` with the value it yields,
and `Ending` while its context exits. It ends `Closed` when the registry
closed it, and `Failed` with a message when entering raised or it stopped
by itself. `_move` holds every transition. A request for a failed notebook
starts it again, so a reload after a fix, or after a composition stopped,
opens Studio.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from dataclasses import dataclass, field
from typing import Generic, TypeAlias, TypeVar

import anyio
from anyio.abc import TaskGroup

K = TypeVar("K", bound=Hashable)
T = TypeVar("T")


@dataclass(frozen=True)
class Starting:
    """The composition's context is entering."""


@dataclass(frozen=True)
class Ready(Generic[T]):
    """The composition serves `value` until it closes."""

    value: T


@dataclass(frozen=True)
class Ending:
    """The composition's context is exiting: the registry is closing it, or
    it stopped by itself."""


@dataclass(frozen=True)
class Failed:
    """Entering the composition raised, or it stopped by itself while the
    registry was open, and `message` says why."""

    message: str


@dataclass(frozen=True)
class Closed:
    """The registry closed the composition, or was closing."""


Phase: TypeAlias = Starting | Ready[T] | Ending | Failed | Closed

_MOVES: dict[type, tuple[type, ...]] = {
    Starting: (Ready, Failed, Closed),
    Ready: (Ending,),
    Ending: (Failed, Closed),
}


@dataclass(eq=False)
class _Composition(Generic[T]):
    phase: Phase[T] = field(default_factory=Starting)
    settled: anyio.Event = field(default_factory=anyio.Event)
    stop: anyio.Event = field(default_factory=anyio.Event)
    ended: anyio.Event = field(default_factory=anyio.Event)
    scope: anyio.CancelScope = field(default_factory=anyio.CancelScope)

    def retire(self) -> None:
        """Close the composition: cancel its start, or end its hold so its
        context exits in order."""
        self.stop.set()
        if isinstance(self.phase, Starting):
            self.scope.cancel()


class Compositions(Generic[K, T]):
    """At most one composition per key, each from `compose(key)`.

    `report` receives a key and a message when a composition fails to
    enter, stops by itself, or fails to exit.

    Owner: the runtime that serves marimo's editor. Leaving, or `aclose`,
    stops new compositions, closes every one, starts in progress included,
    and returns once each context has exited. A request after that answers
    `Closed`.
    """

    def __init__(
        self,
        compose: Callable[[K], AbstractAsyncContextManager[T]],
        *,
        report: Callable[[K, str], None],
    ) -> None:
        self._compose = compose
        self._report = report
        self._compositions: dict[K, _Composition[T]] = {}
        self._running: set[_Composition[T]] = set()
        self._closing = False
        self._stack = AsyncExitStack()
        self._tasks: TaskGroup | None = None

    async def __aenter__(self) -> Compositions[K, T]:
        self._tasks = await self._stack.enter_async_context(anyio.create_task_group())
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()
        await self._stack.aclose()

    async def aclose(self) -> None:
        """Close every composition and wait until each has exited."""
        self._closing = True
        compositions = tuple(self._running)
        for composition in compositions:
            composition.retire()
        for composition in compositions:
            await composition.ended.wait()

    def request(self, key: K) -> Phase[T]:
        """The phase of `key`'s composition, which starts unless it is
        starting, ready, or ending."""
        if self._closing or self._tasks is None:
            return Closed()
        composition = self._compositions.get(key)
        if composition is None or isinstance(composition.phase, Failed):
            composition = _Composition()
            self._compositions[key] = composition
            self._running.add(composition)
            self._tasks.start_soon(self._run, key, composition)
        return composition.phase

    def ready(self) -> tuple[T, ...]:
        """The values of the compositions that serve now."""
        return tuple(
            composition.phase.value
            for composition in self._compositions.values()
            if isinstance(composition.phase, Ready)
        )

    async def settled(self, key: K) -> Phase[T]:
        """`request`, answered once the composition is no longer starting.
        A composition that is ending is waited for and requested again."""
        phase = self.request(key)
        while isinstance(phase, (Starting, Ending)):
            composition = self._compositions[key]
            if isinstance(phase, Starting):
                await composition.settled.wait()
                phase = composition.phase
            else:
                await composition.ended.wait()
                phase = self.request(key)
        return phase

    async def _run(self, key: K, composition: _Composition[T]) -> None:
        message = "Studio stopped"
        try:
            with composition.scope:
                async with self._compose(key) as value:
                    self._move(composition, Ready(value))
                    try:
                        await composition.stop.wait()
                    finally:
                        self._move(composition, Ending())
        except Exception as error:
            message = str(error) or type(error).__name__
            self._report(key, message)
        finally:
            self._move(
                composition, Closed() if composition.stop.is_set() else Failed(message)
            )
            self._running.discard(composition)
            composition.ended.set()

    def _move(self, composition: _Composition[T], phase: Phase[T]) -> None:
        allowed = _MOVES.get(type(composition.phase), ())
        if not isinstance(phase, allowed):
            raise RuntimeError(
                f"A composition cannot move from {composition.phase} to {phase}"
            )
        composition.phase = phase
        composition.settled.set()
