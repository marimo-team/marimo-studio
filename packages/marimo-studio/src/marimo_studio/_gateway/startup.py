"""Run a notebook's cells once, so that its views have results to show.

`OpenRun` starts the notebook's runtime unless one is live, follows it until
it is `ready`, and runs every cell once, as an ordinary client: its request
keys are shared, so every view sees the run. The composition runs it on a
host Studio started, and on no other.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TypeAlias

import anyio

from marimo_studio._host.errors import HostError, Rejected
from marimo_studio._host.keys import new_shared_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, UpstreamHost


@dataclass(frozen=True)
class Ran:
    """Studio ran the notebook's cells. `run` is the completed run, or None
    for a notebook without cells."""

    run: protocol.Run | None


@dataclass(frozen=True)
class Failed:
    """The runtime did not start, or the run was refused or lost."""

    message: str


Outcome: TypeAlias = Ran | Failed


class OpenRun:
    """The run of one notebook's cells. `run` ends in an `Outcome`: a host
    failure becomes `Failed` instead of raising.

    Owner: the composition that serves the notebook, which runs it in a task
    group beside the gateway and cancels it at shutdown.
    """

    def __init__(self, upstream: UpstreamHost, notebook_id: protocol.NotebookId):
        self._upstream = upstream
        self._notebook_id = notebook_id
        self._done = anyio.Event()
        self.outcome: Outcome | None = None

    async def wait(self) -> Outcome:
        """The outcome, once the step has ended."""
        await self._done.wait()
        assert self.outcome is not None
        return self.outcome

    async def run(self) -> Outcome:
        outcome: Outcome = Failed("Studio stopped before the notebook opened")
        try:
            outcome = await self._run()
        except Rejected as error:
            outcome = Failed(_refusal(error))
        except HostError as error:
            outcome = Failed(str(error))
        finally:
            self.outcome = outcome
            self._done.set()
        return outcome

    async def _run(self) -> Outcome:
        cells: list[protocol.Cell] = []
        # The stream stays open across the start, so the runtime's events
        # after it reach `_ready`.
        async with self._upstream.events(
            self._notebook_id, kinds=("runtime", "cell")
        ) as frames:
            async for frame in frames:
                if frame.event == "ready":
                    break
                if frame.event == "cell":
                    cells.append(frame.decode(protocol.CellMessage).cell)
            start = await self._upstream.start_runtime(
                self._notebook_id, protocol.StartRuntimeRequest(), new_shared_key()
            )
            failure = await _ready(frames, start.runtime)
            if failure is not None:
                return failure
        if not cells:
            return Ran(None)
        run = await self._upstream.run(
            self._notebook_id,
            protocol.RunRequest(
                cells=tuple(protocol.RequestedCell(id=cell.id) for cell in cells)
            ),
            new_shared_key(),
        )
        return Ran(await self._upstream.follow_run(self._notebook_id, run.id))


def _refusal(error: Rejected) -> str:
    """Why marimo refused the run, and where to answer what it asks first."""
    problem = error.problem
    if isinstance(problem, protocol.DecisionRequiredProblem) and problem.decisions:
        asked = " ".join(decision.prompt for decision in problem.decisions)
        return f"marimo asks: {asked} Run the notebook in marimo's editor to answer."
    return problem.detail if isinstance(problem.detail, str) else str(error)


async def _ready(
    frames: AsyncIterator[Frame], runtime: protocol.Runtime
) -> Failed | None:
    """Follow `runtime` on `frames` until it is ready, as the protocol asks
    of a client that started one. A runtime that installs the notebook's
    environment first stays `starting` for as long as that takes. Returns
    `Failed` when it ends first."""
    state = runtime.state
    while not isinstance(state, protocol.RuntimeReady):
        if isinstance(state, protocol.RuntimeEnded):
            outcome = state.outcome
            reason = (
                f": {outcome.message}"
                if isinstance(outcome, protocol.RuntimeFailedOutcome)
                and outcome.message
                else ""
            )
            return Failed(f"the runtime ended before it was ready{reason}")
        frame = await anext(frames, None)
        if frame is None:
            return Failed("the notebook's stream ended before its runtime was ready")
        if frame.event == "runtime":
            record = frame.decode(protocol.RuntimeMessage).runtime
            if record.id == runtime.id:
                state = record.state
    return None
