"""`ServingGateway`: the views of a workspace, served to readers.

`marimo-studio serve` answers readers on one origin, below an optional base
path:

| Path | Serves |
| --- | --- |
| `/health` | `{"status": "healthy"}` while the gateway serves |
| `/` | A redirect to the default view |
| `/_studio/login` | The login page, and the password check behind it |
| `/_studio/assets/...` | Studio's packaged browser assets |
| `/<view>/...` | The view's pages, files, and API (see `_gateway.viewing`) |

Every reader has notebooks of their own: marimo hosts on private copies, which
`ReaderNotebooks` starts when the reader opens a view and reclaims once they
leave. Readers share a source `serve` recorded. A reader is a browser session. When
`serve` holds a password, a request without a session opens the login
page, which posts the password once and receives the session cookie. A
client address that sends `LOGIN_ATTEMPTS` wrong passwords within
`LOGIN_WINDOW` seconds gets `429` until the oldest of them is that old.
Behind a proxy, every reader shares the proxy's address. Without a password,
the first page a browser opens starts a session. The cookie is `HttpOnly`
and `SameSite=Lax`, `Secure` on an `https` origin, and names a reader id
with a signature only this gateway process can make, so a restart ends
every session. Each of a reader's tabs uses the same runtime.

All views share the reader's origin and session. A page can call the
operations another view grants to that reader. Reader grants exclude
`notebook.edit`, `notebook.save`, and `runtime.execute`.

Every URL Studio writes is relative to the request's URL. Behind a proxy
that removes a path prefix, the gateway answers at its root. Behind one
that keeps it, the gateway takes `base`, such as `/occupancy`, and answers
only below it.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import time
from collections import deque
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import msgspec

from marimo_studio._delivery.pages.html import Navigation
from marimo_studio._gateway import pages
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.intake import Intake
from marimo_studio._gateway.origin import Public
from marimo_studio._gateway.problems import send_problem
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._gateway.protocol.relay import PING_INTERVAL
from marimo_studio._gateway.viewing import (
    Claim,
    ViewOrigin,
    redirect,
)
from marimo_studio._host.capability import (
    Disconnected,
    Message,
    Receive,
    Scope,
    Send,
    read_body,
)
from marimo_studio._host.errors import Full
from marimo_studio._host.grant import GRANTED_BY, VIEW_OPERATIONS
from marimo_studio._protocol import protocol
from marimo_studio._renders.recorded import SharedRecordings
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.port import ReaderId, ReaderNotebooks
from marimo_studio._workspace_api.port import Views

HEALTH_PATH = "/health"
LOGIN_PATH = "/_studio/login"
LOGIN_ATTEMPTS = 10
LOGIN_WINDOW = 60.0

READER_OPERATIONS = VIEW_OPERATIONS - (GRANTED_BY["edit"] | GRANTED_BY["execute"])

_READS = frozenset({"GET", "HEAD"})
_ANCESTORS = "'self'"
# A login request carries one password. Anything longer is not one.
_LOGIN_LIMIT = 4096


class _Login(msgspec.Struct):
    password: str


class ReaderSessions:
    """The reader sessions of one gateway process, as signed cookies.

    A session cookie holds a reader id and its HMAC under a key drawn per
    process. `path` is the cookie's path, the base path or `/`.
    """

    def __init__(self, *, secure: bool, path: str) -> None:
        self.cookie = f"studio_reader_{secrets.token_hex(6)}"
        self._key = secrets.token_bytes(32)
        self._attributes = f"; HttpOnly; SameSite=Lax; Path={path}" + (
            "; Secure" if secure else ""
        )

    def _signature(self, reader: str) -> str:
        return hmac.new(self._key, reader.encode(), hashlib.sha256).hexdigest()

    def issue(self) -> tuple[ReaderId, bytes]:
        """A new reader and the `Set-Cookie` value of their session."""
        reader = secrets.token_urlsafe(16)
        value = f"{reader}.{self._signature(reader)}"
        return ReaderId(reader), f"{self.cookie}={value}{self._attributes}".encode()

    def reader(self, scope: Scope) -> ReaderId | None:
        """The reader whose session the request carries, or None."""
        for name, value in scope["headers"]:
            if name.lower() != b"cookie":
                continue
            for part in value.decode("latin-1").split(";"):
                key, separator, given = part.strip().partition("=")
                if not separator or key != self.cookie:
                    continue
                reader, _, signature = given.partition(".")
                if reader and hmac.compare_digest(
                    signature.encode("latin-1"), self._signature(reader).encode()
                ):
                    return ReaderId(reader)
        return None


class _Failures:
    """The sign-in attempts each client address made within `LOGIN_WINDOW`.

    A correct password clears its address, and an attempt whose client
    leaves before sending a password stops counting, so the count holds
    wrong passwords and attempts still in flight."""

    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self._times: dict[str, deque[float]] = {}

    def wait(self, address: str) -> float:
        """Seconds until `address` may try again, or 0."""
        times = self._recent(address)
        if len(times) < LOGIN_ATTEMPTS:
            return 0.0
        return times[0] + LOGIN_WINDOW - self._now()

    def add(self, address: str) -> float:
        """Count an attempt from `address`, and return its time."""
        now = self._now()
        self._recent(address).append(now)
        return now

    def forget(self, address: str, time: float) -> None:
        """Stop counting the attempt `add` counted at `time`."""
        times = self._times.get(address)
        if times is not None and time in times:
            times.remove(time)

    def clear(self, address: str) -> None:
        self._times.pop(address, None)

    def _recent(self, address: str) -> deque[float]:
        cutoff = self._now() - LOGIN_WINDOW
        for known in list(self._times):
            times = self._times[known]
            while times and times[0] <= cutoff:
                times.popleft()
            if not times and known != address:
                del self._times[known]
        return self._times.setdefault(address, deque())


@dataclass(frozen=True)
class Notebooks:
    """The notebooks one browser reads through a workspace's pages: `claim`
    holds one by its source, and `renders` renders the pages from them."""

    claim: Claim
    renders: Renders


class ServingGateway:
    """Serve the views `views` publishes to readers at `public`, each reader
    on the notebooks `readers` gives them, with the shared `recordings`.

    `base` is the path prefix a reverse proxy keeps, such as `/occupancy`,
    or the empty string. `home` is the view `/` opens. `password`, when
    given, is what a reader enters once to start a session. `assets` is the
    directory of Studio's browser assets. `now` is the clock the login limit
    counts seconds on.

    Owner: the composition. `aclose` stops intake, cancels every request in
    progress, and returns once they have ended. It leaves the readers'
    runtimes to their owner.
    """

    def __init__(
        self,
        views: Views,
        assets: Path,
        readers: ReaderNotebooks[Notebooks],
        *,
        public: Public,
        base: str,
        home: str,
        password: str | None,
        recordings: SharedRecordings | None = None,
        navigation: Callable[[], Navigation | None] = lambda: None,
        ping: float = PING_INTERVAL,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._views = ViewOrigin(
            views,
            Assets(assets),
            ping=ping,
            operations=READER_OPERATIONS,
            recordings=recordings,
            navigation=navigation,
        )
        self._readers = readers
        self._public = public
        self._base = base
        self._home = home
        self._password = password
        self._failures = _Failures(now)
        self._intake = Intake()
        self.sessions = ReaderSessions(secure=public.secure, path=f"{base}/")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._intake.run(self._answer, scope, receive, send)

    async def aclose(self) -> None:
        """Stop intake, cancel requests in progress, and wait for them to end."""
        await self._intake.aclose()

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        raw = bytes(scope.get("raw_path") or scope["path"].encode()).decode("latin-1")
        if self._base:
            if raw == self._base:
                await redirect(scope, send, f"{self._base.rsplit('/', 1)[1]}/")
                return
            if not raw.startswith(f"{self._base}/"):
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=_ANCESTORS)
                return
            raw = raw.removeprefix(self._base)
        if raw == HEALTH_PATH:
            await _send_health(scope, send)
            return
        target = self._views.target(raw)
        reading = scope["method"] in _READS
        refused = self._public.refusal(scope, navigation=reading and not target.fetched)
        if refused is not None:
            await send_problem(send, refused)
            return
        if raw == "/":
            await redirect(scope, send, f"{self._home}/")
            return
        if raw == LOGIN_PATH:
            await self._login(scope, receive, send)
            return
        reader = self.sessions.reader(scope)
        if reader is None:
            if target.fetched or not reading:
                await send_problem(
                    send,
                    protocol.UnauthorizedProblem(detail="Open the view to sign in"),
                )
                return
            if self._password is not None:
                action = f"{target.root}{LOGIN_PATH.removeprefix('/')}"
                await pages.send_page(
                    send, 401, pages.login(action), ancestors=_ANCESTORS
                )
                return
            reader, cookie = self.sessions.issue()
            send = _with_cookie(send, cookie)
        if reading and not target.fetched and self._views.is_published_page(target):
            try:
                # A page that reads only recordings needs no notebook.
                if self._views.live_sources(target.segment):
                    await self._readers.start(reader)
            except Full:
                await pages.send_page(
                    send,
                    503,
                    pages.FULL,
                    ((b"retry-after", b"60"),),
                    ancestors=_ANCESTORS,
                )
                return
        await self._views.answer(
            scope,
            receive,
            send,
            target,
            claim=partial(_claim, self._readers, reader),
            renders=partial(_renders, self._readers, reader),
            framing=(),
        )

    async def _login(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._password is None:
            await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=_ANCESTORS)
            return
        method = scope["method"]
        if method in _READS:
            await pages.send_page(send, 200, pages.login("login"), ancestors=_ANCESTORS)
            return
        if method != "POST":
            await send_problem(
                send,
                protocol.MethodNotAllowedProblem(detail="Login answers GET and POST"),
                ((b"allow", b"GET, HEAD, POST"),),
            )
            return
        client = scope.get("client")
        address = client[0] if client else ""
        wait = self._failures.wait(address)
        if wait > 0:
            seconds = math.ceil(wait)
            await send_problem(
                send,
                protocol.UnknownProblem(
                    status=429,
                    title="Too many sign-in attempts",
                    type="urn:marimo-studio:problem:too-many-attempts",
                    detail=f"Try the password again in {seconds} seconds",
                ),
                ((b"retry-after", str(seconds).encode()),),
            )
            return
        # The attempt counts before the body arrives, so attempts in flight
        # together cannot all pass the check above.
        attempt = self._failures.add(address)
        try:
            body = await read_body(receive, limit=_LOGIN_LIMIT)
            given = msgspec.json.decode(body, type=_Login).password
        except Disconnected:
            self._failures.forget(address, attempt)
            return
        except (msgspec.DecodeError, ValueError):
            given = ""
        if not hmac.compare_digest(given.encode(), self._password.encode()):
            await send_problem(
                send, protocol.UnauthorizedProblem(detail="That password is not right")
            )
            return
        self._failures.clear(address)
        _reader, cookie = self.sessions.issue()
        await send(
            {
                "type": "http.response.start",
                "status": 204,
                "headers": [(b"set-cookie", cookie), (b"cache-control", b"no-store")],
            }
        )
        await send({"type": "http.response.body", "body": b""})


@asynccontextmanager
async def _claim(
    readers: ReaderNotebooks[Notebooks], reader: ReaderId, source: str | None
) -> AsyncGenerator[Upstream]:
    """Hold the reader's place while a page uses one of their notebooks."""
    async with (
        readers.claim(reader) as notebooks,
        notebooks.claim(source) as upstream,
    ):
        yield upstream


@asynccontextmanager
async def _renders(
    readers: ReaderNotebooks[Notebooks], reader: ReaderId
) -> AsyncGenerator[Renders]:
    async with readers.claim(reader) as notebooks:
        yield notebooks.renders


def _with_cookie(send: Send, cookie: bytes) -> Send:
    """`send`, with the response also setting `cookie`."""

    async def sending(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = [*message.get("headers", ()), (b"set-cookie", cookie)]
            message = {**message, "headers": headers}
        await send(message)

    return sending


async def _send_health(scope: Scope, send: Send) -> None:
    if scope["method"] not in _READS:
        await send_problem(
            send,
            protocol.MethodNotAllowedProblem(detail="Health answers GET and HEAD"),
            ((b"allow", b"GET, HEAD"),),
        )
        return
    body = b'{"status":"healthy"}'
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
    await send(
        {
            "type": "http.response.body",
            "body": b"" if scope["method"] == "HEAD" else body,
        }
    )
