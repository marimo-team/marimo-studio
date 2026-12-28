"""Name the cells of a notebook that failed, and what they raised."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from marimo_studio._protocol import protocol


@dataclass(frozen=True)
class FailedCell:
    """A cell whose latest execution raised `error`. Unnamed cells share the
    name `_`, so `label` names one by its place in the notebook."""

    label: str
    error: str

    def __str__(self) -> str:
        return f"{self.label} raised {self.error}"


def raised(error: protocol.Error) -> str:
    """An error as Python prints it, its class before its message."""
    if error.name and not error.message.startswith(error.name):
        return f"{error.name}: {error.message}"
    return error.message


def failed_cells(
    cells: Iterable[protocol.Cell],
    executions: Mapping[protocol.CellId, protocol.Execution],
) -> tuple[FailedCell, ...]:
    """Those of `cells`, in their order, that failed, given the latest execution
    of each. A cell that did not run because of one of them is left out."""
    failed: list[FailedCell] = []
    for index, cell in enumerate(cells):
        execution = executions.get(cell.id)
        if (
            execution is not None
            and isinstance(execution.state, protocol.ExecutionCompleted)
            and isinstance(execution.state.outcome, protocol.ExecutionFailedOutcome)
        ):
            label = f"Cell {index}" if cell.name == "_" else f"Cell {cell.name!r}"
            failed.append(FailedCell(label, raised(execution.state.outcome.error)))
    return tuple(failed)
