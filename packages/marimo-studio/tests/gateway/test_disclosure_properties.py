"""For every grant, the content of a notebook stream that reaches a client is
content the grant names, and the relay keeps every frame it sends in place.

A stream holds named cells, each with source marked by its name, and runs of
those cells and of scratch code, whose outputs, console, inputs, errors, and
variable previews carry markers of the cell they belong to. Each output
renders a control and a widget model, and the runtime then sends a marked
message to each of them, removes the cell's controls, and answers a function
call. The oracle written out below says what a grant shows: a cell's results
and its controls' messages when `Grant.shows` its name, cell source with
`code`, a function call's result to a grant that may send to widgets, and
everything for a grant that may edit or execute. A replay may start anywhere
in the stream, as a page that resumes from a cursor does, with the relay's
record seeded from a read of the notebook's cells, executions, and outputs.
"""

from __future__ import annotations

from dataclasses import dataclass

import msgspec
from hypothesis import given
from hypothesis import strategies as st

from marimo_studio._gateway.protocol.disclosure import SEEDED, Results, widget_state
from marimo_studio._gateway.protocol.frames import relay
from marimo_studio._gateway.protocol.grants import STABLE, WIDGETS, Access
from marimo_studio._gateway.protocol.rendered import Widgets
from marimo_studio._host import operations
from marimo_studio._host.grant import VIEW_OPERATIONS, WHOLE, Grant
from marimo_studio._host.operations import Operation
from marimo_studio._host.values import Values
from marimo_studio._upstream.port import Frame

from .marimo_markup import control
from .test_grants_properties import subsets

NAMES = ("alpha", "beta", "gamma", "_")
TRACEBACK = "application/vnd.marimo+traceback"


@dataclass(frozen=True)
class Stream:
    frames: tuple[Frame, ...]
    start: int
    """Where a resumed client's stream starts. The relay's record is seeded
    with the cells and executions the host retains by then."""


def _frame(index: int, kind: str, body: dict[str, object]) -> Frame:
    return Frame.of(kind, msgspec.json.encode({kind: body}), f"epoch-{index}")


@st.composite
def streams(draw: st.DrawFn) -> Stream:
    bodies: list[tuple[str, dict[str, object]]] = [
        ("notebook", {"id": "nb", "path": "dir/MARK-PATH.py", "operations": []}),
    ]
    for name in NAMES:
        bodies.append(
            (
                "cell",
                {"id": f"c-{name}", "name": name, "code": f"MARK-SOURCE-{name}"},
            )
        )
    runs = draw(
        st.lists(
            st.tuples(st.sampled_from([*NAMES, None]), st.booleans()),
            min_size=1,
            max_size=6,
        )
    )
    for index, (name, fails) in enumerate(runs):
        owner = "scratch" if name is None else name
        execution = f"ex-{index}"
        origin = (
            {"kind": "code", "code": "MARK-SCRATCH-SOURCE"}
            if name is None
            else {"kind": "cells", "cell_ids": [f"c-{name}"]}
        )
        bodies.append(("run", {"id": f"run-{index}", "origin": origin}))
        outcome: dict[str, object] = (
            {
                "kind": "failed",
                "error": {
                    "kind": "exception",
                    "message": f"MARK-RESULT-{owner}",
                    "name": "ValueError",
                    "range": None,
                    "related": [],
                    "severity": "error",
                    "source": "marimo",
                    "traceback": {
                        "mimetype": TRACEBACK,
                        "data": f"MARK-SOURCE-{owner}",
                    },
                },
            }
            if fails
            else {"kind": "succeeded"}
        )
        bodies.append(
            (
                "execution",
                {
                    "id": execution,
                    "cell_id": None if name is None else f"c-{name}",
                    "state": {"status": "completed", "outcome": outcome},
                },
            )
        )
        item = {"execution_id": execution}
        bodies.extend(
            [
                (
                    "output",
                    {
                        **item,
                        "id": f"o-{index}",
                        "media": {
                            "mimetype": "text/html",
                            "data": f"MARK-RESULT-{owner} "
                            f"<marimo-ui-element object-id='ctl-{owner}'>"
                            "</marimo-ui-element><marimo-anywidget "
                            f"data-model-id='&quot;model-{owner}&quot;'>"
                            "</marimo-anywidget>",
                        },
                    },
                ),
                (
                    "console",
                    {
                        **item,
                        "id": f"t-{index}",
                        "content": {"kind": "text", "text": f"MARK-RESULT-{owner}"},
                    },
                ),
                (
                    "console",
                    {
                        **item,
                        "id": f"tb-{index}",
                        "content": {
                            "kind": "media",
                            "media": {
                                "mimetype": TRACEBACK,
                                "data": f"MARK-SOURCE-{owner}",
                            },
                        },
                    },
                ),
                (
                    "input",
                    {**item, "id": f"i-{index}", "prompt": f"MARK-RESULT-{owner}"},
                ),
                (
                    "variable",
                    {
                        **item,
                        "id": f"v-{index}",
                        "name": f"v{index}",
                        "preview": "MARK-PREVIEW",
                        "type": "MARK-PREVIEW",
                    },
                ),
                (
                    "marimo",
                    {
                        "op": "send-ui-element-message",
                        "ui_element": f"ctl-{owner}",
                        "message": {"note": f"MARK-RESULT-{owner}"},
                    },
                ),
                (
                    "marimo",
                    {
                        "op": "model-lifecycle",
                        "model_id": f"model-{owner}",
                        "message": {
                            "method": "update",
                            "state": {"note": f"MARK-RESULT-{owner}"},
                        },
                    },
                ),
                (
                    "marimo",
                    {
                        "op": "remove-ui-elements",
                        "cell_id": None if name is None else f"c-{name}",
                        "note": f"MARK-RESULT-{owner}",
                    },
                ),
                (
                    "marimo",
                    {
                        "op": "function-call-result",
                        "function_call_id": f"call-{index}",
                        "return_value": "MARK-CALL",
                    },
                ),
            ]
        )
    frames = tuple(
        _frame(index, kind, body) for index, (kind, body) in enumerate(bodies)
    )
    return Stream(frames, draw(st.integers(0, len(frames) - 1)))


