"""Decide what the gateway relays for each frame of an upstream stream.

A frame is forwarded as received, rewritten in place, or dropped. The relay
never inserts or reorders events, so upstream cursors stay valid on the
relayed stream. A client sees only the events of Studio's contract:

- A frame whose `request_id` is a key Studio minted belongs to Studio's own
  emulation and is dropped.
- An `attachment` whose `identity` Studio minted belongs to a stream Studio
  opened for itself and is dropped. `OwnAttachments` remembers its id, so its
  `attachment.removed` is dropped too.
- A `marimo` event is internal to marimo. One that carries a widget
  notification becomes a `custom` widget message for a client that reaches
  `studio.widget.read` or `studio.widget.send`, keeping its cursor. Every
  other `marimo` event is dropped.
- On a surface limited to one notebook, `notebook`, `runtime`, and
  `attachment` records of other notebooks are dropped, and so is the removal
  of another notebook.
- `host`, `project`, and `notebook` records are rewritten with the
  `operations` the client reaches. Every other member keeps its bytes.
- Every other frame, `ready` and `reset` included, is forwarded untouched.

Apart from the removal of Studio's own attachments, each decision depends on
the frame alone, so it is the same in a snapshot, live, and in a replay. A
frame the gateway cannot read for these checks is dropped, so an unreadable
record never reaches a client with operations it may not use.
"""

from __future__ import annotations

import msgspec

from marimo_studio._gateway.protocol.grants import Access
from marimo_studio._host import operations
from marimo_studio._host.keys import is_own
from marimo_studio._upstream.port import Frame

NARROWED = frozenset({"host", "project", "notebook"})

WIDGET_MESSAGE = "studio.widget-message"
"""The `type` of the `custom` events that carry widget messages."""

WIDGET_NOTIFICATIONS = frozenset(
    {
        "send-ui-element-message",
        "remove-ui-elements",
        "model-lifecycle",
        "function-call-result",
    }
)
"""The `op` of each marimo notification a widget message carries: a message
to a control, the removal of a cell's controls, a widget model's lifecycle,
and the result of a function call."""

# The member of each catalog record that names its notebook.
_NOTEBOOK_OF = {"notebook": "id", "runtime": "notebook_id", "attachment": "notebook_id"}
_REQUEST_ID = b'"request_id"'


class _Envelope(msgspec.Struct):
    request_id: str | None = None


class _Removed(msgspec.Struct):
    id: str


class _Attachment(msgspec.Struct):
    id: str
    identity: str | None = None


class _AttachmentMessage(msgspec.Struct):
    attachment: _Attachment


class _Notification(msgspec.Struct):
    op: str
    function_call_id: str | None = None


class _Marimo(msgspec.Struct):
    marimo: msgspec.Raw
    time: str | None = None


class _Custom(msgspec.Struct):
    type: str


class _CustomMessage(msgspec.Struct):
    custom: _Custom


class OwnAttachments:
    """The ids of attachments Studio's own streams hold, as relays saw them.

    One instance is shared by every relay of a gateway, so the removal of an
    attachment that one client's relay saw attach is dropped for every client.
    An id stays while its attachment is attached, however many others come
    and go, and leaves when a relay passes its removal. An own stream that
    closes while no client follows its notebook leaves its id behind. Once a
    relay passes a removal, the id stays among the last `limit` removals, so
    another relay or a replay drops that removal too. `limit` must cover the
    removals a host still replays: marimo's host replays its last 1000 events.
    """

    def __init__(self, limit: int = 4096) -> None:
        self._limit = limit
        self._attached: set[str] = set()
        self._removed: dict[str, None] = {}

    def attached(self, attachment_id: str) -> None:
        """Record that a relay saw Studio's own attachment `attachment_id`."""
        if attachment_id not in self._removed:
            self._attached.add(attachment_id)

    def removed(self, attachment_id: str) -> bool:
        """Whether the removal a relay sees for `attachment_id` is of Studio's
        own attachment."""
        if attachment_id in self._attached:
            self._attached.remove(attachment_id)
            self._removed[attachment_id] = None
            if len(self._removed) > self._limit:
                del self._removed[next(iter(self._removed))]
            return True
        return attachment_id in self._removed


