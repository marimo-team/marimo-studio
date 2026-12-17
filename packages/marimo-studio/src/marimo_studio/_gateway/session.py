"""Browser sessions from launch keys, one session per origin.

`marimo-studio open` prints a link to the Studio shell on the Studio origin,
such as `http://127.0.0.1:8123/open#key=<launch key>`, and one link per view
on that view's own origin, such as
`http://127.0.0.1:8124/_studio/open?view=report#key=<launch key>`. The key
travels in the fragment, which a browser never sends to a server and never
puts in a `Referer`. The launch page removes the fragment from the address
bar, posts the key to its own URL, and then opens the shell or the view. The
gateway accepts each key once, on the origin that issued it, and answers
with that origin's session cookie. A key issued for a view opens that view
alone, and a key for the shell names no view.

Each origin names its cookie at random per gateway process. Cookies on
`127.0.0.1` are scoped by host, not port, so a browser sends every origin's
cookie to every port, and each origin accepts only the cookie it set. The
cookie is `HttpOnly` and `SameSite=Strict`.
"""

from __future__ import annotations

import hmac
import secrets

import anyio
import msgspec

from marimo_studio._gateway import pages
from marimo_studio._gateway.problems import send_problem
from marimo_studio._host.capability import Disconnected, Receive, Scope, Send, read_body
from marimo_studio._protocol import protocol

# A launch request carries one key. Anything longer is not one.
_LAUNCH_LIMIT = 1024


class _Launch(msgspec.Struct):
    key: str


class Sessions:
    """The launch keys and the browser session of one origin.

    Owner: the origin's app. Keys are drawn by `issue` and each one is
    accepted once by `redeem`. Every redeemed key yields the same session
    cookie, and `established` is set once the first key is redeemed.
    """

    def __init__(self) -> None:
        self.cookie = f"studio_{secrets.token_hex(8)}"
        self._secret = secrets.token_urlsafe(32)
        self._keys: list[tuple[str, str | None]] = []
        self.established = anyio.Event()

    def issue(self, view: str | None = None) -> str:
        """Draw a launch key that `redeem` accepts once, for `view`."""
        key = secrets.token_urlsafe(32)
        self._keys.append((key, view))
        return key

    def redeem(self, key: str, view: str | None) -> bool:
        """Accept `key` if it was issued for `view` and not yet redeemed."""
        encoded = key.encode()
        for issued in self._keys:
            if hmac.compare_digest(issued[0].encode(), encoded) and issued[1] == view:
                self._keys.remove(issued)
                self.established.set()
                return True
        return False

    def set_cookie(self) -> bytes:
        """The `Set-Cookie` value that establishes the session."""
        return (
            f"{self.cookie}={self._secret}; HttpOnly; SameSite=Strict; Path=/"
        ).encode()

    def holds(self, scope: Scope) -> bool:
        """Whether the request carries this origin's session cookie."""
        for name, value in scope["headers"]:
            if name.lower() != b"cookie":
                continue
            for part in value.decode("latin-1").split(";"):
                key, separator, given = part.strip().partition("=")
                if separator and key == self.cookie:
                    return hmac.compare_digest(
                        given.encode("latin-1"), self._secret.encode()
                    )
        return False


async def send_launch(
    sessions: Sessions,
    scope: Scope,
    receive: Receive,
    send: Send,
    *,
    view: str | None,
    ancestors: str,
) -> None:
    """Answer the launch page: the page itself for `GET`, and a redeemed key
    for `POST`. `view` is the view the launch opens, or None for the shell.
    `ancestors` is the page's `frame-ancestors` source list."""
    method = scope["method"]
    if method in {"GET", "HEAD"}:
        await pages.send_page(send, 200, pages.LAUNCH, ancestors=ancestors)
        return
    if method != "POST":
        await send_problem(
            send,
            protocol.MethodNotAllowedProblem(detail="Open answers GET and POST"),
            ((b"allow", b"GET, HEAD, POST"),),
        )
        return
    try:
        body = await read_body(receive, limit=_LAUNCH_LIMIT)
        key = msgspec.json.decode(body, type=_Launch).key
    except Disconnected:
        return
    except (msgspec.DecodeError, ValueError):
        key = ""
    if sessions.redeem(key, view):
        headers = [(b"set-cookie", sessions.set_cookie())]
    elif sessions.holds(scope):
        headers = []
    else:
        await send_problem(
            send,
            protocol.UnauthorizedProblem(
                detail="This launch key was already used or never issued"
            ),
        )
        return
    await send(
        {
            "type": "http.response.start",
            "status": 204,
            "headers": [*headers, (b"cache-control", b"no-store")],
        }
    )
    await send({"type": "http.response.body", "body": b""})
