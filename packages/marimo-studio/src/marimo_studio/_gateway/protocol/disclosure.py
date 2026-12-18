"""Rewrite the frames of a stream to what a client's grant shows.

A grant that holds an operation of `WHOLE` sees every frame as the host sent
it. Any other grant sees the notebook's shape, its cells, document, runtime,
runs, executions, and variables with their ids, names, etags, fingerprints,
versions, and revisions, which a page needs to place results and compute
their freshness. Content reaches it only as the grant names it:

- A `cell` carries its source only with `Grant.code`. Otherwise `code` is
  null, which the host protocol defines as withheld source: etags,
  fingerprints, and versions stay the host's.
- An `output`, `console`, or `input` reaches the client only for an
  execution of a cell `Grant.shows`. Without `Grant.code`, a console
  traceback, which quotes source lines and file paths, is dropped.
- A failed or skipped execution of a cell the grant does not show keeps its
  error's kind, name, and severity, with an empty message and no traceback,
  range, or related cells. A shown cell's error keeps its message, and its
  traceback only with `Grant.code`.
- A scratch run, one whose origin is code, is dropped with its executions
  and their items.
- A `variable` carries no `preview` or `type`. Values reach a client through
  `studio.value.read` under its grant.
- An `analysis` carries no diagnostics without `Grant.code`, since they
  describe the source.
- A `project` carries no `root`, a `notebook` no `path`, and a `document` no
  `app_config`, which names files beside the notebook. No page reads them.
- A failed run or runtime carries no message. It names no cell the grant could
  show, and can quote a path or a command.

Each rewrite replaces members in place and keeps every other member's bytes,
so a frame keeps its cursor and the stream keeps its order. Removals carry
ids alone and pass through.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import msgspec

from marimo_studio._host.grant import Grant
from marimo_studio._upstream.port import Frame

TRACEBACK = "application/vnd.marimo+traceback"
"""The media type of the traceback marimo writes to a failing cell's console."""

SEEDED = ("cell", "execution")
"""The kinds a `Results` reads before its stream starts."""

_ITEMS = frozenset({"output", "console", "input"})
_NULL = msgspec.Raw(b"null")


class Results:
    """The cells and executions one relayed notebook stream has seen.

    A grant shows results by cell name, and an item names only its execution,
    so the relay learns each execution's cell and each cell's name from the
    stream. A read of the notebook's cells and executions seeds it before the
    stream starts, because a stream resumed from a cursor replays items whose
    execution came before the cursor. An item whose execution it has not seen
    is dropped. `reset` clears it, and the relay seeds it again.
    """

    def __init__(self, frames: Iterable[Frame] = ()) -> None:
        self._names: dict[str, str] = {}
        self._cells: dict[str, str | None] = {}
        for frame in frames:
            self.observe(frame)

    def observe(self, frame: Frame) -> None:
        """Learn from one frame of the stream."""
        try:
            if frame.event == "reset":
                self._names.clear()
                self._cells.clear()
            elif frame.event == "cell":
                cell = frame.decode(_CellMessage).cell
                self._names[cell.id] = cell.name
            elif frame.event == "execution":
                execution = frame.decode(_ExecutionMessage).execution
                self._cells[execution.id] = execution.cell_id
            elif frame.event == "execution.removed":
                self._cells.pop(frame.decode(_Id).id, None)
            elif frame.event == "cell.removed":
                self._names.pop(frame.decode(_Id).id, None)
        except msgspec.DecodeError:
            return

    def of_cell(self, execution: str) -> bool:
        """Whether `execution` is a cell's execution this stream has seen."""
        return self._cells.get(execution) is not None

    def name(self, execution: str) -> str | None:
        """The name of the cell `execution` evaluates, or None for a scratch
        execution or a cell this stream has not named."""
        cell = self._cells.get(execution)
        return None if cell is None else self._names.get(cell)


def disclose(frame: Frame, grant: Grant, results: Results | None) -> Frame | None:
    """The frame a client with `grant` receives in place of `frame`, or None
    to drop it. `results` follows a notebook stream and is None on the
    catalog stream."""
    if grant.whole:
        return frame
    if results is not None:
        results.observe(frame)
    try:
        return _disclosed(frame, grant, results)
    except (msgspec.DecodeError, KeyError, TypeError):
        return None


