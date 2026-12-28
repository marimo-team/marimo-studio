"""What the relay sends for each frame of an upstream stream."""

from __future__ import annotations

import msgspec
import pytest
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, precondition, rule

from marimo_studio._gateway.protocol.disclosure import Results
from marimo_studio._gateway.protocol.frames import OwnAttachments, relay
from marimo_studio._gateway.protocol.grants import Access
from marimo_studio._gateway.protocol.shown import Answered, Call
from marimo_studio._host.grant import Grant
from marimo_studio._host.keys import IDENTITY, new_identity, new_key
from marimo_studio._host.operations import Operation
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame

from .marimo_markup import control, widget

EVERYTHING = Grant(
    frozenset(
        Operation(name)
        for name in (
            "notebook.edit",
            "notebook.create",
            "runtime.run",
            "runtime.start",
            "studio.value.read",
        )
    )
)
RUN_ONLY = Grant(frozenset({Operation("runtime.run")}))
WIDGETS = ("studio.widget.read", "studio.widget.send")
OFFERED = (
    "notebook.edit",
    "notebook.create",
    "runtime.run",
    "runtime.start",
    "runtime.execute",
)
POSITIONS = pytest.mark.parametrize(
    "cursor", [None, "5327cfde-20"], ids=["snapshot", "live"]
)


def access(grant: Grant = EVERYTHING, extended: tuple[str, ...] = ()) -> Access:
    return Access.of(OFFERED, (Operation(name) for name in extended), grant)


def notebook_frame(cursor: str | None, operations: list[str]) -> Frame:
    data = (
        b'{"notebook":{"id":"nb-1","operations":'
        + msgspec.json.encode(operations)
        + b',"path":"a.py","future":{"x":1.50}},"request_id":null}'
    )
    return Frame.of("notebook", data, cursor)


@POSITIONS
def test_a_cell_is_forwarded_as_received(cursor: str | None) -> None:
    frame = Frame.of("cell", b'{"cell":{"id":"c1","code":"x = 1"}}', cursor)

    assert relay(frame, access()) is frame


@pytest.mark.parametrize("event", ["ready", "reset"])
def test_stream_markers_are_forwarded_as_received(event: str) -> None:
    frame = Frame.of(event, b"{}", "5327cfde-20" if event == "ready" else None)

    assert relay(frame, access()) is frame


@POSITIONS
def test_a_notebook_advertises_only_granted_operations(cursor: str | None) -> None:
    frame = notebook_frame(cursor, ["notebook.edit", "runtime.run", "runtime.start"])

    relayed = relay(frame, access(RUN_ONLY))

    assert relayed is not None
    assert msgspec.json.decode(relayed.data)["notebook"]["operations"] == [
        "runtime.run"
    ]


@POSITIONS
def test_a_rewritten_record_keeps_its_cursor_and_unknown_members(
    cursor: str | None,
) -> None:
    frame = notebook_frame(cursor, ["notebook.edit", "runtime.run"])

    relayed = relay(frame, access(RUN_ONLY))

    assert relayed is not None
    assert (relayed.event, relayed.id) == ("notebook", cursor)
    assert b'"future":{"x":1.50}' in relayed.data
    assert b'"request_id":null' in relayed.data
    assert relayed.raw.endswith(b"\n\n")


def test_operations_the_gateway_does_not_serve_are_dropped() -> None:
    frame = Frame.of(
        "host", b'{"host":{"operations":["runtime.run","experimental.teleport"]}}'
    )

    relayed = relay(frame, access())

    assert relayed is not None
    assert msgspec.json.decode(relayed.data)["host"]["operations"] == ["runtime.run"]


def test_capability_operations_join_host_and_notebook_records() -> None:
    host = Frame.of("host", b'{"host":{"operations":["runtime.run"]}}')
    notebook = notebook_frame(None, ["runtime.run", "runtime.execute"])

    relayed = [
        relay(frame, access(extended=("studio.value.read",)))
        for frame in (host, notebook)
    ]

    assert [msgspec.json.decode(frame.data) for frame in relayed if frame] == [
        {"host": {"operations": ["runtime.run", "studio.value.read"]}},
        {
            "notebook": {
                "id": "nb-1",
                "operations": ["runtime.run", "studio.value.read"],
                "path": "a.py",
                "future": {"x": 1.5},
            },
            "request_id": None,
        },
    ]


