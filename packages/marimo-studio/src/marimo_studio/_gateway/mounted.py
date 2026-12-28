"""`Mounted`: Studio for one workspace on the origin of the server it runs in.

When marimo's editor is reached through a reverse proxy, a path prefix, or
a forwarded port, the browser reaches that one address alone. Studio then
serves the shell, the workspace API, and every view below the server's
`/_studio/` path, each under a path token:

| Path below `/_studio/` | Serves |
| --- | --- |
| `s/<shell token>/...` | The shell and the workspace API, as `Studio` serves them |
| `v/<views token>/<view>/...` | Each view's pages, files, and API, as `ViewOrigin` |
| `v/<views token>/_studio/assets/...` | Studio's packaged browser assets |

The server in front of Studio authenticates every request before it
reaches these paths, and may require headers on a request that changes
state, as marimo requires its `Marimo-Server-Token`. Studio's documents
name those headers in `data-marimo-studio-headers`, and the shell's and the
views' requests carry them. The tokens are the session: a request names one,
so a proxy may drop cookies and rewrite `Origin` and `Host`, and a page on
another site cannot send a request that changes state, since it cannot
learn a token. A token reaches a browser only in a link the dock receives
from a page the server served to an admitted viewer, or in a link the shell
receives from the workspace API.

The shell, the views, and the server's own pages share one origin, so a
script on a view's page can reach everything the editor's page can. Grants
still narrow each view's API on every request.

Studio's pages here carry no `frame-ancestors` rule of their own. They hold
no authority the editor's page lacks and are reachable only through a token
that page hands out, so a page that can frame the editor can already drive
everything they can. Whatever framing rule the server or its proxy applies
to the editor's origin applies to them as well.

Every URL Studio writes is relative to the request's URL, so the paths work
below a prefix that the browser sees and the server does not.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Callable, Mapping
from urllib.parse import quote

from marimo_studio._gateway import pages
from marimo_studio._gateway.intake import Intake
from marimo_studio._gateway.problems import send_problem
from marimo_studio._gateway.studio import Studio
from marimo_studio._gateway.viewing import Claim, Rendering, ViewOrigin, redirect
from marimo_studio._host.capability import Receive, Scope, Send
from marimo_studio._protocol import protocol

SHELL = "s"
VIEWS = "v"


class Mounted:
    """The shell `shell` and the views `pages` serves, below one server's
    `/_studio/` path. `claim` holds a notebook for a view request, and
    `renders` the views' renders. `shell` is set before the first request,
    since it issues its views' links here. `headers` are those the server
    requires on a request that changes state, which the shell's and the views'
    documents name for their pages to send.

    Owner: the composition. `aclose` stops intake on the views, cancels
    their requests in progress, relays included, and returns once they have
    ended. The shell's requests end with the shell.
    """

    def __init__(
        self,
        pages: ViewOrigin,
        claim: Claim,
        renders: Rendering,
        *,
        headers: Mapping[str, str],
        closed: Callable[[Mounted], None],
    ) -> None:
        self.shell: Studio | None = None
        self._headers = headers
        self._pages = pages
        self._claim = claim
        self._renders = renders
        self._closed = closed
        self._tokens = {
            SHELL: secrets.token_urlsafe(32),
            VIEWS: secrets.token_urlsafe(32),
        }
        self._intake = Intake()

    def launch(self) -> str:
        """The shell's link, relative to a URL directly below `/_studio/`."""
        return f"{SHELL}/{self._tokens[SHELL]}/"

    async def view_link(self, name: str, _at: str) -> str | None:
        """The link of view `name`, relative to the shell's document, or None
        when there is no such view."""
        if self._pages.views.served(name) is None:
            return None
        return f"../../{VIEWS}/{self._tokens[VIEWS]}/{quote(name, safe='')}/"

    def serves(self, below: str) -> bool:
        """Whether `below`, a raw path below `/_studio/`, names one of this
        Studio's tokens."""
        kind, token, _rest = _parts(below)
        expected = self._tokens.get(kind)
        return expected is not None and hmac.compare_digest(
            token.encode("latin-1"), expected.encode()
        )

    async def answer(
        self, scope: Scope, receive: Receive, send: Send, below: str
    ) -> None:
        """Answer a request the server admitted, whose raw path below
        `/_studio/` is `below` and names one of this Studio's tokens."""
        kind, token, rest = _parts(below)
        if rest is None:
            await redirect(scope, send, f"{token}/")
            return
        if kind == SHELL:
            assert self.shell is not None
            await self.shell.answer_below(
                scope,
                receive,
                send,
                f"/{rest}",
                headers=self._headers,
            )
            return
        await self._intake.run(
            lambda scope, receive, send: self._view(scope, receive, send, rest),
            scope,
            receive,
            send,
        )

    async def aclose(self) -> None:
        """Stop intake, cancel requests in progress, and wait for them to end."""
        self._closed(self)
        await self._intake.aclose()

    async def _view(
        self, scope: Scope, receive: Receive, send: Send, rest: str
    ) -> None:
        target = self._pages.target(f"/{rest}")
        if not target.segment:
            if target.fetched:
                await send_problem(
                    send, protocol.NotFoundProblem(detail="No such view")
                )
            else:
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=None)
            return
        await self._pages.answer(
            scope,
            receive,
            send,
            target,
            claim=self._claim,
            renders=self._renders,
            framing=None,
            headers=self._headers,
        )


def _parts(below: str) -> tuple[str, str, str | None]:
    """The kind, the token, and the path after the token's slash, which is
    None when no slash follows the token."""
    kind, _, after = below.partition("/")
    token, slash, rest = after.partition("/")
    return kind, token, rest if slash else None
