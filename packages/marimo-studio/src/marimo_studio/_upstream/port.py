"""How Studio reaches a marimo host: one connection, locators, and reader hosts.

`UpstreamHost.forward` takes paths relative to the host API base
(`/api/marimo/v1`). Bodies stay bytes. Studio decodes host messages with
the generated models in `_protocol`.
"""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NewType, Protocol, TypeVar

import msgspec

from marimo_studio._host.failures import FailedCell, failed_cells
from marimo_studio._host.keys import RequestKey
from marimo_studio._host.notebooks import HostAddress, NotebookRef
from marimo_studio._protocol import protocol

T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)
ReaderId = NewType("ReaderId", str)


class SelectionError(Exception):
    """No running host serves the notebook a `NotebookRef` names, or several
    serve the file a path names. `choices` holds the notebooks to choose
    from in that case. `unauthorized` tells that the host refused Studio's
    token."""

    def __init__(
        self,
        message: str,
        choices: Sequence[NotebookRef] = (),
        *,
        unauthorized: bool = False,
    ) -> None:
        super().__init__(message)
        self.choices = tuple(choices)
        self.unauthorized = unauthorized


@dataclass(frozen=True)
class Launch:
    """How Studio reaches marimo. `command` starts it, `options` are added to
    its `marimo edit`, `arguments` go to the notebook, and `environment` is the
    process's complete environment, by default this process's own, whose
    discovery records name the running hosts. `hosts` holds those the workspace
    names by address."""

    command: Sequence[str]
    options: Sequence[str] = ()
    arguments: Sequence[str] = ()
    environment: Mapping[str, str] | None = None
    hosts: Mapping[str, HostAddress] = field(default_factory=dict)

    @property
    def sandboxed(self) -> bool:
        return "--sandbox" in self.options

    def in_sandbox(self) -> Launch:
        """The same launch with the notebook in a sandbox."""
        return replace(self, options=("--sandbox", *self.options))


@dataclass(frozen=True)
class PrivateCopy:
    """A private copy of the notebook's folder, served by a host Studio
    starts. Where the filesystem cannot clone files, the copy holds at most
    `limit` bytes. With `share_cache` it uses the notebook's cell cache."""

    limit: int | None = None
    share_cache: bool = True


@dataclass(frozen=True)
class Target:
    """A notebook a host lists, as an author picks one.

    `path` is the notebook's file on this machine, or None without one, as for
    an unsaved notebook or a host the workspace names, which may run on another
    machine. `host_id` is the ID of the host's
    discovery record, or the name the workspace gives it.
    """

    host_id: str
    ref: NotebookRef
    name: str
    path: Path | None


@dataclass(frozen=True)
class Forward:
    """One HTTP request, forwarded below a base without decoding its body.

    `path` starts with `/`. `query` is the raw query string without `?`.
    The connection sets its own `Authorization` and drops the request's.
    """

    method: str
    path: str
    query: str = ""
    headers: tuple[tuple[str, str], ...] = ()
    body: bytes = b""


@dataclass(frozen=True)
class Reply:
    """The host's answer to a `Forward`: status, end-to-end headers, and the
    body bytes exactly as the host sent them."""

    status: int
    headers: tuple[tuple[str, str], ...]
    body: AsyncIterator[bytes] = field(repr=False)


@dataclass(frozen=True)
class Frame:
    """One server-sent event from a host stream.

    `raw` holds the frame's bytes as received, through its terminating blank
    line and without comment lines, so a relay can forward it untouched.
    `data` joins the frame's data lines with newlines. `event` is `message`
    when the frame names no event.
    """

    event: str
    id: str | None
    data: bytes
    raw: bytes = field(repr=False)

    @classmethod
    def of(cls, event: str, data: bytes, id: str | None = None) -> Frame:
        """Build a frame and its wire bytes."""
        lines = [] if id is None else [b"id: " + id.encode()]
        lines.append(b"event: " + event.encode())
        lines.extend(b"data: " + line for line in data.split(b"\n"))
        return cls(event, id, data, b"\n".join(lines) + b"\n\n")

    def decode(self, type: type[T]) -> T:
        """Decode the data as one generated message, such as `RunMessage`."""
        return msgspec.json.decode(self.data, type=type)


