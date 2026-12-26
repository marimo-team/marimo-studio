"""`FakeHost` and the contract kit every `UpstreamHost` adapter passes.

Run the kit by subclassing `UpstreamHostContract` and providing two fixtures:
`notebook`, a notebook file with at least one cell that the host serves, and
`upstream`, an open connection to that host.

```python
class TestFakeHost(UpstreamHostContract):
    @pytest.fixture
    def notebook(self, tmp_path: Path) -> Path:
        return tmp_path / "small.py"

    @pytest.fixture
    async def upstream(self, notebook: Path) -> AsyncIterator[UpstreamHost]:
        async with FakeHost(notebook.parent) as host:
            host.add_notebook(notebook.name, ("answer",))
            yield host
```
"""

from __future__ import annotations

import math
import secrets
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Callable,
    Collection,
    Generator,
    Mapping,
    Sequence,
)
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
    contextmanager,
)
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, TypeVar, cast
from urllib.parse import parse_qs

import anyio
import msgspec
import pytest
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

from marimo_studio._host.errors import (
    Closed,
    FileTooLarge,
    Problem,
    Rejected,
    Unsupported,
)
from marimo_studio._host.keys import IDENTITY, RequestKey, new_key
from marimo_studio._host.operations import ROUTE_BY_OPERATION
from marimo_studio._protocol import protocol
from marimo_studio._upstream.marimo import follow, notebook_at
from marimo_studio._upstream.port import (
    Forward,
    Frame,
    Reply,
    RuntimeStart,
    Snapshot,
    UpstreamHost,
)

STABLE_OPERATIONS = frozenset(
    operation
    for operation in ROUTE_BY_OPERATION
    if not operation.startswith("studio.")
    and operation not in {"events", "notebook.events"}
)
Accepted = TypeVar("Accepted", protocol.Run, RuntimeStart)


def message(record: msgspec.Struct, **about: Any) -> bytes:
    """The data of the event that carries `record`, with its `request_id` and `time`."""
    name = type(record).__name__
    carrier = getattr(protocol, f"{name}Message")
    return msgspec.json.encode(carrier(**{name.lower(): record}, **about))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def accepted_run() -> bytes:
    """The body a host answers an accepted `runtime.run` with."""
    return msgspec.json.encode(
        protocol.Run(
            created_at=datetime(2026, 12, 18, tzinfo=timezone.utc),
            id=protocol.RunId("run-1"),
            notebook_id=protocol.NotebookId("nb-1"),
            origin=protocol.RunCellsOrigin(cell_ids=(protocol.CellId("cell-1"),)),
            runtime_id=protocol.RuntimeId("rt-1"),
            state=protocol.RunQueued(),
        )
    )


@dataclass(frozen=True)
class _Scripted:
    """How a run completes one cell's execution."""

    outcome: protocol.ExecutionOutcome
    media: protocol.Media | Callable[[str], protocol.Media] | None
    variables: tuple[protocol.Variable, ...]


@dataclass
class _Notebook:
    record: protocol.Notebook
    cells: tuple[protocol.Cell, ...]
    document: protocol.Document
    runtime: protocol.Runtime | None = None
    runs: dict[str, protocol.Run] = field(default_factory=dict)
    variables: dict[str, protocol.Variable] = field(default_factory=dict)
    attachments: dict[str, protocol.Attachment] = field(default_factory=dict)
    scripted: dict[str, _Scripted] = field(default_factory=dict)
    scratch: _Scripted | None = None
    slow_start: bool = False
    executions: dict[str, protocol.Execution] = field(default_factory=dict)
    outputs: dict[str, protocol.Output] = field(default_factory=dict)


@dataclass(frozen=True)
class _Entry:
    """One live event, delivered to the streams it belongs to."""

    frame: Frame
    streams: frozenset[protocol.NotebookId | None]
    kind: str
    run_id: str | None


@dataclass
class _Subscriber:
    stream: protocol.NotebookId | None
    kinds: frozenset[str]
    run_id: str | None
    send: MemoryObjectSendStream[Frame | None]


class _Stream:
    def __init__(self, receive: MemoryObjectReceiveStream[Frame | None]) -> None:
        self._receive = receive

    def __aiter__(self) -> _Stream:
        return self

    async def __anext__(self) -> Frame:
        try:
            frame = await self._receive.receive()
        except anyio.EndOfStream:
            raise StopAsyncIteration from None
        if frame is None:
            raise Closed("The connection to the host was closed")
        return frame


async def _raw(frames: AsyncIterator[Frame]) -> AsyncIterator[bytes]:
    async for frame in frames:
        yield frame.raw


async def _once(body: bytes) -> AsyncIterator[bytes]:
    yield body


class Credentials(Enum):
    """Which secrets a test host's connection holds."""

    BEARER = "bearer"
    EDITOR = "editor"


