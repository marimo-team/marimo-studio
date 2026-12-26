"""`ViewOrigin`: the views' pages, files, and API below each view's root.

An origin's app admits a browser, then hands the request here with the
upstream host that serves the browser's views. Under `open` each view has
an origin of its own, and under `serve` every view shares the public
origin. Below a view's root:

| Path | Serves |
| --- | --- |
| `/<view>/` and below | The view's published entry document and public files |
| `/<view>/api/marimo/v1/...` | The view surface: the API narrowed to the view |
| `/<view>/_studio/events` | The view's record and its renders' records, for its page |
| `/<view>/_studio/renders/...` | Rendered files, by bundle and path, with byte ranges |
| `/<view>/_studio/browser/configuration.json` | The view's `browser` host setup |
| `/<view>/sources/<name>/...` | The same API, files, and setup of a named notebook |

Every URL Studio writes into a response is relative to the request's URL,
so the origin works below any path prefix a reverse proxy adds. Requests
for published files are served locally. Requests that need the upstream
host hold it through the `claim` the app passes.
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
    nullcontext,
    suppress,
)
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import BinaryIO, cast
from urllib.parse import parse_qs, unquote

import anyio

from marimo_studio._artifacts.paths import normalized_artifact_path
from marimo_studio._artifacts.retention import ArtifactIntegrityError, ArtifactLease
from marimo_studio._delivery.pages.assets import ASSETS_PATH
from marimo_studio._delivery.pages.browser import BrowserWheel, configuration
from marimo_studio._delivery.pages.html import (
    NO_HEADERS,
    Navigation,
    page_document,
)
from marimo_studio._delivery.published import page_sources, served_grant, source_root
from marimo_studio._gateway import pages
from marimo_studio._gateway.files import (
    Assets,
    artifact_path,
    asset_file,
    send_artifact_file,
    send_asset,
    send_rendered_file,
)
from marimo_studio._gateway.preview import EVENTS_PATH, send_view_events
from marimo_studio._gateway.problems import send_problem
from marimo_studio._gateway.protocol.api import Upstream, answer
from marimo_studio._host.capability import (
    PUBLIC_FILES,
    VIRTUAL_FILES,
    BodyTooLarge,
    Disconnected,
    Receive,
    Scope,
    Send,
    read_body,
)
from marimo_studio._host.grant import Grant
from marimo_studio._host.operations import API_BASE
from marimo_studio._host.references import Reference
from marimo_studio._protocol import protocol, workspace
from marimo_studio._renders.recorded import (
    INDEX,
    RENDERS_DIRECTORY,
    RecordedReads,
    SharedRecordings,
)
from marimo_studio._renders.run import RENDERS_PATH
from marimo_studio._renders.service import Renders
from marimo_studio._workspace_api.feed import Change, Removed
from marimo_studio._workspace_api.port import Published, Served, Unpublished, Views
from marimo_studio.errors import BrowserConfigurationTooLargeError, ConfigurationError

BROWSER_PATH = "/_studio/browser/configuration.json"
"""Below a view's root, the configuration a `browser` host runs the notebook from."""

_VIEW_API = API_BASE.removeprefix("/")
_HTML = frozenset({".html", ".htm"})
_READS = frozenset({"GET", "HEAD"})

Claim = Callable[[str | None], AbstractAsyncContextManager[Upstream]]
"""Hold the notebook a page reads: the source it names, or the default one."""

Rendering = Callable[[], AbstractAsyncContextManager[Renders | None]]
"""Hold the renders of this request's views, or None when they have none."""


@dataclass(frozen=True)
class Target:
    """A request path of an origin that serves views, below the origin's root.

    `segment` is the path's first segment, such as a view's name, and `rest`
    the path after it and its slash.
    """

    raw: str
    segment: str
    rest: str
    slash: bool
    source: str | None = None

    @classmethod
    def of(cls, raw: str) -> Target:
        segment, slash, rest = raw.removeprefix("/").partition("/")
        return cls(raw, segment, rest, bool(slash))

    def below_source(self) -> Target:
        """The target within the named source its path starts with."""
        if not self.rest.startswith("sources/"):
            return self
        source, _, relative = self.rest.removeprefix("sources/").partition("/")
        return replace(self, rest=relative, source=source)

    @property
    def api(self) -> bool:
        return self.rest == _VIEW_API or self.rest.startswith(f"{_VIEW_API}/")

    @property
    def fetched(self) -> bool:
        """Whether a page reads the path, rather than opening it as a page:
        the view's API, event stream, and configuration."""
        return (
            self.source is not None
            or self.api
            or f"/{self.rest}" in {EVENTS_PATH, BROWSER_PATH}
        )

    @property
    def root(self) -> str:
        """The origin's root, relative to the request's URL."""
        return "../" * (self.raw.count("/") - 1)

    @property
    def view_root(self) -> str:
        """The view's root, relative to the request's URL."""
        return "../" * (self.raw.count("/") - 2) or "./"