class FrameReader:
    """Split server-sent event bytes into frames, across any chunk boundary.

    Lines end in CRLF, LF, or CR. Comment lines are skipped. A frame without
    data lines is not dispatched, and an incomplete frame at the end of the
    stream is discarded, as the SSE standard requires.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._started = False
        self._clear()

    def _clear(self) -> None:
        self._event: str | None = None
        self._id: str | None = None
        self._data: list[bytes] = []
        self._raw: list[bytes] = []

    def feed(self, chunk: bytes) -> list[Frame]:
        self._buffer += chunk
        if not self._started:
            if len(self._buffer) < 3 and b"\xef\xbb\xbf".startswith(self._buffer):
                return []
            if self._buffer.startswith(b"\xef\xbb\xbf"):
                del self._buffer[:3]
            self._started = True
        frames: list[Frame] = []
        start = 0
        while True:
            end = _line_end(self._buffer, start)
            if end is None:
                break
            line_end, next_start = end
            frame = self._line(
                bytes(self._buffer[start:line_end]),
                bytes(self._buffer[start:next_start]),
            )
            if frame is not None:
                frames.append(frame)
            start = next_start
        del self._buffer[:start]
        return frames

    def _line(self, line: bytes, raw: bytes) -> Frame | None:
        if not line:
            frame = None
            if self._data:
                frame = Frame(
                    self._event or "message",
                    self._id,
                    b"\n".join(self._data),
                    b"".join(self._raw) + raw,
                )
            self._clear()
            return frame
        if line.startswith(b":"):
            return None
        self._raw.append(raw)
        name, _, value = line.partition(b":")
        if value.startswith(b" "):
            value = value[1:]
        if name == b"event":
            self._event = value.decode()
        elif name == b"data":
            self._data.append(value)
        elif name == b"id" and b"\0" not in value:
            self._id = value.decode()
        return None


def _line_end(buffer: bytearray, start: int) -> tuple[int, int] | None:
    """The end of the line at `start` and the start of the next, or None."""
    lf = buffer.find(b"\n", start)
    cr = buffer.find(b"\r", start, lf if lf != -1 else len(buffer))
    if cr != -1:
        if cr + 1 == len(buffer):
            # A trailing CR may be the first half of a CRLF in the next chunk.
            return None
        return cr, cr + 2 if buffer[cr + 1 : cr + 2] == b"\n" else cr + 1
    if lf == -1:
        return None
    return lf, lf + 1


async def parse_frames(chunks: AsyncIterable[bytes]) -> AsyncIterator[Frame]:
    """Parse a stream of server-sent event bytes into frames."""
    reader = FrameReader()
    async for chunk in chunks:
        for frame in reader.feed(chunk):
            yield frame


class CellAnalysis(msgspec.Struct):
    """The names a cell defines, and the cells whose names it uses."""

    defs: tuple[str, ...]
    parents: tuple[protocol.CellId, ...] = ()


class _Analysis(msgspec.Struct):
    notebook_id: protocol.NotebookId
    document_etag: protocol.Etag
    cells: dict[protocol.CellId, CellAnalysis]


class _AnalysisMessage(msgspec.Struct):
    analysis: _Analysis


@dataclass(frozen=True)
class Snapshot:
    """A stream read up to `ready`: the opening frames and the ready cursor."""

    frames: tuple[Frame, ...]
    cursor: str

    def messages(self, event: str, type: type[T]) -> tuple[T, ...]:
        """Decode every frame named `event`, such as `cell` as `CellMessage`."""
        return tuple(
            frame.decode(type) for frame in self.frames if frame.event == event
        )

    @property
    def has_results(self) -> bool:
        """Whether the notebook holds the results of a run. They outlive the
        runtime that produced them."""
        return bool(self._ran())

    @property
    def has_live_results(self) -> bool:
        """Whether a cell has run in the notebook's live runtime, so that the
        variables it bound can be read."""
        live = {
            message.runtime.id
            for message in self.messages("runtime", protocol.RuntimeMessage)
            if not isinstance(message.runtime.state, protocol.RuntimeEnded)
        }
        return any(execution.runtime_id in live for execution in self._ran())

    @property
    def failed(self) -> tuple[FailedCell, ...]:
        """The cells that failed, in the notebook's order."""
        return failed_cells(
            (message.cell for message in self.messages("cell", protocol.CellMessage)),
            {
                message.execution.cell_id: message.execution
                for message in self.messages("execution", protocol.ExecutionMessage)
                if message.execution.cell_id is not None
            },
        )

    @property
    def busy(self) -> bool:
        """Whether a run is queued or running, or a runtime is starting."""
        return any(
            isinstance(message.runtime.state, protocol.RuntimeStarting)
            for message in self.messages("runtime", protocol.RuntimeMessage)
        ) or any(
            not isinstance(message.run.state, protocol.RunCompleted)
            for message in self.messages("run", protocol.RunMessage)
        )

    @property
    def in_editor(self) -> bool:
        """Whether marimo's editor has the notebook open. Its tabs attach as
        `client` with the identity of their session, and the protocol names
        `browser` and `editor` for such clients."""
        return any(
            message.attachment.identity is not None
            and message.attachment.kind in {"client", "browser", "editor"}
            for message in self.messages("attachment", protocol.AttachmentMessage)
        )

    @property
    def analysis(self) -> Mapping[protocol.CellId, CellAnalysis]:
        """What the host says of the current document's cells, or nothing."""
        documents = self.messages("document", protocol.DocumentMessage)
        analyses = self.messages("analysis", _AnalysisMessage)
        if not documents or not analyses:
            return {}
        document, latest = documents[-1].document, analyses[-1].analysis
        current = (latest.notebook_id, latest.document_etag) == (
            document.notebook_id,
            document.etag,
        )
        return latest.cells if current else {}

    def _ran(self) -> list[protocol.Execution]:
        """The executions of cells the notebook ran. As its editor opens,
        marimo renders the cells that hold markdown alone, before it runs the
        cell that defines `mo`. So an execution counts once each parent of its
        cell has one in the same runtime."""
        executions = [
            (message.execution.cell_id, message.execution)
            for message in self.messages("execution", protocol.ExecutionMessage)
            if message.execution.cell_id is not None
        ]
        analysis = self.analysis
        ran = {(execution.runtime_id, cell) for cell, execution in executions}
        return [
            execution
            for cell, execution in executions
            if cell not in analysis
            or all(
                (execution.runtime_id, parent) in ran
                for parent in analysis[cell].parents
            )
        ]


