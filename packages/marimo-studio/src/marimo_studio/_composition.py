"""Assemble Studio's adapters behind the ports their consumers declare."""

from __future__ import annotations

import asyncio
import os
import shutil
import socket
import sys
import tempfile
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
)
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Literal, TypeAlias
from urllib.parse import quote

import anyio
from marimo_export.host import hosts_directory

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._attach import (
    Attachment,
    attach,
    attach_host,
    attach_running,
    check_launch,
)
from marimo_studio._delivery import workflow
from marimo_studio._delivery.export import ExportResult
from marimo_studio._delivery.pages.assets import (
    browser_assets_path,
    validate_browser_sources,
)
from marimo_studio._delivery.pages.browser import BrowserWheel
from marimo_studio._delivery.progress import StaticExportProgress
from marimo_studio._delivery.published import PublishedViews, grant_for
from marimo_studio._delivery.recording import FRESH, RECORD_TIMEOUT, Source
from marimo_studio._gateway.app import Gateway, InBrowser, ViewSite
from marimo_studio._gateway.auth import new_token
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.listeners import Serve, ViewListeners, loopback_socket
from marimo_studio._gateway.origin import Public
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._gateway.protocol.relay import PING_INTERVAL
from marimo_studio._gateway.record import HostRecordFile
from marimo_studio._gateway.serving import ServingGateway
from marimo_studio._gateway.startup import Failed, OpenRun
from marimo_studio._gateway.studio import Studio
from marimo_studio._host import operations
from marimo_studio._host.capability import Receive, Scope, Send
from marimo_studio._host.grant import Grant
from marimo_studio._host.operations import API_BASE
from marimo_studio._host.values import Values
from marimo_studio._notebook.host_runner import HostNotebookRunner, Opened
from marimo_studio._notebook.ports import LiveNotebookRunner
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._processes.ownership import (
    propagate_cancellation,
    settle_ownership,
)
from marimo_studio._upstream.discovery import GATEWAY_NAME
from marimo_studio._upstream.port import (
    Launch,
    NotebookRef,
    PrivateCopy,
    UpstreamHost,
)
from marimo_studio._upstream.process_per_reader import ProcessPerReader
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._workspace.config import discover_studio_definition, load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace_api.authoring import Authoring
from marimo_studio._workspace_api.development import Development
from marimo_studio._workspace_api.port import Views
from marimo_studio._workspace_api.watcher import Watcher
from marimo_studio.errors import ConfigurationError, ExportError, ProtocolError

App: TypeAlias = Callable[[Scope, Receive, Send], Awaitable[None]]


@dataclass(frozen=True)
class Listener:
    """A bound loopback socket and the ASGI app that answers it. The
    composition owns the socket, and a server listens on it."""

    sock: socket.socket
    app: App


@dataclass(frozen=True)
class ViewLink:
    """The link that opens one view in a browser, on the view's `origin`.
    Under `open` its launch key establishes the view session once."""

    view: str
    origin: str
    url: str


@dataclass(frozen=True)
class Assembly:
    """A gateway in front of one upstream host and the record that will
    publish it, served on loopback origins.

    `origin` serves the host surface. For a notebook file, `studio_origin`
    serves the Studio shell, `studio` is the link that opens it, and `views`
    holds a link for each view on the view's own origin as the gateway
    started. `opened` is Studio's run of the notebook's cells, or None when
    Studio runs none. `lacking` says what the views miss when they read a
    notebook Studio does not run: `results` when it has none, and `runtime`
    when no cell ran in a live runtime, so pages show saved cell outputs while
    values, renders, and controls cannot work.
    `reference` names the notebook for `--attach`, and is None for a folder.
    `notebook` opens the marimo editor of a host Studio started, which shares
    the views' session, and is None for a host Studio attached to.
    `controls` reports whether the Studio API reads and sends widget state.
    """

    gateway: Gateway
    record: HostRecordFile
    origin: str
    studio_origin: str | None = None
    studio: str | None = None
    views: tuple[ViewLink, ...] = ()
    opened: OpenRun | None = None
    lacking: Literal["results", "runtime"] | None = None
    reference: NotebookRef | None = None
    notebook: str | None = None
    controls: bool = False

    @property
    def url(self) -> str:
        return self.record.record.url


