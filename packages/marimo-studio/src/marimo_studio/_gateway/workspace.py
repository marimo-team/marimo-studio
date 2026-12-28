"""Serve the workspace API at `/api` on the Studio origin.

The Studio origin admits the request with its browser checks and session
cookie before it reaches this module. Each route of the generated workspace
route table decodes its parameters and body with the generated models, calls
`Authoring`, and answers with the record it returns. `view.launch` issues a
link on the view's own origin instead, so the shell can open a view in a
frame. Reads
take no key. Mutations require `Idempotency-Key` and `If-Match`, and a retry
with the same key within the receipt window answers with the first answer.
Every failure answers with a problem: Studio's errors map here, and a stale
precondition answers `412` with the current record.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TypeVar

import msgspec

from marimo_studio._gateway.origin import loopback_name
from marimo_studio._gateway.routing import WrongMethod, match, route_table
from marimo_studio._gateway.streams import send_subscription
from marimo_studio._host.capability import (
    Disconnected,
    Receive,
    Scope,
    Send,
    header,
    read_body,
)
from marimo_studio._host.errors import PROBLEM_JSON, Conflict, HostError
from marimo_studio._host.receipts import Receipts, fingerprint
from marimo_studio._protocol import workspace
from marimo_studio._protocol.workspace_routes import WORKSPACE_ROUTES
from marimo_studio._workspace_api.errors import StaleDocument, StaleView, StaleWorkspace
from marimo_studio._workspace_api.feed import Rendered
from marimo_studio._workspace_api.port import SOURCE_LIMIT, Workspace
from marimo_studio.errors import (
    ConfigurationError,
    MarimoStudioError,
    ViewNotFoundError,
)

API_PATH = "/api"
_ROUTES = route_table(WORKSPACE_ROUTES)

T = TypeVar("T")

_JSON = [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]
_BODY_LIMIT = 64 * 1024
# JSON escapes can grow a document's text by six times, as `\u0000` does.
_DOCUMENT_LIMIT = 6 * SOURCE_LIMIT + _BODY_LIMIT


@dataclass(frozen=True)
class _Answer:
    status: int
    body: bytes
    headers: tuple[tuple[bytes, bytes], ...] = ()


class _Invalid(Exception):
    """The request is malformed."""


def problem_for(error: MarimoStudioError | HostError) -> workspace.WorkspaceProblem:
    """The problem that answers a failed workspace operation."""
    detail = (
        error.public_message() if isinstance(error, MarimoStudioError) else str(error)
    )
    match error:
        case StaleDocument():
            return workspace.SourceConflictProblem(
                document=error.current, detail=detail
            )
        case StaleView():
            return workspace.ViewChangedProblem(view=error.current, detail=detail)
        case StaleWorkspace():
            return workspace.WorkspaceChangedProblem(
                workspace=error.current, detail=detail
            )
        case Conflict():
            return workspace.ConflictProblem(detail=detail)
        case HostError():
            return workspace.InternalProblem(detail="Studio failed")
    match error.status_code:
        case 400 | 413:
            return workspace.InvalidRequestProblem(detail=detail)
        case 403:
            return workspace.ForbiddenProblem(detail=detail)
        case 404:
            return workspace.NotFoundProblem(detail=detail)
        case 409 | 412:
            return workspace.ConflictProblem(detail=detail)
    if isinstance(error, ConfigurationError):
        # The workspace's current state, such as an unavailable provider or
        # a broken configuration, does not allow the request.
        return workspace.ConflictProblem(detail=detail)
    return workspace.InternalProblem(detail="Studio failed")


async def send_problem(
    send: Send,
    problem: workspace.WorkspaceProblem,
    headers: tuple[tuple[bytes, bytes], ...] = (),
) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": problem.status,
            "headers": [
                (b"content-type", PROBLEM_JSON.encode()),
                (b"cache-control", b"no-store"),
                *headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": msgspec.json.encode(problem)})


async def _send(send: Send, answer: _Answer) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": answer.status,
            "headers": [
                *(_JSON if answer.body else [(b"cache-control", b"no-store")]),
                *answer.headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": answer.body})


def _json(status: int, record: object) -> _Answer:
    return _Answer(status, msgspec.json.encode(record))


@dataclass(frozen=True)
class Sources:
    """What the shell shows and asks of the workspace's notebooks."""

    inspect: Callable[[], Awaitable[workspace.SourceList]]
    add: Callable[[workspace.AddSourceRequest, str], Awaitable[None]]
    open: Callable[
        [workspace.OpenSourceRequest, str], Awaitable[workspace.OpenedSource]
    ]


