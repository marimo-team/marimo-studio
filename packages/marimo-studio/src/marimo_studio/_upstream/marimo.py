"""`MarimoHost`: a connection to a marimo host through marimo-export's
`HostClient`."""

from __future__ import annotations

import os
import re
from collections.abc import AsyncGenerator, AsyncIterator, Collection
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Protocol, TypeVar
from urllib.parse import parse_qsl, urlsplit

import anyio
import httpx
import msgspec
from marimo_export.host import HostClient
from marimo_export.host import HostError as ClientError
from marimo_export.host.experimental import MarimoResourceReader

from marimo_studio._host import operations
from marimo_studio._host.adapter import StudioAdapter
from marimo_studio._host.errors import (
    Closed,
    FileTooLarge,
    HostError,
    TimedOut,
    Uncertain,
    Unreachable,
    Unsupported,
    problem_error,
)
from marimo_studio._host.keys import IDENTITY, RequestKey, new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import (
    Credentials,
    Forward,
    Frame,
    Reply,
    RuntimeStart,
    Snapshot,
    parse_frames,
)

T = TypeVar("T")

READ_DEADLINE = 300.0
"""Seconds a call of the host client may take, such as a value read queued
behind cell runs."""
CALL_TIMEOUT = 30.0
"""Seconds a call waits for the host's answer to start, and between two
chunks of it."""
STREAM_SILENCE = 45.0
"""Seconds a stream may stay silent. marimo writes `: ping` after 15 seconds
without an event, so three missed pings mean the host is gone."""
# Hop-by-hop headers (RFC 9110 section 7.6.1) belong to one connection. The
# connection authenticates with its own token and keeps no cookies.
_CONNECTION_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# A reverse proxy in front of `serve` describes the reader in forwarding
# headers. Studio is the client of the upstream host, and marimo trusts these
# headers from loopback, so passing them on would make it refuse Studio.
_FORWARDING_HEADERS = frozenset(
    {
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-port",
        "x-forwarded-prefix",
        "x-forwarded-proto",
        "x-real-ip",
    }
)
_REQUEST_HEADERS_DROPPED = (
    _CONNECTION_HEADERS
    | _FORWARDING_HEADERS
    | {"authorization", "content-length", "cookie", "host"}
)
# Match the literal authority first, so that other spellings of an address
# (`127.1`, `localhost`) never pass through URL normalization.
_LOOPBACK = re.compile(r"^http://(127\.0\.0\.1|\[::1\])(:[0-9]+)?(/|$)")


class _Record(Protocol):
    @property
    def url(self) -> str: ...

    @property
    def token(self) -> str: ...

    @property
    def name(self) -> str | None: ...


def is_loopback_url(url: str) -> bool:
    """Whether `url` is plain HTTP to `127.0.0.1` or `[::1]`, written literally,
    with no user info, query, fragment, backslash, or whitespace."""
    if not _LOOPBACK.match(url) or any(c.isspace() or c in "\\?#" for c in url):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return parts.username is None and parts.password is None and port != 0


def _media_type_is(content_type: str | None, expected: str) -> bool:
    return (content_type or "").split(";")[0].strip().lower() == expected


def _failure(error: ClientError) -> HostError:
    """Studio's error for a transport failure the client reports."""
    if error.code == "closed":
        return Closed("The connection to the host was closed")
    if error.code == "timeout":
        return TimedOut(f"The host did not answer in time: {error}")
    return Unreachable(f"The host could not be reached: {error}")


async def _chunks(response: httpx.Response, silence: float) -> AsyncIterator[bytes]:
    """The body of `response`, raising `TimedOut` once it stays silent for
    `silence` seconds."""
    chunks = response.aiter_raw()
    try:
        while True:
            with anyio.fail_after(silence):
                chunk = await anext(chunks, None)
            if chunk is None:
                return
            yield chunk
    except TimeoutError:
        raise TimedOut(f"The host sent nothing for {silence:g} s") from None
    except ClientError as error:
        raise _failure(error) from error
    except httpx.TimeoutException as error:
        raise TimedOut(f"The host stream stayed silent: {error!r}") from error
    except httpx.HTTPError as error:
        raise Unreachable(f"The host stream broke: {error!r}") from error


