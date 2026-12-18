"""`ClientLens`: read the Lens dock through marimo-export's `HostClient`.

When the host has no Lens route, the client runs `PROGRAM` through
`runtime.execute` under Studio's private request keys. The gateway drops
the run's events. Its outcome says whether the runtime can import
marimo-lens, and its output is the dock, or nothing while the runtime
holds no open Lens.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any, TypeVar

import anyio
import msgspec
from marimo_export.host import HostClient, HostEvent
from marimo_export.host import HostError as ClientError

from marimo_studio._host import operations
from marimo_studio._host.adapter import read_backend, require_operation
from marimo_studio._host.errors import (
    Closed,
    Forbidden,
    HostError,
    Invalid,
    NotFound,
    TimedOut,
    Unauthorized,
    Unreachable,
    Unsupported,
)
from marimo_studio._protocol import protocol

T = TypeVar("T")

_NOT_INSTALLED = "StudioLensNotInstalled"

PROGRAM = f"""\
try:
    import marimo_lens as _studio_lens
except ImportError:
    raise type("{_NOT_INSTALLED}", (Exception,), {{}})() from None
_studio_lens.notebook_lens()
"""
"""Scratch code whose output is the dock. In a runtime that cannot import
marimo-lens it raises an exception named `_NOT_INSTALLED` in place of the
`ImportError`, which marimo answers by asking every editor of the session to
install the package. marimo renames the private names a scratch run binds,
so the program names the exception with a string. Names that start with `_`
stay local to a scratch run, so the program binds nothing in the notebook."""

_WATCHED = ("run", "execution", "output")
# Seconds a cancelled read waits for the host to cancel the run it started.
_CANCEL_WAIT = 3.0


class ClientLens:
    """A `LensReader` over `client`, which mints Studio's private request
    keys."""

    def __init__(self, client: HostClient) -> None:
        self._client = client

    async def read(self, notebook_id: protocol.NotebookId) -> protocol.LensDock:
        try:
            with anyio.fail_after(self._client.timeout):
                return await self._read(notebook_id)
        except TimeoutError as error:
            raise TimedOut("The runtime did not show its Lens in time") from error
        except ClientError as error:
            raise _error(error) from error

    async def _read(self, notebook_id: protocol.NotebookId) -> protocol.LensDock:
        client = self._client
        capabilities = await client.capabilities(notebook_id)
        backend = read_backend(client, capabilities.offered, operations.LENS_READ)
        if backend is None:
            raise Unsupported("The host cannot read a Lens dock.")
        require_operation(capabilities, backend)
        if backend == operations.LENS_READ:
            route = operations.route_path(
                operations.LENS_READ, notebook_id=notebook_id
            ).removeprefix("/")
            return _decode(await client.request("GET", route), protocol.LensDock)
        route = operations.route_path(
            operations.RUNTIME_EXECUTE, notebook_id=notebook_id
        ).removeprefix("/")
        async with client.events(notebook_id, kinds=_WATCHED) as frames:
            async for frame in frames:
                if frame.kind == "ready":
                    break
            key = client.new_key()
            # `HostClient.execute` keeps each run it starts until the client
            # learns that it ended, which only its own readers report. This
            # read follows its run to the end, and cancels it on every other
            # exit once the host may have accepted it.
            run: protocol.Run | None = None
            try:
                run = _decode(
                    await client.request(
                        "POST", route, body={"code": PROGRAM}, key=key
                    ),
                    protocol.Run,
                )
                outcome, media = await _follow(frames, key, run)
            except BaseException as error:
                refused = isinstance(error, ClientError) and error.status is not None
                if run is not None or not refused:
                    await _abandon(client, frames, notebook_id, key, run)
                raise
        return _dock(run.runtime_id, outcome, media)


async def _follow(
    frames: AsyncIterator[HostEvent], key: str, run: protocol.Run
) -> tuple[protocol.ExecutionOutcome | None, protocol.Media | None]:
    """The outcome and media of the scratch execution of `run`, once
    `frames` show the run completed."""
    scratch: str | None = None
    outcome: protocol.ExecutionOutcome | None = None
    media: protocol.Media | None = None
    async for frame in frames:
        if frame.kind == "reset":
            raise Unreachable("The host reset the stream during the read")
        if frame.data.get("request_id") != key:
            continue
        if frame.kind == "execution":
            execution = _decode(frame.data, protocol.ExecutionMessage).execution
            if execution.cell_id is None:
                scratch = execution.id
                if isinstance(execution.state, protocol.ExecutionCompleted):
                    outcome = execution.state.outcome
        elif frame.kind == "output":
            output = _decode(frame.data, protocol.OutputMessage).output
            if output.execution_id == scratch:
                media = output.media
        elif frame.kind == "run":
            record = _decode(frame.data, protocol.RunMessage).run
            if record.id == run.id and isinstance(record.state, protocol.RunCompleted):
                return outcome, media
    raise Unreachable("The host ended the stream during the read")


async def _abandon(
    client: HostClient,
    frames: AsyncIterator[HostEvent],
    notebook_id: protocol.NotebookId,
    key: str,
    run: protocol.Run | None,
) -> None:
    """Cancel the scratch run that `key` started. Without the host's answer,
    the run's id comes from its events on `frames`."""
    with anyio.move_on_after(_CANCEL_WAIT, shield=True):
        with suppress(ClientError, HostError):
            run_id = None if run is None else run.id
            if run_id is None:
                async for frame in frames:
                    if frame.kind == "run" and frame.data.get("request_id") == key:
                        run_id = _decode(frame.data, protocol.RunMessage).run.id
                        break
            if run_id is not None:
                await client.cancel(notebook_id, run_id)


def _dock(
    runtime_id: protocol.RuntimeId,
    outcome: protocol.ExecutionOutcome | None,
    media: protocol.Media | None,
) -> protocol.LensDock:
    """The dock that the scratch execution's `outcome` and `media` show."""
    match outcome:
        case protocol.SucceededOutcome():
            return protocol.LensDock(installed=True, media=media, runtime_id=runtime_id)
        case protocol.ExecutionFailedOutcome(
            error=protocol.Error(kind="exception", name=name)
        ) if name == _NOT_INSTALLED:
            return protocol.LensDock(installed=False, media=None, runtime_id=runtime_id)
    # The host answered, so the failure is the runtime's, never the host's.
    raise Unreachable(
        "The runtime could not read its Lens",
        protocol.InternalProblem(detail="The runtime could not read its Lens"),
    )


def _decode(value: dict[str, Any], kind: type[T]) -> T:
    try:
        return msgspec.convert(value, kind)
    except msgspec.ValidationError as error:
        raise Unreachable(f"The host's answer is not a {kind.__name__}") from error


def _error(error: ClientError) -> HostError:
    """The reader's error for a problem the client reports by code. A
    notebook without a runtime holds no Lens."""
    message = str(error)
    match error.code:
        case "unauthorized":
            return Unauthorized(message)
        case "not-found" | "no-runtime":
            return NotFound(message)
        case "forbidden":
            return Forbidden(message)
        case "unsupported-operation":
            return Unsupported(message)
        case "invalid-request":
            return Invalid(message)
        case "timeout":
            return TimedOut(message)
        case "closed":
            return Closed(message)
    return Unreachable(message)
