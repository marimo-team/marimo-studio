"""Give a notebook results when Studio opens it, as marimo's editor does.

A host Studio started has no runtime and no results, so a view would show
nothing until someone ran cells. `OpenRun` starts the runtime, follows it
until it is `ready`, and runs every cell once, as an ordinary client: its
request keys are shared, so every view sees the run. A notebook whose runtime
is live is left as it is.

Inside marimo's editor, the editor's page starts the notebook's runtime when
it connects, and runs no cell unless marimo's `runtime.auto_instantiate`
setting asks it to. There `OpenRun` waits for that runtime and runs the
cells that have not run in it, the cells marimo's editor shows as not run.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import TypeAlias

import anyio

from marimo_studio._host.errors import HostError, Rejected
from marimo_studio._host.keys import new_shared_key
from marimo_studio._protocol import protocol
from marimo_studio._renders.results import Results
from marimo_studio._upstream.port import Frame, UpstreamHost


@dataclass(frozen=True)
class Ran:
    """Studio ran the notebook's cells, starting its runtime first unless
    marimo's editor owns it. `run` is the completed run, or None for a
    notebook without cells."""

    run: protocol.Run | None


@dataclass(frozen=True)
class Kept:
    """The notebook had a live runtime, or in marimo's editor every cell had
    run in it, so Studio changed nothing."""

    runtime: protocol.Runtime


@dataclass(frozen=True)
class Failed:
    """The runtime did not start, or the run was refused or lost."""

    message: str


Outcome: TypeAlias = Ran | Kept | Failed


class OpenRun:
    """The startup step for one notebook. `run` ends in an `Outcome`: a host
    failure becomes `Failed` instead of raising.

    With `in_editor`, marimo's editor owns the notebook's runtime: the step
    waits for that runtime and for every run of another client to finish,
    then runs the cells without an execution in it.

    Owner: the composition that serves the notebook, which runs it in a task
    group beside the gateway and cancels it at shutdown.
    """

    def __init__(
        self,
        upstream: UpstreamHost,
        notebook_id: protocol.NotebookId,
        *,
        in_editor: bool = False,
    ):
        self._upstream = upstream
        self._notebook_id = notebook_id
        self._in_editor = in_editor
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
            outcome = await (self._join() if self._in_editor else self._open())
        except Rejected as error:
            detail = error.problem.detail
            outcome = Failed(str(error) if not isinstance(detail, str) else detail)
        except HostError as error:
            outcome = Failed(str(error))
        finally:
            self.outcome = outcome
            self._done.set()
        return outcome

    async def _open(self) -> Outcome:
        runtimes: list[protocol.Runtime] = []
        cells: list[protocol.Cell] = []
        # The stream stays open across the start, so the runtime's events
        # after it reach `_ready`.
        async with self._upstream.events(
            self._notebook_id, kinds=("runtime", "cell")
        ) as frames:
            async for frame in frames:
                if frame.event == "ready":
                    break
                if frame.event == "runtime":
                    runtimes.append(frame.decode(protocol.RuntimeMessage).runtime)
                elif frame.event == "cell":
                    cells.append(frame.decode(protocol.CellMessage).cell)
            live = [
                runtime
                for runtime in runtimes
                if not isinstance(runtime.state, protocol.RuntimeEnded)
            ]
            if live:
                return Kept(live[-1])
            start = await self._upstream.start_runtime(
                self._notebook_id, protocol.StartRuntimeRequest(), new_shared_key()
            )
            if not start.started:
                # Another client started the runtime after the snapshot.
                return Kept(start.runtime)
            failure = await _ready(frames, start.runtime)
            if failure is not None:
                return failure
        return await self._run(cells)

    async def _join(self) -> Outcome:
        results = Results(self._upstream, self._notebook_id)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(results.follow)
            await results.until(lambda: results.settled)
            tasks.cancel_scope.cancel()
        runtime = results.runtime
        assert runtime is not None
        cells = [
            cell
            for cell in results.cells
            if not cell.config.disabled
            and not _ran_in(results.latest(cell.id), runtime)
        ]
        if not cells:
            return Kept(runtime)
        return await self._run(cells)

    async def _run(self, cells: Sequence[protocol.Cell]) -> Ran:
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


def _ran_in(execution: protocol.Execution | None, runtime: protocol.Runtime) -> bool:
    return execution is not None and execution.runtime_id == runtime.id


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
