"""Which of a cell's executions counts, in every order a host may name them."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from hypothesis import given
from hypothesis import strategies as st

from marimo_studio._host.executions import latest_executions
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame

from ..rerun_support import SUPERSEDED, execution


def _read(*frames: Frame) -> list[protocol.Execution]:
    return [frame.decode(protocol.ExecutionMessage).execution for frame in frames]


FIRST, WAITING, SKIPPED, RUNNING, NEXT, SCRATCH = _read(
    execution("e1", 1),
    execution("e2", 2, "queued"),
    execution("e2", 2, outcome=SUPERSEDED),
    execution("e3", 3, "running"),
    execution("e3", 3),
    execution("scratch", 9, cell=None),
)


@pytest.mark.parametrize(
    ("held", "latest"),
    [
        ((FIRST,), "e1"),
        ((FIRST, WAITING), "e2"),
        ((FIRST, SKIPPED), "e1"),
        ((FIRST, RUNNING), "e3"),
        ((FIRST, NEXT), "e3"),
        ((SKIPPED,), None),
        ((SCRATCH,), None),
    ],
)
@given(data=st.data())
def test_a_cell_goes_by_its_unfinished_or_newest_execution_in_any_order(
    held: Sequence[protocol.Execution], latest: str | None, data: st.DataObject
) -> None:
    order = data.draw(st.permutations([*held, SCRATCH]))

    found = latest_executions(order).get(protocol.CellId("c"))

    assert (None if found is None else found.id) == latest


def test_of_two_executions_without_a_time_the_one_named_last_is_latest() -> None:
    first, second = _read(execution("a", None), execution("b", None))

    assert latest_executions([first, second])[protocol.CellId("c")] is second
