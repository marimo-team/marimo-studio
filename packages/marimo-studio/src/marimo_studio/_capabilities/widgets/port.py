"""`WidgetChannel`: drive a runtime's controls and widgets for a client.

A send hands one `WidgetRequest` to the runtime under the client's
`Idempotency-Key`. A read returns the runtime's `WidgetState`: the value of
each control and one body per open widget model. Bodies are the runtime's
own notifications, and a channel passes them through without reading them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from marimo_studio._host.capability import ByID
from marimo_studio._host.keys import RequestKey
from marimo_studio._protocol import protocol


@dataclass(frozen=True)
class Setting:
    """A value for the control with the ID `control`, as the control's own
    frontend sends it. `accepted` says whether the control takes it."""

    control: str
    value: Any
    accepted: bool


class WidgetChannel(Protocol):
    """Send widget requests to a notebook's runtime and read its widget state.

    Owner: the widgets `compose`, for as long as the gateway serves. Safe for
    concurrent calls. Both calls raise `NotFound` for an unknown notebook,
    `NoRuntime` when the notebook has no live runtime, `Unsupported` when the
    host offers no way to reach widgets, `Uncertain` when the outcome is
    unknown (`TimedOut` among them), and `Closed`.
    `send` also raises `Conflict` for a key reused with another request.
    Cancelling a read releases what it opened. A send settles within its
    deadline even when its caller is cancelled, so its retries find it.
    """

    async def send(
        self,
        notebook_id: protocol.NotebookId,
        request: ByID,
        key: RequestKey,
        *,
        runtime_id: protocol.RuntimeId | None = None,
    ) -> protocol.Runtime:
        """Hand `request` to the runtime and return the runtime it reached.

        With `runtime_id`, refuse a different runtime before submission.
        A retry with the same `key` and request within the receipt window
        returns the first answer without sending again. A failed send
        reserves nothing.
        """
        ...

    async def resolve(
        self, notebook_id: protocol.NotebookId, controls: Mapping[str, Any]
    ) -> Mapping[str, Setting]:
        """What setting the controls that variables hold to these values sends,
        by variable. A variable that holds no control a page can set, such as
        a password or a disabled one, is left out, and so is one no cell
        binds. The others may be left out with it."""
        ...

    async def read(self, notebook_id: protocol.NotebookId) -> protocol.WidgetState:
        """The runtime's control values and open widget models as they now are."""
        ...
