"""`HostNotebookRunner`: read a notebook's results on a marimo host.

The composition decides which host answers and whether the notebook's cells
run first. An author with the notebook open in marimo validates against the
results they see, and Studio runs nothing in their kernel.

Cells are matched to the saved notebook by the ref of their source. A cell
the host holds with source the saved file lacks, such as an unsaved edit,
has a ref no saved cell has.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path

import anyio
import msgspec

from marimo_studio._capabilities.values.port import ValueReader, ValueUnavailable
from marimo_studio._host.errors import HostError, NotFound, Rejected, Unsupported
from marimo_studio._notebook.cell_refs import cell_refs
from marimo_studio._notebook.ports import RUNTIME_TIMEOUT
from marimo_studio._notebook.records import (
    CellRef,
    CellRun,
    ListedCell,
    NotebookRun,
    RuntimeVariable,
    ValueAnswer,
    ValueFailure,
    ValueRequest,
)
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Snapshot, UpstreamHost
from marimo_studio.errors import ProtocolError, RuntimeTimeoutError


@dataclass(frozen=True)
class Opened:
    """A notebook on a marimo host. `reader` reads its values, or is None
    when the host offers no way to. `run` runs its cells first, and is None
    for a notebook whose results are read as they are."""

    host: UpstreamHost
    notebook_id: protocol.NotebookId
    reader: ValueReader | None
    run: Callable[[], Awaitable[None]] | None = None


Connect = Callable[[Path | None, str | None], AbstractAsyncContextManager[Opened]]
"""Open the host that answers for a notebook file, or for a source of the
workspace by name. Leaving the context releases the connection and whatever was
started for it."""


class HostNotebookRunner:
    """`LiveNotebookRunner` over the notebooks `connect` opens.

    Each call opens its own connection and holds nothing afterwards.
    """

    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    async def __call__(
        self,
        path: Path | None,
        *,
        source: str | None = None,
        values: Collection[ValueRequest] = (),
        timeout: float = RUNTIME_TIMEOUT,
    ) -> NotebookRun:
        try:
            async with self._connect(path, source) as opened:
                with anyio.move_on_after(timeout):
                    return await _read_run(opened, tuple(dict.fromkeys(values)))
        except (HostError, msgspec.MsgspecError) as error:
            raise ProtocolError(f"The marimo host failed: {error}") from error
        raise RuntimeTimeoutError(
            f"The notebook run and its value reads exceeded {timeout:g} seconds"
        )


async def _read_run(opened: Opened, requests: tuple[ValueRequest, ...]) -> NotebookRun:
    if opened.run is not None:
        await opened.run()
    snapshot = await _settled(opened.host, opened.notebook_id)
    variables = {
        message.variable.name: message.variable
        for message in snapshot.messages("variable", protocol.VariableMessage)
    }
    if requests and opened.reader is None:
        raise Unsupported("The host offers no operation that reads values")
    values: dict[ValueRequest, ValueAnswer | ValueFailure] = {}
    for request in requests:
        assert opened.reader is not None
        values[request] = await _read(
            opened.reader,
            opened.notebook_id,
            variables.get(request.read.variable),
            request,
        )
    return NotebookRun(_cells(snapshot), values, _listed(snapshot))


async def _settled(host: UpstreamHost, notebook_id: protocol.NotebookId) -> Snapshot:
    """The notebook's snapshot once no run is pending."""
    snapshot = await host.notebook(notebook_id)
    pending = [
        message.run.id
        for message in snapshot.messages("run", protocol.RunMessage)
        if not isinstance(message.run.state, protocol.RunCompleted)
    ]
    if not pending:
        return snapshot
    for run_id in pending:
        await host.follow_run(notebook_id, run_id)
    return await host.notebook(notebook_id)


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


def _listed(snapshot: Snapshot) -> tuple[ListedCell, ...]:
    """The notebook's cells as its host lists them, in document order."""
    return tuple(
        (cell.name, cell.code, msgspec.to_builtins(cell.config))
        for cell in _ordered(snapshot)
        if cell.code is not None
    )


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
