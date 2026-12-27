"""Decide what a client's grant shows of everything the host sends it.

A grant that holds an operation of `WHOLE` sees every frame and answer as the
host sent it. Any other grant sees the notebook's shape, its cells, document,
runtime, runs, executions, and variables with their ids, names, etags,
fingerprints, versions, and revisions, which a page needs to place results
and compute their freshness. `disclose` names the event kinds it receives and
drops every other kind. Content reaches it only as the grant names it:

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
- A `custom` event carries what its producer defines, so only a widget
  message reaches the client, and only one about a control or widget model
  the page shows, as `Results.widgets` names them, or about the removal of a
  shown cell's controls. A function call's result reaches the clients of the
  surface that made the call.
- A `project` carries no `root`, a `notebook` no `path`, and a `document` no
  `app_config`, which names files beside the notebook. No page reads them.
- A failed run or runtime carries no message. It names no cell the grant could
  show, and can quote a path or a command.

Each rewrite replaces members in place and keeps every other member's bytes,
so a frame keeps its cursor and the stream keeps its order. Removals carry
ids alone and pass through.

`disclose_answer` applies the same rule to the host's answer to a request. It
reads the answer as the record or problem the operation answers with and
keeps the members this protocol version defines. A cell in a problem
carries its source only with `Grant.code`. A client can name a run or an
input that its stream left out, so an answered run carries no scratch code
and an answered input no prompt.

A page's own runtime cuts what it shows to the same grant on every host, in
`packages/presentation/src/Grant.ts`. This module is the boundary that holds
for a page that bypasses the runtime.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, TypeAlias

import msgspec

from marimo_studio._gateway.protocol.shown import Answered, Mounted
from marimo_studio._host import operations
from marimo_studio._host.errors import Problem
from marimo_studio._host.executions import SUPERSEDED
from marimo_studio._host.grant import Grant
from marimo_studio._host.operations import Operation
from marimo_studio._host.rendered import Widgets, widgets_of
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame

WIDGET_MESSAGE = "studio.widget-message"
"""The `type` of the `custom` events that carry widget messages."""

TRACEBACK = "application/vnd.marimo+traceback"
"""The media type of the traceback marimo writes to a failing cell's console."""

SEEDED = ("cell", "execution", "output", "console", "variable")
"""The kinds a `Results` reads before its stream starts."""

Answer: TypeAlias = protocol.Runtime | protocol.Run | protocol.Input

ANSWERS: Mapping[Operation, type[Answer]] = MappingProxyType(
    {
        operations.RUNTIME_START: protocol.Runtime,
        operations.RUNTIME_INTERRUPT: protocol.Runtime,
        operations.RUNTIME_RUN: protocol.Run,
        operations.RUNTIME_CANCEL: protocol.Run,
        operations.INPUT_REPLY: protocol.Input,
    }
)
"""The record that answers each operation the gateway forwards for a grant
that is not whole."""

_UNCHANGED = frozenset(
    {
        "ready",
        "reset",
        "host",
        "attachment",
        "project.removed",
        "notebook.removed",
        "runtime.removed",
        "attachment.removed",
        "cell.removed",
        "run.removed",
        "execution.removed",
        "output.removed",
        "console.removed",
        "variable.removed",
    }
)
"""The kinds every client receives as the relay passes them. Hosts of marimo
0.26.0 send `output.removed`, which later protocols leave out. The page's
notebook state reads it, and the record here waits for `execution.removed`."""

_ITEMS = frozenset({"output", "console", "input"})
_NOTEBOOK_RUNS = frozenset({"cells", "runtime"})
_NULL = msgspec.Raw(b"null")
_UNDATED = datetime.min.replace(tzinfo=timezone.utc)
"""When an execution whose host does not say so was created."""


