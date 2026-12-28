"""`ClientWidgets`: drive widgets through marimo-export's `HostClient`.

Each operation the host offers goes through `StudioWidgetChannel`, which
enforces the notebook's permissions. For an operation the host lacks,
`MarimoWidgetChannel` drives marimo's editor routes with the access token
of a host Studio started. Either channel answers a retry of an
`Idempotency-Key` with the first answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

import msgspec
from marimo_export.host import HostClient
from marimo_export.host import HostError as ClientError
from marimo_export.host.experimental import (
    MarimoWidgetChannel,
    MarimoWidgetDriver,
    WidgetChannel,
    resolve_drivers,
)

from marimo_studio._capabilities.widgets.port import Setting
from marimo_studio._host import operations
from marimo_studio._host.adapter import StudioWidgetChannel
from marimo_studio._host.capability import ByID
from marimo_studio._host.errors import (
    Closed,
    Conflict,
    Forbidden,
    HostError,
    Invalid,
    NoRuntime,
    NotFound,
    TimedOut,
    Unauthorized,
    Uncertain,
    Unreachable,
    Unsupported,
)
from marimo_studio._host.keys import RequestKey
from marimo_studio._protocol import protocol

T = TypeVar("T")


class ClientWidgets:
    """A `WidgetChannel` over `client`."""

    def __init__(self, client: HostClient) -> None:
        self._client = client

    async def send(
        self,
        notebook_id: protocol.NotebookId,
        request: ByID,
        key: RequestKey,
        *,
        runtime_id: protocol.RuntimeId | None = None,
    ) -> protocol.Runtime:
        try:
            channel = await self._channel(notebook_id, operations.WIDGET_SEND)
            runtime = await channel.send(
                notebook_id,
                msgspec.to_builtins(request),
                key=key,
                runtime_id=runtime_id,
            )
        except ClientError as error:
            raise _error(error) from error
        answer = _convert(runtime, protocol.Runtime)
        if runtime_id is not None and answer.id != runtime_id:
            raise Conflict("The widget request belongs to a different runtime.")
        return answer

    async def resolve(
        self, notebook_id: protocol.NotebookId, controls: Mapping[str, Any]
    ) -> Mapping[str, Setting]:
        try:
            drivers = await resolve_drivers(self._client, notebook_id)
            if not isinstance(drivers.inputs, MarimoWidgetDriver):
                raise Unsupported("The host cannot name the notebook's controls")
            state = await drivers.inputs.read_state(notebook_id, names=controls.keys())
        except ClientError as error:
            if error.code == "not-acceptable":
                # A variable has no HTML, so it holds no control.
                return {}
            raise _error(error) from error
        settings: dict[str, Setting] = {}
        for name, control in state.controls.items():
            value = controls[name]
            # marimo's dropdown sends a list of the options it holds.
            if control.plugin == "marimo-dropdown":
                value = [] if value is None else [value]
            accepted = control.accepts(value)
            settings[name] = Setting(control.object_id, value, accepted)
        return settings

    async def read(self, notebook_id: protocol.NotebookId) -> protocol.WidgetState:
        try:
            channel = await self._channel(notebook_id, operations.WIDGET_READ)
            state = await channel.read(notebook_id)
        except ClientError as error:
            raise _error(error) from error
        return _convert(
            {
                "runtime_id": state.runtime_id,
                "values": state.values,
                "models": state.models,
            },
            protocol.WidgetState,
        )

    async def _channel(
        self, notebook_id: protocol.NotebookId, operation: operations.Operation
    ) -> WidgetChannel:
        client = self._client
        grants = await client.capabilities(notebook_id)
        if operation in grants.offered:
            return StudioWidgetChannel(client, grants)
        if client.editor_access:
            return MarimoWidgetChannel(client)
        raise Unsupported("The host cannot drive the notebook's widgets")


def _convert(value: object, kind: type[T]) -> T:
    try:
        return msgspec.convert(value, kind)
    except msgspec.ValidationError as error:
        raise Unreachable(f"The host's answer is not a {kind.__name__}") from error


def _error(error: ClientError) -> HostError:
    """The channel's error for a problem the client reports by code."""
    message = str(error)
    match error.code:
        case "unauthorized":
            return Unauthorized(message)
        case "not-found":
            return NotFound(message)
        case "no-runtime":
            return NoRuntime(message)
        case "conflict" | "busy" | "runtime-changed":
            return Conflict(message)
        case "forbidden":
            return Forbidden(message)
        case "invalid-request" | "too-large":
            return Invalid(message)
        case "unsupported-operation":
            return Unsupported(message)
        case "timeout":
            return TimedOut(message)
        case "closed":
            return Closed(message)
        case "uncertain":
            return Uncertain(message)
    return Unreachable(message)
