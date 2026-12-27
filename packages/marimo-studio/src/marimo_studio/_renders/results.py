"""`Results`: what one notebook's stream says about the results renders read.
`Group` follows the notebooks of one render as if they were one.

`Results.follow` reads the notebook's stream from the upstream host, narrowed
to runtimes, runs, variables, cells, executions, and outputs, and keeps the
current record of each. It reconnects with its cursor when the stream ends,
and starts over from a fresh snapshot after `reset`.

The records are the evidence that one render's reads happened between two
runs. `epoch` advances on every `run` record of another client, on `reset`,
and on every reconnect, so two equal epochs bracket a stretch in which no
run started, progressed, or finished. Runs that Studio submits to read
values carry its own request keys and leave the epoch alone: they read
the namespace and change nothing a render reads.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone

import anyio

from marimo_studio._host.errors import Closed, HostError, Unauthorized
from marimo_studio._host.keys import is_own
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, UpstreamHost

KINDS = ("runtime", "run", "variable", "cell", "execution", "output")
"""The object kinds of the stream `Results` reads."""

RETRY = (0.25, 0.5, 1.0, 2.0, 5.0)
"""Seconds between reconnects after the stream ends, the last repeating."""


class Changes:
    """A signal that some of the records a session follows changed."""

    def __init__(self) -> None:
        self._changed = anyio.Event()

    def notify(self) -> None:
        changed, self._changed = self._changed, anyio.Event()
        changed.set()

    async def until(self, predicate: Callable[[], bool]) -> None:
        """Return once `predicate` holds, checking after every change."""
        while True:
            changed = self._changed
            if predicate():
                return
            await changed.wait()


class Results:
    """The runtime, runs, variables, cells, executions, and outputs of
    one notebook, as its stream last reported them.

    Owner: the render session that runs `follow` in its task group. Reads are
    pure lookups. `changes` hears each change, and notebooks that one render
    reads share one. `problem` says why the notebook cannot be read, once it
    cannot.
    """

    def __init__(
        self, changes: Changes | None = None, *, retry: tuple[float, ...] = RETRY
    ) -> None:
        self.changes = changes or Changes()
        self.problem: str | None = None
        self._retry = retry
        self._cursor: str | None = None
        self._clear()
        self.epoch = 0
        self.ready = False

    def _clear(self) -> None:
        self.runtime: protocol.Runtime | None = None
        self._runs: dict[str, protocol.Run] = {}
        self._variables: dict[str, protocol.Variable] = {}
        self._cells: dict[str, protocol.Cell] = {}
        self._executions: dict[str, protocol.Execution] = {}
        self._outputs: dict[str, protocol.Output] = {}
        # Scratch executions, such as Studio's own value reads, belong to no
        # cell. Their outputs are dropped as they arrive.
        self._scratch: set[str] = set()

    # Reads

    @property
    def live(self) -> bool:
        """Whether the notebook has a runtime that accepts work."""
        return self.runtime is not None and isinstance(
            self.runtime.state, protocol.RuntimeReady
        )

    @property
    def ended(self) -> bool:
        """Whether the notebook's runtime has ended, so no result will come
        until another starts."""
        return self.runtime is not None and isinstance(
            self.runtime.state, protocol.RuntimeEnded
        )

    @property
    def settled(self) -> bool:
        """Whether the stream is past its snapshot, the runtime is live, and
        no run of another client is queued or running."""
        return (
            self.ready
            and self.live
            and all(
                isinstance(run.state, protocol.RunCompleted)
                for run in self._runs.values()
            )
        )

    def variable(self, name: str) -> protocol.Variable | None:
        """The variable that binds `name`, or None. A rebinding is a new item,
        so the item the stream named last wins until the host removes the
        one it replaced."""
        return next(
            (item for item in reversed(self._variables.values()) if item.name == name),
            None,
        )

    def variable_by_id(self, variable_id: str) -> protocol.Variable | None:
        return self._variables.get(variable_id)

    @property
    def cells(self) -> tuple[protocol.Cell, ...]:
        """The notebook's cells, in the order the stream first named them."""
        return tuple(self._cells.values())

    def cell(self, name: str) -> protocol.Cell | None:
        """The cell named `name`. Anonymous cells, named `_`, have no name."""
        if name == "_":
            return None
        return next((cell for cell in self._cells.values() if cell.name == name), None)

    def cell_of(self, execution_id: str) -> protocol.Cell | None:
        """The cell whose execution `execution_id` is, or None."""
        execution = self._executions.get(execution_id)
        if execution is None or execution.cell_id is None:
            return None
        return self._cells.get(execution.cell_id)

    def latest(self, cell_id: str) -> protocol.Execution | None:
        """The cell's latest execution: the one not yet completed when there is
        one, otherwise the most recently created."""
        latest: protocol.Execution | None = None
        for execution in self._executions.values():
            if execution.cell_id != cell_id:
                continue
            if latest is None or _later(execution, latest):
                latest = execution
        return latest

    def output(self, execution_id: str) -> protocol.Output | None:
        """The execution's output item, absent until its code sets one."""
        return self._outputs.get(execution_id)

    def fail(self, problem: str | None) -> None:
        """Say that the notebook cannot be read, for `problem`, or None once it
        may be again."""
        self.problem = problem
        self.changes.notify()

    # Following

    async def follow(
        self, upstream: UpstreamHost, notebook_id: protocol.NotebookId
    ) -> None:
        """Read the stream of notebook `notebook_id` on `upstream` until the
        connection closes, reconnecting with the last cursor whenever the
        stream ends or fails. Raises `Unauthorized` when the host refuses the
        connection's token, which no reconnect changes. Another
        connection then starts from none of the records, since the notebook may be
        back on another host."""
        attempt = 0
        while True:
            try:
                async with upstream.events(
                    notebook_id, cursor=self._cursor, kinds=KINDS
                ) as frames:
                    if self._cursor is None:
                        self._clear()
                    async for frame in frames:
                        self._apply(frame)
                        if frame.event == "ready":
                            attempt = 0
            except (Closed, Unauthorized) as error:
                self._cursor = None
                self.ready = False
                self.epoch += 1
                self._clear()
                self.changes.notify()
                if isinstance(error, Unauthorized):
                    raise
                return
            except HostError:
                pass
            self.ready = False
            self.epoch += 1
            self.changes.notify()
            await anyio.sleep(self._retry[min(attempt, len(self._retry) - 1)])
            attempt += 1

    def _apply(self, frame: Frame) -> None:
        event = frame.event
        if event == "reset":
            self._cursor = None
            self.ready = False
            self.epoch += 1
            self._clear()
        elif event == "ready":
            self.ready = True
        elif event == "runtime":
            runtime = frame.decode(protocol.RuntimeMessage).runtime
            if self.runtime is None or runtime != self.runtime:
                self.epoch += 1
            self.runtime = runtime
        elif event == "runtime.removed":
            self.runtime = None
            self.epoch += 1
        elif event == "run":
            message = frame.decode(protocol.RunMessage)
            request = message.request_id
            if not (isinstance(request, str) and is_own(request)):
                self._runs[message.run.id] = message.run
                self.epoch += 1
        elif event == "run.removed":
            self._runs.pop(frame.decode(protocol.RunRemovedMessage).id, None)
        elif event == "variable":
            variable = frame.decode(protocol.VariableMessage).variable
            self._variables[variable.id] = variable
        elif event == "variable.removed":
            self._variables.pop(frame.decode(protocol.VariableRemovedMessage).id, None)
        elif event == "cell":
            cell = frame.decode(protocol.CellMessage).cell
            self._cells[cell.id] = cell
        elif event == "cell.removed":
            self._cells.pop(frame.decode(protocol.CellRemovedMessage).id, None)
        elif event == "execution":
            execution = frame.decode(protocol.ExecutionMessage).execution
            if execution.cell_id is None:
                self._scratch.add(execution.id)
            else:
                self._executions[execution.id] = execution
        elif event == "execution.removed":
            removed = frame.decode(protocol.ExecutionRemovedMessage).id
            self._executions.pop(removed, None)
            self._outputs.pop(removed, None)
            self._scratch.discard(removed)
        elif event == "output":
            message = frame.decode(protocol.OutputMessage)
            output = message.output
            request = message.request_id
            if output.execution_id not in self._scratch and not (
                isinstance(request, str) and is_own(request)
            ):
                self._outputs[output.execution_id] = output
        elif event == "output.removed":
            removed = frame.decode(protocol.OutputRemovedMessage).id
            self._outputs = {
                execution: output
                for execution, output in self._outputs.items()
                if output.id != removed
            }
        if frame.id is not None and (self.ready or self._cursor is not None):
            self._cursor = frame.id
        self.changes.notify()


