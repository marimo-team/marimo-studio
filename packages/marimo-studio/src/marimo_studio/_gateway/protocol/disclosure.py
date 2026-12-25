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
- A `project` carries no `root` and a `notebook` no `path`.
- A widget message reaches the client only for a control or widget model
  that the output of a shown cell renders, that the control of a variable an
  export sets (`Values.roots`) renders, or, for a client that may read it,
  that the notebook's Lens dock renders, and for the removal of a shown
  cell's controls. A function call's result reaches only a client that may
  call one. `widget_state` cuts a widget state read the same way.

Each rewrite replaces members in place and keeps every other member's bytes,
so a frame keeps its cursor and the stream keeps its order. Removals carry
ids alone and pass through.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import msgspec

from marimo_studio._gateway.protocol.rendered import Widgets, widgets_of
from marimo_studio._host import operations
from marimo_studio._host.grant import Grant
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame

TRACEBACK = "application/vnd.marimo+traceback"
"""The media type of the traceback marimo writes to a failing cell's console."""

SEEDED = ("cell", "execution", "output", "variable")
"""The kinds a `Results` reads before its stream starts."""

_ITEMS = frozenset({"output", "console", "input"})
_NULL = msgspec.Raw(b"null")


@dataclass(frozen=True)
class _Mounted:
    """What one output of an execution, or one control it bound, mounts."""

    execution_id: str
    widgets: Widgets


class AnsweredWidgets:
    """The widgets that answers to reads showed outside cells' outputs.

    One instance is shared by every client of a gateway, and a client reaches
    a widget here only when its grant covers the read that showed it.

    An export sets controls that no cell on its page may show. marimo-export
    finds each one by reading its variable as HTML, and then looks up the
    `object-id` that HTML names in the widget state. So a control's own HTML
    names the widgets the export reads, whatever else its cell renders.

    A page mounts the notebook's Lens dock beside its cells. The output that
    shows the Lens may belong to a cell the page does not show, or to Studio's
    own scratch run, so the dock itself names the model the page follows. Its
    `object-id` counts for nothing, because marimo gives the controls of every
    scratch run the same ids.
    """

    def __init__(self) -> None:
        self._notebooks: dict[str, _NotebookAnswers] = {}

    def of(self, notebook_id: protocol.NotebookId) -> _NotebookAnswers:
        return self._notebooks.setdefault(notebook_id, _NotebookAnswers())

    def control(
        self,
        notebook_id: protocol.NotebookId,
        variable: str,
        execution_id: protocol.ExecutionId,
        media: protocol.Media,
    ) -> None:
        self.of(notebook_id).controls[variable] = _Mounted(
            execution_id, widgets_of(media.mimetype, media.data)
        )

    def lens(
        self, notebook_id: protocol.NotebookId, media: protocol.Media | None
    ) -> None:
        self.of(notebook_id).lens = (
            frozenset()
            if media is None
            else widgets_of(media.mimetype, media.data).models
        )


@dataclass
class _NotebookAnswers:
    """`controls` holds, by variable, the latest answer for each control, and
    `lens` the models of the latest Lens dock."""

    controls: dict[str, _Mounted] = field(default_factory=dict)
    lens: frozenset[str] = frozenset()