class Results:
    """The cells and executions one relayed notebook stream has seen.

    A grant shows results by cell name, and an item names only its execution,
    so the relay learns each execution's cell and each cell's name from the
    stream, and which controls and widget models each output and console item
    renders. An item's next record replaces what it renders. A read of the
    `SEEDED` kinds seeds it before the stream starts, because a stream resumed
    from a cursor replays items whose execution came before the cursor. `reset`
    clears it, and the relay seeds it again.

    A host may send an item before its execution, and an execution before its
    cell. `disclose` withholds what such a frame shows and sets `unplaced`, and
    the relay seeds the record again and decides anew.

    `answered` holds the widgets that answers to the same surface's requests
    showed. A value there counts while the execution that was read still binds
    its variable, because a cell that runs again gives its next controls the
    same ids.
    """

    def __init__(
        self, frames: Iterable[Frame] = (), answered: Answered | None = None
    ) -> None:
        self.unplaced = False
        self._names: dict[str, str | None] = {}
        self._cells: dict[str, str | None] = {}
        self._completed: dict[str, datetime | None] = {}
        self._items: dict[str, Mounted] = {}
        self._bound: dict[str, str] = {}
        self._answered = Answered() if answered is None else answered
        for frame in frames:
            self.observe(frame)

    def observe(self, frame: Frame) -> None:
        """Learn from one frame of the stream."""
        try:
            if frame.event == "reset":
                self._names.clear()
                self._cells.clear()
                self._completed.clear()
                self._items.clear()
                self._bound.clear()
            elif frame.event == "cell":
                cell = frame.decode(_CellMessage).cell
                self._names[cell.id] = cell.name
            elif frame.event == "execution":
                execution = frame.decode(_ExecutionMessage).execution
                self._cells[execution.id] = execution.cell_id
                self._completed[execution.id] = (
                    execution.created_at or _UNDATED
                    if execution.state.status == "completed"
                    else None
                )
                # A superseded attempt leaves its cell's result as it was.
                if execution.state.outcome.reason != SUPERSEDED:
                    self._render(execution.id)
            elif frame.event == "output":
                output = frame.decode(_RenderingMessage).output
                self._mount(output.id, output.execution_id, output.media)
            elif frame.event == "console":
                console = frame.decode(_PrintingMessage).console
                self._mount(console.id, console.execution_id, console.content.media)
            elif frame.event == "console.removed":
                self._items.pop(frame.decode(_Id).id, None)
            elif frame.event == "variable":
                variable = frame.decode(_VariableMessage).variable
                self._bound[variable.id] = variable.execution_id
            elif frame.event == "variable.removed":
                self._bound.pop(frame.decode(_Id).id, None)
            elif frame.event == "execution.removed":
                removed = frame.decode(_Id).id
                self._cells.pop(removed, None)
                self._completed.pop(removed, None)
                self._items = {
                    item: mounted
                    for item, mounted in self._items.items()
                    if mounted.execution_id != removed
                }
            elif frame.event == "custom":
                self._hear(frame)
            elif frame.event == "cell.removed":
                self._names[frame.decode(_Id).id] = None
        except msgspec.DecodeError:
            return

    def _mount(self, item: str, execution: str, media: _Text | None) -> None:
        """Record what the item `item` now renders."""
        widgets = Widgets() if media is None else widgets_of(media.mimetype, media.data)
        if widgets == Widgets():
            self._items.pop(item, None)
        else:
            self._items[item] = Mounted(execution, widgets)
        self._render(execution)

    def _render(self, execution: str) -> None:
        """Keep what a completed cell execution shows, for its cell's next run."""
        cell, created = self._cells.get(execution), self._completed.get(execution)
        if cell is not None and created is not None:
            widgets = Widgets.all(
                mounted.widgets
                for mounted in self._items.values()
                if mounted.execution_id == execution
            )
            self._answered.render(cell, created, Mounted(execution, widgets))

    def _hear(self, frame: Frame) -> None:
        """Follow the models that a model's messages name."""
        if frame.decode(_CustomMessage).custom.type != WIDGET_MESSAGE:
            return
        notification = frame.decode(_WidgetMessage).custom.data.message
        message = notification.message
        if notification.function_call_id is not None:
            self._answered.answer(
                notification.function_call_id, notification.return_value
            )
        if notification.model_id is not None and isinstance(message, dict):
            method = str(message.get("method"))
            self._answered.hear(notification.model_id, method, message)

    def places(self, frame: Frame) -> bool:
        """Whether the record knows the cell of the result in `frame`, or knows
        that it has none."""
        if frame.event == "execution":
            cell = frame.decode(_ExecutionMessage).execution.cell_id
        elif frame.event in _ITEMS:
            execution = _owner(frame)
            if execution not in self._cells:
                return False
            cell = self._cells[execution]
        else:
            return True
        return cell is None or cell in self._names

    def place(self, frame: Frame) -> None:
        """Take the result in `frame` for one of no cell, unless the record
        knows its cell, because the notebook no longer holds it."""
        if frame.event in _ITEMS:
            cell = self._cells.setdefault(_owner(frame), None)
        else:
            cell = frame.decode(_ExecutionMessage).execution.cell_id
        if cell is not None:
            self._names.setdefault(cell, None)

    def of_cell(self, execution: str) -> bool:
        """Whether `execution` is a cell's execution this stream has seen."""
        return self._cells.get(execution) is not None

    def name(self, execution: str) -> str | None:
        """The name of the cell `execution` evaluates, or None for a scratch
        execution or a cell this stream has not named."""
        cell = self._cells.get(execution)
        return None if cell is None else self._names.get(cell)

    def cell_name(self, cell: str) -> str | None:
        """The name of the cell with id `cell`, or None for one this stream
        has not named."""
        return self._names.get(cell)

    def called(self, key: str | None) -> bool:
        """Whether the surface made the function call under `key`."""
        return key in self._answered.calls

    def shown(self, grant: Grant) -> dict[str, str]:
        """The controls a page with `grant` shows, each by the execution that
        shows it: those its cells render, those in the values it reads, and
        those a function of one of them returned."""
        controls = {
            control: mounted.execution_id
            for mounted in self._mounted(grant)
            for control in mounted.widgets.controls
        }
        while found := {
            control: mounted.execution_id
            for mounted in self._returned(controls)
            for control in mounted.widgets.controls
            if control not in controls
        }:
            controls |= found
        return controls

    def widgets(self, grant: Grant) -> Widgets:
        """The controls and widget models a page with `grant` shows. The models
        are those beside its controls and those of a Lens dock it may read,
        each with the models inside it."""
        controls = self.shown(grant)
        models = {
            model
            for mounted in (*self._mounted(grant), *self._returned(controls))
            for model in mounted.widgets.models
        }
        if grant.allows(operations.LENS_READ):
            models |= self._answered.lens
        return Widgets(frozenset(controls), self._answered.within(models))

    def _mounted(self, grant: Grant) -> list[Mounted]:
        """What the page's cells and values show. A cell that runs again gives
        its controls the same ids, so what its unfinished execution shows comes
        after what its result does."""
        rerunning = {
            cell
            for execution, cell in self._cells.items()
            if cell is not None
            and self._completed.get(execution) is None
            and grant.shows(self._names.get(cell))
        }
        cells = [
            self._answered.rendered[cell][1]
            for cell in rerunning & self._answered.rendered.keys()
        ]
        cells.extend(
            sorted(
                (
                    mounted
                    for mounted in self._items.values()
                    if self.of_cell(mounted.execution_id)
                    and grant.shows(self.name(mounted.execution_id))
                ),
                key=lambda shown: self._completed.get(shown.execution_id) is None,
            )
        )
        values = [
            mounted
            for name, (variable, mounted) in self._answered.values.items()
            if self._bound.get(variable) == mounted.execution_id
            and grant.allows(operations.VALUE_READ)
            and grant.values.resolve(name) is not None
        ]
        return cells + values

    def _returned(self, controls: Mapping[str, str]) -> list[Mounted]:
        """What functions of `controls` returned, while the execution that
        showed the control when the page called one still shows it."""
        return [
            mounted
            for (control, _name), mounted in self._answered.returned.items()
            if controls.get(control) == mounted.execution_id
        ]