@st.composite
def grants(draw: st.DrawFn) -> Grant:
    operations = draw(subsets(sorted(VIEW_OPERATIONS)))
    cells = draw(st.one_of(st.none(), subsets(NAMES).map(frozenset)))
    return Grant(
        frozenset(Operation(name) for name in operations),
        cells=cells,
        code=draw(st.booleans()),
    )


def may_see(grant: Grant, marker: str) -> bool:
    """The oracle: whether a client with `grant` may receive `marker`."""
    if not grant.operations.isdisjoint(WHOLE):
        return True
    kind, _, owner = marker.removeprefix("MARK-").partition("-")
    if kind == "RESULT":
        return owner != "scratch" and (
            grant.cells is None or (owner != "_" and owner in grant.cells)
        )
    if kind == "SOURCE":
        return grant.code and owner != "scratch"
    if kind == "CALL":
        return grant.allows(operations.WIDGET_SEND)
    return False


def relayed(stream: Stream, grant: Grant) -> list[Frame]:
    access = Access.of(STABLE, WIDGETS, grant)
    seed = Results(
        frame for frame in stream.frames[: stream.start] if frame.event in SEEDED
    )
    sent = (
        relay(frame, access, "nb", None, None, seed)
        for frame in stream.frames[stream.start :]
    )
    return [frame for frame in sent if frame is not None]


@given(streams(), grants())
def test_a_client_receives_only_content_its_grant_names(
    stream: Stream, grant: Grant
) -> None:
    for frame in relayed(stream, grant):
        text = frame.data.decode()
        markers = {
            word.strip('"\\,:{}[]')
            for word in text.replace('"', " ").split()
            if word.startswith("MARK-")
        }
        assert [marker for marker in markers if not may_see(grant, marker)] == []


@given(streams(), grants())
def test_the_relay_keeps_each_frame_it_sends_in_place(
    stream: Stream, grant: Grant
) -> None:
    sent = [frame.id for frame in relayed(stream, grant)]
    upstream = [frame.id for frame in stream.frames[stream.start :]]
    assert sent == [frame for frame in upstream if frame in sent]


@given(streams(), grants())
def test_every_message_to_a_shown_control_reaches_a_client_that_reads_widgets(
    stream: Stream, grant: Grant
) -> None:
    if not grant.allows(operations.WIDGET_READ):
        return
    sent = {frame.id for frame in relayed(stream, grant)}
    for frame in stream.frames[stream.start :]:
        if frame.event != "marimo":
            continue
        notification = msgspec.json.decode(frame.data)["marimo"]
        marker = msgspec.json.encode(notification).decode()
        owner = next((name for name in NAMES if f"MARK-RESULT-{name}" in marker), None)
        if owner is not None and may_see(grant, f"MARK-RESULT-{owner}"):
            assert frame.id in sent, notification