@dataclass(frozen=True)
class InBrowser:
    """The notebooks that run in the reader's browser, by source: each file,
    whose saved source a view's page loads, and the marimo wheel and Pyodide
    they run on."""

    notebooks: Mapping[str | None, Path]
    wheel: BrowserWheel


def _unnamed() -> Navigation | None:
    return None


class ViewOrigin:
    """Serve the views `views` publishes, with Studio's browser `assets`.

    `operations`, when given, are the only operations each view's grant
    keeps, as a reader's runtime serves it. `browser`, when given, runs its
    notebooks in each view's page, and `recordings` answers for the sources of
    each view it holds.
    `navigation` names the workspace and its pages for the bar each page
    shows, or None without a title. `ping` is the silence in seconds after
    which a relayed stream receives a ping.
    """

    def __init__(
        self,
        views: Views,
        assets: Assets,
        *,
        ping: float,
        operations: frozenset[str] | None = None,
        browser: InBrowser | None = None,
        recordings: SharedRecordings | None = None,
        navigation: Callable[[], Navigation | None] = _unnamed,
    ) -> None:
        self.views = views
        self.assets = assets
        self._ping = ping
        self._operations = operations
        self._browser = browser
        self._recordings = recordings
        self._navigation = navigation

    def target(self, raw: str) -> Target:
        """The target of path `raw`. `sources/` below a view belongs to its
        artifact, unless the view reads a named source."""
        target = Target.of(raw)
        served = self.views.served(target.segment)
        named = isinstance(served, Published) and any(served.artifact.sources)
        return target.below_source() if named else target

    def live_sources(self, view: str) -> tuple[str | None, ...]:
        """The sources view `view` reads from a host."""
        served = self.views.served(view)
        if not isinstance(served, Published):
            return ()
        return tuple(
            source
            for source in served.artifact.sources
            if source not in self._recorded(view) and not self._in_browser(source)
        )

    def is_published_page(self, target: Target) -> bool:
        served = self.views.served(target.segment)
        if not isinstance(served, Published):
            return False
        path = artifact_path(served.artifact, unquote(target.rest))
        return path is not None and path.suffix.lower() in _HTML

    async def answer(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        target: Target,
        *,
        claim: Claim,
        renders: Rendering,
        framing: tuple[str, ...] | None,
        headers: Mapping[str, str] = NO_HEADERS,
    ) -> None:
        """Answer an admitted request. `framing` holds the origins that may
        frame the views' pages beside the view origin's own, such as the
        Studio shell's, or is None when the pages follow the framing of the
        page that embeds them. Each entry document names `headers`, which
        every request of its page carries."""
        ancestors = None if framing is None else " ".join(framing) or "'self'"
        reading = scope["method"] in _READS
        segment, rest = target.segment, target.rest
        if segment == "_studio":
            if not target.raw.startswith(f"{ASSETS_PATH}/"):
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
                return
            if not reading:
                await send_problem(
                    send,
                    protocol.MethodNotAllowedProblem(
                        detail="Assets answer GET and HEAD"
                    ),
                    ((b"allow", b"GET, HEAD"),),
                )
                return
            name = unquote(target.raw.removeprefix(ASSETS_PATH))
            if not await self.assets.send(name, scope, send):
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
            return
        served = self.views.served(segment)
        if served is None:
            if target.api:
                await send_problem(
                    send, protocol.NotFoundProblem(detail="No such view")
                )
            else:
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
            return
        source = target.source
        below = f"/{rest}"
        if source is not None and (
            not isinstance(served, Published) or source not in served.artifact.sources
        ):
            await send_problem(send, protocol.NotFoundProblem(detail="No such source"))
            return
        if (
            self._recordings is not None
            and source in self._recorded(segment)
            and not below.startswith(RENDERS_PATH)
        ):
            path = await anyio.to_thread.run_sync(
                asset_file,
                self._recordings.directory / segment / source_root(source),
                unquote(rest),
            )
            if reading and path is not None:
                await send_asset(path, scope, send, immutable=False)
                return
            if source is not None or target.api:
                await send_problem(
                    send, protocol.NotFoundProblem(detail="No such recording file")
                )
                return
        if below == BROWSER_PATH and self._in_browser(source):
            assert self._browser is not None
            await _send_configuration(
                scope, send, segment, served, self._browser, source, target.root
            )
            return
        if source is not None and not (
            target.api or below.startswith((VIRTUAL_FILES, PUBLIC_FILES))
        ):
            await send_problem(
                send, protocol.NotFoundProblem(detail="No such source route")
            )
            return
        if target.api:
            if (
                not isinstance(served, Published)
                or source not in served.artifact.sources
            ):
                await send_problem(send, _unread(segment, served))
                return
            relative = rest.removeprefix(_VIEW_API) or "/"
            async with claim(source) as upstream:
                current = self.views.served(segment)
                if (
                    not isinstance(current, Published)
                    or source not in current.artifact.sources
                ):
                    await send_problem(send, _unread(segment, current))
                    return
                grant = self._grant(current, source)
                surface = upstream.surface(f"view:{segment}", grant)
                await answer(
                    upstream,
                    surface,
                    scope,
                    receive,
                    send,
                    relative,
                    ping=self._ping,
                    stream_guard=partial(self._stream_grant, segment, grant, source),
                )
            return
        if below == EVENTS_PATH:
            if scope["method"] != "GET":
                await send_problem(
                    send,
                    protocol.MethodNotAllowedProblem(detail="The stream answers GET"),
                    ((b"allow", b"GET"),),
                )
                return
            try:
                await read_body(receive, limit=0)
            except Disconnected:
                return
            except BodyTooLarge:
                await send_problem(
                    send,
                    protocol.InvalidRequestProblem(
                        detail="An event stream takes no body"
                    ),
                )
                return
            query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            states = {
                reference.source: reference.target
                for reference in map(Reference.parse, query.get("state", ()))
            }
            recorded = self._recorded(segment)
            for source, state in states.items():
                if source not in recorded or state not in recorded[source].states:
                    await send_problem(
                        send,
                        protocol.NotFoundProblem(
                            detail=f"No recording of {segment} holds {state!r}"
                        ),
                    )
                    return
            rendering = (
                renders() if self._renders_live(segment, served) else nullcontext()
            )
            async with rendering as held:
                await send_view_events(
                    self.views,
                    held,
                    segment,
                    states,
                    scope,
                    receive,
                    send,
                    ping=self._ping,
                )
            return
        if below.startswith(RENDERS_PATH) and await self._recorded_render(
            scope, send, segment, below
        ):
            return
        if below.startswith(RENDERS_PATH) and self.live_sources(segment):
            await self._rendered(scope, send, segment, below, renders, ancestors)
            return
        if not target.slash:
            await redirect(scope, send, f"{segment}/")
            return
        if not reading:
            await _views_answer_reads(send)
            return
        if isinstance(served, Published):
            path = (
                artifact_path(served.artifact, unquote(rest))
                if source is None
                else None
            )
            if path is not None:
                await self._file(
                    scope, send, target, served, path, framing, ancestors, headers
                )
                return
            if (
                below.startswith((VIRTUAL_FILES, PUBLIC_FILES))
                and source in served.artifact.sources
            ):
                async with claim(source) as upstream:
                    for prefix, handler in upstream.view_paths.items():
                        if below.startswith(prefix):
                            surface = upstream.surface(
                                f"view:{segment}", self._grant(served, source)
                            )
                            assert upstream.notebook is not None
                            await handler(
                                surface.caller(upstream.host, upstream.notebook),
                                {
                                    **scope,
                                    "path": below,
                                    "path_params": {"notebook_id": upstream.notebook},
                                },
                                receive,
                                send,
                            )
                            return
        if isinstance(served, Unpublished):
            await pages.send_page(
                send,
                503,
                pages.unpublished(segment, served.code, served.message, served.hint),
                ancestors=ancestors,
            )
            return
        await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)

    def _recorded(self, view: str) -> Mapping[str | None, RecordedReads]:
        """The sources of `view` that readers share as recordings."""
        return {} if self._recordings is None else self._recordings.reads.get(view, {})

    def _in_browser(self, source: str | None) -> bool:
        return self._browser is not None and source in self._browser.notebooks

    def _renders_live(self, view: str, served: Served) -> bool:
        """Whether a page may follow renders here. A page without them holds
        none of its notebooks open. A render that reads only recorded sources
        was made with the recordings."""
        recorded = self._recorded(view)
        return isinstance(served, Published) and any(
            not recorded or any(source not in recorded for source in sources)
            for sources in served.artifact.renders.values()
        )

    def _grant(self, served: Published, source: str | None) -> Grant:
        grant = served_grant(served, source)
        return grant if self._operations is None else grant.within(self._operations)

    @asynccontextmanager
    async def _stream_grant(
        self, view: str, grant: Grant, source: str | None
    ) -> AsyncGenerator[None]:
        with anyio.CancelScope() as scope:

            def check() -> None:
                current = self.views.served(view)
                if (
                    not isinstance(current, Published)
                    or source not in current.artifact.sources
                    or self._grant(current, source) != grant
                ):
                    scope.cancel()

            def changed(change: Change) -> None:
                if (isinstance(change, workspace.View) and change.name == view) or (
                    isinstance(change, Removed)
                    and change.kind == "view"
                    and change.id == view
                ):
                    check()

            with self.views.feed.observe(changed):
                check()
                yield

    def _reach(self, view: str, root: str, source: str | None) -> dict[str, str]:
        """How a page of `view` finds a source that no host answers for, below
        the view's `root`."""
        base = root if source is None else f"{root}{source_root(source)}/"
        if source in self._recorded(view):
            return {"snapshot": base}
        if self._in_browser(source):
            return {"browser": f"{base}{BROWSER_PATH.removeprefix('/')}"}
        return {}

    async def _file(
        self,
        scope: Scope,
        send: Send,
        target: Target,
        served: Published,
        path: PurePosixPath,
        framing: tuple[str, ...] | None,
        ancestors: str | None,
        headers: Mapping[str, str],
    ) -> None:
        lease = await self.views.lease(target.segment)
        if lease is None:
            await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
            return
        try:
            if path.suffix.lower() in _HTML:
                document = await _document(
                    lease,
                    path,
                    target.view_root,
                    target.segment,
                    self._navigation(),
                    partial(self._reach, target.segment, target.view_root),
                    partial(self._grant, replace(served, artifact=lease.artifact)),
                    headers,
                )
                if document is None:
                    await pages.send_page(
                        send, 404, pages.NOT_FOUND, ancestors=ancestors
                    )
                    return
                await _send_document(
                    scope,
                    send,
                    document,
                    framing,
                    browser=any(map(self._in_browser, lease.artifact.sources)),
                )
                return
            if not await send_artifact_file(lease, path, scope, send):
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(lease.close)

    async def _recorded_render(
        self, scope: Scope, send: Send, view: str, below: str
    ) -> bool:
        """Answer with the index of the page's recorded renders or one of their
        files. False when the recordings hold no such file."""
        if self._recordings is None or scope["method"] not in _READS:
            return False
        name = unquote(below.removeprefix(RENDERS_PATH))
        media_type = self._recordings.media_types.get(view, {}).get(name)
        if name != INDEX and media_type is None:
            return False
        directory = self._recordings.directory / view / RENDERS_DIRECTORY
        path = await anyio.to_thread.run_sync(asset_file, directory, name)
        if path is None:
            return False
        if media_type is None:
            await send_asset(path, scope, send, immutable=False)
            return True
        with await anyio.to_thread.run_sync(partial(path.open, mode="rb")) as stream:
            await send_rendered_file(
                cast(BinaryIO, stream),
                media_type,
                # The name holds the bundle's content id.
                hashlib.sha256(name.encode()).hexdigest(),
                path.stat().st_size,
                scope,
                send,
            )
        return True

    async def _rendered(
        self,
        scope: Scope,
        send: Send,
        view: str,
        below: str,
        renders: Rendering,
        ancestors: str | None,
    ) -> None:
        """Answer one rendered file of `view`, named below `RENDERS_PATH` as
        `<bundle id>/<file path>`."""
        if scope["method"] not in _READS:
            await send_problem(
                send,
                protocol.MethodNotAllowedProblem(
                    detail="Rendered files answer GET and HEAD"
                ),
                ((b"allow", b"GET, HEAD"),),
            )
            return
        bundle, _, relative = unquote(below.removeprefix(RENDERS_PATH)).partition("/")
        try:
            path = normalized_artifact_path(relative, "Rendered file path")
        except ConfigurationError:
            path = None
        if path is not None and path.as_posix() == relative:
            async with renders() as held:
                if held is not None:
                    found = await anyio.to_thread.run_sync(
                        held.open_file, view, bundle, path
                    )
                    if found is not None:
                        with found.stream:
                            await send_rendered_file(
                                found.stream,
                                found.media_type,
                                found.sha256,
                                found.size,
                                scope,
                                send,
                            )
                        return
        await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)


