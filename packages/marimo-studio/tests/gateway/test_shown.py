"""What a page shows while its cells run again."""

from __future__ import annotations

from collections.abc import Mapping

import msgspec
import pytest

from marimo_studio._gateway.protocol.disclosure import Results
from marimo_studio._gateway.protocol.shown import Answered, Call
from marimo_studio._host.grant import Grant
from marimo_studio._upstream.port import Frame

from ..rerun_support import SUPERSEDED
from .marimo_markup import control

PAGE = Grant.for_view(("controls",), cells=frozenset({"held"}))


def _frame(kind: str, record: Mapping[str, object]) -> Frame:
    return Frame.of(kind, msgspec.json.encode({kind: record}))


def _removed(kind: str, name: str) -> Frame:
    return Frame.of(f"{kind}.removed", msgspec.json.encode({"id": name}))


CELL = _frame("cell", {"id": "c", "name": "held"})


def _execution(
    name: str,
    second: int,
    status: str = "completed",
    outcome: Mapping[str, object] | None = None,
) -> Frame:
    record = {
        "id": name,
        "cell_id": "c",
        "created_at": f"2026-12-26T12:00:{second:02}Z",
        "state": {"status": status, "outcome": outcome or {}},
    }
    return _frame("execution", record)


def _output(execution: str, *controls: str) -> Frame:
    markup = "".join(control(name) for name in controls)
    media = {"mimetype": "text/html", "data": markup}
    record = {"id": f"o-{execution}", "execution_id": execution, "media": media}
    return _frame("output", record)


FIRST = (_execution("e1", 1), _output("e1", "c-0", "c-1"))
DROPS = (_removed("output", "o-e1"), _removed("execution", "e1"))
# marimo 0.26.0 drops a cell's result as its next run is queued. Later releases
# keep it until that run completes.
hosts = pytest.mark.parametrize(
    ("first", "last"), [(DROPS, ()), ((), DROPS[1:])], ids=["drops", "keeps"]
)


@hosts
def test_a_cell_shows_its_last_output_until_its_next_run_completes(
    first: tuple[Frame, ...], last: tuple[Frame, ...]
) -> None:
    answered = Answered()
    stream = Results((CELL, *FIRST), answered)

    running = _execution("e2", 2, "running")
    for frame in (*first, running):
        stream.observe(frame)

    # A read of the notebook made meanwhile holds no output of the cell.
    read = Results((CELL, running), answered)
    assert set(stream.shown(PAGE)) == set(read.shown(PAGE)) == {"c-0", "c-1"}

    for frame in (_output("e2", "c-0"), _execution("e2", 2), *last):
        stream.observe(frame)
    assert set(stream.shown(PAGE)) == {"c-0"}


def test_a_view_that_never_showed_a_cell_does_not_learn_what_it_held() -> None:
    Results((CELL, *FIRST), Answered())

    other = Results((CELL, _execution("e2", 2, "running")), Answered())

    assert other.shown(PAGE) == {}


def test_a_replay_of_an_earlier_run_leaves_the_later_one() -> None:
    answered = Answered()
    Results((CELL, _execution("e2", 2), _output("e2", "c-9")), answered)

    Results((CELL, *FIRST), answered)
    read = Results((CELL, _execution("e3", 3, "running")), answered)

    assert set(read.shown(PAGE)) == {"c-9"}


@hosts
def test_what_a_function_returned_lasts_as_long_as_its_control(
    first: tuple[Frame, ...], last: tuple[Frame, ...]
) -> None:
    answered = Answered()
    answered.call("k-1", Call("c-0", "load", "e1"))
    stream = Results((CELL, *FIRST), answered)
    answered.answer("k-1", {"html": control("c-5")})
    assert "c-5" in stream.shown(PAGE)

    running = _execution("e2", 2, "running")
    for frame in (*first, running):
        stream.observe(frame)
    assert "c-5" in stream.shown(PAGE)

    for frame in (_output("e2", "c-0"), _execution("e2", 2), *last):
        stream.observe(frame)
    assert set(stream.shown(PAGE)) == {"c-0"}


@hosts
def test_a_control_belongs_to_the_run_whose_output_the_page_shows(
    first: tuple[Frame, ...], last: tuple[Frame, ...]
) -> None:
    """A cell that runs again gives its controls the same ids."""
    stream = Results((CELL, *FIRST), Answered())
    owners = []
    for frame in (
        *first,
        _execution("e2", 2, "running"),
        _output("e2", "c-0"),
        _execution("e2", 2),
        *last,
    ):
        stream.observe(frame)
        owners.append(stream.shown(PAGE).get("c-0"))

    queued = len(first)
    assert owners[queued:] == ["e1", *["e2"] * (len(owners) - queued - 1)]


@hosts
def test_an_attempt_another_replaced_leaves_what_the_cell_shows(
    first: tuple[Frame, ...], last: tuple[Frame, ...]
) -> None:
    del last
    stream = Results((CELL, *FIRST), Answered())
    for frame in (
        *first,
        _execution("e2", 2, "queued"),
        _execution("e2", 2, outcome=SUPERSEDED),
        _removed("execution", "e2"),
        _execution("e3", 3, "running"),
    ):
        stream.observe(frame)

    assert set(stream.shown(PAGE)) == {"c-0", "c-1"}
