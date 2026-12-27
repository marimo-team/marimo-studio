"""How Studio reaches a marimo host: one connection, locators, and reader hosts.

`UpstreamHost.forward` takes paths relative to the host API base
(`/api/marimo/v1`). Bodies stay bytes. Studio decodes host messages with
the generated models in `_protocol`.
"""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import NewType, Protocol, TypeVar

import msgspec

from marimo_studio._host.keys import RequestKey
from marimo_studio._protocol import protocol

T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)
ReaderId = NewType("ReaderId", str)


@dataclass(frozen=True)
class NotebookRef:
    """A notebook a running host serves: the ID of the host's discovery
    record, and the host's ID of the notebook. A person writes it as
    `HOST_ID/NOTEBOOK_ID`."""

    host_id: str
    notebook_id: str

    def __str__(self) -> str:
        return f"{self.host_id}/{self.notebook_id}"

    @classmethod
    def parse(cls, text: str) -> NotebookRef:
        """Read `HOST_ID/NOTEBOOK_ID`. Raises `ValueError` for other text."""
        host_id, slash, notebook_id = text.partition("/")
        if not (host_id and slash and notebook_id):
            raise ValueError(f"Expected HOST_ID/NOTEBOOK_ID, received {text!r}")
        return cls(host_id, notebook_id)


class SelectionError(Exception):
    """No running host serves the notebook a `NotebookRef` names, or several
    serve the file a path names. `choices` holds the notebooks to choose
    from in that case."""

    def __init__(self, message: str, choices: Sequence[NotebookRef] = ()) -> None:
        super().__init__(message)
        self.choices = tuple(choices)


@dataclass(frozen=True)
class Launch:
    """How Studio starts marimo: `command` runs marimo, `arguments` are added
    to its `marimo edit`, and `environment` is the process's complete
    environment, by default this process's own."""

    command: Sequence[str]
    arguments: Sequence[str] = ()
    environment: Mapping[str, str] | None = None


@dataclass(frozen=True)
class PrivateCopy:
    """A private copy of the notebook's folder, served by a host Studio
    starts. Where the filesystem cannot clone files, the copy holds at most
    `limit` bytes. With `share_cache` it uses the notebook's cell cache."""

    limit: int | None = None
    share_cache: bool = True


class Credentials(Enum):
    """Which secrets a connection holds, and so which routes it reaches."""

    BEARER = "bearer"
    """The host token from the discovery record. It opens the host API only."""

    EDITOR = "editor"
    """The host token and the access token of a host Studio started.
    The access token also opens marimo's editor routes, such as `/sse`,
    `/api/kernel/*`, and `/@file/`."""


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
        """Whether the notebook holds the results of a cell. They outlive the
        runtime that produced them."""
        return any(execution.cell_id is not None for execution in self._executions())

    @property
    def has_live_results(self) -> bool:
        """Whether a cell has run in the notebook's live runtime, so that the
        variables it bound can be read."""
        live = {
            message.runtime.id
            for message in self.messages("runtime", protocol.RuntimeMessage)
            if not isinstance(message.runtime.state, protocol.RuntimeEnded)
        }
        return any(
            execution.cell_id is not None and execution.runtime_id in live
            for execution in self._executions()
        )

    def _executions(self) -> tuple[protocol.Execution, ...]:
        return tuple(
            message.execution
            for message in self.messages("execution", protocol.ExecutionMessage)
        )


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

    Calls raise `Rejected` for a problem below status 500, `Unreachable` for a
    transport failure, server error, or non-protocol answer, `TimedOut` when
    the host stays silent past the connection's deadline, and `Closed`.
    A connection never reconnects a stream on its own.
    """

    @property
    def credentials(self) -> Credentials: ...

    async def operations(self) -> frozenset[str]:
        """The operations the host advertises in its `host` record."""
        ...

    def forward(self, request: Forward) -> AbstractAsyncContextManager[Reply]:
        """Send a request below the host API base and stream its reply.

        Any status is a reply, including problems. Only transport failures,
        deadlines, and closing raise.
        """
        ...

    async def read_output_file(
        self, name: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        """Return the Content-Type and bytes of a virtual file by name.

        Return None when the host cannot supply the file at the length encoded
        in its name. Raises `FileTooLarge` above `max_bytes`. Requires editor access.
        """
        ...

    async def read_public_file(
        self, notebook_id: protocol.NotebookId, path: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        """Return the Content-Type and bytes of a file in a notebook's public directory.

        The path starts with `public/`. Return None for unavailable files.
        Raises `FileTooLarge` above `max_bytes`. Requires editor access.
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

    async def start(self, reader: ReaderId) -> None:
        """Start the reader's runtime unless it has one, without waiting for
        it to be ready."""
        ...

    def claim(self, reader: ReaderId) -> AbstractAsyncContextManager[T_co]:
        """Hold the reader's runtime while the context is open, starting it
        if needed. Entering waits until the runtime is ready and raises what
        its start raised, or `Closed` when it was reclaimed while starting.
        Cancelling the wait leaves the start running."""
        ...

    async def aclose(self) -> None:
        """Stop every runtime and return once they have stopped. Idempotent."""
        ...
