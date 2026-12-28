"""`Dock`: Studio's part of marimo's server, on marimo's own origin.

| Path below marimo's prefix | Serves |
| --- | --- |
| `/` | marimo's editor document, with the dock's script before `</body>` |
| `/_studio/dock.js` | The dock, a module from Studio's browser assets |
| `/_studio/dock` | Where Studio stands for the page that holds a dock key |
| `/_studio/s/...`, `/_studio/v/...` | Studio on the editor's origin, as `Mounted` |

Every other request reaches marimo untouched, streaming as marimo sends it.

marimo serves its editor document only to a viewer it admitted, so the dock
key in the document reaches only that viewer. The dock sends the key in the
`Marimo-Studio-Dock` header of a `GET`, because marimo refuses a `POST`
without the token its own frontend sends. The editor document carries a key
each time, so it is served fresh: Studio drops marimo's `ETag` and the
request's `If-None-Match`, and the document is `no-store`. The script names
the dock's paths relative to the document, so they hold below any prefix.

With Studio's pages on loopback origins of their own, a page reached at
another address gets no dock, since its browser cannot reach them. With
Studio's pages on the editor's origin, every page gets the dock, and every
request below `/_studio/` but the script needs marimo's authentication to
admit it to the editor.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import parse_qs

import msgspec
from markupsafe import escape

from marimo_studio._delivery.pages.assets import DOCK_ENTRY
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.origin import LOOPBACK_NAMES, Origin, loopback_name
from marimo_studio._gateway.problems import send_problem
from marimo_studio._host.capability import Receive, Scope, Send, header
from marimo_studio._marimo_server.runtime import EditorStudio
from marimo_studio._marimo_server.server import Editor, admitted
from marimo_studio._protocol import protocol

App = Callable[[Scope, Receive, Send], Awaitable[None]]
Message = MutableMapping[str, Any]

STUDIO_PATH = "/_studio/"
SCRIPT_PATH = "/_studio/dock.js"
EXCHANGE_PATH = "/_studio/dock"
KEY_HEADER = b"marimo-studio-dock"
WAIT_LIMIT = 25.0
"""Seconds an exchange may wait for Studio to open."""
_REVALIDATION = frozenset({b"if-none-match", b"if-modified-since"})
_REPLACED = frozenset({b"content-length", b"etag", b"last-modified", b"cache-control"})
_BODY_END = b"</body>"


class Dock:
    """The dock of `studio` in marimo's editor at `editor`, with the dock's
    script from `assets`. `mounted` says Studio serves its pages on the
    editor's origin."""

    def __init__(
        self,
        editor: Editor,
        studio: EditorStudio,
        assets: Assets,
        *,
        mounted: bool = False,
    ) -> None:
        self._editor = editor
        self._studio = studio
        self._assets = assets
        self._mounted = mounted

    async def answer(
        self, scope: Scope, receive: Receive, send: Send, app: App
    ) -> None:
        """Answer one request on marimo's origin, or pass it to `app`."""
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        path = scope["path"]
        if path == self._editor.path(SCRIPT_PATH):
            await self._script(scope, send)
        elif path == self._editor.path(EXCHANGE_PATH):
            await self._exchange(scope, send)
        elif self._mounted and path.startswith(self._editor.path(STUDIO_PATH)):
            await self._below(scope, receive, send)
        elif (
            scope["method"] == "GET"
            and path == self._editor.path("/")
            and (self._mounted or self._at_loopback(scope))
        ):
            await self._editor_document(scope, receive, send, app)
        else:
            await app(scope, receive, send)

    async def _below(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer a request for Studio on the editor's origin."""
        if not admitted(scope):
            await send_problem(send, _SIGN_IN)
            return
        raw = bytes(scope.get("raw_path") or scope["path"].encode()).decode("latin-1")
        # The raw path spells the prefix percent-encoded, such as `/caf%C3%A9`
        # for `/café`, in as many segments.
        depth = self._editor.path(STUDIO_PATH).count("/")
        below = "".join(raw.split("/", depth)[depth:])
        mounted = self._studio.mounted(below)
        if mounted is None:
            await send_problem(
                send,
                protocol.NotFoundProblem(
                    detail="This Studio link ended. Reload marimo's editor."
                ),
            )
            return
        await mounted.answer(scope, receive, send, below)

    def _at_loopback(self, scope: Scope) -> bool:
        name, _, port = (header(scope, b"host") or "").lower().rpartition(":")
        return name in LOOPBACK_NAMES and port == str(self._editor.port)

    async def _script(self, scope: Scope, send: Send) -> None:
        if scope["method"] not in {"GET", "HEAD"}:
            await send_problem(
                send,
                protocol.MethodNotAllowedProblem(
                    detail="The dock answers GET and HEAD"
                ),
                ((b"allow", b"GET, HEAD"),),
            )
            return
        if not await self._assets.send(DOCK_ENTRY, scope, send):
            await send_problem(
                send, protocol.NotFoundProblem(detail="Studio's dock is not built")
            )

    async def _exchange(self, scope: Scope, send: Send) -> None:
        refused = (
            (None if admitted(scope) else _SIGN_IN)
            if self._mounted
            else Origin(self._editor.port).refusal(scope, navigation=False)
        )
        if refused is not None:
            await send_problem(send, refused)
            return
        if scope["method"] != "GET":
            await send_problem(
                send,
                protocol.MethodNotAllowedProblem(detail="The dock answers GET"),
                ((b"allow", b"GET"),),
            )
            return
        key = header(scope, KEY_HEADER)
        answer = (
            None
            if key is None
            else await self._studio.exchange(key, loopback_name(scope), _wait(scope))
        )
        if answer is None:
            await send_problem(
                send,
                protocol.NotFoundProblem(
                    detail="This page's dock key was spent. Reload the page."
                ),
            )
            return
        body = msgspec.json.encode(answer)
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"cache-control", b"no-store"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def _editor_document(
        self, scope: Scope, receive: Receive, send: Send, app: App
    ) -> None:
        """Pass the request to marimo and add the dock to the editor
        document it answers. Any other answer streams through as it is."""
        fresh = {
            **scope,
            "headers": [
                (name, value)
                for name, value in scope["headers"]
                if name.lower() not in _REVALIDATION
            ],
        }
        held: Message | None = None
        body = bytearray()
        passing = False

        async def capture(message: Message) -> None:
            nonlocal held, passing
            if passing:
                await send(message)
            elif message["type"] == "http.response.start":
                if _is_document(message):
                    held = message
                else:
                    passing = True
                    await send(message)
            elif message["type"] == "http.response.body" and held is not None:
                body.extend(message.get("body", b""))
                if not message.get("more_body", False):
                    await self._send_document(held, bytes(body), _file(scope), send)
            else:
                await send(message)

        await app(fresh, receive, capture)

    async def _send_document(
        self, start: Message, document: bytes, file: str | None, send: Send
    ) -> None:
        end = document.rfind(_BODY_END)
        key = None if end < 0 else self._studio.issue(file)
        if end >= 0 and key is not None:
            document = document[:end] + self._script_tag(key) + document[end:]
        await send(
            {
                **start,
                "headers": [
                    *(
                        (name, value)
                        for name, value in start.get("headers", [])
                        if name.lower() not in _REPLACED
                    ),
                    (b"content-length", str(len(document)).encode()),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": document})

    def _script_tag(self, key: str) -> bytes:
        return (
            f'<script type="module" src="{escape(SCRIPT_PATH.removeprefix("/"))}"'
            f' data-marimo-studio-dock="{escape(EXCHANGE_PATH.removeprefix("/"))}"'
            f' data-key="{escape(key)}"></script>'
        ).encode()


_SIGN_IN = protocol.UnauthorizedProblem(
    detail="Your sign-in to marimo ended. Reload marimo's editor to sign in again."
)


def _is_document(start: Message) -> bool:
    """Whether a response start opens an HTML document Studio can amend."""
    headers = {name.lower(): value for name, value in start.get("headers", [])}
    return (
        start["status"] == 200
        and headers.get(b"content-type", b"").lower().startswith(b"text/html")
        and b"content-encoding" not in headers
    )


def _query(scope: Scope, name: str) -> str | None:
    values = parse_qs(scope.get("query_string", b"").decode("latin-1")).get(name)
    return values[0] if values else None


def _file(scope: Scope) -> str | None:
    """The `file` query value of an editor page, which names the notebook a
    folder's page shows."""
    return _query(scope, "file")


def _wait(scope: Scope) -> float:
    """The seconds an exchange may wait, from its `wait` query value."""
    try:
        wait = float(_query(scope, "wait") or 0)
    except ValueError:
        return 0.0
    return min(max(wait, 0.0), WAIT_LIMIT) if math.isfinite(wait) else 0.0