def test_a_project_gains_no_capability_operations() -> None:
    frame = Frame.of(
        "project", b'{"project":{"id":"p","operations":["notebook.create"]}}'
    )

    relayed = relay(frame, access(extended=("studio.value.read",)))

    assert relayed is not None
    assert msgspec.json.decode(relayed.data)["project"]["operations"] == [
        "notebook.create"
    ]


@POSITIONS
@pytest.mark.parametrize("event", ["run", "execution", "output", "run.removed"])
def test_a_frame_of_studio_s_own_request_is_dropped(
    cursor: str | None, event: str
) -> None:
    data = msgspec.json.encode(
        {event.split(".")[0]: {"id": "r1"}, "request_id": new_key()}
    )

    assert relay(Frame.of(event, data, cursor), access()) is None


@POSITIONS
def test_a_frame_of_a_client_request_is_forwarded(cursor: str | None) -> None:
    frame = Frame.of("run", b'{"run":{"id":"r1"},"request_id":"client-key"}', cursor)

    assert relay(frame, access()) is frame


def test_a_nested_request_id_does_not_mark_a_frame_as_studio_s() -> None:
    data = msgspec.json.encode(
        {"console": {"text": {"request_id": new_key()}}, "request_id": None}
    )
    frame = Frame.of("console", data, "e-3")

    assert relay(frame, access()) is frame


@pytest.mark.parametrize(
    "data",
    [b'{"notebook":{"id":"nb-1"}}', b'{"notebook":', b'{"notebook":{"operations":7}}'],
    ids=["no operations", "truncated", "not a list"],
)
def test_an_unreadable_record_is_dropped(data: bytes) -> None:
    assert relay(Frame.of("notebook", data), access()) is None


# marimo events


def marimo_frame(notification: bytes, cursor: str | None = "5327cfde-41") -> Frame:
    return Frame.of("marimo", b'{"marimo":' + notification + b"}", cursor)


MODEL_UPDATE = (
    b'{"op":"model-lifecycle","model_id":"d7126adc","message":{"method":"update",'
    b'"state":{"count":9},"buffer_paths":[],"buffers":[],"esm_spec":null}}'
)
WIDGET_NOTIFICATIONS = [
    MODEL_UPDATE,
    b'{"op":"send-ui-element-message","ui_element":"Xref-0",'
    b'"message":{"type":"stream_chunk"},"buffers":null}',
    b'{"op":"remove-ui-elements","cell_id":"Xref"}',
    b'{"op":"function-call-result","function_call_id":"call-1",'
    b'"return_value":{"total_rows":1},"status":{"code":"ok","title":null,'
    b'"message":null},"found":true}',
]
WIDGET_GRANT = Grant(frozenset(Operation(name) for name in WIDGETS))


def widget_access(*granted: str) -> Access:
    """The access of a page that shows the cell `controls`."""
    names = frozenset(Operation(name) for name in granted)
    return access(Grant(names, cells=frozenset({"controls"})), WIDGETS)


def heard(notification: bytes, *granted: str) -> Frame | None:
    """What that page receives of `notification`."""
    return relay(marimo_frame(notification), widget_access(*granted), results=mounted())


def mounted() -> Results:
    """The cell `controls`, whose output shows what the notifications name, and
    the page's function call `call-1`."""
    markup = control("Xref-0") + widget("Xref-1", "d7126adc")
    media = {"mimetype": "text/html", "data": markup}
    call = Call("Xref-0", "search", "ex-1")
    return Results(
        (
            Frame.of(kind, msgspec.json.encode({kind: record}))
            for kind, record in (
                ("cell", {"id": "Xref", "name": "controls"}),
                ("execution", {"id": "ex-1", "cell_id": "Xref"}),
                ("output", {"id": "o-1", "execution_id": "ex-1", "media": media}),
            )
        ),
        Answered(calls={"call-1": call}),
    )