def _disclosed(frame: Frame, grant: Grant, results: Results | None) -> Frame | None:
    event = frame.event
    if event == "project":
        return _rewritten(frame, {"root": lambda _: None})
    if event == "notebook":
        return _rewritten(frame, {"path": lambda _: None})
    if event == "cell":
        return frame if grant.code else _rewritten(frame, {"code": lambda _: None})
    if event == "document":
        return _rewritten(frame, {"app_config": lambda _: {}})
    if event == "runtime":
        return _rewritten(frame, {"state": _unexplained})
    if event == "run":
        run = frame.decode(_RunMessage).run
        if run.origin.kind == "code":
            return None
        return _rewritten(frame, {"state": _unexplained})
    if event == "variable":
        return _rewritten(frame, {"preview": lambda _: None, "type": lambda _: None})
    if event == "analysis":
        return frame if grant.code else _rewritten(frame, {"cells": _undiagnosed})
    if results is None:
        return frame
    if event == "execution":
        execution = frame.decode(_ExecutionMessage).execution
        if execution.cell_id is None:
            return None
        shown = grant.shows(results.name(execution.id))
        if shown and grant.code:
            return frame
        return _rewritten(frame, {"state": lambda state: _state(state, shown)})
    if event in _ITEMS:
        item = frame.decode(_ItemMessage[event])
        record = getattr(item, event)
        if not results.of_cell(record.execution_id) or not grant.shows(
            results.name(record.execution_id)
        ):
            return None
        if event == "console" and not grant.code and _is_traceback(record.content):
            return None
    return frame


def _rewritten(frame: Frame, members: dict[str, Callable[[Any], Any]]) -> Frame:
    """`frame` with each named member of its record replaced by what its
    function returns for the member's value. A member the record lacks stays
    absent, and every other member keeps its bytes."""
    message = msgspec.json.decode(frame.data, type=dict[str, msgspec.Raw])
    record = msgspec.json.decode(message[frame.event], type=dict[str, msgspec.Raw])
    for name, change in members.items():
        if name not in record:
            continue
        value = change(msgspec.json.decode(record[name]))
        record[name] = (
            _NULL if value is None else msgspec.Raw(msgspec.json.encode(value))
        )
    message[frame.event] = msgspec.Raw(msgspec.json.encode(record))
    return Frame.of(frame.event, msgspec.json.encode(message), frame.id)


def _state(state: dict[str, Any], shown: bool) -> dict[str, Any]:
    """An execution's state with its outcome's error text cut to what the
    grant shows: a shown cell keeps its message, and no traceback."""
    outcome = state.get("outcome")
    if not isinstance(outcome, dict):
        return state
    if outcome.get("kind") == "failed" and isinstance(outcome.get("error"), dict):
        error = {**outcome["error"], "traceback": None}
        if not shown:
            error.update(message="", range=None, related=[])
        return {**state, "outcome": {**outcome, "error": error}}
    if outcome.get("kind") == "skipped" and not shown:
        return {**state, "outcome": {**outcome, "message": "", "related": []}}
    return state


def _unexplained(state: dict[str, Any]) -> dict[str, Any]:
    """A run's or a runtime's state without the message of its failure."""
    outcome = state.get("outcome")
    if not isinstance(outcome, dict) or outcome.get("kind") != "failed":
        return state
    return {**state, "outcome": {**outcome, "message": None}}


def _undiagnosed(cells: dict[str, Any]) -> dict[str, Any]:
    return {
        cell: {**analysis, "diagnostics": []}
        if isinstance(analysis, dict)
        else analysis
        for cell, analysis in cells.items()
    }


def _is_traceback(content: _Content) -> bool:
    return content.media is not None and content.media.mimetype == TRACEBACK


class _Id(msgspec.Struct):
    id: str


class _Cell(msgspec.Struct):
    id: str
    name: str


class _CellMessage(msgspec.Struct):
    cell: _Cell


class _Execution(msgspec.Struct):
    id: str
    cell_id: str | None


class _ExecutionMessage(msgspec.Struct):
    execution: _Execution


class _Origin(msgspec.Struct):
    kind: str


class _Run(msgspec.Struct):
    origin: _Origin


class _RunMessage(msgspec.Struct):
    run: _Run


class _Media(msgspec.Struct):
    mimetype: str


class _Content(msgspec.Struct):
    media: _Media | None = None


class _Output(msgspec.Struct):
    execution_id: str


class _Console(msgspec.Struct):
    execution_id: str
    content: _Content


class _OutputMessage(msgspec.Struct):
    output: _Output


class _ConsoleMessage(msgspec.Struct):
    console: _Console


class _InputMessage(msgspec.Struct):
    input: _Output


_ItemMessage: dict[str, type[_OutputMessage | _ConsoleMessage | _InputMessage]] = {
    "output": _OutputMessage,
    "console": _ConsoleMessage,
    "input": _InputMessage,
}