@given(streams(), grants())
def test_every_result_the_grant_shows_reaches_the_client(
    stream: Stream, grant: Grant
) -> None:
    text = b"".join(frame.data for frame in relayed(stream, grant)).decode()
    shown = {
        f"MARK-RESULT-{name}"
        for name in NAMES
        if any(
            frame.event == "output" and f"MARK-RESULT-{name}" in frame.data.decode()
            for frame in stream.frames[stream.start :]
        )
        and may_see(grant, f"MARK-RESULT-{name}")
    }
    assert [marker for marker in shown if marker not in text] == []


CONTROLS = ("one", "two", "three")

# A step on the outputs of two executions of a shown cell: an output renders
# the controls it names, or is cleared or removed, or its execution is.
output_steps = st.lists(
    st.one_of(
        st.tuples(
            st.just("render"),
            st.sampled_from(["ex-0/a", "ex-0/b", "ex-1/a"]),
            subsets(CONTROLS).map(frozenset),
        ),
        st.tuples(
            st.sampled_from(["clear", "remove"]),
            st.sampled_from(["ex-0/a", "ex-0/b", "ex-1/a"]),
            st.just(frozenset[str]()),
        ),
        st.tuples(
            st.just("forget"),
            st.sampled_from(["ex-0", "ex-1"]),
            st.just(frozenset[str]()),
        ),
    ),
    max_size=8,
)


@given(output_steps)
def test_a_client_hears_exactly_the_controls_its_outputs_now_render(
    steps: list[tuple[str, str, frozenset[str]]],
) -> None:
    access = Access.of(
        STABLE, WIDGETS, Grant(WIDGETS & VIEW_OPERATIONS, cells=frozenset({"shown"}))
    )
    results = Results([_frame(0, "cell", {"id": "c", "name": "shown"})])
    for execution in ("ex-0", "ex-1"):
        results.observe(_frame(0, "execution", {"id": execution, "cell_id": "c"}))
    retained = {"ex-0", "ex-1"}
    shown: dict[str, frozenset[str]] = {}

    for step, target, controls in steps:
        execution = target.partition("/")[0]
        if step in {"render", "clear"}:
            markup = "".join(control(name) for name in sorted(controls))
            media = {"mimetype": "text/html", "data": markup}
            frame = _frame(
                0,
                "output",
                {
                    "id": target,
                    "execution_id": execution,
                    "media": media if step == "render" else None,
                },
            )
            if execution in retained:
                shown[target] = controls
        elif step == "remove":
            frame = Frame.of("output.removed", msgspec.json.encode({"id": target}))
            shown.pop(target, None)
        else:
            frame = Frame.of("execution.removed", msgspec.json.encode({"id": target}))
            retained.discard(target)
            shown = {
                output: ids
                for output, ids in shown.items()
                if not output.startswith(f"{target}/")
            }
        relay(frame, access, "nb", None, None, results)

        heard = {
            name
            for name in CONTROLS
            if relay(
                _frame(
                    0, "marimo", {"op": "send-ui-element-message", "ui_element": name}
                ),
                access,
                "nb",
                None,
                None,
                results,
            )
        }
        assert heard == frozenset().union(*shown.values())


def test_an_export_reads_the_controls_its_plan_sets_and_no_others() -> None:
    # The cell `level` binds the control `level`, which no host shows and a
    # recording plan sets. The cell `other` renders a control nobody names.
    frames = [
        _frame(0, "cell", {"id": "c-level", "name": "level"}),
        _frame(1, "cell", {"id": "c-other", "name": "other"}),
        _frame(2, "execution", {"id": "ex-level", "cell_id": "c-level"}),
        _frame(3, "execution", {"id": "ex-other", "cell_id": "c-other"}),
        _frame(4, "variable", {"execution_id": "ex-level", "name": "level"}),
        *(
            _frame(
                5 + index,
                "output",
                {
                    "id": f"o-{name}",
                    "execution_id": f"ex-{name}",
                    "media": {
                        "mimetype": "text/html",
                        "data": f"<marimo-ui-element object-id='{name}-0'>",
                    },
                },
            )
            for index, name in enumerate(("level", "other"))
        ),
    ]
    results = Results(frames)
    state = msgspec.json.encode(
        {"runtime_id": "rt", "values": {"level-0": 3, "other-0": 9}, "models": []}
    )
    recording = Grant(frozenset(), values=Values().reading(["level"]))

    widgets = results.widgets(recording)
    assert widgets is not None
    assert widgets == Widgets(frozenset({"level-0"}))
    assert msgspec.json.decode(widget_state(state, widgets))["values"] == {"level-0": 3}
    assert results.widgets(Grant(frozenset())) == Widgets()