@asynccontextmanager
async def compose_host(
    notebook: Path,
    launch: Launch,
    *,
    serve: Serve,
    reference: NotebookRef | None = None,
    report: Callable[[str], None] | None = None,
) -> AsyncGenerator[Assembly]:
    """Compose the Studio API for `notebook`, served through `serve` on
    loopback ports the operating system picks.

    The upstream host is the one `attach` finds or starts for `reference`, or
    for `notebook` without one. The host surface grants every operation the
    gateway serves and every value, on an origin of its own. For a notebook
    file, the gateway also serves each view from its current publication on
    an origin of the view's own, which opens when the view appears and closes
    when it goes, and the Studio shell and the workspace API on the Studio
    origin. The gateway renders each view's renders from the notebook's
    results, except when the notebook's host is `browser`: each view's page
    then runs the notebook in a worker, and its render hosts report
    `render-results-unavailable`. A view without a publication is built
    first, and a view whose build inputs change is built again while the
    gateway serves.

    On a host Studio started, the notebook's cells run once while the gateway
    serves, unless its views run it in the browser. On a host it found, the
    views show the results the notebook has. `report` receives the message when
    the run fails, and defaults to standard error. The context returns once
    every origin serves, and the caller writes `record`.

    Leaving the context ends that run, then closes the Studio origin, then
    each view's origin, then the host surface, each ending its requests
    before its listener stops. It then stops the development loop and
    releases the views, closes the upstream connection and the host Studio
    started, and withdraws the record. Raises what `attach` raises, and
    `ProtocolError` when a source checkout's browser assets are older than
    its sources.
    """
    file = notebook.is_file()
    if file:
        await anyio.to_thread.run_sync(validate_browser_sources)
    token = new_token()
    async with AsyncExitStack() as stack:
        host_socket = stack.enter_context(
            await anyio.to_thread.run_sync(loopback_socket)
        )
        port = host_socket.getsockname()[1]
        record = HostRecordFile(
            hosts_directory(launch.environment),
            name=GATEWAY_NAME,
            url=f"http://127.0.0.1:{port}{API_BASE}",
            token=token,
        )
        stack.callback(record.remove)
        views = await _authored(notebook) if file else None
        attachment = await stack.enter_async_context(
            attach(
                reference or notebook,
                launch,
                file=notebook,
                views=None if views is None else views.rendered,
                lens=True,
            )
        )
        served = await _serve_notebook(
            stack,
            attachment,
            views,
            serve=serve,
            token=token,
            host=host_socket,
            editor=attachment.editor,
            framed_by=None,
        )
        opened = None
        lacking: Literal["results", "runtime"] | None = None
        if views is not None and attachment.notebook is not None:
            if attachment.started and views.browser is None:
                opened = OpenRun(attachment.host, attachment.notebook)
                tasks = await stack.enter_async_context(anyio.create_task_group())
                stack.callback(tasks.cancel_scope.cancel)
                tasks.start_soon(_open, opened, report or _to_stderr)
            elif views.browser is None:
                snapshot = await attachment.host.notebook(attachment.notebook)
                if not snapshot.has_results:
                    lacking = "results"
                elif not snapshot.has_live_results:
                    lacking = "runtime"
        shell = served.shell
        yield Assembly(
            served.gateway,
            record,
            served.gateway.origin.url,
            None if shell is None else shell.origin.url,
            None if shell is None else shell.launch_link(),
            served.views,
            opened,
            lacking,
            attachment.reference,
            attachment.editor,
            controls={operations.WIDGET_READ, operations.WIDGET_SEND}
            <= attachment.extended,
        )


@dataclass(frozen=True)
class Attached:
    """Studio for one notebook of the marimo host it runs in, served on
    loopback origins. `launch` issues a link that opens the Studio shell at
    a loopback name and establishes the Studio session once."""

    launch: Callable[[str], str]


