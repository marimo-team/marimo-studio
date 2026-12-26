"""What the gateway sends a client in place of each frame and answer.

The grant of `ONE` shows the cell `shown`, without `code`. The property tests
beside this module cover which results reach a client for every grant.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

import msgspec
import pytest

from marimo_studio._gateway.protocol.disclosure import (
    ANSWERS,
    Results,
    disclose,
    disclose_answer,
)
from marimo_studio._gateway.protocol.grants import STREAMS
from marimo_studio._host import operations
from marimo_studio._host.grant import GRANTED_BY, WHOLE, Grant
from marimo_studio._host.operations import Operation
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame

ONE = Grant.for_view(("run", "controls", "values"), cells=frozenset({"shown"}))
SECRET = "key = 'secret'"
NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
DIAGNOSED = {"c-shown": {"defs": ["key"], "diagnostics": [{"message": SECRET}]}}
SKIPPED = {"kind": "skipped", "reason": "upstream-failed", "message": SECRET}


def _frame(kind: str, record: object) -> Frame:
    return Frame.of(kind, json.dumps({kind: record}).encode(), "c-1")


def _results() -> Results:
    return Results(
        _frame(kind, record)
        for kind, record in (
            ("cell", {"id": "c-shown", "name": "shown"}),
            ("cell", {"id": "c-hidden", "name": "hidden"}),
        )
    )


@pytest.mark.parametrize(
    ("kind", "record", "cut"),
    [
        ("project", {"id": "p", "root": "/work"}, {"root": None}),
        ("notebook", {"id": "n", "path": "a.py"}, {"path": None}),
        ("cell", {"id": "c", "name": "shown", "code": SECRET}, {"code": None}),
        ("run", {"id": "r", "origin": {"kind": "runtime"}}, {}),
        ("run", {"id": "r", "origin": {"kind": "code", "code": SECRET}}, None),
        ("run", {"id": "r", "origin": {"kind": "debugger"}}, None),
        (
            "analysis",
            {"cells": DIAGNOSED},
            {"cells": {"c-shown": {"defs": ["key"], "diagnostics": []}}},
        ),
        (
            "execution",
            {"id": "e", "cell_id": "c-hidden", "state": {"outcome": SKIPPED}},
            {"state": {"outcome": {**SKIPPED, "message": "", "related": []}}},
        ),
        ("custom", {"type": "studio.widget-message", "data": {}}, None),
        ("custom", {"type": "marimo.pair.agent-message", "data": SECRET}, None),
        ("marimo.configuration", {"theme": "dark"}, None),
        ("marimo.breakpoints", {"c-hidden": [1]}, None),
    ],
)
def test_a_narrowed_client_receives_each_frame_cut_or_not_at_all(
    kind: str, record: dict[str, Any], cut: dict[str, Any] | None
) -> None:
    frame = _frame(kind, record)

    sent = disclose(frame, ONE, _results())

    assert disclose(frame, Grant(WHOLE), _results()) is frame
    if cut is None:
        assert sent is None
    else:
        assert sent is not None
        assert (sent.event, sent.id) == (kind, "c-1")
        assert json.loads(sent.data) == {kind: {**record, **cut}}


CELL = protocol.Cell(
    code=SECRET,
    code_fingerprint=protocol.CodeFingerprint("f"),
    config=protocol.CellConfig(
        column=None, disabled=False, expand_output=False, hide_code=False
    ),
    etag=protocol.Etag("e"),
    id=protocol.CellId("c-hidden"),
    name="hidden",
    notebook_id=protocol.NotebookId("n"),
    version=1,
)
STALE = protocol.PreconditionFailedProblem(
    cell=CELL,
    document=protocol.Document(
        app_config={"css_file": SECRET},
        app_config_etag=protocol.Etag("a"),
        etag=protocol.Etag("d"),
        notebook_id=protocol.NotebookId("n"),
        order=(CELL.id,),
        order_etag=protocol.Etag("o"),
        saved_etag=None,
        version=1,
    ),
    index=0,
    detail="Cell c-hidden has changed since it was read.",
)
PLAIN = msgspec.structs.replace(STALE.document, app_config={})
RUN = protocol.Run(
    created_at=NOW,
    id=protocol.RunId("run-1"),
    notebook_id=protocol.NotebookId("n"),
    origin=protocol.RunCellsOrigin(cell_ids=(CELL.id,)),
    runtime_id=protocol.RuntimeId("rt"),
    state=protocol.RunQueued(),
)
SCRATCH = msgspec.structs.replace(RUN, origin=protocol.RunCodeOrigin(code=SECRET))
RUNTIME = protocol.Runtime(
    created_at=NOW,
    id=protocol.RuntimeId("rt"),
    marimo_version="0.26.0",
    notebook_id=protocol.NotebookId("n"),
    state=protocol.RuntimeReady(),
)


def ended(message: str | None) -> protocol.Runtime:
    outcome = protocol.RuntimeFailedOutcome(message=message)
    state = protocol.RuntimeEnded(ended_at=NOW, outcome=outcome)
    return msgspec.structs.replace(RUNTIME, state=state)


INPUT = protocol.Input(
    execution_id=protocol.ExecutionId("e"),
    id=protocol.ItemId("i"),
    password=False,
    prompt=SECRET,
    seq=0,
    status="answered",
)
CONFLICT = protocol.ConflictProblem(detail="the runtime is starting.")


@pytest.mark.parametrize(
    ("operation", "status", "answer", "sent"),
    [
        (
            operations.RUNTIME_RUN,
            412,
            STALE,
            msgspec.structs.replace(
                STALE, cell=msgspec.structs.replace(CELL, code=None), document=PLAIN
            ),
        ),
        (operations.RUNTIME_RUN, 202, RUN, RUN),
        (operations.RUNTIME_START, 200, RUNTIME, RUNTIME),
        (operations.RUNTIME_START, 200, ended(SECRET), ended(None)),
        (operations.RUNTIME_INTERRUPT, 202, RUNTIME, RUNTIME),
        (operations.RUNTIME_INTERRUPT, 409, CONFLICT, CONFLICT),
        (
            operations.RUNTIME_CANCEL,
            202,
            SCRATCH,
            msgspec.structs.replace(SCRATCH, origin=protocol.RunCodeOrigin(code="")),
        ),
        (
            operations.INPUT_REPLY,
            200,
            INPUT,
            msgspec.structs.replace(INPUT, prompt=""),
        ),
    ],
)
def test_an_answer_is_cut_to_the_grant(
    operation: Operation, status: int, answer: msgspec.Struct, sent: msgspec.Struct
) -> None:
    body = msgspec.json.encode(answer)

    assert disclose_answer(operation, status, body, ONE) == sent


def test_a_stale_run_carries_its_cell_s_source_with_code() -> None:
    body = msgspec.json.encode(STALE)

    sent = disclose_answer(operations.RUNTIME_RUN, 412, body, replace(ONE, code=True))

    assert sent == msgspec.structs.replace(STALE, document=PLAIN)


@pytest.mark.parametrize(
    ("operation", "status", "body", "sent"),
    [
        (operations.RUNTIME_RUN, 202, msgspec.json.encode(CELL), 500),
        (operations.NOTEBOOK_SAVE, 200, msgspec.json.encode(CELL), 500),
        (operations.RUNTIME_RUN, 204, b"", 500),
        (operations.RUNTIME_RUN, 302, SECRET.encode(), 500),
        (operations.RUNTIME_RUN, 200, b"\xff\x00", 500),
        (operations.RUNTIME_RUN, 502, f"<p>{SECRET}</p>".encode(), 502),
        (
            operations.RUNTIME_RUN,
            409,
            json.dumps(
                {"type": "urn:x:busy", "title": "Busy", "status": 409, "detail": SECRET}
            ).encode(),
            409,
        ),
    ],
)
def test_an_answer_studio_does_not_know_is_withheld(
    operation: Operation, status: int, body: bytes, sent: int
) -> None:
    encoded = msgspec.json.encode(disclose_answer(operation, status, body, ONE))

    assert json.loads(encoded)["status"] == sent
    assert b"secret" not in encoded


def test_a_member_the_protocol_does_not_define_is_left_out() -> None:
    body = json.dumps({**msgspec.to_builtins(RUN), "source": SECRET}).encode()

    assert disclose_answer(operations.RUNTIME_RUN, 202, body, ONE) == RUN


def test_every_operation_a_narrowed_view_forwards_has_an_answer() -> None:
    words = [granted for granted in GRANTED_BY.values() if granted.isdisjoint(WHOLE)]
    forwarded = {
        operation
        for operation in frozenset().union(*words) - STREAMS
        if not operation.startswith("studio.")
    }

    assert forwarded == set(ANSWERS)
