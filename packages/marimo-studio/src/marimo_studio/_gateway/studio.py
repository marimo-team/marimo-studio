"""`Studio`: the Studio origin, which serves the shell and the workspace API.

| Path | Serves |
| --- | --- |
| `/` | The Studio shell |
| `/open` | Session establishment from a launch key |
| `/editor/{key}` | Redirect to the active notebook editor for this launch |
| `/assets/...` | Studio's packaged browser assets |
| `/api/...` | The workspace API |

On its own loopback origin, every request passes the origin's checks in
`_gateway.origin`, and every path but `/open` takes the Studio session. The
shell shows each view in a frame from the view's own origin, which it opens
with the workspace API's `view.launch`. Inside marimo's editor, the editor's
page frames the shell, so the shell's pages name that page's origin as their
frame ancestor and `/open` admits the `same-site` navigation of its frame.

On the origin of the server it runs in, `Mounted` admits each request and
hands it to `answer_below` with the path below the shell's root, which
serves the same paths but `/open`. Every URL the shell's document names is
relative to it, so both layouts serve one document.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from urllib.parse import unquote

from marimo_studio._delivery.pages.assets import SHELL_ENTRY, SHELL_STYLES
from marimo_studio._gateway import pages
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.intake import Intake
from marimo_studio._gateway.origin import LOOPBACK, Origin, loopback_name
from marimo_studio._gateway.problems import send_problem
from marimo_studio._gateway.session import Sessions, send_launch
from marimo_studio._gateway.workspace import API_PATH, Sources, WorkspaceApi
from marimo_studio._host.capability import Receive, Scope, Send
from marimo_studio._protocol import protocol
from marimo_studio._workspace_api.port import Workspace

SHELL_PATH = "/"
OPEN_PATH = "/open"
ASSETS_PATH = "/assets"

_READS = frozenset({"GET", "HEAD"})


class Studio:
    """The ASGI app of the Studio origin on loopback `port`, or, without a
    port, the shell below a root on another app's origin.

    `workspace` is what the workspace API calls, and `launch` issues the
    link that opens a view, which `view.launch` answers: on the view's own
    origin at a loopback name, or relative to the shell's document. `assets`
    holds the shell's files. `framed_by`, when given, is the loopback port of
    marimo's editor, whose page frames the shell. Otherwise nothing frames
    the origin's pages.

    `sessions.established` is set once a launch link is redeemed, or, below
    another app's origin, once the shell's document is served.

    Owner: the composition. `aclose` stops intake, cancels every request in
    progress, and returns once they have ended.
    """

    def __init__(
        self,
        workspace: Workspace,
        *,
        port: int | None,
        assets: Assets,
        launch: Callable[[str, str], Awaitable[str | None]],
        ping: float,
        sources: Sources | None = None,
        framed_by: int | None = None,
    ) -> None:
        self._origin = None if port is None else Origin(port)
        self._framed_by = None if framed_by is None else Origin(framed_by)
        self.sessions = Sessions()
        self._assets = assets
        self._intake = Intake()
        self._sources = sources
        self._api = WorkspaceApi(workspace, ping=ping, launch=launch, sources=sources)

    @property
    def origin(self) -> Origin:
        """The loopback origin the shell serves on.

        Raises `RuntimeError` for a shell below another app's origin."""
        if self._origin is None:
            raise RuntimeError("This shell serves below another app's origin")
        return self._origin

    def launch_link(self, name: str = LOOPBACK) -> str:
        """A link that opens the shell at loopback name `name` and
        establishes the Studio session once."""
        return f"{self.origin.at(name)}{OPEN_PATH}#key={self.sessions.issue()}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._intake.run(self._answer, scope, receive, send)

    async def answer_below(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        raw: str,
        *,
        headers: Mapping[str, str],
    ) -> None:
        """Answer a request another app admitted, whose raw path below the
        shell's root is `raw`. The shell's pages carry no framing rule of
        their own, so they show wherever the page embedding them shows, and
        the shell's document names `headers`, which its requests carry."""
        await self._intake.run(
            partial(
                self._serve,
                raw=raw,
                ancestors=None,
                frames="'self'",
                headers=headers,
            ),
            scope,
            receive,
            send,
        )

    async def aclose(self) -> None:
        """Stop intake, cancel requests in progress, and wait for them to end."""
        await self._intake.aclose()

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        raw = bytes(scope.get("raw_path") or scope["path"].encode()).decode("latin-1")
        api = raw == API_PATH or raw.startswith(f"{API_PATH}/")
        editor = raw.startswith("/editor/")
        opening = raw == OPEN_PATH
        reading = scope["method"] in _READS
        refused = self.origin.refusal(
            scope,
            navigation=not (api or editor or (opening and not reading)),
            framed=self._framed_by is not None and opening and reading,
        )
        if refused is not None:
            await send_problem(send, refused)
            return
        ancestors = (
            "'none'"
            if self._framed_by is None
            else self._framed_by.at(loopback_name(scope))
        )
        if opening:
            if scope.get("query_string"):
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
                return
            await send_launch(
                self.sessions, scope, receive, send, view=None, ancestors=ancestors
            )
            return
        if not self.sessions.holds(scope):
            if api:
                await send_problem(
                    send,
                    protocol.UnauthorizedProblem(
                        detail="Open the Studio link marimo-studio open printed"
                    ),
                )
            else:
                await pages.send_page(
                    send, 401, pages.SESSION_REQUIRED, ancestors=ancestors
                )
            return
        await self._serve(
            scope,
            receive,
            send,
            raw=raw,
            ancestors=ancestors,
            frames=pages.LOOPBACK,
            headers={},
        )

    async def _serve(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        *,
        raw: str,
        ancestors: str | None,
        frames: str,
        headers: Mapping[str, str],
    ) -> None:
        """Answer an admitted request whose raw path below the shell's root
        is `raw`. `frames` is the shell document's `frame-src` source list,
        and the document names `headers`."""
        api = raw == API_PATH or raw.startswith(f"{API_PATH}/")
        editor = raw.startswith("/editor/")
        if api:
            await self._api(scope, receive, send, raw.removeprefix(API_PATH) or "/")
            return
        if editor and self._sources is not None and scope["method"] == "GET":
            url = self._sources.editors().get(raw)
            if url is not None:
                await send(
                    {
                        "type": "http.response.start",
                        "status": 302,
                        "headers": [
                            (b"location", url.encode("ascii")),
                            (b"cache-control", b"no-store"),
                            (b"referrer-policy", b"no-referrer"),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": b""})
                return
        if raw.startswith(f"{ASSETS_PATH}/"):
            if scope["method"] not in _READS:
                await _read_only(send, "Assets")
                return
            name = unquote(raw.removeprefix(ASSETS_PATH))
            if not await self._assets.send(name, scope, send):
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
            return
        if raw != SHELL_PATH:
            await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
            return
        if scope["method"] not in _READS:
            await _read_only(send, "Studio")
            return
        document = pages.shell_document(
            f"{ASSETS_PATH.removeprefix('/')}/{SHELL_ENTRY}",
            f"{ASSETS_PATH.removeprefix('/')}/{SHELL_STYLES}",
            headers,
        ).encode()
        if self._origin is None:
            # Below another app's origin no launch link is redeemed, so the
            # shell's first document marks the moment the author opened it.
            self.sessions.established.set()
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    *pages.shell_headers(ancestors, frames),
                    (b"content-length", str(len(document)).encode()),
                ],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"" if scope["method"] == "HEAD" else document,
            }
        )


async def _read_only(send: Send, subject: str) -> None:
    await send_problem(
        send,
        protocol.MethodNotAllowedProblem(detail=f"{subject} answers GET and HEAD"),
        ((b"allow", b"GET, HEAD"),),
    )
