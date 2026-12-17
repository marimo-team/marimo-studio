"""`Studio`: the Studio origin, which serves the shell and the workspace API.

| Path | Serves |
| --- | --- |
| `/` | The Studio shell |
| `/open` | Session establishment from a launch key |
| `/editor/{key}` | Redirect to the active notebook editor for this launch |
| `/assets/...` | Studio's packaged browser assets |
| `/api/...` | The workspace API |

Every request passes the origin's checks in `_gateway.origin`, and every
path but `/open` takes the Studio session. The shell shows each view in a
frame from the view's own origin, which it opens with the workspace API's
`view.launch`. Inside marimo's editor, the editor's page frames the shell,
so the shell's pages name that page's origin as their frame ancestor and
`/open` admits the `same-site` navigation of its frame.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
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
    """The ASGI app of the Studio origin on loopback `port`.

    `workspace` is what the workspace API calls, and `launch` issues the
    link that opens a view on its own origin at a loopback name, which
    `view.launch` answers. `assets` holds the shell's files. `framed_by`,
    when given, is the loopback port of marimo's editor, whose page frames
    the shell. Otherwise nothing frames the origin's pages.

    Owner: the composition. `aclose` stops intake, cancels every request in
    progress, and returns once they have ended.
    """

    def __init__(
        self,
        workspace: Workspace,
        *,
        port: int,
        assets: Assets,
        launch: Callable[[str, str], Awaitable[str | None]],
        ping: float,
        sources: Sources | None = None,
        framed_by: int | None = None,
    ) -> None:
        self.origin = Origin(port)
        self._framed_by = None if framed_by is None else Origin(framed_by)
        self.sessions = Sessions()
        self._assets = assets
        self._intake = Intake()
        self._sources = sources
        self._api = WorkspaceApi(workspace, ping=ping, launch=launch, sources=sources)

    def launch_link(self, name: str = LOOPBACK) -> str:
        """A link that opens the shell at loopback name `name` and
        establishes the Studio session once."""
        return f"{self.origin.at(name)}{OPEN_PATH}#key={self.sessions.issue()}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._intake.run(self._answer, scope, receive, send)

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
            f"{ASSETS_PATH}/{SHELL_ENTRY}", f"{ASSETS_PATH}/{SHELL_STYLES}"
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    *pages.shell_headers(ancestors),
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