def relay(
    frame: Frame,
    access: Access,
    notebook: str | None = None,
    own: OwnAttachments | None = None,
) -> Frame | None:
    """The frame to send downstream in place of `frame`, or None to drop it.

    `notebook`, when given, is the only notebook the client may see. `own`
    collects the ids of Studio's own attachments across relays.
    """
    if frame.event == "marimo":
        translated = _widget_message(frame)
        if translated is None:
            return None
        frame = translated
    if frame.event == "custom":
        try:
            message = msgspec.json.decode(frame.data, type=_CustomMessage)
        except msgspec.DecodeError:
            return None
        if message.custom.type == WIDGET_MESSAGE and not follows_widgets(access):
            return None
    if _REQUEST_ID in frame.data:
        try:
            envelope = msgspec.json.decode(frame.data, type=_Envelope)
        except msgspec.DecodeError:
            return None
        if envelope.request_id is not None and is_own(envelope.request_id):
            return None
    if frame.event == "attachment":
        try:
            attachment = msgspec.json.decode(frame.data, type=_AttachmentMessage)
        except msgspec.DecodeError:
            return None
        identity = attachment.attachment.identity
        if identity is not None and is_own(identity):
            if own is not None:
                own.attached(attachment.attachment.id)
            return None
    elif frame.event == "attachment.removed" and own is not None:
        try:
            removed = msgspec.json.decode(frame.data, type=_Removed)
        except msgspec.DecodeError:
            return None
        if own.removed(removed.id):
            return None
    if notebook is not None and not _shows(frame, notebook):
        return None
    if frame.event in NARROWED:
        return _narrowed(frame, access)
    return frame


def follows_widgets(access: Access) -> bool:
    """Whether a client with `access` receives widget messages."""
    return access.check(operations.WIDGET_READ) is None or (
        access.check(operations.WIDGET_SEND) is None
    )


def _widget_message(frame: Frame) -> Frame | None:
    """The `custom` widget message for a `marimo` widget notification.

    The notification passes through as received. The result of a function
    call carries its call id as `request_id`, since `studio.widget.send`
    issues an `invoke` under the client's `Idempotency-Key` as that id.
    """
    try:
        envelope = msgspec.json.decode(frame.data, type=_Marimo)
        notification = msgspec.json.decode(envelope.marimo, type=_Notification)
    except msgspec.DecodeError:
        return None
    if notification.op not in WIDGET_NOTIFICATIONS:
        return None
    message: dict[str, object] = {
        "custom": {"type": WIDGET_MESSAGE, "data": {"message": envelope.marimo}},
        # A marimo notification can lack a time. Use the epoch so its
        # required custom event timestamp stays the same on every replay.
        "time": envelope.time if envelope.time is not None else "1970-01-01T00:00:00Z",
    }
    if (
        notification.op == "function-call-result"
        and notification.function_call_id is not None
    ):
        message["request_id"] = notification.function_call_id
    return Frame.of("custom", msgspec.json.encode(message), frame.id)


def _shows(frame: Frame, notebook: str) -> bool:
    try:
        if frame.event == "notebook.removed":
            return msgspec.json.decode(frame.data, type=_Removed).id == notebook
        member = _NOTEBOOK_OF.get(frame.event)
        if member is None:
            return True
        message = msgspec.json.decode(frame.data, type=dict[str, msgspec.Raw])
        record = msgspec.json.decode(message[frame.event], type=dict[str, msgspec.Raw])
        return msgspec.json.decode(record[member], type=str) == notebook
    except (msgspec.DecodeError, KeyError):
        return False


def _narrowed(frame: Frame, access: Access) -> Frame | None:
    # Raw members keep the bytes upstream sent, including members this
    # version of the protocol does not know.
    try:
        message = msgspec.json.decode(frame.data, type=dict[str, msgspec.Raw])
        record = msgspec.json.decode(message[frame.event], type=dict[str, msgspec.Raw])
        advertised = msgspec.json.decode(record["operations"], type=tuple[str, ...])
    except (msgspec.DecodeError, KeyError):
        return None
    record["operations"] = msgspec.Raw(
        msgspec.json.encode(access.narrow(frame.event, advertised))
    )
    message[frame.event] = msgspec.Raw(msgspec.json.encode(record))
    return Frame.of(frame.event, msgspec.json.encode(message), frame.id)