class WorkspaceApi:
    """The workspace API over `operations`.

    `launch` issues the link that opens a view on its own origin at a
    loopback name, with a one-time key, or None when the view has no origin.
    `view.launch` asks for the name the shell's request reached Studio at. `ping` is the
    silence in seconds after which a stream receives a `: ping` comment.
    Receipts of mutations live for the window of `Receipts`.

    Owner: the Studio origin's app.
    """

    def __init__(
        self,
        operations: Workspace,
        *,
        ping: float,
        sources: Sources,
        launch: Callable[[str, str], Awaitable[str | None]],
    ) -> None:
        self._sources = sources
        self._operations = operations
        self._ping = ping
        self._launch = launch
        self._receipts: Receipts[_Answer] = Receipts()
        self._reads: Mapping[str, Callable[[dict[str, str]], Awaitable[_Answer]]] = {
            "workspace.read": self._read_workspace,
            "provider.list": self._list_providers,
            "starter.list": self._list_starters,
            "starter.preview": self._read_starter_preview,
            "source.list": self._list_sources,
            "view.list": self._list_views,
            "view.read": self._read_view,
            "build.list": self._list_builds,
            "document.list": self._list_documents,
            "document.read": self._read_document,
        }

    async def __call__(
        self, scope: Scope, receive: Receive, send: Send, relative: str
    ) -> None:
        matched = match(scope["method"], relative, _ROUTES)
        if matched is None:
            await send_problem(
                send, workspace.NotFoundProblem(detail=f"No route {relative}")
            )
            return
        if isinstance(matched, WrongMethod):
            await send_problem(
                send,
                workspace.MethodNotAllowedProblem(
                    detail=f"{relative} does not answer {scope['method']}"
                ),
                ((b"allow", ", ".join(matched.allowed).encode()),),
            )
            return
        operation = matched.route.operation
        assert operation is not None
        try:
            if operation == "workspace.events":
                await self._events(scope, receive, send)
                return
            read = self._reads.get(operation)
            if read is not None:
                answer = await read(matched.parameters)
            else:
                answer = await self._mutate(
                    operation, matched.parameters, scope, receive
                )
        except Disconnected:
            return
        except _Invalid as error:
            await send_problem(send, workspace.InvalidRequestProblem(detail=str(error)))
            return
        except (MarimoStudioError, HostError) as error:
            problem = problem_for(error)
            if operation in self._reads and isinstance(
                problem, workspace.ConflictProblem
            ):
                # A read declares no conflict. What it asks for is not
                # available in the workspace as it stands.
                problem = workspace.NotFoundProblem(detail=problem.detail)
            await send_problem(send, problem)
            return
        await _send(send, answer)

    async def _events(self, scope: Scope, receive: Receive, send: Send) -> None:
        async with self._operations.feed.subscribe(
            header(scope, b"last-event-id"),
            self._operations.snapshot,
            # Render records belong to the streams of view pages.
            lambda change: not isinstance(change, Rendered),
        ) as subscription:
            await send_subscription(subscription, receive, send, ping=self._ping)

    async def _read_workspace(self, _parameters: dict[str, str]) -> _Answer:
        return _json(200, self._operations.read_workspace())

    async def _list_providers(self, _parameters: dict[str, str]) -> _Answer:
        return _json(200, await self._operations.providers())

    async def _list_starters(self, _parameters: dict[str, str]) -> _Answer:
        return _json(200, await self._operations.starters())

    async def _read_starter_preview(self, parameters: dict[str, str]) -> _Answer:
        preview = await self._operations.starter_preview(parameters["starter_id"])
        return _Answer(
            200,
            preview.content,
            (
                (b"content-type", preview.media_type.encode()),
                (b"etag", f'"{preview.digest}"'.encode()),
            ),
        )

    async def _list_sources(self, _parameters: dict[str, str]) -> _Answer:
        return _json(200, await self._sources.inspect())

    async def _list_views(self, _parameters: dict[str, str]) -> _Answer:
        return _json(200, workspace.ViewList(views=self._operations.views()))

    async def _read_view(self, parameters: dict[str, str]) -> _Answer:
        return _json(200, self._operations.view(parameters["view_name"]))

    async def _list_builds(self, _parameters: dict[str, str]) -> _Answer:
        return _json(200, workspace.BuildList(builds=self._operations.builds()))

    async def _list_documents(self, parameters: dict[str, str]) -> _Answer:
        return _json(200, self._operations.documents(parameters["view_name"]))

    async def _read_document(self, parameters: dict[str, str]) -> _Answer:
        return _json(
            200,
            await self._operations.read_document(
                parameters["view_name"], parameters["path"]
            ),
        )

    async def _mutate(
        self, operation: str, parameters: dict[str, str], scope: Scope, receive: Receive
    ) -> _Answer:
        key = header(scope, b"idempotency-key")
        expected = header(scope, b"if-match")
        if not key:
            raise _Invalid("A mutation needs an Idempotency-Key header")
        if not expected:
            raise _Invalid("A mutation needs an If-Match header with the etag it read")
        etag = expected.removeprefix("W/").strip('"')
        limit = _DOCUMENT_LIMIT if operation == "document.write" else _BODY_LIMIT
        try:
            body = await read_body(receive, limit=limit)
        except ValueError as error:
            raise _Invalid(str(error)) from None
        call = self._call(operation, parameters, etag, body, loopback_name(scope))
        return await self._receipts.once(
            key, fingerprint(operation, "workspace", (parameters, etag, body)), call
        )

    def _call(
        self,
        operation: str,
        parameters: dict[str, str],
        etag: str,
        body: bytes,
        at: str,
    ) -> Callable[[], Awaitable[_Answer]]:
        operations = self._operations
        match operation:
            case "source.add":
                addition = _decode(body, workspace.AddSourceRequest)

                async def add() -> _Answer:
                    await self._sources.add(addition, etag)
                    return _Answer(204, b"")

                return add
            case "source.open":
                requested = _decode(body, workspace.OpenSourceRequest)

                async def show() -> _Answer:
                    return _json(200, await self._sources.open(requested, etag))

                return show
            case "view.create":
                request = _decode(body, workspace.CreateViewRequest)

                async def create() -> _Answer:
                    return _json(201, await operations.create_view(request, etag))

                return create
            case "view.update":
                update = _decode(body, workspace.UpdateViewRequest)

                async def change() -> _Answer:
                    return _json(
                        200,
                        await operations.update_view(
                            parameters["view_name"], update, etag
                        ),
                    )

                return change
            case "view.delete":
                if body:
                    raise _Invalid("A view deletion takes no body")

                async def delete() -> _Answer:
                    await operations.delete_view(parameters["view_name"], etag)
                    return _Answer(204, b"")

                return delete
            case "view.launch":
                if body:
                    raise _Invalid("A view launch takes no body")
                name = parameters["view_name"]

                async def launch() -> _Answer:
                    view = operations.view(name)
                    if view.etag != etag:
                        raise StaleView(f"View {name} changed", view)
                    url = await self._launch(name, at)
                    if url is None:
                        raise ViewNotFoundError(name)
                    return _json(200, workspace.ViewLaunch(view=view.name, url=url))

                return launch
            case "document.write":
                write = _decode(body, workspace.WriteDocumentRequest)

                async def replace() -> _Answer:
                    return _json(
                        200,
                        await operations.write_document(
                            parameters["view_name"],
                            parameters["path"],
                            write.content,
                            etag,
                        ),
                    )

                return replace
        raise AssertionError(f"No handler for {operation}")


def _decode(body: bytes, model: type[T]) -> T:
    try:
        return msgspec.json.decode(body, type=model)
    except msgspec.DecodeError as error:
        raise _Invalid(f"The request body is invalid: {error}") from None