@dataclass(frozen=True)
class RuntimeStart:
    """What `runtime.start` answered."""

    runtime: protocol.Runtime
    started: bool
    """Whether this start created the runtime. The host answers `202` for a
    start that changes a runtime and `200` for one that finds it running."""


class UpstreamHost(Protocol):
    """One open connection to a marimo host.

    Owner: the context that opened the connection.
    `aclose` ends every open stream and reply with `Closed`, and every later
    call raises `Closed`. Calls are safe to make concurrently. Cancelling a
    call or leaving a stream or reply context releases its HTTP response.

    Calls raise `Unauthorized` when the host refuses the connection's token,
    `Rejected` for another problem below status 500, `Unreachable` for a
    transport failure, server error, or non-protocol answer, `TimedOut` when
    the host stays silent past the connection's deadline, and `Closed`.
    A connection never reconnects a stream on its own.
    """

    async def operations(self) -> frozenset[str]:
        """The operations the host advertises in its `host` record."""
        ...

    def forward(self, request: Forward) -> AbstractAsyncContextManager[Reply]:
        """Send a request below the host API base and stream its reply.

        Any status is a reply, including problems, except `401`, which
        raises `Unauthorized`: the host refused the connection's own token,
        which a reply would present as the requester's. Transport failures,
        deadlines, and closing raise too.
        """
        ...

    def events(
        self,
        notebook_id: protocol.NotebookId | None = None,
        *,
        cursor: str | None = None,
        kinds: Collection[str] = (),
        run_id: protocol.RunId | None = None,
    ) -> AbstractAsyncContextManager[AsyncIterator[Frame]]:
        """Open the catalog stream, or the stream of `notebook_id`.

        The stream starts with a snapshot ending in `ready`, or with the
        events after `cursor`. An unknown cursor yields `reset` and a fresh
        snapshot. `kinds` selects object kinds. `run_id` narrows a notebook
        stream to one run. The iterator ends when the host ends the stream.
        The stream is Studio's own: its attachment carries the identity
        `keys.IDENTITY`, so the gateway keeps it from the clients it relays to.
        """
        ...

    async def catalog(self) -> Snapshot:
        """Read the catalog stream to `ready`."""
        ...

    async def notebook(self, notebook_id: protocol.NotebookId) -> Snapshot:
        """Read the notebook stream to `ready`."""
        ...

    async def resolve(self, path: Path) -> protocol.NotebookId | None:
        """The current id of the notebook file at `path`, or None when the
        host serves no notebook there. Ids change when a host restarts."""
        ...

    async def start_runtime(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.StartRuntimeRequest,
        key: RequestKey,
    ) -> RuntimeStart:
        """`runtime.start`: the existing runtime, or a new one starting."""
        ...

    async def open_notebook(
        self, notebook_id: protocol.NotebookId, key: RequestKey
    ) -> str:
        """`notebook.open`: ask the host to show the notebook in its own
        interface. Returns the address it showed, which can carry the host's
        access token."""
        ...

    async def run(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.RunRequest,
        key: RequestKey,
    ) -> protocol.Run:
        """`runtime.run`: the accepted run. Its events carry `key`."""
        ...

    async def execute(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.ExecuteRequest,
        key: RequestKey,
    ) -> protocol.Run:
        """`runtime.execute`: the accepted run. Its events carry `key`."""
        ...

    async def follow_run(
        self, notebook_id: protocol.NotebookId, run_id: protocol.RunId
    ) -> protocol.Run:
        """Wait until the run is completed and return its final record.

        Raises `Uncertain` when the host retains no record of the run.
        """
        ...

    async def aclose(self) -> None:
        """Close the connection. Idempotent."""
        ...


class ReaderNotebooks(Protocol[T_co]):
    """Give each reader of one notebook a runtime of its own.

    A reader's runtime is a host for the notebook and what the composition
    assembles in front of it, the `T_co` a claim yields. It starts on the
    reader's first `start` or `claim` and runs until it is reclaimed: once it
    has held no claim for the idle timeout, when another reader needs its
    place, or at close. A reclaimed reader's next claim starts a new runtime.

    Owner: the composition that serves readers. `aclose` stops every runtime,
    and every later call raises `Closed`. Calls are safe to make
    concurrently, and one reader's start never waits for another's.
    `start` and `claim` raise `Full` when every runtime the limit allows
    holds a claim.
    """

    async def start(self, reader: ReaderId, /) -> None:
        """Start the reader's runtime unless it has one, without waiting for
        it to be ready."""
        ...

    def claim(self, reader: ReaderId, /) -> AbstractAsyncContextManager[T_co]:
        """Hold the reader's runtime while the context is open, starting it
        if needed. Entering waits until the runtime is ready and raises what
        its start raised, or `Closed` when it was reclaimed while starting.
        Cancelling the wait leaves the start running."""
        ...

    async def aclose(self) -> None:
        """Stop every runtime and return once they have stopped. Idempotent."""
        ...