@pytest.mark.parametrize(
    "notification", WIDGET_NOTIFICATIONS, ids=lambda n: msgspec.json.decode(n)["op"]
)
def test_a_widget_notification_becomes_a_widget_message_with_its_cursor(
    notification: bytes,
) -> None:
    relayed = heard(notification, *WIDGETS)

    assert relayed is not None
    assert (relayed.event, relayed.id) == ("custom", "5327cfde-41")
    message = msgspec.json.decode(relayed.data, type=protocol.CustomMessage)
    assert message.custom.type == "studio.widget-message"
    assert message.custom.data == {"message": msgspec.json.decode(notification)}
    assert b'{"message":' + notification + b"}" in relayed.data


@pytest.mark.parametrize("granted", WIDGETS)
def test_either_widget_operation_receives_widget_messages(granted: str) -> None:
    assert heard(MODEL_UPDATE, granted) is not None


def test_a_function_result_carries_its_call_id_as_the_request_id() -> None:
    relayed = heard(WIDGET_NOTIFICATIONS[-1], *WIDGETS)

    assert relayed is not None
    message = msgspec.json.decode(relayed.data, type=protocol.CustomMessage)
    assert message.request_id == "call-1"


def test_the_result_of_a_call_another_view_made_is_dropped() -> None:
    result = WIDGET_NOTIFICATIONS[-1].replace(b"call-1", b"call-2")

    assert heard(result, *WIDGETS) is None


def test_other_widget_messages_carry_no_request_id() -> None:
    relayed = heard(MODEL_UPDATE, *WIDGETS)

    assert relayed is not None
    message = msgspec.json.decode(relayed.data, type=protocol.CustomMessage)
    assert message.request_id is msgspec.UNSET


def test_a_widget_notification_is_dropped_for_a_client_without_widgets() -> None:
    assert relay(marimo_frame(MODEL_UPDATE), access()) is None


def test_a_widget_operation_the_gateway_does_not_serve_brings_no_messages() -> None:
    granted = Access.of(OFFERED, (), WIDGET_GRANT)

    assert relay(marimo_frame(MODEL_UPDATE), granted) is None


@pytest.mark.parametrize(
    "notification",
    [
        b'{"op":"completed-run","run_id":"r1"}',
        b'{"op":"kernel-ready","ui_values":{}}',
        b'{"op":"variable-values","variables":[]}',
        b'{"op":"focus-cell","cell_id":"Xref"}',
    ],
    ids=lambda n: msgspec.json.decode(n)["op"],
)
def test_other_marimo_events_are_dropped_for_every_client(notification: bytes) -> None:
    assert heard(notification, *WIDGETS) is None


@pytest.mark.parametrize(
    "data", [b'{"marimo":', b'{"other":{}}', b'{"marimo":{"model_id":"m"}}']
)
def test_an_unreadable_marimo_event_is_dropped(data: bytes) -> None:
    assert relay(Frame.of("marimo", data, "e-1"), widget_access(*WIDGETS)) is None


# Attachments


def attachment_frame(identity: str | None, cursor: str | None) -> Frame:
    return Frame.of(
        "attachment",
        msgspec.json.encode(
            {
                "attachment": {
                    "created_at": "2026-11-23T12:00:00Z",
                    "id": "att-1",
                    "identity": identity,
                    "kind": "client",
                    "name": None,
                    "notebook_id": "nb-1",
                }
            }
        ),
        cursor,
    )


REMOVED = Frame.of("attachment.removed", b'{"id":"att-1"}', "5327cfde-50")


@POSITIONS
@pytest.mark.parametrize("identity", [IDENTITY, new_identity()], ids=["host", "editor"])
def test_studio_s_own_attachment_and_its_removal_are_dropped(
    cursor: str | None, identity: str
) -> None:
    own = OwnAttachments()

    assert relay(attachment_frame(identity, cursor), access(), "nb-1", own) is None
    assert relay(REMOVED, access(), "nb-1", own) is None


