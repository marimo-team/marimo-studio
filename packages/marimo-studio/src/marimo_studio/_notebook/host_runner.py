"""`HostNotebookRunner`: give a notebook results on a marimo host and read them.

The runner leaves a live runtime as it is, as `marimo-studio open` does: an
author with the notebook open in marimo validates against the results they
see, and their kernel keeps its state. A notebook without a live runtime
gets one, and its cells run once. Runs the runner starts carry shared
request keys, so every client of the host sees them, as an editor's runs.

Cells are matched to the saved notebook by the ref of their source. A cell
the host holds with source the saved file lacks, such as an unsaved edit,
has a ref no saved cell has.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from contextlib import AbstractAsyncContextManager
from pathlib import Path

import anyio
import msgspec

from marimo_studio._capabilities.values.port import ValueReader, ValueUnavailable
from marimo_studio._host.errors import HostError, NotFound, Rejected, Unsupported
from marimo_studio._host.keys import new_shared_key
from marimo_studio._notebook.cell_refs import cell_refs
from marimo_studio._notebook.ports import RUNTIME_TIMEOUT
from marimo_studio._notebook.records import (
    CellRef,
    CellRun,
    NotebookRun,
    RuntimeVariable,
    ValueAnswer,
    ValueFailure,
    ValueRequest,
)
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Snapshot, UpstreamHost, until_ready
from marimo_studio.errors import (
    ConfigurationError,
    ProtocolError,
    RuntimeTimeoutError,
)

Connect = Callable[
    [Path],
    AbstractAsyncContextManager[tuple[UpstreamHost, protocol.NotebookId | None]],
]
"""Open a connection to a host for a notebook file, with the id of the
notebook to run there, or None when the host does not serve it. Leaving the
context releases the connection and whatever was started for it."""

ChooseReader = Callable[[UpstreamHost, frozenset[str]], ValueReader | None]
"""The reader for the operations a host offers, or None when it offers none
that reads values."""


class HostNotebookRunner:
    """`LiveNotebookRunner` over `connect` and the reader `reader` chooses.

    Each call opens its own connection and holds nothing afterwards.
    """

    def __init__(self, connect: Connect, reader: ChooseReader) -> None:
        self._connect = connect
        self._reader = reader

    async def __call__(
        self,
        path: Path,
        *,
        values: Collection[ValueRequest] = (),
        timeout: float = RUNTIME_TIMEOUT,
    ) -> NotebookRun:
        try:
            async with self._connect(path) as (upstream, notebook_id):
                if notebook_id is None:
                    raise ConfigurationError(f"The marimo host does not serve {path}")
                with anyio.move_on_after(timeout):
                    return await _Run(upstream, self._reader).run(
                        notebook_id, tuple(dict.fromkeys(values))
                    )
        except (HostError, msgspec.MsgspecError) as error:
            failure = ProtocolError(f"The marimo host failed: {error}")
            failure.public_hint = (
                "Fix the cause the marimo host names, then rerun. A 409 problem "
                "describes the notebook's current state on that host."
            )
            raise failure from error
        raise RuntimeTimeoutError(
            f"The notebook run and its value reads exceeded {timeout:g} seconds"
        )


class _Run:
    def __init__(self, upstream: UpstreamHost, reader: ChooseReader) -> None:
        self._upstream = upstream
        self._reader = reader

    async def run(
        self, notebook_id: protocol.NotebookId, requests: tuple[ValueRequest, ...]
    ) -> NotebookRun:
        snapshot = await self._results(notebook_id)
        variables = {
            message.variable.name: message.variable
            for message in snapshot.messages("variable", protocol.VariableMessage)
        }
        values: dict[ValueRequest, ValueAnswer | ValueFailure] = {}
        if requests:
            reader = self._reader(
                self._upstream, frozenset(await self._upstream.operations())
            )
            if reader is None:
                raise Unsupported("The host offers no operation that reads values")
            for request in requests:
                values[request] = await _read(
                    reader, notebook_id, variables.get(request.read.variable), request
                )
        return NotebookRun(_cells(snapshot), values)

    async def _results(self, notebook_id: protocol.NotebookId) -> Snapshot:
        """The notebook's snapshot once it has results and no run is pending."""
        snapshot = await self._upstream.notebook(notebook_id)
        runtimes = snapshot.messages("runtime", protocol.RuntimeMessage)
        if not any(
            not isinstance(message.runtime.state, protocol.RuntimeEnded)
            for message in runtimes
        ):
            await self._start(notebook_id)
            cells = _ordered(snapshot)
            if cells:
                run = await self._upstream.run(
                    notebook_id,
                    protocol.RunRequest(
                        cells=tuple(
                            protocol.RequestedCell(id=cell.id) for cell in cells
                        )
                    ),
                    new_shared_key(),
                )
                await self._upstream.follow_run(notebook_id, run.id)
            return await self._upstream.notebook(notebook_id)
        pending = [
            message.run.id
            for message in snapshot.messages("run", protocol.RunMessage)
            if not isinstance(message.run.state, protocol.RunCompleted)
        ]
        if not pending:
            return snapshot
        for run_id in pending:
            await self._upstream.follow_run(notebook_id, run_id)
        return await self._upstream.notebook(notebook_id)

    async def _start(self, notebook_id: protocol.NotebookId) -> None:
        """Start the notebook's runtime and wait until it is `ready`. A host
        that prepares the notebook's environment first, such as marimo's
        `--sandbox`, keeps it `starting` until then and refuses runs."""
        # The stream stays open across the start, so the runtime's events
        # after it reach `until_ready`.
        async with self._upstream.events(notebook_id, kinds=("runtime",)) as frames:
            async for frame in frames:
                if frame.event == "ready":
                    break
            start = await self._upstream.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), new_shared_key()
            )
            if start.runtime.notebook_id != notebook_id:
                raise ProtocolError(
                    "The marimo host started the runtime for another notebook, "
                    f"{start.runtime.notebook_id}"
                )
            failure = await until_ready(frames, start.runtime)
        if failure is not None:
            error = ProtocolError(f"The notebook's runtime did not start: {failure}")
            error.public_hint = (
                "Fix what stopped the runtime, such as the notebook's script "
                "dependencies under marimo's --sandbox, then rerun."
            )
            raise error