@asynccontextmanager
async def compose_attached(
    notebook: Path,
    upstream: UpstreamHost,
    *,
    serve: Serve,
    framed_by: int,
) -> AsyncGenerator[Attached]:
    """Compose Studio for notebook file `notebook` in front of `upstream`,
    a connection to the running marimo host Studio runs in, whose editor
    page on loopback port `framed_by` frames the Studio shell.

    Studio serves the views and the shell as `compose_host` serves them for
    a notebook file, with no host surface and no Notebook pane, since the
    shell runs beside marimo's editor. The shell's pages and the views'
    pages name the editor's origin among their frame ancestors.

    Studio runs nothing here. The author's editor starts the notebook's
    runtime and runs its cells, and the views show the results it has.

    Leaving the context closes the Studio origin, then each view's origin,
    stops the development loop, and closes `upstream`.
    Raises `ConfigurationError` when `notebook` is not a file the host
    serves, and `ProtocolError` when a source checkout's browser assets are
    older than its sources.
    """
    async with AsyncExitStack() as stack:
        stack.push_async_callback(upstream.aclose)
        if not notebook.is_file():
            raise ConfigurationError(f"{notebook} is not a notebook file")
        await anyio.to_thread.run_sync(validate_browser_sources)
        notebook_id = await upstream.resolve(notebook)
        if notebook_id is None:
            raise ConfigurationError(f"The marimo host does not serve {notebook}")
        views = await _authored(notebook)
        attachment = await stack.enter_async_context(
            attach_host(upstream, notebook_id, views=views.rendered, lens=True)
        )
        served = await _serve_notebook(
            stack,
            attachment,
            views,
            serve=serve,
            token=new_token(),
            host=None,
            editor=None,
            framed_by=framed_by,
        )
        assert served.shell is not None
        yield Attached(served.shell.launch_link)


@dataclass(frozen=True)
class _Authored:
    """The views of a notebook file under authoring, not yet open, and how
    their pages run the notebook when its host is `browser`."""

    development: Development
    browser: InBrowser | None

    @property
    def rendered(self) -> Development | None:
        """The views whose renders read the host's results."""
        return self.development if self.browser is None else None


async def _authored(notebook: Path) -> _Authored:
    return _Authored(
        Development(notebook, watching=Watcher),
        await anyio.to_thread.run_sync(_in_browser, notebook),
    )


@dataclass(frozen=True)
class _Served:
    """What Studio serves for one notebook: the gateway, the Studio shell
    for a notebook file, and the link of each view as the gateway started."""

    gateway: Gateway
    shell: Studio | None
    views: tuple[ViewLink, ...]


async def _serve_notebook(
    stack: AsyncExitStack,
    attachment: Attachment,
    authored: _Authored | None,
    *,
    serve: Serve,
    token: str,
    host: socket.socket | None,
    editor: str | None,
    framed_by: int | None,
) -> _Served:
    """Serve `attachment` until `stack` closes.

    `host`, when given, serves the gateway's host surface. For a notebook
    file, Studio also opens and serves its `authored` views, each on an
    origin of its own, and the Studio shell, whose workspace links marimo's
    editor at `editor`. `framed_by`, when given, is the loopback port of
    marimo's editor page, which frames the shell.
    """
    site = development = studio_socket = None
    if authored is not None and attachment.notebook is not None:
        studio_socket = stack.enter_context(
            await anyio.to_thread.run_sync(loopback_socket)
        )
        authored.development.editor = editor
        development = await stack.enter_async_context(authored.development)
        studio_port = studio_socket.getsockname()[1]
        site = ViewSite(
            attachment.notebook,
            development,
            browser_assets_path(),
            framing=(studio_port,) if framed_by is None else (studio_port, framed_by),
            renders=attachment.renders,
            browser=authored.browser,
        )
    # A gateway without a host surface serves only the views' origins.
    port = 0 if host is None else host.getsockname()[1]
    gateway = _gateway(attachment, token, port, site)
    if host is None:
        stack.push_async_callback(gateway.aclose)
    else:
        await _served(stack, serve, gateway, host)
    shell = None
    views: list[ViewLink] = []
    if development is not None and studio_socket is not None:
        authoring = Authoring(development)
        listeners = await stack.enter_async_context(
            ViewListeners(gateway, authoring, serve)
        )
        for view in development.views():
            origin = await listeners.serving(view.name)
            if origin is not None:
                views.append(
                    ViewLink(view.name, origin.origin.url, origin.launch_link())
                )
        shell = Studio(
            authoring,
            port=studio_socket.getsockname()[1],
            assets=Assets(browser_assets_path()),
            launch=listeners.launch,
            ping=PING_INTERVAL,
            framed_by=framed_by,
        )
        await _served(stack, serve, shell, studio_socket)
    return _Served(gateway, shell, tuple(views))


