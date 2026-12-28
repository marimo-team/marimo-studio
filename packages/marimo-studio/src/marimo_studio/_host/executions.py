"""Which of a cell's executions a reader of the notebook goes by.

A host may keep a cell's completed execution, with its output, until the next
one completes, so two executions of a cell can be present, in any order.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone

from marimo_studio._protocol import protocol

SUPERSEDED = "superseded"
"""Why a host skips an attempt that another one replaces before it starts. The
attempt never becomes its cell's result."""

_NEVER = datetime.min.replace(tzinfo=timezone.utc)


def latest_executions(
    executions: Iterable[protocol.Execution],
) -> dict[protocol.CellId, protocol.Execution]:
    """The latest execution of each cell: the one not yet completed when there
    is one, otherwise the most recently created. Of two created at the same
    time, it is the later one of `executions`."""
    latest: dict[protocol.CellId, protocol.Execution] = {}
    for execution in executions:
        if execution.cell_id is None or _superseded(execution):
            continue
        held = latest.get(execution.cell_id)
        if held is None or _order(execution) >= _order(held):
            latest[execution.cell_id] = execution
    return latest


def _superseded(execution: protocol.Execution) -> bool:
    state = execution.state
    return (
        isinstance(state, protocol.ExecutionCompleted)
        and isinstance(state.outcome, protocol.ExecutionSkippedOutcome)
        and state.outcome.reason == SUPERSEDED
    )


def _order(execution: protocol.Execution) -> tuple[bool, datetime]:
    pending = not isinstance(execution.state, protocol.ExecutionCompleted)
    return pending, execution.created_at or _NEVER