class Group:
    """The notebooks one render reads, by source. It is settled when all of
    them are, so a render that reads none always is."""

    def __init__(self, changes: Changes, members: Mapping[str | None, Results]) -> None:
        self._changes = changes
        self._members = members

    @property
    def problem(self) -> str | None:
        """Why the render has no results, or None while it may get them."""
        for source, results in self._members.items():
            notebook = "The notebook" if source is None else f"The notebook {source!r}"
            if results.problem is not None:
                return f"{notebook} cannot be read. {results.problem}"
            if results.ended:
                return f"{notebook} has no runtime, because its runtime ended."
        return None

    @property
    def settled(self) -> bool:
        return all(results.settled for results in self._members.values())

    @property
    def epoch(self) -> tuple[int, ...]:
        return tuple(results.epoch for results in self._members.values())

    async def until(self, predicate: Callable[[], bool]) -> None:
        """Return once `predicate` holds, checking after every change."""
        await self._changes.until(predicate)


def _later(execution: protocol.Execution, than: protocol.Execution) -> bool:
    pending = not isinstance(execution.state, protocol.ExecutionCompleted)
    if pending != (not isinstance(than.state, protocol.ExecutionCompleted)):
        return pending
    return (execution.created_at or _NEVER) > (than.created_at or _NEVER)


_NEVER = datetime.min.replace(tzinfo=timezone.utc)