async def _served(
    stack: AsyncExitStack, serve: Serve, app: Gateway | Studio, sock: socket.socket
) -> None:
    """Serve `app` on `sock` until `stack` closes, which ends the app's
    requests before its listener stops."""
    await stack.enter_async_context(serve(app, sock))
    stack.push_async_callback(app.aclose)


def _in_browser(notebook: Path) -> InBrowser | None:
    """The notebook and the marimo wheel its pages run it with, when its host is
    `browser`. Its views' pages then run it in a worker of their own."""
    definition = discover_studio_definition(notebook)
    if definition is None or definition.default_host != "browser":
        return None
    return InBrowser(notebook, BrowserWheel.read(browser_assets_path()))


@asynccontextmanager
async def _open_source(
    studio: StudioWorkspace,
    view: str,
    lease: ArtifactLease,
    *,
    launch: Launch,
    reference: NotebookRef | None,
) -> AsyncGenerator[Source]:
    """Open what an export of `view` records: the running notebook `reference`
    names, as it is, or without one a private copy whose cells run first."""
    notebook = studio.notebook
    async with attach(
        reference or notebook,
        launch,
        file=notebook,
        private=PrivateCopy() if reference is None else None,
        views=PublishedViews(studio, {view: lease}),
    ) as attachment:
        assert attachment.notebook is not None and attachment.client is not None
        template = lease.artifact.template
        if attachment.started:
            outcome = await OpenRun(attachment.host, attachment.notebook).run()
            if isinstance(outcome, Failed):
                raise ExportError(_not_run(outcome))
        else:
            snapshot = await attachment.host.notebook(attachment.notebook)
            if not snapshot.has_results:
                raise ExportError("The running notebook has no results", hint=FRESH)
            if (
                template is not None
                and template.renders
                and not snapshot.has_live_results
            ):
                raise ExportError(
                    f"The running notebook has no live runtime to render {view} from",
                    hint=FRESH,
                )
        grant = grant_for(lease.artifact)
        yield Source(
            attachment.host,
            attachment.client,
            attachment.notebook,
            grant,
            attachment.surface(f"view:{view}", grant).decide,
            attachment.renders,
            attached=not attachment.started,
        )


async def export_view(
    notebook: Path,
    view: str,
    output: Path,
    launch: Launch,
    *,
    force: bool,
    reference: NotebookRef | None = None,
    progress: Callable[[StaticExportProgress], None] | None = None,
    record_timeout: float = RECORD_TIMEOUT,
) -> ExportResult:
    """Build and export a static view of `notebook`, from a private run of it
    or from the running notebook `reference` names."""
    return await workflow.export_view(
        notebook,
        view,
        output,
        force=force,
        open_source=partial(_open_source, launch=launch, reference=reference),
        attached=reference is not None,
        progress=progress,
        record_timeout=record_timeout,
    )


