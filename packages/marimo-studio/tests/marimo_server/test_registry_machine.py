"""Check the per-notebook compositions against random dock requests,
failures, compositions that stop by themselves, slow starts and stops, and a
close from another caller."""

from __future__ import annotations

from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import anyio
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import invariant, precondition, rule

from marimo_studio._marimo_server.registry import Closed, Compositions, Phase, Ready
from marimo_studio.errors import ConfigurationError

from ..machines import PortalMachine

NOTEBOOKS = st.sampled_from(["a.py", "b.py", "sub/c.py"])


class Served:
    """One composition's resources, open from its start until its exit.
    `fail` ends a ready composition's server, which stops it."""

    def __init__(self, notebook: str) -> None:
        self.notebook = notebook
        self.open = True
        self.ready = False
        self.failed = False
        self.closes = 0
        self.fail = anyio.Event()

    async def serve(self) -> None:
        await self.fail.wait()
        raise OSError(f"{self.notebook}'s server stopped")


class NotebookCompositions(PortalMachine):
    """Each composition holds servers and a host connection from the moment
    it starts entering until its context exits, and both a start and a stop
    can take a while. A ready composition stops by itself when its server
    fails. A notebook never holds two compositions at once, none starts once
    closing began, and every one that started closes once. A request never
    answers a composition that is stopping as ready, and while the registry
    is open it never answers closed, so a request after a composition
    stopped by itself composes the notebook again."""

    def __init__(self) -> None:
        super().__init__()
        self.started: list[Served] = []
        self.failing: set[str] = set()
        self.starts = self.portal.call(anyio.Event)
        self.stops = self.portal.call(anyio.Event)
        self.seen_dead: list[Served] = []
        self.seen_closed: list[str] = []
        self.closing = False
        self.started_before_close = 0
        self.registry = self.enter(
            Compositions(self.compose, report=lambda _key, _message: None)
        )

    @asynccontextmanager
    async def compose(self, notebook: str) -> AsyncGenerator[Served]:
        served = Served(notebook)
        self.started.append(served)
        try:
            await self.starts.wait()
            if notebook in self.failing:
                raise ConfigurationError(f"{notebook} has a broken view")
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(served.serve)
                served.ready = True
                yield served
                tasks.cancel_scope.cancel()
        finally:
            with anyio.CancelScope(shield=True):
                await self.stops.wait()
            served.open = False
            served.closes += 1

    def answered(self, notebook: str, phase: Phase[Served]) -> None:
        if isinstance(phase, Ready) and (phase.value.failed or not phase.value.open):
            self.seen_dead.append(phase.value)
        if isinstance(phase, Closed) and not self.closing:
            self.seen_closed.append(notebook)

    async def dock(self, notebook: str) -> None:
        self.answered(notebook, await self.registry.settled(notebook))

    def peek(self, notebook: str) -> None:
        self.answered(notebook, self.registry.request(notebook))

    @rule(notebook=NOTEBOOKS)
    def request(self, notebook: str) -> None:
        self.soon(self.dock, notebook)

    @rule(notebook=NOTEBOOKS)
    def request_without_waiting(self, notebook: str) -> None:
        self.portal.call(self.peek, notebook)
        self.settle()

    @rule(notebook=NOTEBOOKS)
    def fail_server(self, notebook: str) -> None:
        for served in self.started:
            if served.notebook == notebook and served.ready and not served.failed:
                served.failed = True
                self.portal.call(served.fail.set)
        self.settle()

    @rule(notebook=NOTEBOOKS)
    def break_views(self, notebook: str) -> None:
        self.failing.add(notebook)

    @rule(notebook=NOTEBOOKS)
    def fix_views(self, notebook: str) -> None:
        self.failing.discard(notebook)

    @rule()
    def finish_starts(self) -> None:
        starts, self.starts = self.starts, self.portal.call(anyio.Event)
        self.portal.call(starts.set)
        self.settle()

    @rule()
    def finish_stops(self) -> None:
        stops, self.stops = self.stops, self.portal.call(anyio.Event)
        self.portal.call(stops.set)
        self.settle()

    @precondition(lambda self: not self.closing)
    @rule()
    def close(self) -> None:
        self.closing = True
        self.started_before_close = len(self.started)
        self.soon(self.registry.aclose)

    @invariant()
    def a_notebook_holds_one_composition_at_most(self) -> None:
        holding = Counter(served.notebook for served in self.started if served.open)
        assert all(count <= 1 for count in holding.values()), holding

    @invariant()
    def nothing_starts_after_close(self) -> None:
        if self.closing:
            assert len(self.started) == self.started_before_close

    @invariant()
    def a_dock_never_sees_a_stopping_composition_ready(self) -> None:
        assert not self.seen_dead

    @invariant()
    def a_dock_sees_closed_only_once_closing_began(self) -> None:
        assert not self.seen_closed

    def teardown(self) -> None:
        self.portal.call(self.starts.set)
        self.portal.call(self.stops.set)
        super().teardown()
        assert all(served.closes == 1 for served in self.started), [
            (served.notebook, served.closes) for served in self.started
        ]


NotebookCompositions.TestCase.settings = settings(
    max_examples=80, stateful_step_count=30, deadline=None
)
test_notebook_compositions = NotebookCompositions.TestCase
