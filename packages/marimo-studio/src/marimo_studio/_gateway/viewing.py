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

Every URL Studio writes into a response is relative to the request's URL,
so the origin works below any path prefix a reverse proxy adds. Requests
for published files are served locally. Requests that need the upstream
host hold it through the `claim` the app passes.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

import anyio

from marimo_studio._artifacts.paths import normalized_artifact_path
from marimo_studio._artifacts.retention import ArtifactIntegrityError, ArtifactLease
from marimo_studio._delivery.pages.assets import ASSETS_PATH
from marimo_studio._delivery.pages.browser import BrowserWheel, configuration
from marimo_studio._delivery.pages.html import (
    NO_HEADERS,
    runtime_document,
    site_document,
)
from marimo_studio._delivery.published import grant_for, served_grant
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
    Caller,
    Disconnected,
    Receive,
    Scope,
    Send,
    read_body,
)
from marimo_studio._host.grant import Grant
from marimo_studio._host.operations import API_BASE
from marimo_studio._protocol import protocol, workspace
from marimo_studio._renders.service import RENDERS_PATH
from marimo_studio._workspace.site import Site
from marimo_studio._workspace_api.feed import Change, Removed
from marimo_studio._workspace_api.port import Published, Served, Unpublished, Views
from marimo_studio.errors import BrowserConfigurationTooLargeError, ConfigurationError

BROWSER_PATH = "/_studio/browser/configuration.json"
"""Below a view's root, the configuration a `browser` host runs the notebook from."""

_VIEW_API = API_BASE.removeprefix("/")
_HTML = frozenset({".html", ".htm"})
_READS = frozenset({"GET", "HEAD"})

Claim = Callable[[str | None], AbstractAsyncContextManager[Upstream]]
"""Hold the upstream host that serves this request's views."""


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
    def of(cls, raw: str, *, named: bool = False) -> Target:
        segment, slash, rest = raw.removeprefix("/").partition("/")
        if named and rest.startswith("sources/"):
            source, _, relative = rest.removeprefix("sources/").partition("/")
            return cls(raw, segment, relative, bool(slash), source)
        return cls(raw, segment, rest, bool(slash))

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
    """A notebook that runs in the reader's browser: its file, whose saved
    source each view's page loads, and the marimo wheel and Pyodide it runs
    on."""

    notebook: Path
    wheel: BrowserWheel


