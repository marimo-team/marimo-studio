"""`Gateway`: the Studio API in front of one upstream host, and
`LoopbackView`, the app of one view's own loopback origin.

The gateway's own app serves the host surface at `/api/marimo/v1` to bearer
clients and answers every other path with `404`. It admits a loopback
client with a loopback `Host` header and the Studio bearer token (`403`,
`401`), then runs routing, the surface's notebook, authorization, and a
capability's handler or forwarding, as `_gateway.protocol.api.answer` runs them.

Each view of the opened notebook gets an origin of its own, served by a
`LoopbackView`:

| Path | Serves |
| --- | --- |
| `/_studio/open?view=<view>` | View session establishment from a launch key |
| `/_studio/assets/...` | Studio's packaged browser assets |
| `/<view>/...` | The view's pages, files, and API (see `_gateway.viewing`) |

A request below another view's name answers `404`, so a script on one
view's page reaches no other view's API under that view's grant. A browser
navigation there that carries the origin's session, such as a link from one
view's page to `../<other view>/`, is redirected to a launch link of the
other view on its own origin, when the origin knows one. Scripts cannot
send a navigation, so they never receive that key. A view request passes
its origin's checks (`403`) and the origin's session (`401`) before it
reaches the view.

A view serves the publication its development loop holds now, and each
request reads the view's grant from that publication. When the notebook's
runtime is `browser`, each view's entry document names its configuration, and
the page runs the notebook in a worker from the notebook's source as saved
when the page loads.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from urllib.parse import quote, unquote

from marimo_studio._delivery.pages.html import Navigation
from marimo_studio._gateway import pages
from marimo_studio._gateway.auth import admit
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.intake import Intake
from marimo_studio._gateway.mounted import Mounted
from marimo_studio._gateway.origin import LOOPBACK, Origin, loopback_name
from marimo_studio._gateway.problems import send_problem
from marimo_studio._gateway.protocol.api import Upstream, answer
from marimo_studio._gateway.protocol.relay import PING_INTERVAL
from marimo_studio._gateway.protocol.surface import HOST, Surface
from marimo_studio._gateway.session import Sessions, send_launch
from marimo_studio._gateway.viewing import (
    Claim,
    InBrowser,
    Rendering,
    ViewOrigin,
)
from marimo_studio._host.capability import Capability, Receive, Scope, Send, header
from marimo_studio._host.grant import NO_GRANT, Grant
from marimo_studio._host.operations import API_BASE
from marimo_studio._protocol import protocol
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio._workspace_api.port import Views

__all__ = ["OPEN_PATH", "Gateway", "InBrowser", "LoopbackView", "ViewSite"]

OPEN_PATH = "/_studio/open"

_READS = frozenset({"GET", "HEAD"})

Elsewhere = Callable[[str, str], Awaitable[str | None]]
"""Issue the launch link of a view by name, on that view's own origin at a
loopback name, or None when there is no such view."""
# The first path segment of Studio's own paths on a view origin.
_STUDIO = "_studio"


@dataclass(frozen=True)
class ViewSite:
    """What the gateway serves to browsers for the opened workspace.

    `notebook` is the upstream host's id of the default notebook, `views` the
    workspace's views, and `assets` the directory of Studio's browser assets.
    `claim`, when given, holds the notebook of any source for one request, so a
    host that restarted serves the next one. Without it pages read the gateway's
    upstream. `framing` holds
    the loopback ports of the pages that may frame the views' pages: the
    Studio shell's, and marimo's editor's when the shell runs in it. A
    browser checks every frame around a page against its policy, so each
    one is named. `renders`, when given,
    renders each view's renders while its pages follow its stream.
    `browser`, when given, runs its notebooks in each view's page, and
    `navigation` names the bar the pages show.
    """

    notebook: str | None
    views: Views
    assets: Path
    framing: tuple[int, ...] = ()
    renders: Renders | None = None
    browser: InBrowser | None = None
    claim: Claim | None = None
    navigation: Callable[[], Navigation | None] = lambda: None

    def ancestors(self, name: str) -> tuple[str, ...]:
        """The origins at loopback name `name` that may frame the views'
        pages."""
        return tuple(Origin(port).at(name) for port in self.framing)


class Gateway:
    """Serve the Studio API in front of one upstream connection.

    `offered` is the upstream host's advertised `operations`. Each capability
    serves its routes, and `grant` bounds what a client holding `token` may
    call on the host surface. `port` is the loopback port of the host
    surface, which a request's `Host` header must name. A gateway without an
    `upstream` serves no host surface. `site`, when given,
    lets `view` serve each view of the opened workspace on an origin of its
    own, and each view's grant comes from the manifest of the publication
    it serves. `ping` is the silence in seconds after which a relayed stream
    receives a `: ping` comment.

    Owner: the composition that created it. `aclose` stops intake on the
    host surface and on every view origin it made, cancels every request in
    progress, relays included, and returns once they have ended. A request
    that arrives after `aclose` begins is refused.
    """

    def __init__(
        self,
        upstream: UpstreamHost | None,
        *,
        offered: Collection[str] = (),
        capabilities: Sequence[Capability] = (),
        grant: Grant = NO_GRANT,
        token: str = "",
        port: int = 0,
        site: ViewSite | None = None,
        ping: float = PING_INTERVAL,
    ) -> None:
        self._upstream = (
            None
            if upstream is None
            else Upstream(
                upstream,
                frozenset(offered),
                tuple(capabilities),
                notebook=None if site is None else site.notebook,
            )
        )
        self._grant = grant
        self._site = site
        self._token = token
        self._ping = ping
        self._intake = Intake()
        self._closing = False
        self._views: set[LoopbackView | Mounted] = set()
        self.origin = Origin(port)
        self._pages: ViewOrigin | None = None
        if site is not None:
            self._pages = ViewOrigin(
                site.views,
                Assets(site.assets),
                ping=ping,
                browser=site.browser,
                navigation=site.navigation,
            )

    def view(
        self, name: str, port: int, *, elsewhere: Elsewhere | None = None
    ) -> LoopbackView:
        """The app of view `name`'s own origin on loopback `port`, which
        serves that view alone. `elsewhere`, when given, issues the launch
        link of another view, where a navigation to that view's path goes.
        The gateway closes the origin in `aclose`.

        Raises `RuntimeError` for a gateway without a site, or once `aclose`
        has begun.
        """
        if self._site is None or self._pages is None:
            raise RuntimeError("This gateway serves no views")
        if self._closing:
            raise RuntimeError("Studio is shutting down")
        app = LoopbackView(
            name,
            port,
            ancestors=self._site.ancestors,
            pages=self._pages,
            claim=self._claim,
            renders=partial(nullcontext, self._site.renders),
            closed=self._views.discard,
            elsewhere=elsewhere,
        )
        self._views.add(app)
        return app

    def _claim(self, source: str | None) -> AbstractAsyncContextManager[Upstream]:
        if self._site is not None and self._site.claim is not None:
            return self._site.claim(source)
        assert self._upstream is not None
        return nullcontext(self._upstream)

    def mounted(self, *, headers: Mapping[str, str]) -> Mounted:
        """The shell and every view, served below `/_studio/` on the origin of
        the server Studio runs in, whose requests carry `headers`. The caller
        sets the shell, and the gateway closes the views in `aclose`.

        Raises `RuntimeError` for a gateway without a site, or once `aclose`
        has begun.
        """
        if self._site is None or self._pages is None:
            raise RuntimeError("This gateway serves no views")
        if self._closing:
            raise RuntimeError("Studio is shutting down")
        app = Mounted(
            self._pages,
            self._claim,
            partial(nullcontext, self._site.renders),
            headers=headers,
            closed=self._views.discard,
        )
        self._views.add(app)
        return app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._intake.run(self._answer, scope, receive, send)

    async def aclose(self) -> None:
        """Stop intake, cancel requests in progress, and wait for them to end."""
        self._closing = True
        await self._intake.aclose()
        for app in tuple(self._views):
            await app.aclose()

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        raw = bytes(scope.get("raw_path") or scope["path"].encode()).decode("latin-1")
        if self._upstream is None or (
            raw != API_BASE and not raw.startswith(f"{API_BASE}/")
        ):
            await send_problem(send, protocol.NotFoundProblem(detail="No such route"))
            return
        refused = admit(scope, token=self._token, port=self.origin.port)
        if refused is not None:
            challenge = (
                ((b"www-authenticate", b"Bearer"),)
                if isinstance(refused, protocol.UnauthorizedProblem)
                else ()
            )
            await send_problem(send, refused, challenge)
            return
        relative = raw.removeprefix(API_BASE) or "/"
        async with self._claim(None) as upstream:
            await answer(
                upstream,
                Surface(HOST, upstream.access(self._grant), own=upstream.own),
                scope,
                receive,
                send,
                relative,
                ping=self._ping,
            )


class LoopbackView:
    """The app of view `name`'s own origin, `http://127.0.0.1:<port>`.

    The origin issues its own launch keys and its own session cookie, and
    serves `name` alone with the gateway's `pages`. The pages on the ports
    of `site.framing` may frame its pages. `elsewhere`, when given, issues the
    launch link of another view by name, or None when there is no such
    view.

    Owner: whoever asked the gateway for it, and the gateway. `aclose`
    stops intake, cancels every request in progress, relays included, and
    returns once they have ended. Every later request is refused.
    """

    def __init__(
        self,
        name: str,
        port: int,
        *,
        ancestors: Callable[[str], tuple[str, ...]],
        pages: ViewOrigin,
        claim: Claim,
        renders: Rendering,
        closed: Callable[[LoopbackView], None],
        elsewhere: Elsewhere | None,
    ) -> None:
        self.name = name
        self.origin = Origin(port)
        self.sessions = Sessions()
        self._ancestors = ancestors
        self._pages = pages
        self._claim = claim
        self._renders = renders
        self._closed = closed
        self._elsewhere = elsewhere
        self._intake = Intake()

    def launch_link(self, name: str = LOOPBACK) -> str:
        """A link that opens the view on its origin at loopback name `name`
        and establishes the view session once."""
        return (
            f"{self.origin.at(name)}{OPEN_PATH}?view={quote(self.name, safe='')}"
            f"#key={self.sessions.issue(self.name)}"
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._intake.run(self._answer, scope, receive, send)

    async def aclose(self) -> None:
        """Stop intake, cancel requests in progress, and wait for them to end."""
        self._closed(self)
        await self._intake.aclose()

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        name = loopback_name(scope)
        framing = self._ancestors(name)
        ancestors = " ".join(framing) or "'self'"
        raw = bytes(scope.get("raw_path") or scope["path"].encode()).decode("latin-1")
        target = self._pages.target(raw)
        opening = raw == OPEN_PATH
        reading = scope["method"] in _READS
        refused = self.origin.refusal(
            scope,
            navigation=not target.fetched and (reading or not opening),
            framed=opening and reading,
        )
        if refused is not None:
            await send_problem(send, refused)
            return
        if opening:
            if (
                _launched_view(scope) != self.name
                or self._pages.views.served(self.name) is None
            ):
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
                return
            await send_launch(
                self.sessions, scope, receive, send, view=self.name, ancestors=ancestors
            )
            return
        if target.segment not in {self.name, _STUDIO}:
            if (
                reading
                and self._elsewhere is not None
                and header(scope, b"sec-fetch-mode") == "navigate"
                and self.sessions.holds(scope)
            ):
                link = await self._elsewhere(unquote(target.segment), name)
                if link is not None:
                    await _see_other(send, link)
                    return
            if target.fetched:
                await send_problem(
                    send, protocol.NotFoundProblem(detail="No such view")
                )
            else:
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
            return
        if not self.sessions.holds(scope):
            if target.fetched:
                await send_problem(
                    send,
                    protocol.UnauthorizedProblem(
                        detail="Open the view from Studio, or run marimo-studio open "
                        "in your terminal for a new link."
                    ),
                )
            else:
                await pages.send_page(
                    send, 401, pages.SESSION_REQUIRED, ancestors=ancestors
                )
            return
        await self._pages.answer(
            scope,
            receive,
            send,
            target,
            claim=self._claim,
            renders=self._renders,
            framing=framing,
        )


async def _see_other(send: Send, location: str) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 303,
            "headers": [
                (b"location", location.encode()),
                (b"cache-control", b"no-store"),
                (b"referrer-policy", b"no-referrer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": b""})


def _launched_view(scope: Scope) -> str | None:
    """The view a launch request's query names, or None unless it names
    exactly one."""
    query = scope.get("query_string", b"").decode("latin-1")
    views = [
        unquote(value)
        for name, _, value in (part.partition("=") for part in query.split("&"))
        if name == "view"
    ]
    return views[0] if len(views) == 1 else None
