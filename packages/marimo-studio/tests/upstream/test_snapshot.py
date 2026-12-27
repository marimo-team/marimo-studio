"""What a snapshot taken during a rerun says of a cell."""

from __future__ import annotations

import itertools

import pytest

from marimo_studio._upstream.port import Frame, Snapshot

from ..rerun_support import execution, record

CELL = record(
    "cell",
    id="c",
    name="chart",
    code="1 / 0",
    code_fingerprint="fp",
    config={
        "column": None,
        "disabled": False,
        "hide_code": False,
        "expand_output": False,
    },
    etag="etag",
    notebook_id="nb",
    version=1,
)
RAISED = {
    "kind": "failed",
    "error": {
        "kind": "exception",
        "name": "ZeroDivisionError",
        "message": "division by zero",
        "traceback": None,
        "source": "marimo",
        "severity": "error",
        "range": None,
        "related": [],
    },
}


@pytest.mark.parametrize(
    ("first", "second", "failed"),
    [
        (execution("e1", 1, outcome=RAISED), execution("e2", 2, "running"), []),
        (execution("e1", 1, outcome=RAISED), execution("e2", 2), []),
        (
            execution("e1", 1),
            execution("e2", 2, outcome=RAISED),
            ["Cell 'chart' raised ZeroDivisionError: division by zero"],
        ),
    ],
)
def test_a_cell_failed_when_its_latest_execution_did_in_any_order(
    first: Frame, second: Frame, failed: list[str]
) -> None:
    for frames in itertools.permutations((first, second)):
        snapshot = Snapshot((CELL, *frames), "cursor")

        assert [str(cell) for cell in snapshot.failed] == failed