class Results:
    """The cells and executions one relayed notebook stream has seen.

    A grant shows results by cell name, and an item names only its execution,
    so the relay learns each execution's cell and each cell's name from the
    stream, and which controls and widget models each output renders. An
    output's next record replaces what it renders, and a cleared or removed
    output renders nothing. A read of the notebook's cells, executions, and
    outputs seeds it before the stream starts, because a stream resumed from a
    cursor replays items whose execution came before the cursor. An item whose
    execution it has not seen is dropped. `reset` clears it, and the relay
    seeds it again.

    `answered` holds the widgets that answers to reads of the notebook
    showed. A control there counts while the execution that was read still
    binds its variable, because a cell that runs again gives its next
    controls the same ids.
    """

    def __init__(
        self,
        frames: Iterable[Frame] = (),
        answered: _NotebookAnswers | None = None,
    ) -> None:
        self._names: dict[str, str] = {}
        self._cells: dict[str, str | None] = {}
        self._outputs: dict[str, _Mounted] = {}
        self._variables: dict[str, _Variable] = {}
        self._answered = _NotebookAnswers() if answered is None else answered
        for frame in frames:
            self.observe(frame)

    def observe(self, frame: Frame) -> None:
        """Learn from one frame of the stream."""
        try:
            if frame.event == "reset":
                self._names.clear()
                self._cells.clear()
                self._outputs.clear()
                self._variables.clear()
            elif frame.event == "cell":
                cell = frame.decode(_CellMessage).cell
                self._names[cell.id] = cell.name
            elif frame.event == "execution":
                execution = frame.decode(_ExecutionMessage).execution
                self._cells[execution.id] = execution.cell_id
            elif frame.event == "variable":
                variable = frame.decode(_VariableMessage).variable
                self._variables[variable.id] = variable
            elif frame.event == "variable.removed":
                self._variables.pop(frame.decode(_Id).id, None)
            elif frame.event == "output":
                output = frame.decode(_RenderingMessage).output
                media = output.media
                self._outputs[output.id] = _Mounted(
                    output.execution_id,
                    Widgets()
                    if media is None
                    else widgets_of(media.mimetype, media.data),
                )
            elif frame.event == "output.removed":
                self._outputs.pop(frame.decode(_Id).id, None)
            elif frame.event == "execution.removed":
                removed = frame.decode(_Id).id
                self._cells.pop(removed, None)
                self._outputs = {
                    output: mounted
                    for output, mounted in self._outputs.items()
                    if mounted.execution_id != removed
                }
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

    def cell_name(self, cell: str) -> str | None:
        """The name of the cell with id `cell`, or None for one this stream
        has not named."""
        return self._names.get(cell)

    def widgets(self, grant: Grant) -> Widgets | None:
        """The controls and widget models that outputs of the cells `grant`
        shows render, those of the controls an export sets, and the models of
        a Lens dock `grant` may read, or None for a whole grant."""
        if grant.whole:
            return None
        shown = [
            mounted.widgets
            for mounted in self._outputs.values()
            if self.of_cell(mounted.execution_id)
            and grant.shows(self.name(mounted.execution_id))
        ]
        for variable in self._variables.values():
            if variable.name not in grant.values.roots:
                continue
            control = self._answered.controls.get(variable.name)
            if control is not None and control.execution_id == variable.execution_id:
                shown.append(control.widgets)
        if grant.allows(operations.LENS_READ):
            shown.append(Widgets(models=self._answered.lens))
        return Widgets.all(shown)


def widget_state(state: bytes, widgets: Widgets) -> bytes:
    """A widget state read cut to the values of the controls and the models in
    `widgets`."""
    record = msgspec.json.decode(state, type=dict[str, msgspec.Raw])
    values = msgspec.json.decode(record["values"], type=dict[str, msgspec.Raw])
    models = msgspec.json.decode(record["models"], type=list[msgspec.Raw])
    record["values"] = msgspec.Raw(
        msgspec.json.encode(
            {name: value for name, value in values.items() if name in widgets.controls}
        )
    )
    record["models"] = msgspec.Raw(
        msgspec.json.encode(
            [
                model
                for model in models
                if msgspec.json.decode(model, type=_WidgetNotification).model_id
                in widgets.models
            ]
        )
    )
    return msgspec.json.encode(record)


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
    if event == "run":
        run = frame.decode(_RunMessage).run
        return None if run.origin.kind == "code" else frame
    if event == "variable":
        return _rewritten(frame, {"preview": lambda _: None, "type": lambda _: None})
    if event == "analysis":
        return frame if grant.code else _rewritten(frame, {"cells": _undiagnosed})
    if results is None:
        return frame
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
    """Whether a client with `grant` receives one widget message. The relay
    passes another `custom` event only to a whole grant, so every `custom`
    event here is a widget message."""
    notification = frame.decode(_WidgetMessage).custom.data.message
    if notification.op == "function-call-result":
        return grant.allows(operations.WIDGET_SEND)
    widgets = results.widgets(grant)
    if widgets is None:
        return True
    if notification.op == "remove-ui-elements":
        return notification.cell_id is not None and grant.shows(
            results.cell_name(notification.cell_id)
        )
    return (
        notification.ui_element in widgets.controls
        or notification.model_id in widgets.models
    )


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


class _Text(msgspec.Struct):
    mimetype: str
    data: str


class _Rendering(msgspec.Struct):
    id: str
    execution_id: str
    media: _Text | None = None


class _RenderingMessage(msgspec.Struct):
    output: _Rendering


class _Variable(msgspec.Struct):
    id: str
    name: str
    execution_id: str


class _VariableMessage(msgspec.Struct):
    variable: _Variable


class _WidgetNotification(msgspec.Struct):
    op: str = ""
    ui_element: str | None = None
    model_id: str | None = None
    cell_id: str | None = None


class _WidgetData(msgspec.Struct):
    message: _WidgetNotification


class _Widget(msgspec.Struct):
    data: _WidgetData


class _WidgetMessage(msgspec.Struct):
    custom: _Widget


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