class ViewOrigin:
    """Serve the views `views` publishes, with Studio's browser `assets`.

    `operations`, when given, are the only operations each view's grant
    keeps, as an export records the view or a reader's runtime serves it.
    Each view's grant also reads the variables `controls` names whole, the
    controls an export sets.
    `browser`, when given, runs the notebook in each view's page. `ping` is
    the silence in seconds after which a relayed stream receives a ping.
    """

    def __init__(
        self,
        views: Views,
        assets: Assets,
        *,
        ping: float,
        operations: frozenset[str] | None = None,
        controls: frozenset[str] = frozenset(),
        browser: InBrowser | None = None,
        recordings: Path | None = None,
    ) -> None:
        self.views = views
        self.assets = assets
        self._ping = ping
        self._operations = operations
        self._controls = controls
        self._browser = browser
        self._recordings = recordings

    @property
    def site(self) -> Site | None:
        return self.views.site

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
        alias = target.source
        if alias is not None:
            if (
                not isinstance(served, Published)
                or alias not in served.artifact.sources
                or self.site is None
                or alias not in self.site.sources
            ):
                await send_problem(
                    send, protocol.NotFoundProblem(detail="No such source")
                )
                return
            if self._recorded(alias):
                assert self._recordings is not None
                path = await anyio.to_thread.run_sync(
                    asset_file, self._recordings / segment / alias, unquote(rest)
                )
                if reading and path is not None:
                    await send_asset(path, scope, send, immutable=False)
                else:
                    await send_problem(
                        send, protocol.NotFoundProblem(detail="No such recording file")
                    )
                return
            if not target.api and not f"/{rest}".startswith(
                (VIRTUAL_FILES, PUBLIC_FILES)
            ):
                await send_problem(
                    send, protocol.NotFoundProblem(detail="No such source route")
                )
                return
        elif self.site is not None and (
            target.api or f"/{rest}".startswith((VIRTUAL_FILES, PUBLIC_FILES))
        ):
            await send_problem(
                send, protocol.NotFoundProblem(detail="Select a notebook source")
            )
            return
        if target.api:
            if not isinstance(served, Published) or (
                self.site is None and served.artifact.sources
            ):
                await send_problem(
                    send,
                    protocol.NotFoundProblem(detail=f"{segment} has no publication"),
                )
                return
            relative = rest.removeprefix(_VIEW_API) or "/"
            async with claim(alias) as upstream:
                current = self.views.served(segment)
                if not isinstance(current, Published) or (
                    alias is not None and alias not in current.artifact.sources
                ):
                    await send_problem(
                        send,
                        protocol.NotFoundProblem(
                            detail=f"{segment} has no publication"
                        ),
                    )
                    return
                grant = self._grant(current, alias)
                surface = upstream.surface(f"view:{segment}", grant)
                await answer(
                    upstream,
                    surface,
                    scope,
                    receive,
                    send,
                    relative,
                    ping=self._ping,
                    stream_guard=partial(self._stream_grant, segment, grant, alias),
                )
            return
        below = f"/{rest}"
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
            if self.site is not None:
                await send_view_events(
                    self.views, None, segment, scope, receive, send, ping=self._ping
                )
                return
            async with claim(None) as upstream:
                await send_view_events(
                    self.views,
                    upstream.renders,
                    segment,
                    scope,
                    receive,
                    send,
                    ping=self._ping,
                )
            return
        if below.startswith(RENDERS_PATH) and self.site is None:
            await self._rendered(scope, send, segment, below, claim, ancestors)
            return
        if below == BROWSER_PATH and self._browser is not None:
            await _send_configuration(
                scope, send, segment, served, self._browser, target.root
            )
            return
        if not target.slash:
            await redirect(scope, send, f"{segment}/")
            return
        if not reading:
            await _views_answer_reads(send)
            return
        if isinstance(served, Published):
            path = (
                artifact_path(served.artifact, unquote(rest)) if alias is None else None
            )
            if path is not None:
                await self._file(scope, send, target, path, framing, ancestors, headers)
                return
            if below.startswith((VIRTUAL_FILES, PUBLIC_FILES)):
                async with claim(alias) as upstream:
                    for prefix, handler in upstream.view_paths.items():
                        if below.startswith(prefix):
                            surface = upstream.surface(
                                f"view:{segment}", self._grant(served, alias)
                            )
                            caller = Caller(
                                surface.name, surface.access.grant, upstream.answered
                            )
                            await handler(
                                caller,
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

    def _recorded(self, alias: str) -> bool:
        return (
            self._recordings is not None
            and self.site is not None
            and self.site.sources[alias].delivery == "recorded"
        )

    def _grant(self, served: Published, alias: str | None) -> Grant:
        grant = served_grant(served, alias).reading(self._controls)
        return grant if self._operations is None else grant.within(self._operations)

    @asynccontextmanager
    async def _stream_grant(
        self, view: str, grant: Grant, alias: str | None
    ) -> AsyncGenerator[None]:
        with anyio.CancelScope() as scope:

            def check() -> None:
                current = self.views.served(view)
                if (
                    not isinstance(current, Published)
                    or (alias is not None and alias not in current.artifact.sources)
                    or self._grant(current, alias) != grant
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

    async def _file(
        self,
        scope: Scope,
        send: Send,
        target: Target,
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
                browser = None
                if self._browser is not None:
                    browser = f"{target.view_root}{BROWSER_PATH.removeprefix('/')}"
                document = await _document(
                    lease,
                    path,
                    target.view_root,
                    browser,
                    self.site,
                    target.segment,
                    self._recorded,
                    headers,
                )
                if document is None:
                    await pages.send_page(
                        send, 404, pages.NOT_FOUND, ancestors=ancestors
                    )
                    return
                await _send_document(
                    scope, send, document, framing, browser=browser is not None
                )
                return
            if not await send_artifact_file(lease, path, scope, send):
                await pages.send_page(send, 404, pages.NOT_FOUND, ancestors=ancestors)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(lease.close)

    async def _rendered(
        self,
        scope: Scope,
        send: Send,
        view: str,
        below: str,
        claim: Claim,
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
            async with claim(None) as upstream:
                if upstream.renders is not None:
                    found = await anyio.to_thread.run_sync(
                        upstream.renders.open_file, view, bundle, path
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


async def _document(
    lease: ArtifactLease,
    path: PurePosixPath,
    root: str,
    browser: str | None,
    site: Site | None,
    page: str,
    recorded: Callable[[str], bool],
    headers: Mapping[str, str],
) -> str | None:
    """An HTML file of the artifact, with the runtime when it is the entry
    document, `root` naming the view's root relative to the document, the
    URL of the `browser` host's configuration when the notebook runs in the
    browser, and the `headers` its page's requests carry. None when its
    bytes fail verification."""
    try:
        source = await anyio.to_thread.run_sync(lease.read_text, path)
    except ArtifactIntegrityError as error:
        with suppress(OSError, ConfigurationError):
            await anyio.to_thread.run_sync(lease.record_corruption, error)
        return None
    except ConfigurationError:
        return None
    if path == lease.artifact.document:
        if site is not None:
            sources: dict[str, dict[str, object]] = {}
            for alias in lease.artifact.sources:
                metadata: dict[str, object] = {}
                variables = grant_for(lease.artifact, alias).values.variables
                if variables:
                    metadata["values"] = variables
                if recorded(alias):
                    metadata["snapshot"] = f"{root}sources/{alias}/"
                sources[alias] = metadata
            return site_document(
                source,
                site=site,
                page=page,
                root=root,
                sources=sources,
                revision=lease.artifact.artifact_revision,
            )
        return runtime_document(
            source,
            lease.artifact.artifact_revision,
            root=root,
            browser=browser,
            variables=lease.artifact.declared.variables,
            headers=headers,
        )
    return source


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
    site: InBrowser,
    root: str,
) -> None:
    """Answer with the configuration a `browser` host runs `view`'s page
    from, with the notebook's source as saved now. `root` is the origin's
    root relative to the configuration's URL."""
    if scope["method"] != "GET":
        await send_problem(
            send,
            protocol.MethodNotAllowedProblem(detail="The configuration answers GET"),
            ((b"allow", b"GET"),),
        )
        return
    if not isinstance(served, Published):
        await send_problem(
            send, protocol.NotFoundProblem(detail=f"{view} has no publication")
        )
        return
    artifact = served.artifact
    try:
        body = await anyio.to_thread.run_sync(
            partial(
                configuration,
                view,
                artifact.artifact_revision,
                served_grant(served),
                site.notebook,
                site.wheel,
                f"{root}{ASSETS_PATH.removeprefix('/')}/{site.wheel.path.as_posix()}",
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