def create_notebook_runner(
    launch: Launch, *, reference: NotebookRef | None = None
) -> LiveNotebookRunner:
    """The runner that reads a notebook's results on a marimo host.

    A running host's notebook whose cells ran in its live runtime is read as
    it is, and Studio runs nothing there. `reference`, when given, names that
    notebook, and one without such results is refused. Without `reference`,
    the cells run once on a host `launch` starts: on a private copy of the
    folder beside a running host, whose files are its own, and otherwise in
    place, where the notebook's relative paths and project are. No client
    discovers a host started here, so checks of one notebook never meet.
    """

    @asynccontextmanager
    async def connect(notebook: Path) -> AsyncGenerator[Opened]:
        async with AsyncExitStack() as stack:
            running = await stack.enter_async_context(
                attach_running(reference or notebook, launch, file=notebook)
            )
            if running is not None:
                assert running.notebook is not None
                snapshot = await running.host.notebook(running.notebook)
                if snapshot.has_live_results:
                    yield Opened(running.host, running.notebook, running.reader)
                    return
                if reference is not None:
                    raise ConfigurationError(
                        "No cell has run in the running notebook's live runtime. "
                        "Run its cells in marimo, or leave out --attach to run "
                        "them on a private copy."
                    )
            hidden = await stack.enter_async_context(_undiscovered(launch))
            # marimo ignores XDG_STATE_HOME on Windows, where a copy's path
            # keeps other clients from finding the host by the notebook's file.
            private = running is not None or os.name != "posix"
            started = await stack.enter_async_context(
                attach(notebook, hidden, private=PrivateCopy() if private else None)
            )
            assert started.notebook is not None
            yield Opened(
                started.host,
                started.notebook,
                started.reader,
                run=partial(_run, OpenRun(started.host, started.notebook)),
            )

    return HostNotebookRunner(connect)


@asynccontextmanager
async def _undiscovered(launch: Launch) -> AsyncGenerator[Launch]:
    """`launch` for hosts whose records go to a private state directory, so
    that clients that discover hosts never reach them."""
    environment = os.environ if launch.environment is None else launch.environment
    state, cancelled = await settle_ownership(
        asyncio.to_thread(tempfile.mkdtemp, prefix="marimo-studio-state-")
    )
    try:
        propagate_cancellation(cancelled)
        yield replace(
            launch, environment={**environment, "XDG_STATE_HOME": os.fsdecode(state)}
        )
    finally:
        await _finish_cleanup(partial(shutil.rmtree, state, ignore_errors=True))


async def _run(opened: OpenRun) -> None:
    outcome = await opened.run()
    if isinstance(outcome, Failed):
        raise ProtocolError(_not_run(outcome))


def _gateway(
    attachment: Attachment, token: str, port: int, site: ViewSite | None
) -> Gateway:
    return Gateway(
        attachment.host,
        offered=attachment.offered,
        capabilities=attachment.capabilities,
        grant=Grant(serves(attachment.extended), Values(any_selector=True)),
        token=token,
        port=port,
        site=site,
    )


async def _open(opened: OpenRun, report: Callable[[str], None]) -> None:
    outcome = await opened.run()
    if isinstance(outcome, Failed):
        report(_not_run(outcome))


def _not_run(failed: Failed) -> str:
    return f"Studio could not run the notebook's cells: {failed.message}"


def _to_stderr(message: str) -> None:
    sys.stderr.write(message + "\n")


@dataclass(frozen=True)
class ReaderAssembly:
    """A serving gateway for readers and the listener that serves it.

    `url` is where readers open the views, the public origin and base path,
    and `views` holds each view's address below it.
    """

    gateway: ServingGateway
    listener: Listener
    url: str
    views: tuple[ViewLink, ...]


