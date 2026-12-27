"""Check the reader pool against admissions, claims, crashes, and slow stops."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress

import anyio
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, consumes, invariant, rule

from marimo_studio._host.errors import Closed, Full
from marimo_studio._upstream.port import ReaderId
from marimo_studio._upstream.process_per_reader import RuntimePool

from ..machines import PortalMachine
from .support import ManualClock

LIMIT = 2
IDLE = 10.0
READERS = st.sampled_from(
    [ReaderId(name) for name in ("ada", "grace", "linus", "barbara")]
)


class Runtime:
    def __init__(self) -> None:
        self.open = True
        self.alive = True


class Claim:
    def __init__(self, reader: ReaderId, leave: anyio.Event) -> None:
        self.reader = reader
        self.leave = leave
        self.value: Runtime | None = None


class ReaderPool(PortalMachine):
    """Every runtime the pool opens holds a marimo process until its context
    exits, and a stop can take a while. The pool must never hold more than
    its limit of them. A live runtime stays open while claimed."""

    claims = Bundle("claims")

    def __init__(self) -> None:
        super().__init__()
        self.clock = self.portal.call(ManualClock)
        self.live: list[Runtime] = []
        self.peak = 0
        self.stops = self.portal.call(anyio.Event)
        self.holding: list[Claim] = []
        self.pool = self.enter(
            RuntimePool(
                self.open_runtime,
                limit=LIMIT,
                idle=IDLE,
                clock=self.clock,
                alive=lambda runtime: runtime.alive,
            )
        )

    @asynccontextmanager
    async def open_runtime(self, _key: str) -> AsyncGenerator[Runtime]:
        runtime = Runtime()
        self.live.append(runtime)
        self.peak = max(self.peak, len(self.live))
        try:
            yield runtime
        finally:
            with anyio.CancelScope(shield=True):
                await self.stops.wait()
            runtime.open = False
            self.live.remove(runtime)

    @rule(reader=READERS)
    def start(self, reader: ReaderId) -> None:
        with suppress(Full):
            self.call(self.pool.start, reader)

    @rule(target=claims, reader=READERS)
    def claim(self, reader: ReaderId) -> Claim:
        claim = Claim(reader, self.portal.call(anyio.Event))
        self.holding.append(claim)
        self.soon(self.hold, claim)
        return claim

    async def hold(self, claim: Claim) -> None:
        try:
            async with self.pool.claim(claim.reader) as runtime:
                assert runtime.alive, "a claim received an exited generation"
                claim.value = runtime
                await claim.leave.wait()
                claim.value = None
        except (Full, Closed):
            pass

    @rule(claim=claims)
    def crash(self, claim: Claim) -> None:
        async def exit_process() -> None:
            if claim.value is not None:
                claim.value.alive = False

        self.call(exit_process)

    @rule(claim=consumes(claims))
    def leave(self, claim: Claim) -> None:
        self.portal.call(claim.leave.set)
        self.settle()

    @rule(seconds=st.sampled_from([1.0, IDLE, 2 * IDLE]))
    def wait(self, seconds: float) -> None:
        self.portal.call(self.clock.advance, seconds)
        self.settle()

    @rule()
    def finish_stops(self) -> None:
        stops, self.stops = self.stops, self.portal.call(anyio.Event)
        self.portal.call(stops.set)
        self.settle()

    @invariant()
    def runtimes_stay_within_the_limit(self) -> None:
        assert self.peak <= LIMIT, f"{self.peak} runtimes were open at once"

    @invariant()
    def a_live_claimed_runtime_stays_open(self) -> None:
        for claim in self.holding:
            assert claim.value is None or not claim.value.alive or claim.value.open

    def teardown(self) -> None:
        for claim in self.holding:
            self.portal.call(claim.leave.set)
        self.portal.call(self.stops.set)
        super().teardown()
        assert not self.live, "leaving the pool closes every runtime"


ReaderPool.TestCase.settings = settings(
    max_examples=60, stateful_step_count=25, deadline=None
)
test_reader_pool = ReaderPool.TestCase