class FakeHost:
    """An in-memory `UpstreamHost` with one project rooted at `root`.

    A run completes as soon as the host accepts it, and fails when one of its
    executions fails. The notebook's snapshot
    retains every run and every execution, as marimo's does. Each notebook stream
    holds an attachment while it is open: `events` attaches with Studio's own
    identity, as `MarimoHost` does, and a forwarded stream with the identity
    its `Marimo-Attachment-Identity` header names. A forwarded
    `runtime.execute` runs as `execute` does. Script the rest with
    `add_notebook`, `script_cell` (the execution a run gives a cell),
    `script_scratch` (the execution `runtime.execute` gives its code), `bind`
    and `unbind` (a variable record), `publish` (a live event, such as an
    output), `reject` (the next call of an operation), `start_slowly` and
    `finish_start` (a runtime that stays `starting`),
    `reply` (the answer to a forwarded request), `output_files` (the virtual
    files the host has), `public_files` (the files a notebook serves),
    `end_runtime`, and `restart_runtime`.
    `forwarded` records the requests it received.
    """

    def __init__(
        self,
        root: Path,
        *,
        operations: Collection[str] = STABLE_OPERATIONS,
        credentials: Credentials = Credentials.BEARER,
    ) -> None:
        self._operations = tuple(operations)
        self._credentials = credentials
        self._epoch = secrets.token_hex(4)
        self._sequence = 0
        self._log: list[_Entry] = []
        self._subscribers: list[_Subscriber] = []
        self._notebooks: dict[str, _Notebook] = {}
        self._keys: dict[str, tuple[bytes, object]] = {}
        self._rejections: dict[str, list[Problem]] = {}
        self._replies: dict[
            tuple[str, str], tuple[int, tuple[tuple[str, str], ...], bytes]
        ] = {}
        self.output_files: dict[str, tuple[str, bytes]] = {}
        self.public_files: dict[tuple[protocol.NotebookId, str], tuple[str, bytes]] = {}
        self._closed = False
        self.project = protocol.Project(
            id=protocol.ProjectId("proj-fake"),
            message=None,
            name=root.name,
            operations=self._operations,
            root=str(root),
            status="indexed",
        )
        self.shown: list[protocol.NotebookId] = []
        self.forwarded: list[Forward] = []

    async def __aenter__(self) -> FakeHost:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    # Scripting

    def add_notebook(
        self,
        path: str,
        cells: Sequence[str],
        *,
        code: Mapping[str, str] | None = None,
    ) -> protocol.NotebookId:
        """Serve the notebook at `path` below the root, with named cells in
        document order. `code` gives a cell's source by name, and defaults
        to `None`."""
        notebook_id = protocol.NotebookId(
            f"nb-{len(self._notebooks)}-{secrets.token_hex(3)}"
        )
        records = tuple(
            protocol.Cell(
                code=(code or {}).get(name, "None"),
                code_fingerprint=protocol.CodeFingerprint(f"fake:{name}"),
                config=protocol.CellConfig(
                    column=None,
                    disabled=False,
                    expand_output=False,
                    hide_code=False,
                ),
                etag=protocol.Etag(f"etag-{name}"),
                id=protocol.CellId(f"cell-{name}"),
                name=name,
                notebook_id=notebook_id,
                version=1,
            )
            for name in cells
        )
        self._notebooks[notebook_id] = _Notebook(
            protocol.Notebook(
                id=notebook_id,
                modified_at=None,
                name=Path(path).stem,
                operations=self._operations,
                path=path,
                project_id=self.project.id,
            ),
            records,
            protocol.Document(
                app_config={},
                app_config_etag=protocol.Etag("etag-app"),
                etag=protocol.Etag("etag-document"),
                notebook_id=notebook_id,
                order=tuple(cell.id for cell in records),
                order_etag=protocol.Etag("etag-order"),
                saved_etag=protocol.Etag("etag-document"),
                version=1,
            ),
        )
        return notebook_id

    def permit(
        self, notebook_id: protocol.NotebookId, operations: Collection[str]
    ) -> Frame:
        """Replace a notebook's operations and publish its updated record."""
        notebook = self._notebook(notebook_id)
        notebook.record = msgspec.structs.replace(
            notebook.record, operations=tuple(operations)
        )
        return self._publish(
            frozenset({None, notebook_id}),
            "notebook",
            message(notebook.record, time=_now()),
            None,
        )

    def move(self, notebook_id: protocol.NotebookId, path: str | None) -> Frame:
        """Give a notebook a new path, or none, and publish its updated record."""
        notebook = self._notebook(notebook_id)
        notebook.record = msgspec.structs.replace(notebook.record, path=path)
        return self._publish(
            frozenset({None, notebook_id}),
            "notebook",
            message(notebook.record, time=_now()),
            None,
        )

    def script_cell(
        self,
        notebook_id: protocol.NotebookId,
        cell: str,
        *,
        outcome: protocol.ExecutionOutcome | None = None,
        media: protocol.Media | None = None,
        variables: Sequence[protocol.Variable] = (),
    ) -> None:
        """Complete the cell's execution in every later run of it with
        `outcome`, `succeeded` by default, show `media`, and bind
        `variables`. The execution takes the id the variables name, so a
        `FakeValueReader` that defined them reads them."""
        self._notebook(notebook_id).scripted[f"cell-{cell}"] = _Scripted(
            outcome or protocol.SucceededOutcome(), media, tuple(variables)
        )

    def script_scratch(
        self,
        notebook_id: protocol.NotebookId,
        *,
        outcome: protocol.ExecutionOutcome | None = None,
        media: protocol.Media | Callable[[str], protocol.Media] | None = None,
    ) -> None:
        """Give every later `runtime.execute` of the notebook a scratch
        execution that completes with `outcome`, `succeeded` by default, and
        shows `media`, or what `media` gives for the code the run executes."""
        self._notebook(notebook_id).scratch = _Scripted(
            outcome or protocol.SucceededOutcome(), media, ()
        )

    def publish(
        self,
        notebook_id: protocol.NotebookId | None,
        event: str,
        data: bytes,
        *,
        run_id: protocol.RunId | None = None,
    ) -> Frame:
        """Send a live event, such as a `marimo` notification, and return it
        with its cursor."""
        return self._publish(frozenset({notebook_id}), event, data, run_id)

    def bind(
        self, notebook_id: protocol.NotebookId, variable: protocol.Variable
    ) -> Frame:
        """Record the variable in the notebook's snapshot and publish it."""
        self._notebook(notebook_id).variables[variable.id] = variable
        return self._publish(
            frozenset({notebook_id}),
            "variable",
            message(variable, time=_now()),
            None,
        )

    def unbind(self, notebook_id: protocol.NotebookId, variable_id: str) -> Frame:
        """Remove the variable record and publish its removal."""
        del self._notebook(notebook_id).variables[variable_id]
        return self._publish(
            frozenset({notebook_id}),
            "variable.removed",
            msgspec.json.encode({"id": variable_id}),
            None,
        )

    def reject(self, operation: str, problem: Problem) -> None:
        """Answer the next call of `operation` with `problem`."""
        self._rejections.setdefault(operation, []).append(problem)

    def reply(
        self,
        method: str,
        path: str,
        status: int,
        body: bytes = b"",
        headers: Mapping[str, str] | None = None,
    ) -> None:
        """Answer forwarded requests for `method` and `path`."""
        self._replies[(method, path)] = (
            status,
            tuple((headers or {}).items()),
            body,
        )

    def edit_unsaved(self, notebook_id: protocol.NotebookId) -> None:
        """Accept a change marimo has not saved: the document's etag runs
        ahead of its saved etag, as after a keystroke in marimo's editor."""
        notebook = self._notebook(notebook_id)
        notebook.document = msgspec.structs.replace(
            notebook.document,
            etag=protocol.Etag(f"etag-{secrets.token_hex(4)}"),
            version=notebook.document.version + 1,
        )

    def save(self, notebook_id: protocol.NotebookId) -> None:
        """Persist the document, as marimo's save or autosave does."""
        notebook = self._notebook(notebook_id)
        notebook.document = msgspec.structs.replace(
            notebook.document, saved_etag=notebook.document.etag
        )

    def start_slowly(self, notebook_id: protocol.NotebookId) -> None:
        """Keep the notebook's next runtime `starting` until `finish_start`,
        as marimo does while it installs a sandboxed notebook's packages. A
        run sent meanwhile is a `conflict`, as marimo answers it."""
        self._notebook(notebook_id).slow_start = True

    def finish_start(self, notebook_id: protocol.NotebookId) -> protocol.Runtime:
        """Make the notebook's starting runtime ready."""
        notebook = self._notebook(notebook_id)
        assert notebook.runtime is not None, "The notebook has no runtime"
        assert isinstance(notebook.runtime.state, protocol.RuntimeStarting)
        ready = msgspec.structs.replace(notebook.runtime, state=protocol.RuntimeReady())
        return self._set_runtime(notebook, ready, new_key())

    def end_runtime(self, notebook_id: protocol.NotebookId) -> protocol.Runtime:
        """End the notebook's runtime, as a kernel that exited does."""
        notebook = self._notebook(notebook_id)
        assert notebook.runtime is not None, "The notebook has no runtime"
        ended = msgspec.structs.replace(
            notebook.runtime,
            state=protocol.RuntimeEnded(
                ended_at=_now(), outcome=protocol.RuntimeStoppedOutcome()
            ),
        )
        return self._set_runtime(notebook, ended, new_key())

    def restart_runtime(self, notebook_id: protocol.NotebookId) -> protocol.Runtime:
        """Replace the notebook's runtime with a new, ready one."""
        notebook = self._notebook(notebook_id)
        notebook.runtime = None
        return self._start(notebook, new_key()).runtime

    # UpstreamHost

    @property
    def credentials(self) -> Credentials:
        return self._credentials

    async def operations(self) -> frozenset[str]:
        self._check()
        return frozenset(self._operations)

    @asynccontextmanager
    async def forward(self, request: Forward) -> AsyncGenerator[Reply]:
        self._check()
        self.forwarded.append(request)
        scripted = self._replies.get((request.method, request.path))
        if scripted is not None:
            status, headers, body = scripted
            yield Reply(status, headers, _once(body))
            return
        executed = await self._executed(request)
        if executed is not None:
            yield executed
            return
        stream = self._stream_of(request)
        if stream is None:
            yield _problem_reply(
                protocol.NotFoundProblem(detail=f"No route {request.path}")
            )
            return
        notebook_id, query = stream
        if notebook_id is not None and notebook_id not in self._notebooks:
            yield _problem_reply(
                protocol.NotFoundProblem(detail=f"No notebook {notebook_id}")
            )
            return
        headers = {name.lower(): value for name, value in request.headers}
        async with self._events(
            notebook_id,
            cursor=headers.get("last-event-id", query.get("cursor", [None])[0]),
            kinds=",".join(query.get("kinds", ())).split(",")
            if "kinds" in query
            else (),
            run_id=protocol.RunId(query["run_id"][0]) if "run_id" in query else None,
            identity=headers.get("marimo-attachment-identity"),
            kind=headers.get("marimo-attachment-kind", "client"),
        ) as frames:
            yield Reply(
                200,
                (("content-type", "text/event-stream; charset=utf-8"),),
                _raw(frames),
            )

    def files(self) -> FakeFiles:
        """A `NotebookFiles` reading the scripted `output_files` and
        `public_files` of this host."""
        return FakeFiles(self)

    def _file(
        self, output: tuple[str, bytes] | None, max_bytes: int
    ) -> tuple[str, bytes] | None:
        self._check()
        if self._credentials is not Credentials.EDITOR:
            raise Unsupported("Notebook files require the host's access token")
        if output is not None and len(output[1]) > max_bytes:
            raise FileTooLarge(f"Notebook files must be at most {max_bytes} bytes")
        return output

    def events(
        self,
        notebook_id: protocol.NotebookId | None = None,
        *,
        cursor: str | None = None,
        kinds: Collection[str] = (),
        run_id: protocol.RunId | None = None,
    ) -> AbstractAsyncContextManager[AsyncIterator[Frame]]:
        return self._events(
            notebook_id,
            cursor=cursor,
            kinds=kinds,
            run_id=run_id,
            identity=IDENTITY,
            kind="studio",
        )

    @contextmanager
    def attached(
        self, notebook_id: protocol.NotebookId, identity: str, *, kind: str = "client"
    ) -> Generator[None]:
        """Attach another client to the notebook. marimo's editor attaches as
        `client`."""
        notebook = self._notebook(notebook_id)
        attachment = self._attach(notebook, identity, kind)
        yield
        self._detach(notebook, attachment)

    @asynccontextmanager
    async def _events(
        self,
        notebook_id: protocol.NotebookId | None,
        *,
        cursor: str | None,
        kinds: Collection[str],
        run_id: protocol.RunId | None,
        identity: str | None,
        kind: str,
    ) -> AsyncGenerator[AsyncIterator[Frame]]:
        self._check()
        if notebook_id is None and run_id is not None:
            raise ValueError("run_id narrows a notebook stream")
        notebook = None if notebook_id is None else self._notebook(notebook_id)
        attachment = (
            None if notebook is None else self._attach(notebook, identity, kind)
        )
        wanted = frozenset(kinds)
        send, receive = anyio.create_memory_object_stream[Frame | None](math.inf)
        subscriber = _Subscriber(notebook_id, wanted, run_id, send)
        for frame in self._opening(subscriber, cursor):
            send.send_nowait(frame)
        self._subscribers.append(subscriber)
        try:
            async with receive:
                yield _Stream(receive)
        finally:
            self._subscribers.remove(subscriber)
            send.close()
            if notebook is not None and attachment is not None and not self._closed:
                self._detach(notebook, attachment)

    async def catalog(self) -> Snapshot:
        return self._snapshot(None)

    async def notebook(self, notebook_id: protocol.NotebookId) -> Snapshot:
        self._check()
        self._notebook(notebook_id)
        return self._snapshot(notebook_id)

    async def resolve(self, path: Path) -> protocol.NotebookId | None:
        self._check()
        return notebook_at(self._snapshot(None), path)

    async def start_runtime(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.StartRuntimeRequest,
        key: RequestKey,
    ) -> RuntimeStart:
        return self._mutate(
            "runtime.start",
            notebook_id,
            request,
            key,
            lambda notebook: self._start(notebook, key),
        )

    async def open_notebook(
        self, notebook_id: protocol.NotebookId, key: RequestKey
    ) -> str:
        self._check()
        self._notebook(notebook_id)
        self.shown.append(notebook_id)
        return f"http://localhost:2718/lab/?file={notebook_id}&access_token=secret"

    async def run(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.RunRequest,
        key: RequestKey,
    ) -> protocol.Run:
        def accept(notebook: _Notebook) -> protocol.Run:
            cells = {cell.id for cell in notebook.cells}
            for cell in request.cells:
                if cell.id not in cells:
                    raise Rejected(
                        protocol.NotFoundProblem(detail=f"No cell {cell.id}")
                    )
            return self._run(
                notebook,
                protocol.RunCellsOrigin(
                    cell_ids=tuple(cell.id for cell in request.cells)
                ),
                key,
            )

        return self._mutate("runtime.run", notebook_id, request, key, accept)

    async def execute(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.ExecuteRequest,
        key: RequestKey,
    ) -> protocol.Run:
        return self._mutate(
            "runtime.execute",
            notebook_id,
            request,
            key,
            lambda notebook: self._run(
                notebook, protocol.RunCodeOrigin(code=request.code), key
            ),
        )

    async def follow_run(
        self, notebook_id: protocol.NotebookId, run_id: protocol.RunId
    ) -> protocol.Run:
        async with self.events(notebook_id, kinds=("run",), run_id=run_id) as stream:
            return await follow(stream, run_id)

    def connection(self) -> UpstreamHost:
        """One connection to this host, which goes on once it closes."""
        return cast("UpstreamHost", _Connection(self))

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        for subscriber in self._subscribers:
            subscriber.send.send_nowait(None)

    # Internals

    def _check(self) -> None:
        if self._closed:
            raise Closed("The connection to the host was closed")

    def _notebook(self, notebook_id: str) -> _Notebook:
        notebook = self._notebooks.get(notebook_id)
        if notebook is None:
            raise Rejected(
                protocol.NotFoundProblem(detail=f"No notebook {notebook_id}")
            )
        return notebook

    def _cursor(self) -> str:
        return f"{self._epoch}-{self._sequence}"

    async def _executed(self, request: Forward) -> Reply | None:
        """The answer to a forwarded `runtime.execute`, or None for another
        request."""
        parts = request.path.strip("/").split("/")
        if request.method != "POST" or (
            len(parts) != 4
            or parts[0] != "notebooks"
            or parts[2:] != ["runtime", "execute"]
        ):
            return None
        headers = {name.lower(): value for name, value in request.headers}
        try:
            run = await self.execute(
                protocol.NotebookId(parts[1]),
                msgspec.json.decode(request.body, type=protocol.ExecuteRequest),
                RequestKey(headers["idempotency-key"]),
            )
        except Rejected as error:
            return _problem_reply(error.problem)
        return Reply(
            202,
            (("content-type", "application/json"),),
            _once(msgspec.json.encode(run)),
        )

    def _stream_of(
        self, request: Forward
    ) -> tuple[protocol.NotebookId | None, dict[str, list[str]]] | None:
        if request.method != "GET":
            return None
        query = parse_qs(request.query)
        parts = request.path.strip("/").split("/")
        if parts == ["events"]:
            return None, query
        if len(parts) == 3 and parts[0] == "notebooks" and parts[2] == "events":
            return protocol.NotebookId(parts[1]), query
        return None

    def _mutate(
        self,
        operation: str,
        notebook_id: protocol.NotebookId,
        request: msgspec.Struct,
        key: RequestKey,
        apply: Callable[[_Notebook], Accepted],
    ) -> Accepted:
        self._check()
        rejections = self._rejections.get(operation)
        if rejections:
            raise Rejected(rejections.pop(0))
        fingerprint = msgspec.json.encode([operation, notebook_id, request])
        if key in self._keys:
            seen, result = self._keys[key]
            if seen != fingerprint:
                raise Rejected(
                    protocol.ConflictProblem(
                        detail="The key was used for another request"
                    )
                )
            return cast(Accepted, result)
        result = apply(self._notebook(notebook_id))
        self._keys[key] = (fingerprint, result)
        return result

    def _attach(
        self, notebook: _Notebook, identity: str | None, kind: str
    ) -> protocol.Attachment:
        attachment = protocol.Attachment(
            created_at=_now(),
            id=protocol.AttachmentId(f"att-{secrets.token_hex(4)}"),
            identity=identity,
            kind=kind,
            name=None,
            notebook_id=notebook.record.id,
        )
        notebook.attachments[attachment.id] = attachment
        self._publish(
            frozenset({None, notebook.record.id}),
            "attachment",
            message(attachment, time=_now()),
            None,
        )
        return attachment

    def _detach(self, notebook: _Notebook, attachment: protocol.Attachment) -> None:
        del notebook.attachments[attachment.id]
        self._publish(
            frozenset({None, notebook.record.id}),
            "attachment.removed",
            msgspec.json.encode({"id": attachment.id, "time": _now()}),
            None,
        )

    def _start(self, notebook: _Notebook, key: RequestKey) -> RuntimeStart:
        if notebook.runtime is not None:
            return RuntimeStart(notebook.runtime, started=False)
        runtime = protocol.Runtime(
            created_at=_now(),
            id=protocol.RuntimeId(f"rt-{secrets.token_hex(4)}"),
            marimo_version=None,
            notebook_id=notebook.record.id,
            state=protocol.RuntimeStarting(message=None),
        )
        return RuntimeStart(self._set_runtime(notebook, runtime, key), started=True)

    def _set_runtime(
        self, notebook: _Notebook, runtime: protocol.Runtime, key: str
    ) -> protocol.Runtime:
        notebook.runtime = runtime
        data = message(runtime, request_id=key, time=_now())
        self._publish(
            frozenset({None, notebook.record.id}),
            "runtime",
            data,
            None,
        )
        if isinstance(runtime.state, protocol.RuntimeStarting):
            if notebook.slow_start:
                notebook.slow_start = False
                return runtime
            self._set_runtime(
                notebook,
                msgspec.structs.replace(runtime, state=protocol.RuntimeReady()),
                key,
            )
        return runtime

    def _run(
        self, notebook: _Notebook, origin: protocol.RunOrigin, key: RequestKey
    ) -> protocol.Run:
        if notebook.runtime is None:
            raise Rejected(
                protocol.NoRuntimeProblem(
                    detail=f"Notebook {notebook.record.id} has no runtime"
                )
            )
        if isinstance(notebook.runtime.state, protocol.RuntimeStarting):
            raise Rejected(protocol.ConflictProblem(detail="the runtime is starting."))
        accepted = protocol.Run(
            created_at=_now(),
            id=protocol.RunId(f"run-{secrets.token_hex(4)}"),
            notebook_id=notebook.record.id,
            origin=origin,
            runtime_id=notebook.runtime.id,
            state=protocol.RunQueued(),
        )
        started = _now()
        running = msgspec.structs.replace(
            accepted, state=protocol.RunRunning(started_at=started)
        )
        for run in (accepted, running):
            self._publish_run(notebook, run, key)
        executions: list[tuple[str | None, _Scripted]] = []
        if isinstance(origin, protocol.RunCellsOrigin):
            for cell_id in origin.cell_ids:
                scripted = notebook.scripted.get(cell_id)
                if scripted is not None:
                    executions.append((cell_id, scripted))
        elif notebook.scratch is not None:
            executions.append((None, notebook.scratch))
        for cell_id, scripted in executions:
            self._execute(notebook, accepted, cell_id, scripted, key)
        failed = any(
            isinstance(scripted.outcome, protocol.ExecutionFailedOutcome)
            for _, scripted in executions
        )
        completed = msgspec.structs.replace(
            accepted,
            state=protocol.RunCompleted(
                completed_at=_now(),
                outcome=protocol.RunFailedOutcome(message=None)
                if failed
                else protocol.SucceededOutcome(),
                started_at=started,
            ),
        )
        self._publish_run(notebook, completed, key)
        return accepted

    def _publish_run(
        self, notebook: _Notebook, run: protocol.Run, key: RequestKey
    ) -> None:
        notebook.runs[run.id] = run
        data = message(run, request_id=key, time=_now())
        self._publish(
            frozenset({notebook.record.id}),
            "run",
            data,
            run.id,
        )

    def _execute(
        self,
        notebook: _Notebook,
        run: protocol.Run,
        cell_id: str | None,
        scripted: _Scripted,
        key: RequestKey,
    ) -> None:
        """Complete one execution in `run` as `scripted` says: the cell's, or
        the scratch execution of the run's code when `cell_id` is None."""
        cell = (
            None
            if cell_id is None
            else next(cell for cell in notebook.cells if cell.id == cell_id)
        )
        execution_id = (
            scripted.variables[0].execution_id
            if scripted.variables
            else protocol.ExecutionId(f"ex-{secrets.token_hex(4)}")
        )
        execution = protocol.Execution(
            caused_by_id=None,
            cell_id=None if cell is None else cell.id,
            code_fingerprint=protocol.CodeFingerprint("fake:scratch")
            if cell is None
            else cell.code_fingerprint,
            created_at=_now(),
            id=execution_id,
            run_id=run.id,
            runtime_id=run.runtime_id,
            state=protocol.ExecutionCompleted(
                completed_at=_now(),
                depends_on={},
                outcome=scripted.outcome,
                started_at=_now(),
            ),
        )
        media = scripted.media
        if not (media is None or isinstance(media, protocol.Media)):
            assert isinstance(run.origin, protocol.RunCodeOrigin)
            media = media(run.origin.code)
        output = protocol.Output(
            execution_id=execution_id,
            id=protocol.ItemId(f"{execution_id}-output"),
            media=media,
        )
        notebook.executions[execution_id] = execution
        notebook.outputs[execution_id] = output
        streams = frozenset({notebook.record.id})
        for kind, body in (("execution", execution), ("output", output)):
            data = message(body, request_id=key, time=_now())
            self._publish(streams, kind, data, run.id)
        for variable in scripted.variables:
            notebook.variables[variable.id] = variable
            data = message(variable, request_id=key, time=_now())
            self._publish(streams, "variable", data, run.id)

    def _publish(
        self,
        streams: frozenset[protocol.NotebookId | None],
        event: str,
        data: bytes,
        run_id: str | None,
    ) -> Frame:
        self._sequence += 1
        frame = Frame.of(event, data, self._cursor())
        entry = _Entry(frame, streams, event.split(".")[0], run_id)
        self._log.append(entry)
        for subscriber in self._subscribers:
            if _delivers(subscriber, entry):
                subscriber.send.send_nowait(frame)
        return frame

    def _snapshot(self, notebook_id: protocol.NotebookId | None) -> Snapshot:
        self._check()
        frames = tuple(self._records(notebook_id, frozenset(), None))
        return Snapshot(frames, self._cursor())

    def _records(
        self,
        notebook_id: protocol.NotebookId | None,
        kinds: frozenset[str],
        run_id: str | None,
    ) -> list[Frame]:
        records: list[tuple[str, msgspec.Struct]] = []
        if notebook_id is None:
            records.append(("host", protocol.Host(operations=self._operations)))
            records.append(("project", self.project))
            records.extend(
                ("notebook", notebook.record) for notebook in self._notebooks.values()
            )
            records.extend(
                ("runtime", notebook.runtime)
                for notebook in self._notebooks.values()
                if notebook.runtime is not None
            )
            records.extend(
                ("attachment", attachment)
                for notebook in self._notebooks.values()
                for attachment in notebook.attachments.values()
            )
        else:
            notebook = self._notebooks[notebook_id]
            if run_id is None:
                records.append(("notebook", notebook.record))
                records.extend(("cell", cell) for cell in notebook.cells)
                records.append(("document", notebook.document))
                if notebook.runtime is not None:
                    records.append(("runtime", notebook.runtime))
                records.extend(
                    ("attachment", attachment)
                    for attachment in notebook.attachments.values()
                )
                records.extend(
                    ("variable", variable) for variable in notebook.variables.values()
                )
            records.extend(
                ("execution", execution)
                for execution in notebook.executions.values()
                if run_id is None or execution.run_id == run_id
            )
            records.extend(
                ("output", notebook.outputs[execution_id])
                for execution_id, execution in notebook.executions.items()
                if run_id is None or execution.run_id == run_id
            )
            records.extend(
                ("run", run)
                for run in notebook.runs.values()
                if run_id is None or run.id == run_id
            )
        return [
            Frame.of(kind, msgspec.json.encode({kind: body}))
            for kind, body in records
            if not kinds or kind in kinds
        ]

    def _opening(self, subscriber: _Subscriber, cursor: str | None) -> list[Frame]:
        ready = Frame.of("ready", b"{}", self._cursor())
        snapshot = self._records(subscriber.stream, subscriber.kinds, subscriber.run_id)
        if cursor is None:
            return [*snapshot, ready]
        epoch, _, position = cursor.rpartition("-")
        if (
            epoch != self._epoch
            or not position.isdigit()
            or int(position) > self._sequence
        ):
            return [Frame.of("reset", b"{}"), *snapshot, ready]
        missed = self._log[int(position) :]
        return [
            *(entry.frame for entry in missed if _delivers(subscriber, entry)),
            ready,
        ]