@POSITIONS
@pytest.mark.parametrize("identity", [None, "browser-7"])
def test_a_client_attachment_and_its_removal_pass(
    cursor: str | None, identity: str | None
) -> None:
    own = OwnAttachments()
    frame = attachment_frame(identity, cursor)

    assert relay(frame, access(), "nb-1", own) is frame
    assert relay(REMOVED, access(), "nb-1", own) is REMOVED


def test_an_own_attachment_one_relay_saw_is_removed_unseen_on_another() -> None:
    own = OwnAttachments()
    relay(attachment_frame(IDENTITY, "5327cfde-49"), access(), None, own)

    assert relay(REMOVED, access(RUN_ONLY), "nb-1", own) is None


def attachment(attachment_id: str, studio: bool, cursor: str | None = None) -> Frame:
    identity = IDENTITY if studio else "browser-7"
    data = {"attachment": {"id": attachment_id, "identity": identity}}
    return Frame.of("attachment", msgspec.json.encode(data), cursor)


def removed(attachment_id: str, cursor: str | None = None) -> Frame:
    data = {"id": attachment_id}
    return Frame.of("attachment.removed", msgspec.json.encode(data), cursor)


def test_an_own_attachment_stays_own_while_others_come_and_go() -> None:
    own = OwnAttachments(limit=2)
    relay(attachment("att-1", studio=True), access(), None, own)
    for attachment_id in ("att-2", "att-3", "att-4"):
        relay(attachment(attachment_id, studio=True), access(), None, own)
        relay(removed(attachment_id), access(), None, own)

    assert relay(removed("att-1"), access(), None, own) is None


def test_an_own_removal_is_dropped_on_every_relay_that_passes_it() -> None:
    own = OwnAttachments()
    relay(attachment("att-1", studio=True), access(), None, own)

    assert relay(removed("att-1"), access(), None, own) is None
    assert relay(removed("att-1"), access(RUN_ONLY), None, own) is None


HISTORY = 2
"""The events the machine's host replays. `OwnAttachments` keeps as many
removals, since each removal is one event."""


class Relays(RuleBasedStateMachine):
    """A host opens and closes attachments of Studio and of clients while
    relays come and go. A relay opens on a snapshot of the attachments, or
    resumes from a cursor a relay reached while the host still replays it,
    and then follows the host's events. A client sees every attachment and
    removal of its own kind and none of Studio's."""

    def __init__(self) -> None:
        super().__init__()
        self.own = OwnAttachments(limit=HISTORY)
        self.log: list[tuple[Frame, bool]] = []
        self.attached: dict[str, bool] = {}
        self.relays = 0
        self.cursors = [0]

    def publish(self, frame: Frame, studio: bool) -> None:
        self.log.append((frame, studio))
        for _ in range(self.relays):
            self.follow(frame, studio)

    def follow(self, frame: Frame, studio: bool) -> None:
        sent = relay(frame, access(), None, self.own)
        assert sent is (None if studio else frame)

    @rule(studio=st.booleans())
    def attach(self, studio: bool) -> None:
        attachment_id = f"att-{len(self.log)}"
        self.attached[attachment_id] = studio
        self.publish(attachment(attachment_id, studio, str(len(self.log))), studio)

    @precondition(lambda self: self.attached)
    @rule(data=st.data())
    def close(self, data: st.DataObject) -> None:
        attachment_id = data.draw(st.sampled_from(sorted(self.attached)))
        studio = self.attached.pop(attachment_id)
        self.publish(removed(attachment_id, str(len(self.log))), studio)

    @rule()
    def open_on_a_snapshot(self) -> None:
        for attachment_id, studio in self.attached.items():
            self.follow(attachment(attachment_id, studio), studio)
        self.relays += 1

    @precondition(lambda self: self.replayable())
    @rule(data=st.data())
    def resume(self, data: st.DataObject) -> None:
        cursor = data.draw(st.sampled_from(self.replayable()))
        for frame, studio in self.log[cursor:]:
            self.follow(frame, studio)
        self.relays += 1

    @precondition(lambda self: self.relays)
    @rule()
    def leave(self) -> None:
        self.relays -= 1
        self.cursors.append(len(self.log))

    def replayable(self) -> list[int]:
        return [c for c in self.cursors if len(self.log) - c <= HISTORY]


TestRelays = Relays.TestCase