def _ordered(snapshot: Snapshot) -> tuple[protocol.Cell, ...]:
    """The notebook's cells in document order."""
    cells = {
        message.cell.id: message.cell
        for message in snapshot.messages("cell", protocol.CellMessage)
    }
    documents = snapshot.messages("document", protocol.DocumentMessage)
    if not documents:
        raise ProtocolError("The marimo host sent a notebook without its document")
    return tuple(cells[cell_id] for cell_id in documents[-1].document.order)


def _cells(snapshot: Snapshot) -> dict[CellRef, CellRun]:
    executions: dict[protocol.CellId, protocol.Execution] = {}
    for message in snapshot.messages("execution", protocol.ExecutionMessage):
        if message.execution.cell_id is not None:
            executions[message.execution.cell_id] = message.execution
    outputs = {
        message.output.execution_id: message.output.media
        for message in snapshot.messages("output", protocol.OutputMessage)
    }
    bound: dict[protocol.ExecutionId, list[RuntimeVariable]] = {}
    for message in snapshot.messages("variable", protocol.VariableMessage):
        variable = message.variable
        bound.setdefault(variable.execution_id, []).append(
            RuntimeVariable(variable.name, variable.type, variable.preview)
        )
    sourced = [cell for cell in _ordered(snapshot) if cell.code is not None]
    refs = cell_refs(cell.code or "" for cell in sourced)
    return {
        ref: _cell_run(executions.get(cell.id), outputs, bound)
        for ref, cell in zip(refs, sourced, strict=True)
    }


def _cell_run(
    execution: protocol.Execution | None,
    outputs: dict[protocol.ExecutionId, protocol.Media | None],
    bound: dict[protocol.ExecutionId, list[RuntimeVariable]],
) -> CellRun:
    if execution is None:
        return CellRun(None, None, (), None, ())
    state = execution.state
    outcome: str | None = None
    errors: tuple[str, ...] = ()
    if isinstance(state, protocol.ExecutionCompleted):
        ended = state.outcome
        outcome = str(ended.__struct_config__.tag)
        if isinstance(ended, protocol.ExecutionFailedOutcome):
            errors = (_described(ended.error),)
        elif isinstance(ended, protocol.ExecutionSkippedOutcome):
            errors = (ended.message,)
    media = outputs.get(execution.id)
    return CellRun(
        status=str(state.__struct_config__.tag),
        outcome=outcome,
        errors=errors,
        output=media.mimetype if media is not None and media.data else None,
        variables=tuple(bound.get(execution.id, ())),
    )


def _described(error: protocol.Error) -> str:
    if error.name and not error.message.startswith(error.name):
        return f"{error.name}: {error.message}"
    return error.message


async def _read(
    reader: ValueReader,
    notebook_id: protocol.NotebookId,
    variable: protocol.Variable | None,
    request: ValueRequest,
) -> ValueAnswer | ValueFailure:
    if variable is None:
        return ValueFailure(
            "missing",
            f"The running notebook binds no variable {request.read.variable!r}",
        )
    try:
        _info, value = await reader.read(
            notebook_id, request.read, rules=request.rules, revision=variable.revision
        )
    except NotFound as error:
        return ValueFailure("not-found", str(error))
    except ValueUnavailable as error:
        return ValueFailure("unavailable", str(error))
    except Rejected as error:
        detail = error.problem.detail or str(error)
        match error.problem.status:
            case 413:
                return ValueFailure("too-large", detail)
            case 406 | 409:
                return ValueFailure("unavailable", detail)
        raise
    return ValueAnswer(value.mimetype)