class MarimoHost:
    """A connection to a marimo host's API over loopback HTTP.

    `client` speaks to the host. Its editor credential, when it holds one,
    opens marimo's editor routes, so the connection's credentials are
    `Credentials.EDITOR`. A call waits `CALL_TIMEOUT` seconds for each part
    of its answer, and a stream ends with `TimedOut` after `silence` seconds
    without a byte.
    """

    def __init__(self, client: HostClient, *, silence: float = STREAM_SILENCE) -> None:
        self.client = client
        self._files = MarimoResourceReader(client)
        self._silence = silence

    @classmethod
    def connect(
        cls,
        url: str,
        token: str,
        *,
        access_token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        silence: float = STREAM_SILENCE,
        name: str | None = None,
    ) -> MarimoHost:
        """A connection to the host API at `url`. `transport` replaces the
        network, for tests. `name` is the label of the host's discovery
        record, which tells marimo-export's adapter that the host is marimo
        before a runtime reports its version. The client mints Studio's
        private request keys."""
        url = url.rstrip("/")
        if not is_loopback_url(url):
            raise ValueError("A host URL must be plain HTTP to a loopback address")
        return cls(
            HostClient(
                url,
                token,
                access_token=access_token,
                timeout=READ_DEADLINE,
                key_factory=new_key,
                transport=transport,
                adapters=(StudioAdapter(),),
                name=name,
            ),
            silence=silence,
        )

    @classmethod
    def from_record(
        cls, record: _Record, *, access_token: str | None = None
    ) -> MarimoHost:
        return cls.connect(
            record.url, record.token, access_token=access_token, name=record.name
        )

    async def __aenter__(self) -> MarimoHost:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    @property
    def credentials(self) -> Credentials:
        return Credentials.EDITOR if self.client.editor_access else Credentials.BEARER

    async def operations(self) -> frozenset[str]:
        snapshot = await self._snapshot(None, ("host",))
        hosts = snapshot.messages("host", protocol.HostMessage)
        if not hosts:
            raise Unreachable("The catalog has no host record")
        return frozenset(hosts[0].host.operations)

    @asynccontextmanager
    async def forward(self, request: Forward) -> AsyncGenerator[Reply]:
        if not request.path.startswith("/") or any(
            part in {".", ".."} for part in request.path.split("/")
        ):
            raise ValueError(f"Not a path below the base: {request.path!r}")
        headers = [
            (name, value)
            for name, value in request.headers
            if name.lower() not in _REQUEST_HEADERS_DROPPED
        ]
        async with self._response(
            request.method,
            request.path,
            params=parse_qsl(request.query, keep_blank_values=True),
            headers=headers,
            body=request.body or None,
        ) as response:
            yield Reply(
                response.status_code,
                tuple(
                    (name, value)
                    for name, value in response.headers.multi_items()
                    if name.lower() not in _CONNECTION_HEADERS
                ),
                _chunks(response, CALL_TIMEOUT),
            )

    async def read_output_file(
        self, name: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        return await self._read_file(None, f"@file/{name}", max_bytes=max_bytes)

    async def read_public_file(
        self, notebook_id: protocol.NotebookId, path: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        if not path.startswith("public/"):
            return None
        return await self._read_file(notebook_id, path, max_bytes=max_bytes)

    async def _read_file(
        self, notebook_id: protocol.NotebookId | None, path: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        if not self.client.editor_access:
            raise Unsupported("Notebook files require the host's access token")
        try:
            return await self._files.read_file(
                notebook_id, path, max_bytes=max_bytes, read_timeout=CALL_TIMEOUT
            )
        except ValueError:
            return None
        except ClientError as error:
            if error.code == "too-large" or error.status == 413:
                raise FileTooLarge(
                    f"Notebook files must be at most {max_bytes} bytes"
                ) from error
            if error.code in {"invalid-response", "not-found"}:
                return None
            # marimo answers a public read with 400 when the notebook has no
            # public directory. It starts its answer for an output file before
            # it looks for the file, and breaks it off when it has none, so a
            # host that still answers does not have the file.
            if notebook_id is not None and error.status == 400:
                return None
            if (
                notebook_id is None
                and error.code == "connection-failed"
                and await self._answers()
            ):
                return None
            raise _failure(error) from error

    async def _answers(self) -> bool:
        try:
            await self.client.snapshot(kinds=("host",))
        except ClientError:
            return False
        return True

    @asynccontextmanager
    async def _response(
        self,
        method: str,
        path: str,
        *,
        params: list[tuple[str, str]],
        headers: list[tuple[str, str]],
        body: bytes | None = None,
    ) -> AsyncGenerator[httpx.Response]:
        try:
            async with AsyncExitStack() as stack:
                try:
                    with anyio.fail_after(CALL_TIMEOUT):
                        response = await stack.enter_async_context(
                            self.client.forward(
                                method,
                                path,
                                params=params,
                                headers=headers,
                                body=body,
                            )
                        )
                except TimeoutError:
                    raise TimedOut(
                        f"The host did not answer within {CALL_TIMEOUT:g} s"
                    ) from None
                yield response
        except ClientError as error:
            raise _failure(error) from error

    @asynccontextmanager
    async def events(
        self,
        notebook_id: protocol.NotebookId | None = None,
        *,
        cursor: str | None = None,
        kinds: Collection[str] = (),
        run_id: protocol.RunId | None = None,
    ) -> AsyncGenerator[AsyncIterator[Frame]]:
        if notebook_id is None:
            if run_id is not None:
                raise ValueError("run_id narrows a notebook stream")
            path = operations.route_path(operations.EVENTS)
        else:
            path = operations.route_path(
                operations.NOTEBOOK_EVENTS, notebook_id=notebook_id
            )
        params: list[tuple[str, str]] = [("kinds", ",".join(kinds))] if kinds else []
        if run_id is not None:
            params.append(("run_id", run_id))
        headers = [
            ("Accept", "text/event-stream"),
            ("Marimo-Attachment-Identity", IDENTITY),
        ]
        if cursor is not None:
            headers.append(("Last-Event-ID", cursor))
        async with self._response(
            "GET", path, params=params, headers=headers
        ) as response:
            body = _chunks(response, self._silence)
            if response.status_code != 200:
                raise problem_error(
                    response.status_code,
                    response.headers.get("content-type"),
                    b"".join([chunk async for chunk in body]),
                )
            if not _media_type_is(
                response.headers.get("content-type"), "text/event-stream"
            ):
                raise Unreachable("The host did not answer with an event stream")
            yield parse_frames(body)

    async def _snapshot(
        self, notebook_id: protocol.NotebookId | None, kinds: Collection[str] = ()
    ) -> Snapshot:
        frames: list[Frame] = []
        async with self.events(notebook_id, kinds=kinds) as stream:
            async for frame in stream:
                if frame.event != "ready":
                    frames.append(frame)
                    continue
                if not frame.id:
                    raise Unreachable("The host sent `ready` without a cursor")
                return Snapshot(tuple(frames), frame.id)
        raise Unreachable("The host ended the stream before `ready`")

    async def catalog(self) -> Snapshot:
        return await self._snapshot(None)

    async def notebook(self, notebook_id: protocol.NotebookId) -> Snapshot:
        return await self._snapshot(notebook_id)

    async def resolve(self, path: Path) -> protocol.NotebookId | None:
        snapshot = await self._snapshot(None, ("project", "notebook"))
        return await anyio.to_thread.run_sync(notebook_at, snapshot, path)

    async def start_runtime(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.StartRuntimeRequest,
        key: RequestKey,
    ) -> RuntimeStart:
        path = operations.route_path(operations.RUNTIME_START, notebook_id=notebook_id)
        status, runtime = await self._answer(
            "PUT", path, request, key, protocol.Runtime
        )
        return RuntimeStart(runtime, started=status == 202)

    async def run(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.RunRequest,
        key: RequestKey,
    ) -> protocol.Run:
        path = operations.route_path(operations.RUNTIME_RUN, notebook_id=notebook_id)
        return await self._call("POST", path, request, key, protocol.Run)

    async def execute(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.ExecuteRequest,
        key: RequestKey,
    ) -> protocol.Run:
        path = operations.route_path(
            operations.RUNTIME_EXECUTE, notebook_id=notebook_id
        )
        return await self._call("POST", path, request, key, protocol.Run)

    async def follow_run(
        self, notebook_id: protocol.NotebookId, run_id: protocol.RunId
    ) -> protocol.Run:
        async with self.events(notebook_id, kinds=("run",), run_id=run_id) as stream:
            return await follow(stream, run_id)

    async def aclose(self) -> None:
        await self.client.aclose()

    async def _call(
        self,
        method: str,
        path: str,
        request: msgspec.Struct,
        key: RequestKey,
        answer: type[T],
    ) -> T:
        return (await self._answer(method, path, request, key, answer))[1]

    async def _answer(
        self,
        method: str,
        path: str,
        request: msgspec.Struct,
        key: RequestKey,
        answer: type[T],
    ) -> tuple[int, T]:
        """The status and the decoded body of the host's answer."""
        async with self._response(
            method,
            path,
            params=[],
            headers=[("Content-Type", "application/json"), ("Idempotency-Key", key)],
            body=msgspec.json.encode(request),
        ) as response:
            body = b"".join([chunk async for chunk in _chunks(response, CALL_TIMEOUT)])
        if response.status_code >= 400:
            raise problem_error(
                response.status_code, response.headers.get("content-type"), body
            )
        try:
            return response.status_code, msgspec.json.decode(body, type=answer)
        except msgspec.DecodeError as error:
            raise Unreachable(
                f"The host's answer is not a {answer.__name__}"
            ) from error


def notebook_at(snapshot: Snapshot, path: Path) -> protocol.NotebookId | None:
    """The id of the catalog's notebook whose file is `path`."""
    target = _same_file_key(path)
    return next(
        (id for id, file in _files(snapshot).items() if _same_file_key(file) == target),
        None,
    )


def file_of(snapshot: Snapshot, notebook_id: str) -> Path | None:
    """The file the catalog lists `notebook_id` at, on the host's machine, or
    None when it lists none."""
    return _files(snapshot).get(protocol.NotebookId(notebook_id))


def notebook_for(snapshot: Snapshot, file: str | None) -> Path | None:
    """The file of the catalog's notebook that marimo's editor shows for a
    page's `file` query value: the notebook at that path, absolute or below
    a project's root, or the catalog's only notebook when the page names
    none. None when the catalog has no such notebook."""
    paths = list(_files(snapshot).values())
    if file is None:
        return paths[0] if len(paths) == 1 else None
    wanted = {_same_file_key(root / file) for root in _roots(snapshot).values()}
    return next((path for path in paths if _same_file_key(path) in wanted), None)


def _roots(snapshot: Snapshot) -> dict[str, Path]:
    return {
        message.project.id: Path(message.project.root)
        for message in snapshot.messages("project", protocol.ProjectMessage)
        if message.project.root is not None
    }


def _files(snapshot: Snapshot) -> dict[protocol.NotebookId, Path]:
    """The file of each notebook the catalog gives one."""
    roots = _roots(snapshot)
    return {
        message.notebook.id: roots[message.notebook.project_id] / message.notebook.path
        for message in snapshot.messages("notebook", protocol.NotebookMessage)
        if message.notebook.project_id in roots and message.notebook.path is not None
    }


def _same_file_key(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


async def follow(stream: AsyncIterator[Frame], run_id: protocol.RunId) -> protocol.Run:
    """Read a stream narrowed to one run until the run is completed."""
    seen = False
    async for frame in stream:
        if frame.event == "reset":
            seen = False
        elif frame.event == "ready" and not seen:
            raise Uncertain(f"The host retains no record of run {run_id}")
        elif frame.event == "run.removed":
            if frame.decode(protocol.RemovedMessage).id == run_id:
                raise Uncertain(f"The host removed run {run_id} before it completed")
        elif frame.event == "run":
            run = frame.decode(protocol.RunMessage).run
            if run.id == run_id:
                seen = True
                if isinstance(run.state, protocol.RunCompleted):
                    return run
    raise Unreachable("The host ended the stream before the run completed")
