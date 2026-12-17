"""Exercise reader admission, cancellation, and reclamation."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

import anyio
import pytest

from marimo_studio._host.errors import Closed, Full, Unreachable
from marimo_studio._upstream.port import ReaderId
from marimo_studio._upstream.process_per_reader import ProcessPerReader

from ..upstream.support import FakeHost, FakeLocator, ManualClock

pytestmark = pytest.mark.anyio

ADA = ReaderId("ada")
GRACE = ReaderId("grace")
LINUS = ReaderId("linus")
IDLE = 60.0


@pytest.fixture
def notebook(tmp_path: Path) -> Path:
    return tmp_path / "analysis.py"


@pytest.fixture
def locator() -> FakeLocator:
    return FakeLocator()


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock()


@asynccontextmanager
async def readers(
    notebook: Path,
    locator: FakeLocator,
    clock: ManualClock,
    *,
    limit: int = 2,
) -> AsyncGenerator[ProcessPerReader[FakeHost]]:
    async with ProcessPerReader(
        partial(locator.locate, notebook),
        limit=limit,
        idle=IDLE,
        clock=clock,
    ) as pool:
        yield pool


async def test_each_reader_gets_a_separate_runtime(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    async with (
        readers(notebook, locator, clock) as pool,
        pool.claim(ADA) as ada,
        pool.claim(GRACE) as grace,
    ):
        assert ada is not grace
        assert len(locator.hosts) == 2


async def test_a_reader_holds_one_host_across_claims(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    async with readers(notebook, locator, clock) as pool:
        async with pool.claim(ADA) as first, pool.claim(ADA) as second:
            assert first is second
        async with pool.claim(ADA) as third:
            assert third is first
        assert len(locator.located) == 1


async def test_a_slow_start_does_not_hold_up_another_reader(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    gate = locator.gate = anyio.Event()
    async with readers(notebook, locator, clock) as pool:
        await pool.start(ADA)
        while len(locator.located) < 1:
            await locator.changed.wait()
        locator.gate = None
        async with pool.claim(GRACE) as grace:
            assert locator.hosts.keys() == {locator.located[1]}
            assert await grace.resolve(locator.located[1]) is not None
        gate.set()
        async with pool.claim(ADA):
            assert locator.located[0] in locator.hosts


async def test_a_reader_beyond_the_limit_is_refused_while_every_reader_claims(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    async with (
        readers(notebook, locator, clock) as pool,
        pool.claim(ADA),
        pool.claim(GRACE),
    ):
        with pytest.raises(Full):
            await pool.start(LINUS)
        with pytest.raises(Full):
            async with pool.claim(LINUS):
                pass


async def test_a_new_reader_takes_the_place_of_the_longest_idle_one(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    async with readers(notebook, locator, clock) as pool:
        async with pool.claim(ADA):
            pass
        ada = locator.located[0]
        clock.advance(1)
        async with pool.claim(GRACE):
            pass
        clock.advance(1)

        async with pool.claim(LINUS):
            assert ada in locator.released
            assert set(locator.hosts) == set(locator.located[1:])
        assert pool.running == 2


async def test_an_idle_reader_is_reclaimed_after_the_timeout(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    async with readers(notebook, locator, clock) as pool:
        async with pool.claim(ADA):
            pass
        copy = locator.located[0]
        clock.advance(IDLE - 1)
        await pool.reclaim()
        assert copy in locator.hosts

        clock.advance(1)
        await pool.reclaim()

        assert locator.released == [copy]
        assert pool.running == 0


async def test_the_timeout_reclaims_an_idle_reader_on_its_own(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    async with readers(notebook, locator, clock) as pool:
        async with pool.claim(ADA):
            pass
        copy = locator.located[0]
        clock.advance(IDLE)
        while copy not in locator.released:
            await locator.changed.wait()

        async with pool.claim(ADA):
            assert locator.located == [copy, locator.located[1]]


async def test_a_claimed_reader_is_never_idle(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    async with readers(notebook, locator, clock) as pool, pool.claim(ADA):
        clock.advance(IDLE * 10)
        await pool.reclaim()
        assert locator.released == []


async def test_a_failed_start_raises_for_its_claims_and_the_next_claim_retries(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    locator.failure = Unreachable("marimo exited with status 1")
    async with readers(notebook, locator, clock) as pool:
        with pytest.raises(Unreachable):
            async with pool.claim(ADA):
                pass

        async with pool.claim(ADA) as host:
            assert await host.resolve(locator.located[1]) is not None


async def test_closing_stops_ready_and_starting_readers(
    notebook: Path, locator: FakeLocator, clock: ManualClock
) -> None:
    gate = anyio.Event()
    async with readers(notebook, locator, clock) as pool:
        async with pool.claim(ADA):
            pass
        locator.gate = gate
        await pool.start(GRACE)
        while len(locator.located) < 2:
            await locator.changed.wait()
    assert locator.hosts == {}
    assert sorted(locator.released) == sorted(locator.located)
    with pytest.raises(Closed):
        await pool.start(ADA)