def disclose(frame: Frame, grant: Grant, results: Results | None) -> Frame | None:
    """The frame a client with `grant` receives in place of `frame`, or None
    to drop it. `results` follows a notebook stream and is None on the
    catalog stream."""
    if grant.whole:
        return frame
    try:
        if results is not None:
            results.observe(frame)
            results.unplaced = not results.places(frame)
        return _disclosed(frame, grant, results)
    except (msgspec.DecodeError, KeyError, TypeError):
        return None


def disclose_answer(
    operation: Operation, status: int, body: bytes, grant: Grant
) -> Answer | Problem:
    """What a client with `grant`, which is not whole, receives for the
    host's answer to `operation`. An answer that is not one the operation
    gives becomes a problem that carries none of its body."""
    if status >= 400:
        return _problem(status, body, grant)
    record = ANSWERS.get(operation)
    try:
        if record is None or not 200 <= status < 300:
            raise msgspec.DecodeError
        answer = msgspec.json.decode(body, type=record)
    except msgspec.DecodeError:
        return protocol.InternalProblem(
            detail="The host gave an answer this view cannot receive"
        )
    if isinstance(answer, protocol.Input):
        return msgspec.structs.replace(answer, prompt="")
    if isinstance(answer, protocol.Run) and isinstance(
        answer.origin, protocol.RunCodeOrigin
    ):
        answer = msgspec.structs.replace(answer, origin=protocol.RunCodeOrigin(code=""))
    outcome = getattr(answer.state, "outcome", None)
    if isinstance(outcome, (protocol.RunFailedOutcome, protocol.RuntimeFailedOutcome)):
        silent = msgspec.structs.replace(outcome, message=None)
        state = msgspec.structs.replace(answer.state, outcome=silent)
        answer = msgspec.structs.replace(answer, state=state)
    return answer


