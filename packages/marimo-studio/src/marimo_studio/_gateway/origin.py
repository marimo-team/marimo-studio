"""The loopback origins the gateway answers browsers on, and their checks.

The gateway serves browsers on loopback origins, each its own port. The
Studio origin serves the Studio shell, its assets, its session, and the
workspace API. Each view's origin serves that view's pages, its Studio API
and preview stream, the page runtime, and the view's session.

A view page runs the author's code and scripts from other sites. Origin
boundaries keep those scripts away from the workspace API and from every
other view's API: browsers attach an origin to every request a page makes,
and each origin admits only requests from its own pages.

A request passes an origin's checks when it comes from a loopback client,
its `Host` header names a loopback address and the origin's port, its
`Sec-Fetch-Site` is `same-origin`, and any `Origin` header names the origin
itself. A request that changes state must carry that `Origin`. A browser
omits `Sec-Fetch-Site` only when it predates the header, and a request
without one passes on its other checks.

Two kinds of navigation pass with another `Sec-Fetch-Site`. A navigation the
person started from the address bar or another application sends `none`.
The Studio shell opens a view in a preview frame through the launch page on
the view's origin, so that page also admits `same-site`, which a frame on
the Studio origin sends: two loopback ports are one site and two origins.

`127.0.0.1` and `localhost` are two sites, and a browser withholds each
origin's `SameSite=Strict` session from a frame of the other site. A page
therefore links Studio's other origins at the loopback name it was reached
at, `loopback_name`, so the shell, its views, and marimo's editor around them
stay one site.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from marimo_studio._gateway.auth import host_header_ok, is_loopback
from marimo_studio._host.capability import Scope, header
from marimo_studio._host.errors import Problem
from marimo_studio._protocol import protocol

_READS = frozenset({"GET", "HEAD"})
LOOPBACK = "127.0.0.1"
LOOPBACK_NAMES = frozenset({"localhost", LOOPBACK})
"""The names a page around Studio's loopback origins can be reached at, so
that `loopback_name` keeps it and the origins one site."""


def loopback_name(scope: Scope) -> str:
    """The loopback name a request reached Studio at: `localhost` when its
    `Host` header names it, otherwise `127.0.0.1`, the address Studio
    listens on."""
    host = header(scope, b"host") or ""
    return "localhost" if host.partition(":")[0].lower() == "localhost" else LOOPBACK


@dataclass(frozen=True)
class Origin:
    """The origin `http://127.0.0.1:<port>`, which also answers at
    `http://localhost:<port>`."""

    port: int

    @property
    def url(self) -> str:
        return self.at(LOOPBACK)

    def at(self, name: str) -> str:
        """The origin's URL at loopback name `name`."""
        return f"http://{name}:{self.port}"

    def refusal(
        self, scope: Scope, *, navigation: bool, framed: bool = False
    ) -> Problem | None:
        """The problem that refuses a browser request, or None to admit it.

        `navigation` admits `Sec-Fetch-Site: none` for a page the person
        opened. `framed` also admits `same-site` for a page the Studio shell
        frames.
        """
        client = scope.get("client")
        if client is None or not is_loopback(client[0]):
            return protocol.ForbiddenProblem(detail="Studio answers only this machine")
        host = header(scope, b"host")
        if host is None or not host_header_ok(host, self.port):
            return protocol.ForbiddenProblem(
                detail="Studio answers only its own address"
            )
        site = header(scope, b"sec-fetch-site")
        admitted = {"same-origin", *(("none",) if navigation else ())}
        if framed:
            admitted.add("same-site")
        if site is not None and site not in admitted:
            return protocol.ForbiddenProblem(
                detail="Studio answers only pages it serves itself"
            )
        origin = header(scope, b"origin")
        if origin is not None and origin != f"http://{host}":
            return protocol.ForbiddenProblem(
                detail="Studio answers only pages it serves itself"
            )
        if origin is None and scope["method"] not in _READS:
            return protocol.ForbiddenProblem(
                detail="A request that changes state must come from a Studio page"
            )
        return None


@dataclass(frozen=True)
class Public:
    """The origin readers open the views at, such as `https://example.com`,
    for the views `marimo-studio serve` serves, often behind a reverse proxy.

    `url` is the origin and `hosts` the `Host` header values it answers:
    the origin's own host, and the address Studio listens on, for a proxy
    that rewrites `Host` to it. Studio reads no forwarded header, so a
    proxy's `X-Forwarded-*` headers change nothing.

    A request passes when its `Host` is one of `hosts`, any `Origin` header
    names `url`, and its `Sec-Fetch-Site` is `same-origin`, except that a
    page the reader opens may come from any site, such as a link elsewhere.
    A request that changes state must carry `Origin`.
    """

    url: str
    hosts: frozenset[str]

    @classmethod
    def of(cls, url: str, listening: str | None) -> Public:
        """The origin at `url`, which also answers `Host: <listening>` when
        given, such as `127.0.0.1:8000`.

        Raises `ValueError` unless `url` is an `http` or `https` origin with
        no path, query, fragment, or credentials.
        """
        parts = urlsplit(url)
        try:
            port = parts.port
        except ValueError:
            raise ValueError(f"{url} names an invalid port") from None
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or not re.fullmatch(r"[a-z0-9._:-]+", parts.hostname)
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
            or parts.username is not None
            or parts.password is not None
        ):
            raise ValueError(f"{url} is not an http or https origin")
        default = 443 if parts.scheme == "https" else 80
        name = parts.hostname
        if ":" in name:
            name = f"[{name}]"
        authority = name if port in {None, default} else f"{name}:{port}"
        hosts = {authority}
        if listening is not None:
            hosts.add(listening.lower())
        return cls(f"{parts.scheme}://{authority}", frozenset(hosts))

    @property
    def secure(self) -> bool:
        return self.url.startswith("https://")

    def refusal(self, scope: Scope, *, navigation: bool) -> Problem | None:
        """The problem that refuses a browser request, or None to admit it.
        `navigation` admits a page the reader opened from any site."""
        host = header(scope, b"host")
        if host is None or host.lower() not in self.hosts:
            return protocol.ForbiddenProblem(
                detail=f"Studio answers only at {self.url}"
            )
        site = header(scope, b"sec-fetch-site")
        if site is not None and site != "same-origin" and not navigation:
            return protocol.ForbiddenProblem(
                detail="Studio answers only pages it serves itself"
            )
        origin = header(scope, b"origin")
        if origin is not None and origin != self.url:
            return protocol.ForbiddenProblem(
                detail="Studio answers only pages it serves itself"
            )
        if origin is None and scope["method"] not in _READS:
            return protocol.ForbiddenProblem(
                detail="A request that changes state must come from a Studio page"
            )
        return None