async def _views_answer_reads(send: Send) -> None:
    await send_problem(
        send,
        protocol.MethodNotAllowedProblem(detail="Views answer GET and HEAD"),
        ((b"allow", b"GET, HEAD"),),
    )


async def redirect(scope: Scope, send: Send, location: str) -> None:
    """Redirect to `location`, relative to the request's URL, with the
    request's query."""
    query = scope.get("query_string", b"")
    encoded = location.encode() + (b"?" + query if query else b"")
    await send(
        {
            "type": "http.response.start",
            "status": 308,
            "headers": [(b"location", encoded), (b"cache-control", b"no-store")],
        }
    )
    await send({"type": "http.response.body", "body": b""})


def _unread(view: str, served: Served | None) -> protocol.NotFoundProblem:
    return protocol.NotFoundProblem(
        detail="Select a notebook source"
        if isinstance(served, Published)
        else f"{view} has no publication"
    )


async def _document(
    lease: ArtifactLease,
    path: PurePosixPath,
    root: str,
    page: str,
    navigation: Navigation | None,
    reach: Callable[[str | None], Mapping[str, str]],
    grant: Callable[[str | None], Grant],
    headers: Mapping[str, str],
) -> str | None:
    """An HTML file of the artifact, with the runtime when it is the entry
    document. `root` names the view's root relative to the document, `reach`
    how the page finds a source, `grant` what it holds of one, and `headers`
    what its requests carry. None when its bytes fail verification."""
    try:
        source = await anyio.to_thread.run_sync(lease.read_text, path)
    except ArtifactIntegrityError as error:
        with suppress(OSError, ConfigurationError):
            await anyio.to_thread.run_sync(lease.record_corruption, error)
        return None
    except ConfigurationError:
        return None
    if path != lease.artifact.document:
        return source
    return page_document(
        source,
        page_sources(lease.artifact, reach, grant),
        revision=lease.artifact.artifact_revision,
        root=root,
        navigation=None if navigation is None else (navigation, page),
        headers=headers,
    )