def _problem(status: int, body: bytes, grant: Grant) -> Problem:
    """The host's problem. One of a type this protocol version does not
    define keeps its type and title alone, and any other body its status."""
    try:
        problem = msgspec.json.decode(body, type=protocol.Problem)
    except msgspec.DecodeError:
        try:
            unknown = msgspec.json.decode(body, type=protocol.UnknownProblem)
        except msgspec.DecodeError:
            unknown = protocol.UnknownProblem(
                status=status, title="The host refused the request", type="about:blank"
            )
        return protocol.UnknownProblem(
            status=status, title=unknown.title, type=unknown.type
        )
    if isinstance(problem, protocol.PreconditionFailedProblem):
        cell = problem.cell
        if cell is not None and not grant.code:
            cell = msgspec.structs.replace(cell, code=None)
        document = msgspec.structs.replace(problem.document, app_config={})
        return msgspec.structs.replace(problem, cell=cell, document=document)
    return problem


def _disclosed(frame: Frame, grant: Grant, results: Results | None) -> Frame | None:
    event = frame.event
    if event in _UNCHANGED:
        return frame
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
        if run.origin.kind not in _NOTEBOOK_RUNS:
            return None
        return _rewritten(frame, {"state": _unexplained})
    if event == "variable":
        return _rewritten(frame, {"preview": lambda _: None, "type": lambda _: None})
    if event == "analysis":
        return frame if grant.code else _rewritten(frame, {"cells": _undiagnosed})
    if results is None:
        return None
    if event == "custom":
        return frame if _widget_message_shown(frame, grant, results) else None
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
    return None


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


def _widget_message_shown(frame: Frame, grant: Grant, results: Results) -> bool:
    """Whether a client with `grant`, which is not whole, receives a `custom`
    event."""
    if frame.decode(_CustomMessage).custom.type != WIDGET_MESSAGE:
        return False
    notification = frame.decode(_WidgetMessage).custom.data.message
    if notification.op == "function-call-result":
        return results.called(notification.function_call_id)
    if notification.op == "remove-ui-elements":
        return notification.cell_id is not None and grant.shows(
            results.cell_name(notification.cell_id)
        )
    widgets = results.widgets(grant)
    return (
        notification.ui_element in widgets.controls
        or notification.model_id in widgets.models
    )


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


def _owner(frame: Frame) -> str:
    """The execution of the item in `frame`."""
    message = frame.decode(_ItemMessage[frame.event])
    return getattr(message, frame.event).execution_id


def _is_traceback(content: _Content) -> bool:
    return content.media is not None and content.media.mimetype == TRACEBACK


class _Id(msgspec.Struct):
    id: str


class _Cell(msgspec.Struct):
    id: str
    name: str


class _CellMessage(msgspec.Struct):
    cell: _Cell


class _Outcome(msgspec.Struct):
    reason: str = ""


class _Status(msgspec.Struct):
    status: str = ""
    outcome: _Outcome = msgspec.field(default_factory=_Outcome)


class _Execution(msgspec.Struct):
    id: str
    cell_id: str | None
    state: _Status = msgspec.field(default_factory=_Status)
    created_at: datetime | None = None


class _ExecutionMessage(msgspec.Struct):
    execution: _Execution


class _Origin(msgspec.Struct):
    kind: str


class _Run(msgspec.Struct):
    origin: _Origin


class _RunMessage(msgspec.Struct):
    run: _Run


class _Custom(msgspec.Struct):
    type: str


class _CustomMessage(msgspec.Struct):
    custom: _Custom


class _WidgetNotification(msgspec.Struct):
    op: str = ""
    ui_element: str | None = None
    model_id: str | None = None
    cell_id: str | None = None
    message: object = None
    function_call_id: str | None = None
    return_value: object = None


class _WidgetData(msgspec.Struct):
    message: _WidgetNotification


class _WidgetCustom(msgspec.Struct):
    data: _WidgetData


class _WidgetMessage(msgspec.Struct):
    custom: _WidgetCustom


class _Text(msgspec.Struct):
    mimetype: str
    data: str


class _Rendering(msgspec.Struct):
    id: str
    execution_id: str
    media: _Text | None = None


class _RenderingMessage(msgspec.Struct):
    output: _Rendering


class _PrintedContent(msgspec.Struct):
    media: _Text | None = None


class _Printing(msgspec.Struct):
    id: str
    execution_id: str
    content: _PrintedContent


class _PrintingMessage(msgspec.Struct):
    console: _Printing


class _Variable(msgspec.Struct):
    id: str
    execution_id: str


class _VariableMessage(msgspec.Struct):
    variable: _Variable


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