class FakeFiles:
    """A `NotebookFiles` over a `FakeHost`'s scripted files."""

    def __init__(self, host: FakeHost) -> None:
        self._host = host

    async def read_output_file(
        self, name: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        return self._host._file(self._host.output_files.get(name), max_bytes)

    async def read_public_file(
        self, notebook_id: protocol.NotebookId, path: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        return self._host._file(
            self._host.public_files.get((notebook_id, path)), max_bytes
        )


def _delivers(subscriber: _Subscriber, entry: _Entry) -> bool:
    return (
        subscriber.stream in entry.streams
        and (not subscriber.kinds or entry.kind in subscriber.kinds)
        and (subscriber.run_id is None or subscriber.run_id == entry.run_id)
    )


def _problem_reply(problem: Problem) -> Reply:
    return Reply(
        problem.status,
        (("content-type", "application/problem+json"),),
        _once(msgspec.json.encode(problem)),
    )


# Contract kit


async def until_ready(frames: AsyncIterator[Frame]) -> list[Frame]:
    """Read a stream through `ready` and return the frames before it."""
    seen: list[Frame] = []
    async for frame in frames:
        if frame.event == "ready":
            return seen
        seen.append(frame)
    raise AssertionError("The stream ended before `ready`")


# Waits in the kit are bounded so a broken adapter fails instead of hanging.
DEADLINE = 60.0


@pytest.mark.anyio
class UpstreamHostContract:
    """Behavior every `UpstreamHost` adapter guarantees."""

    @pytest.fixture
    def notebook(self) -> Path:
        raise NotImplementedError

    @pytest.fixture
    async def upstream(self, notebook: Path) -> AsyncIterator[UpstreamHost]:
        raise NotImplementedError
        yield

    async def _served(
        self, upstream: UpstreamHost, notebook: Path
    ) -> protocol.NotebookId:
        notebook_id = await upstream.resolve(notebook)
        assert notebook_id is not None
        return notebook_id

    async def _first_cell(
        self, upstream: UpstreamHost, notebook_id: protocol.NotebookId
    ) -> protocol.Cell:
        snapshot = await upstream.notebook(notebook_id)
        return snapshot.messages("cell", protocol.CellMessage)[0].cell

    async def test_advertises_the_runtime_operations(
        self, upstream: UpstreamHost
    ) -> None:
        assert {
            "runtime.start",
            "runtime.run",
            "runtime.execute",
        } <= await upstream.operations()

    async def test_catalog_starts_with_the_host_and_ends_at_a_cursor(
        self, upstream: UpstreamHost
    ) -> None:
        snapshot = await upstream.catalog()

        assert snapshot.frames[0].event == "host"
        assert snapshot.cursor
        assert all(frame.id is None for frame in snapshot.frames)

    async def test_resolves_a_served_notebook_to_its_catalog_id(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await upstream.resolve(notebook)

        catalog = await upstream.catalog()
        ids = {
            message.notebook.id
            for message in catalog.messages("notebook", protocol.NotebookMessage)
        }
        assert notebook_id in ids

    async def test_resolves_an_unserved_path_to_none(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        assert await upstream.resolve(notebook.with_name("absent.py")) is None

    async def test_notebook_snapshot_holds_its_cells(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        snapshot = await upstream.notebook(await self._served(upstream, notebook))

        assert snapshot.messages("cell", protocol.CellMessage)
        assert snapshot.cursor

    async def test_kinds_select_what_a_stream_sends(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)

        async with upstream.events(notebook_id, kinds=("cell",)) as frames:
            opening = await until_ready(frames)

        assert opening
        assert {frame.event for frame in opening} == {"cell"}

    async def test_a_live_event_carries_its_cursor_and_request_key(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)
        key = new_key()

        with anyio.fail_after(DEADLINE):
            async with upstream.events(notebook_id, kinds=("runtime",)) as frames:
                await until_ready(frames)
                await upstream.start_runtime(
                    notebook_id, protocol.StartRuntimeRequest(), key
                )
                frame = await frames.__anext__()

        assert frame.event == "runtime"
        assert frame.id
        assert frame.decode(protocol.RuntimeMessage).request_id == key

    async def test_a_start_says_whether_it_created_the_runtime(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)

        with anyio.fail_after(DEADLINE):
            first = await upstream.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), new_key()
            )
            again = await upstream.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), new_key()
            )

        assert first.started
        assert not again.started
        assert again.runtime.id == first.runtime.id

    async def test_a_cursor_replays_the_events_after_it(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)
        before = await upstream.notebook(notebook_id)
        key = new_key()
        with anyio.fail_after(DEADLINE):
            async with upstream.events(notebook_id, kinds=("runtime",)) as frames:
                await until_ready(frames)
                await upstream.start_runtime(
                    notebook_id, protocol.StartRuntimeRequest(), key
                )
                live = await frames.__anext__()

            async with upstream.events(
                notebook_id, cursor=before.cursor, kinds=("runtime",)
            ) as frames:
                replayed = await until_ready(frames)

        assert live.id in [frame.id for frame in replayed]

    async def test_an_unknown_cursor_resets_the_stream(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)

        async with upstream.events(notebook_id, cursor="unknown-1") as frames:
            first = await frames.__anext__()

        assert first.event == "reset"

    async def test_a_run_is_followed_to_completion(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)
        cell = await self._first_cell(upstream, notebook_id)
        await upstream.start_runtime(
            notebook_id, protocol.StartRuntimeRequest(), new_key()
        )

        with anyio.fail_after(DEADLINE):
            run = await upstream.run(
                notebook_id,
                protocol.RunRequest(cells=(protocol.RequestedCell(id=cell.id),)),
                new_key(),
            )
            done = await upstream.follow_run(notebook_id, run.id)

        assert done.id == run.id
        assert isinstance(done.state, protocol.RunCompleted)
        assert isinstance(done.state.outcome, protocol.SucceededOutcome)

    async def test_executed_code_is_followed_to_completion(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)
        await upstream.start_runtime(
            notebook_id, protocol.StartRuntimeRequest(), new_key()
        )

        with anyio.fail_after(DEADLINE):
            run = await upstream.execute(
                notebook_id, protocol.ExecuteRequest(code="1 + 1"), new_key()
            )
            done = await upstream.follow_run(notebook_id, run.id)

        assert isinstance(done.state, protocol.RunCompleted)
        assert isinstance(done.origin, protocol.RunCodeOrigin)

    async def test_a_repeated_key_returns_the_same_run(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)
        await upstream.start_runtime(
            notebook_id, protocol.StartRuntimeRequest(), new_key()
        )
        key = new_key()
        request = protocol.ExecuteRequest(code="1 + 1")

        first = await upstream.execute(notebook_id, request, key)
        again = await upstream.execute(notebook_id, request, key)

        assert again.id == first.id

    async def test_a_key_reused_for_another_request_is_rejected(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)
        await upstream.start_runtime(
            notebook_id, protocol.StartRuntimeRequest(), new_key()
        )
        key = new_key()
        await upstream.execute(notebook_id, protocol.ExecuteRequest(code="1"), key)

        with pytest.raises(Rejected) as rejected:
            await upstream.execute(notebook_id, protocol.ExecuteRequest(code="2"), key)

        assert isinstance(rejected.value.problem, protocol.ConflictProblem)

    async def test_execute_without_a_runtime_is_rejected(
        self, upstream: UpstreamHost, notebook: Path
    ) -> None:
        notebook_id = await self._served(upstream, notebook)

        with pytest.raises(Rejected) as rejected:
            await upstream.execute(
                notebook_id, protocol.ExecuteRequest(code="1"), new_key()
            )

        assert isinstance(rejected.value.problem, protocol.NoRuntimeProblem)

    async def test_a_call_on_an_unknown_notebook_is_rejected(
        self, upstream: UpstreamHost
    ) -> None:
        with pytest.raises(Rejected) as rejected:
            await upstream.start_runtime(
                protocol.NotebookId("nb-absent"),
                protocol.StartRuntimeRequest(),
                new_key(),
            )

        assert isinstance(rejected.value.problem, protocol.NotFoundProblem)

    async def test_forward_streams_the_reply_bytes(
        self, upstream: UpstreamHost
    ) -> None:
        received = b""
        with anyio.fail_after(DEADLINE):
            async with upstream.forward(
                Forward(
                    "GET",
                    "/events",
                    query="kinds=host",
                    headers=(("Accept", "text/event-stream"),),
                )
            ) as reply:
                async for chunk in reply.body:
                    received += chunk
                    if b"event: ready" in received:
                        break

        assert reply.status == 200
        assert received.startswith(b"event: host\n")

    async def test_forward_answers_a_problem_as_a_reply(
        self, upstream: UpstreamHost
    ) -> None:
        async with upstream.forward(
            Forward("GET", "/notebooks/nb-absent/events")
        ) as reply:
            body = b"".join([chunk async for chunk in reply.body])

        assert reply.status == 404
        problem = msgspec.json.decode(body, type=protocol.Problem)
        assert isinstance(problem, protocol.NotFoundProblem)

    async def test_forward_authenticates_with_the_connection_token(
        self, upstream: UpstreamHost
    ) -> None:
        async with upstream.forward(
            Forward(
                "GET",
                "/events",
                query="kinds=host",
                headers=(("Authorization", "Bearer not-the-host-token"),),
            )
        ) as reply:
            status = reply.status

        assert status == 200

    async def test_calls_after_close_raise_closed(self, upstream: UpstreamHost) -> None:
        await upstream.aclose()

        with pytest.raises(Closed):
            await upstream.operations()

    async def test_streams_after_close_raise_closed(
        self, upstream: UpstreamHost
    ) -> None:
        await upstream.aclose()

        with pytest.raises(Closed):
            async with upstream.events():
                pass

    async def test_forwards_after_close_raise_closed(
        self, upstream: UpstreamHost
    ) -> None:
        await upstream.aclose()

        with pytest.raises(Closed):
            async with upstream.forward(Forward("GET", "/events")):
                pass

    async def test_close_ends_an_open_stream(self, upstream: UpstreamHost) -> None:
        ended: list[BaseException] = []

        async def read(frames: AsyncIterator[Frame]) -> None:
            try:
                await frames.__anext__()
            except Closed as error:
                ended.append(error)

        with anyio.fail_after(DEADLINE):
            async with upstream.events(kinds=("host",)) as frames:
                await until_ready(frames)
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(read, frames)
                    await anyio.wait_all_tasks_blocked()
                    await upstream.aclose()

        assert len(ended) == 1

    async def test_close_is_idempotent(self, upstream: UpstreamHost) -> None:
        await upstream.aclose()
        await upstream.aclose()

        with pytest.raises(Closed):
            await upstream.catalog()


class ManualClock:
    """A `Clock` for `RuntimePool` that moves only when `advance`
    moves it."""

    def __init__(self) -> None:
        self._now = 0.0
        self._moved = anyio.Event()

    def now(self) -> float:
        return self._now

    async def sleep_until(self, deadline: float) -> None:
        while self._now < deadline:
            await self._moved.wait()

    def advance(self, seconds: float) -> None:
        self._now += seconds
        moved, self._moved = self._moved, anyio.Event()
        moved.set()


class FakeLocator:
    """Serve each opened notebook from a `FakeHost`
    of its own, rooted at the notebook's directory, with one cell `answer`.

    `located` lists the located paths in order, `hosts` maps each path to
    its host while it serves, and `released` lists the paths whose context
    ended. While `gate` is set, a `locate` waits for it before its host
    serves. `failure`, when set, is raised by the next `locate`. `changed`
    is set, and replaced, whenever a locate starts or ends.
    """

    def __init__(self) -> None:
        self.located: list[Path] = []
        self.hosts: dict[Path, FakeHost] = {}
        self.released: list[Path] = []
        self.gate: anyio.Event | None = None
        self.failure: Exception | None = None
        self.changed = anyio.Event()

    def _change(self) -> None:
        changed, self.changed = self.changed, anyio.Event()
        changed.set()

    @asynccontextmanager
    async def locate(self, source: Path) -> AsyncGenerator[FakeHost]:
        notebook = source.parent / f"reader-{len(self.located)}" / source.name
        self.located.append(notebook)
        self._change()
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.failure is not None:
                failure, self.failure = self.failure, None
                raise failure
            async with FakeHost(notebook.parent) as host:
                host.add_notebook(notebook.name, ("answer",))
                self.hosts[notebook] = host
                try:
                    yield host
                finally:
                    del self.hosts[notebook]
        finally:
            self.released.append(notebook)
            self._change()


class _Connection:
    def __init__(self, host: FakeHost) -> None:
        self._host = host

    def __getattr__(self, name: str) -> object:
        return getattr(self._host, name)

    async def aclose(self) -> None: ...
