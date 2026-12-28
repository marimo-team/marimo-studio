"""What `Results` says a cell displays while its host replaces the result."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import cast

import anyio
import pytest

from marimo_studio._protocol import protocol
from marimo_studio._renders.results import Results
from marimo_studio._upstream.port import Frame, UpstreamHost

from ..rerun_support import FIRST, RERUN, RERUN_0_26_0
from .support import DEADLINE

pytestmark = pytest.mark.anyio


class _Host:
    """A host whose one stream sends `frames`, each once the test asks."""

    def __init__(self) -> None:
        self.send, self._frames = anyio.create_memory_object_stream[Frame]()

    @asynccontextmanager
    async def events(
        self, *_: object, **__: object
    ) -> AsyncGenerator[AsyncIterator[Frame]]:
        yield self._frames


async def _displayed(frames: Sequence[Frame]) -> list[tuple[str | None, str | None]]:
    """The cell's latest execution and its output after each of `frames`."""
    host, results = _Host(), Results()
    seen: list[tuple[str | None, str | None]] = []
    with anyio.fail_after(DEADLINE):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(
                results.follow, cast(UpstreamHost, host), protocol.NotebookId("nb")
            )
            for frame in frames:
                await host.send.send(frame)
                await anyio.wait_all_tasks_blocked()
                latest = results.latest("c")
                output = None if latest is None else results.output(latest.id)
                media = None if output is None else output.media
                seen.append(
                    (
                        None if latest is None else str(latest.id),
                        None if media is None else media.data,
                    )
                )
            tasks.cancel_scope.cancel()
    return seen


NEXT = [
    ("e3", None),  # queued
    ("e3", None),  # running
    ("e3", None),  # cleared
    ("e3", "43"),
    ("e3", "43"),  # completed
]


async def test_a_superseded_attempt_leaves_the_result_and_the_next_replaces_it() -> (
    None
):
    seen = await _displayed((*FIRST, *RERUN))

    assert seen == [
        ("e1", None),
        ("e1", "42"),
        ("e2", None),  # queued
        ("e1", "42"),  # superseded
        ("e1", "42"),  # removed
        *NEXT,
        ("e3", "43"),  # e1 removed
    ]


async def test_a_host_that_removes_the_result_first_ends_with_the_same_one() -> None:
    seen = await _displayed((*FIRST, *RERUN_0_26_0))

    assert seen[3] == (None, None)
    assert seen[-len(NEXT) :] == NEXT