@asynccontextmanager
async def compose_readers(
    notebook: Path,
    launch: Launch,
    *,
    host: str,
    port: int,
    origin: str | None,
    base: str,
    password: str | None,
    limit: int,
    idle: float,
    copy_limit: int,
    report: Callable[[str], None] | None = None,
) -> AsyncGenerator[ReaderAssembly]:
    """Serve the views of `notebook` to readers, each on a marimo host of
    their own, at `host` and `port`.

    Each view is served from its production publication, built first when
    it has none that is current. `launch` starts each reader's
    `marimo edit` on a private copy of the notebook's folder, and its cells
    run once. At most `limit` readers hold a host, and a host idle
    for `idle` seconds is reclaimed. Where the filesystem cannot clone the
    folder's files, a copy may hold at most `copy_limit` bytes. Readers
    open the views at `origin`, which defaults to the address Studio listens
    on, below the path prefix `base` a proxy keeps. `password`, when given,
    is what readers enter once. `report` receives the message when a
    reader's cells fail to run, and defaults to standard error. Leaving the
    context stops the gateway, stops every reader's host and removes its
    copy, then closes the socket and releases the views.

    Raises `ConfigurationError` for a notebook whose views run in the
    browser, for an origin that is not one, and when Studio listens on every
    interface without an origin, `FolderTooLargeError` for a folder above
    `copy_limit` without clones, `ProtocolError` when a source checkout's
    browser assets are older than its sources, and the build's error when a
    view fails to build.
    """
    private = PrivateCopy(copy_limit, share_cache=False)
    wildcard = host in {"0.0.0.0", "::", ""}
    if origin is None and wildcard:
        raise ConfigurationError(
            "Studio listens on every interface. Pass --origin with the "
            "address readers open, such as https://notebooks.example.com."
        )
    if origin is not None:
        try:
            Public.of(origin, None)
        except ValueError as error:
            raise ConfigurationError(str(error)) from None
    await anyio.to_thread.run_sync(validate_browser_sources)
    studio = await anyio.to_thread.run_sync(load_studio, notebook)
    if studio.default_host == "browser":
        raise ConfigurationError(
            f'{notebook.name} sets host = "browser", so its views run in each '
            "reader's browser. Export them with `marimo-studio view export` and "
            "serve the folder from a static file server."
        )
    await check_launch(notebook, launch, private)
    async with AsyncExitStack() as stack:
        leases: dict[str, ArtifactLease] = {}
        for name in studio.views:
            lease = await run_provider_operation(
                partial(
                    build_view_project_sync, studio.view(name), profile="production"
                ),
                discard=lambda built: built.close(),
            )
            stack.push_async_callback(_finish_cleanup, lease.close)
            leases[name] = lease
        views = PublishedViews(studio, leases)
        listener, cancelled = await settle_ownership(
            asyncio.to_thread(_listening_socket, host, port)
        )
        stack.enter_context(listener)
        propagate_cancellation(cancelled)
        bound = listener.getsockname()[1]
        authority = f"[{host}]" if ":" in host else host
        listening = None if wildcard else f"{authority}:{bound}"
        public = Public.of(origin or f"http://{listening}", listening)
        hidden = await stack.enter_async_context(_undiscovered(launch))
        readers = await stack.enter_async_context(
            ProcessPerReader(
                partial(
                    _reader_upstream,
                    notebook,
                    hidden,
                    private,
                    views=views,
                    report=report or _to_stderr,
                ),
                limit=limit,
                idle=idle,
                alive=lambda upstream: upstream.alive(),
            )
        )
        gateway = ServingGateway(
            views,
            browser_assets_path(),
            readers,
            public=public,
            base=base,
            home=studio.default_view,
            password=password,
        )
        stack.push_async_callback(gateway.aclose)
        url = f"{public.url}{base}/"
        yield ReaderAssembly(
            gateway,
            Listener(listener, gateway),
            url,
            tuple(
                ViewLink(name, public.url, f"{url}{quote(name, safe='')}/")
                for name in leases
            ),
        )


@asynccontextmanager
async def _reader_upstream(
    notebook: Path,
    launch: Launch,
    private: PrivateCopy,
    *,
    views: Views,
    report: Callable[[str], None],
) -> AsyncGenerator[Attachment]:
    """Start the reader's host and run its notebook."""
    async with (
        attach(notebook, launch, private=private, views=views) as attachment,
        anyio.create_task_group() as tasks,
    ):
        assert attachment.notebook is not None
        opened = OpenRun(attachment.host, attachment.notebook)
        tasks.start_soon(_open, opened, report)
        yield attachment
        tasks.cancel_scope.cancel()


async def _finish_cleanup(cleanup: Callable[[], None]) -> None:
    _, cancelled = await settle_ownership(asyncio.to_thread(cleanup))
    propagate_cancellation(cancelled)


def _listening_socket(host: str, port: int) -> socket.socket:
    """A listening socket on `host` and `port`, or a port the operating
    system picks when `port` is 0."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    return socket.create_server((host, port), family=family)