async def _send_document(
    scope: Scope,
    send: Send,
    document: str,
    framing: tuple[str, ...] | None,
    *,
    browser: bool,
) -> None:
    encoded = document.encode()
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [
                *pages.view_headers(document, framing, browser=browser),
                (b"content-length", str(len(encoded)).encode()),
            ],
        }
    )
    await send(
        {
            "type": "http.response.body",
            "body": b"" if scope["method"] == "HEAD" else encoded,
        }
    )


async def _send_configuration(
    scope: Scope,
    send: Send,
    view: str,
    served: Served,
    browser: InBrowser,
    source: str | None,
    root: str,
) -> None:
    """Answer with the configuration a `browser` host runs `source` of view
    `view` from, with the notebook's source as saved now. `root` is the
    origin's root relative to the configuration's URL."""
    if scope["method"] != "GET":
        await send_problem(
            send,
            protocol.MethodNotAllowedProblem(detail="The configuration answers GET"),
            ((b"allow", b"GET"),),
        )
        return
    if not isinstance(served, Published) or source not in served.artifact.sources:
        await send_problem(send, _unread(view, served))
        return
    artifact = served.artifact
    wheel = f"{ASSETS_PATH.removeprefix('/')}/{browser.wheel.path.as_posix()}"
    try:
        body = await anyio.to_thread.run_sync(
            partial(
                configuration,
                view,
                artifact.artifact_revision,
                served_grant(served, source),
                browser.notebooks[source],
                browser.wheel,
                f"{root}{wheel}",
            )
        )
    except (OSError, BrowserConfigurationTooLargeError) as error:
        await send_problem(send, protocol.ConflictProblem(detail=str(error)))
        return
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
