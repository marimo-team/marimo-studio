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
host is `browser`, each view's entry document names its configuration, and
the page runs the notebook in a worker from the notebook's source as saved
when the page loads.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote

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
from marimo_studio._gateway.studio import Studio
from marimo_studio._gateway.viewing import Claim, InBrowser, Target, ViewOrigin
from marimo_studio._host.capability import Capability, Receive, Scope, Send, header
from marimo_studio._host.grant import Grant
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
    """What the gateway serves to browsers for the opened notebook.

    `notebook` is the upstream host's id of the notebook, `views` its views,
    and `assets` the directory of Studio's browser assets. `framing` holds
    the loopback ports of the pages that may frame the views' pages: the
    Studio shell's, and marimo's editor's when the shell runs in it. A
    browser checks every frame around a page against its policy, so each
    one is named. `exported`, when given, keeps only those operations of each
    view's grant, as an export records the view, and `controls` names the
    variables whose controls an export sets, which each view's grant then
    reads whole. `renders`, when given,
    renders each view's renders while its pages follow its stream.
    `browser`, when given, runs the notebook in each view's page.
    """

    notebook: str
    views: Views
    assets: Path
    framing: tuple[int, ...] = ()
    exported: frozenset[str] | None = None
    controls: frozenset[str] = frozenset()
    renders: Renders | None = None
    browser: InBrowser | None = None

    def ancestors(self, name: str) -> tuple[str, ...]:
        """The origins at loopback name `name` that may frame the views'
        pages."""
        return tuple(Origin(port).at(name) for port in self.framing)


class Gateway:
    """Serve the Studio API in front of one upstream connection.

    `offered` is the upstream host's advertised `operations`. Each capability
    serves its routes, and `grant` bounds what a client holding `token` may
    call on the host surface. `port` is the loopback port of the host
    surface, which a request's `Host` header must name. `site`, when given,
    lets `view` serve each view of the opened notebook on an origin of its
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
        upstream: UpstreamHost,
        *,
        offered: Collection[str],
        capabilities: Sequence[Capability] = (),
        grant: Grant,
        token: str,
        port: int,
        site: ViewSite | None = None,
        ping: float = PING_INTERVAL,
    ) -> None:
        self._upstream = Upstream(
            upstream,
            frozenset(offered),
            tuple(capabilities),
            notebook=None if site is None else site.notebook,
            renders=None if site is None else site.renders,
        )
        self._host = Surface(HOST, self._upstream.access(grant), own=self._upstream.own)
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
                operations=site.exported,
                controls=site.controls,
                browser=site.browser,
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
            claim=lambda _: nullcontext(self._upstream),
            closed=self._views.discard,
            elsewhere=elsewhere,
        )
        self._views.add(app)
        return app

    def mounted(
        self,
        shell: Studio,
        *,
        headers: Mapping[str, str],
    ) -> Mounted:
        """The shell `shell` and every view, served below `/_studio/` on the
        origin of the server Studio runs in, whose requests carry `headers`.
        The gateway closes the views in `aclose`.

        Raises `RuntimeError` for a gateway without a site, or once `aclose`
        has begun.
        """
        if self._site is None or self._pages is None:
            raise RuntimeError("This gateway serves no views")
        if self._closing:
            raise RuntimeError("Studio is shutting down")
        app = Mounted(
            shell,
            self._pages,
            lambda _: nullcontext(self._upstream),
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
        if raw != API_BASE and not raw.startswith(f"{API_BASE}/"):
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
        await answer(
            self._upstream,
            self._host,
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
        closed: Callable[[LoopbackView], None],
        elsewhere: Elsewhere | None,
    ) -> None:
        self.name = name
        self.origin = Origin(port)
        self.sessions = Sessions()
        self._ancestors = ancestors
        self._pages = pages
        self._claim = claim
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
        target = Target.of(raw, named=self._pages.site is not None)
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
                        detail="Open a link marimo-studio open printed"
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
