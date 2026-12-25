"""Assemble Studio's adapters behind the ports their consumers declare."""

from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import socket
import sys
import tempfile
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TypeAlias, TypeVar
from urllib.parse import parse_qs, quote, urlsplit

import anyio
import httpx
from marimo_export import RecordingPlan
from marimo_export.host import (
    CopyLimitError,
    HostClient,
    HostError,
    hosts_directory,
    measure_copy,
)

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._capabilities.lens.client import ClientLens
from marimo_studio._capabilities.lens.routes import routes as lens_routes
from marimo_studio._capabilities.media.client import ClientFiles
from marimo_studio._capabilities.media.held import HeldMedia
from marimo_studio._capabilities.media.routes import handles, output_files
from marimo_studio._capabilities.values.client import ClientValueReader
from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._capabilities.values.routes import routes as value_routes
from marimo_studio._capabilities.widgets.client import ClientWidgets
from marimo_studio._capabilities.widgets.routes import routes as widget_routes
from marimo_studio._delivery import site as publication
from marimo_studio._delivery import workflow
from marimo_studio._delivery.asgi_client import PageRequests, client_for
from marimo_studio._delivery.export import ExportResult
from marimo_studio._delivery.pages.assets import (
    browser_assets_path,
    validate_browser_sources,
)
from marimo_studio._delivery.pages.browser import BrowserWheel
from marimo_studio._delivery.progress import StaticExportProgress
from marimo_studio._delivery.published import PublishedViews
from marimo_studio._delivery.recording import (
    RECORD_TIMEOUT,
    Snapshot,
    SourceRecordingHost,
)
from marimo_studio._filesystem.errors import FolderTooLargeError
from marimo_studio._gateway.app import Gateway, InBrowser, LoopbackView, ViewSite
from marimo_studio._gateway.auth import new_token
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.listeners import Serve, ViewListeners, loopback_socket
from marimo_studio._gateway.mounted import Mounted
from marimo_studio._gateway.origin import Origin, Public
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._gateway.protocol.grants import Access, serves
from marimo_studio._gateway.protocol.relay import PING_INTERVAL
from marimo_studio._gateway.record import HostRecordFile
from marimo_studio._gateway.serving import ServingGateway, SiteReaders
from marimo_studio._gateway.startup import Failed, OpenRun, Undecided
from marimo_studio._gateway.studio import Studio
from marimo_studio._gateway.viewing import Claim, ViewOrigin
from marimo_studio._gateway.workspace import Sources
from marimo_studio._host import operations
from marimo_studio._host.adapter import StudioAdapter, read_backend
from marimo_studio._host.capability import Capability, Receive, Scope, Send
from marimo_studio._host.errors import Conflict
from marimo_studio._host.grant import READS, VIEW_STREAMS, Grant
from marimo_studio._host.keys import new_shared_key
from marimo_studio._host.operations import API_BASE
from marimo_studio._host.values import Values
from marimo_studio._notebook.host_runner import HostNotebookRunner
from marimo_studio._notebook.ports import LiveNotebookRunner
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._processes.ownership import (
    propagate_cancellation,
    settle_ownership,
)
from marimo_studio._protocol import protocol, workspace
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.configured import ConfiguredHost
from marimo_studio._upstream.connection import open_upstream, start_upstream
from marimo_studio._upstream.discovery import GATEWAY_NAME, Probe, process_liveness
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import (
    AmbiguousTarget,
    MissingTarget,
    Target,
    TargetError,
    UpstreamHost,
    refusal,
)
from marimo_studio._upstream.process_per_reader import RuntimePool
from marimo_studio._upstream.sources import Input, editor_links, inspect_sources, public
from marimo_studio._upstream.targets import attach, probe, select, targets
from marimo_studio._upstream.unsaved import unsaved_hosts as _unsaved_hosts
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._views.plan import load_plan
from marimo_studio._workspace.config import discover_studio_definition, load_studio
from marimo_studio._workspace.locations import ARTIFACT_DIRECTORY
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.project_manifest import validate_source_alias
from marimo_studio._workspace.site import Host as SiteHost
from marimo_studio._workspace.site import (
    Site,
    Source,
    add_source,
    load_site,
    load_site_hosts,
)
from marimo_studio._workspace.view_owners import VIEW_OWNER_DIRECTORY, PresentViewOwner
from marimo_studio._workspace_api.authoring import Authoring
from marimo_studio._workspace_api.development import Development
from marimo_studio._workspace_api.errors import StaleWorkspace
from marimo_studio._workspace_api.port import Views
from marimo_studio._workspace_api.watcher import Watcher
from marimo_studio.errors import (
    ConfigurationError,
    ExportError,
    MarimoStudioError,
    NoHostRecordError,
    WorkspaceGenerationConflictError,
)

_HOST_POLL = 0.25
"""Seconds between two checks that the upstream host's process runs."""
_COPY_EXCLUDE = (ARTIFACT_DIRECTORY, ".locks", VIEW_OWNER_DIRECTORY)
T = TypeVar("T")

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
    started. `opened` is the run that gives the notebook its results, and
    None for a directory or a notebook whose views run in the browser.
    `notebook` opens the marimo editor of a host Studio started, which shares
    the views' session, and is None for a host Studio attached to.
    `controls` reports whether the Studio API reads and sends widget state.
    `stopped` returns once the process of the upstream host has exited.
    """

    gateway: Gateway
    record: HostRecordFile
    origin: str
    stopped: Callable[[], Awaitable[None]]
    studio_origin: str | None = None
    studio: str | None = None
    views: tuple[ViewLink, ...] = ()
    opened: OpenRun | None = None
    notebook: str | None = None
    controls: bool = False

    @property
    def url(self) -> str:
        return self.record.record.url


@asynccontextmanager
async def compose_host(
    notebook: Path,
    *,
    command: Sequence[str],
    serve: Serve,
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
    report: Callable[[str], None] | None = None,
    target: tuple[str, str] | None = None,
) -> AsyncGenerator[Assembly]:
    """Compose the Studio API for `notebook`, served through `serve` on
    loopback ports the operating system picks.

    The upstream host is a running host that serves the notebook, or one
    `command` starts with `arguments` added to `marimo edit`. `target`, a
    host id and a notebook id, selects the running notebook whose results
    the views show, whatever path its host lists it under. The host
    surface grants every operation the gateway serves and every value, on an
    origin of its own. For a notebook file, the gateway also serves each
    view from its current publication on an origin of the view's own, which
    opens when the view appears and closes when it goes, and the Studio
    shell and the workspace API on the Studio origin. The gateway renders
    each view's renders from the notebook's results, except when the
    notebook's host is `browser`: each view's page then runs the notebook in
    a worker, its render hosts report `render-results-unavailable`, and the
    upstream host runs no cells. A view without a publication is built
    first, and a view whose build inputs change is built again while the
    gateway serves. Otherwise a notebook without a live runtime gets one,
    and its cells run once while the gateway serves. `report` receives the
    message when that fails, and defaults to standard error. The context
    returns once every origin serves, and the caller writes `record`.

    Leaving the context ends that run, then closes the Studio origin, then
    each view's origin, then the host surface, each ending its requests
    before its listener stops. It then stops the development loop and
    releases the views, closes the upstream connection and whatever the
    locator started for it, and withdraws the record. Raises
    `NoHostRecordError` when the started host publishes no record,
    `ConfigurationError` when the host does not serve the notebook file, and
    `ProtocolError` when a source checkout's browser assets are older than
    its sources.
    """
    environment = dict(os.environ if environment is None else environment)
    if notebook.is_file():
        await anyio.to_thread.run_sync(validate_browser_sources)
    token = new_token()
    async with AsyncExitStack() as stack:
        host_socket = stack.enter_context(
            await anyio.to_thread.run_sync(loopback_socket)
        )
        port = host_socket.getsockname()[1]
        record = HostRecordFile(
            hosts_directory(environment),
            name=GATEWAY_NAME,
            url=f"http://127.0.0.1:{port}{API_BASE}",
            token=token,
        )
        stack.callback(record.remove)
        upstream, notebook_id, offered, capabilities = await _upstream(
            stack, notebook, command, arguments, environment, target
        )
        editor = (
            upstream.client.editor_url if isinstance(upstream, MarimoHost) else None
        )
        alive = await _liveness(upstream, environment)
        served = await _serve_notebook(
            stack,
            notebook,
            upstream,
            notebook_id,
            offered,
            capabilities,
            serve=serve,
            token=token,
            host=host_socket,
            editor=editor,
            framed_by=None,
            in_editor=False,
            environment=environment,
        )
        if served.opened is not None:
            tasks = await stack.enter_async_context(anyio.create_task_group())
            stack.callback(tasks.cancel_scope.cancel)
            tasks.start_soon(_open, served.opened, report or _to_stderr)
        shell = served.shell
        yield Assembly(
            served.gateway,
            record,
            served.gateway.origin.url,
            partial(_until_exited, alive),
            None if shell is None else shell.origin.url,
            None if shell is None else shell.launch_link(),
            served.views,
            served.opened,
            editor,
            controls={operations.WIDGET_READ, operations.WIDGET_SEND}
            <= {
                operation
                for capability in capabilities
                for operation in capability.operations
            },
        )


@dataclass(frozen=True)
class Attached:
    """Studio for one notebook of the marimo host it runs in.

    `launch` issues a link that opens the Studio shell: at a loopback name,
    establishing the Studio session once, or, when `mounted` serves the
    shell and the views on the origin of marimo's editor, relative to a URL
    directly below that server's `/_studio/` path."""

    launch: Callable[[str], str]
    mounted: Mounted | None = None


@dataclass(frozen=True)
class EditorOrigin:
    """Serve the shell and the views below `/_studio/` on the origin of
    marimo's editor. `headers` are those marimo's server requires on a
    request that changes state."""

    headers: Mapping[str, str] = field(default_factory=dict)


@asynccontextmanager
async def compose_attached(
    notebook: Path,
    upstream: UpstreamHost,
    *,
    serve: Serve,
    framed_by: int | EditorOrigin,
    report: Callable[[str], None],
) -> AsyncGenerator[Attached]:
    """Compose Studio for notebook file `notebook` in front of `upstream`,
    a connection to the running marimo host Studio runs in, whose editor
    page frames the Studio shell. `framed_by` is the editor's loopback port,
    and Studio serves each view and the shell on a loopback origin of its
    own through `serve`, or an `EditorOrigin`, and Studio serves them on the
    editor's origin.

    Studio serves the views and the shell as `compose_host` serves them for
    a notebook file, with no host surface and no Notebook pane, since the
    shell runs beside marimo's editor. On loopback origins, the shell's
    pages and the views' pages name the editor's origin among their frame
    ancestors. On the editor's origin, they carry no framing rule of their
    own, so they show wherever the editor page shows.

    Studio never starts the notebook's runtime: the author's editor page
    starts it when it connects, so marimo's editor never resumes a session
    Studio started. The first launch link redeemed, which the dock does
    when the author opens Studio's panel, gives the notebook results once:
    Studio waits for the editor's runtime and runs the cells that have not
    run in it, unless the views run the notebook in the browser. `report`
    receives the message when that fails.

    Leaving the context ends the open step, closes the Studio origin, then
    each view's origin, stops the development loop, and closes `upstream`.
    Raises `ConfigurationError` when `notebook` is not a file the host
    serves, and `ProtocolError` when a source checkout's browser assets are
    older than its sources.
    """
    async with AsyncExitStack() as stack:
        stack.push_async_callback(upstream.aclose)
        if not notebook.is_file():
            raise ConfigurationError(f"{notebook} is not a notebook file")
        await anyio.to_thread.run_sync(validate_browser_sources)
        offered, capabilities = await _capabilities(stack, upstream, lens=True)
        served = await _serve_notebook(
            stack,
            notebook,
            upstream,
            await upstream.resolve(notebook),
            offered,
            capabilities,
            serve=serve,
            token=new_token(),
            host=None,
            editor=None,
            framed_by=framed_by,
            in_editor=True,
        )
        if served.shell is None:
            raise ConfigurationError(f"The marimo host does not serve {notebook}")
        if served.opened is not None:
            tasks = await stack.enter_async_context(anyio.create_task_group())
            stack.callback(tasks.cancel_scope.cancel)
            tasks.start_soon(_open_when_shown, served.shell, served.opened, report)
        mounted = served.mounted
        yield (
            Attached(served.shell.launch_link)
            if mounted is None
            else Attached(lambda _at: mounted.launch(), mounted)
        )


@dataclass(frozen=True)
class _Served:
    """What Studio serves for one notebook: the gateway, the Studio shell
    for a notebook file, the link of each view as the gateway started, and
    the step that gives the notebook its results, which the caller begins."""

    gateway: Gateway
    shell: Studio | None
    views: tuple[ViewLink, ...]
    opened: OpenRun | None
    mounted: Mounted | None = None


async def _serve_notebook(
    stack: AsyncExitStack,
    notebook: Path,
    upstream: UpstreamHost,
    notebook_id: protocol.NotebookId | None,
    offered: frozenset[str],
    capabilities: Sequence[Capability],
    *,
    serve: Serve,
    token: str,
    host: socket.socket | None,
    editor: str | None,
    framed_by: int | EditorOrigin | None,
    in_editor: bool,
    environment: Mapping[str, str] | None = None,
) -> _Served:
    """Serve `notebook` in front of `upstream` until `stack` closes.

    `notebook_id` names the notebook on `upstream` whose results the views
    show, or is None when `notebook` is a folder. `host`, when given, serves
    the gateway's host surface. For a notebook file, Studio also serves the
    views, each on an origin of its own, and the Studio shell, whose
    workspace links marimo's editor at `editor`.
    `framed_by`, when given, is the loopback port of marimo's editor page,
    which frames the shell, or an `EditorOrigin`, and the shell and the
    views share the editor's origin. A notebook file whose views read the
    host's results gets an open step, `in_editor` when marimo's editor owns
    its runtime.
    """
    shared = framed_by if isinstance(framed_by, EditorOrigin) else None
    studio_socket = (
        stack.enter_context(await anyio.to_thread.run_sync(loopback_socket))
        if notebook.is_file() and shared is None
        else None
    )
    opened = browser = None
    if notebook.is_file():
        if notebook_id is None:
            raise ConfigurationError(f"The marimo host does not serve {notebook}")
        browser = await anyio.to_thread.run_sync(_in_browser, notebook)
    if notebook_id is not None and browser is None:
        opened = OpenRun(upstream, notebook_id, in_editor=in_editor)
    site = development = None
    if notebook_id is not None and (studio_socket is not None or shared is not None):
        development = await stack.enter_async_context(
            Development(notebook, watching=Watcher, editor=editor)
        )
        framing = () if studio_socket is None else (studio_socket.getsockname()[1],)
        if isinstance(framed_by, int):
            framing = (*framing, framed_by)
        site = ViewSite(
            notebook_id,
            development,
            browser_assets_path(),
            framing=framing,
            renders=None
            if browser is not None
            else await _renders(
                stack, upstream, offered, notebook_id, development, notebook
            ),
            browser=browser,
        )
    # A gateway without a host surface serves only the views' origins.
    port = 0 if host is None else host.getsockname()[1]
    gateway = _gateway(upstream, offered, capabilities, token, port, site)
    if host is None:
        stack.push_async_callback(gateway.aclose)
    else:
        await _served(stack, serve, gateway, host)
    shell = mounted = None
    views: list[ViewLink] = []
    if development is not None:
        authoring = Authoring(development)
        if shared is None:
            listeners = await stack.enter_async_context(
                ViewListeners(gateway, authoring, serve)
            )
            launch = listeners.launch
            for view in development.views():
                origin = await listeners.serving(view.name)
                if origin is not None:
                    views.append(
                        ViewLink(view.name, origin.origin.url, origin.launch_link())
                    )
        else:

            async def launch(name: str, at: str) -> str | None:
                assert mounted is not None
                return await mounted.view_link(name, at)

        assert notebook_id is not None
        connection = (upstream, notebook_id)
        primary = Input(None, notebook, active=connection)
        inspected: dict[str, Input] = {}

        async def inspect() -> workspace.SourceList:
            return await inspect_sources([primary, *inspected.values()], environment)

        async def include(alias: str, target: Target, _etag: str) -> None:
            if alias in inspected:
                raise Conflict(f"Source {alias!r} already exists.")
            inspected[alias] = Input(
                alias, target.path, binding=(target.host_id, target.notebook_id)
            )

        shell = Studio(
            authoring,
            sources=_source_api(
                authoring,
                inspect,
                include,
                environment,
                lambda: editor_links([connection]),
            ),
            port=None if studio_socket is None else studio_socket.getsockname()[1],
            assets=Assets(browser_assets_path()),
            launch=launch,
            ping=PING_INTERVAL,
            framed_by=framed_by if isinstance(framed_by, int) else None,
        )
        if studio_socket is not None:
            await _served(stack, serve, shell, studio_socket)
        else:
            assert shared is not None
            stack.push_async_callback(shell.aclose)
            mounted = gateway.mounted(shell, headers=shared.headers)
    return _Served(gateway, shell, tuple(views), opened, mounted)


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
async def _open_snapshot(
    notebook: Path,
    studio: StudioWorkspace,
    view: str,
    lease: ArtifactLease,
    controls: frozenset[str],
    member_bytes: int,
    *,
    command: Sequence[str],
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
) -> AsyncGenerator[Snapshot]:
    """Serve a view in process against a private notebook run for recording."""
    async with AsyncExitStack() as stack:
        published = PublishedViews(studio, {view: lease})
        upstream = await _recording_upstream(
            stack,
            notebook,
            command=command,
            arguments=arguments,
            environment=dict(os.environ if environment is None else environment),
            member_bytes=member_bytes,
            views=published,
        )
        pages = ViewOrigin(
            published,
            Assets(browser_assets_path()),
            ping=PING_INTERVAL,
            operations=READS | {operations.WIDGET_SEND} if controls else READS,
            controls=controls,
        )
        async with _recording_page(pages, view, upstream) as snapshot:
            yield snapshot


async def _recording_upstream(
    stack: AsyncExitStack,
    notebook: Path,
    *,
    command: Sequence[str],
    arguments: Sequence[str],
    environment: Mapping[str, str],
    member_bytes: int | None = None,
    views: Views | None = None,
    copy_limit: int | None = None,
) -> Upstream:
    host, ids = await _enter_host(
        stack,
        command,
        start_upstream(
            notebook,
            command=command,
            arguments=arguments,
            environment=environment,
            copy=True,
            exclude=_COPY_EXCLUDE,
            copy_limit=copy_limit,
        ),
    )
    notebook_id = _file_id(notebook, ids)
    offered, capabilities = await _capabilities(stack, host, value_bytes=member_bytes)
    renders = (
        await _renders(stack, host, offered, notebook_id, views, notebook)
        if views is not None
        else None
    )
    outcome = await OpenRun(host, notebook_id).run()
    if isinstance(outcome, Failed):
        raise ExportError(f"Studio could not run {notebook.name}: {outcome.message}")
    return Upstream(
        host, offered, tuple(capabilities), notebook=notebook_id, renders=renders
    )


@asynccontextmanager
async def _recording_page(
    pages: ViewOrigin,
    page: str,
    upstream: Upstream,
    alias: str | None = None,
) -> AsyncGenerator[Snapshot]:
    """Record through the same session and grant as a browser on this page."""

    @asynccontextmanager
    async def claim(source: str | None) -> AsyncGenerator[Upstream]:
        if source != alias:
            raise ExportError(f"Unexpected source {source!r} while recording {page}")
        yield upstream

    async with AsyncExitStack() as stack:
        sock = stack.enter_context(await anyio.to_thread.run_sync(loopback_socket))
        port = sock.getsockname()[1]
        origin = LoopbackView(
            page,
            port,
            ancestors=lambda _: (),
            pages=pages,
            claim=claim,
            closed=lambda _: None,
            elsewhere=None,
        )
        stack.push_async_callback(origin.aclose)
        root = quote(page, safe="")
        if alias is not None:
            root += f"/sources/{quote(alias, safe='')}"
        async with client_for(origin, port=port) as (http, transport):
            await _open_session(http, origin.launch_link())
            session = "; ".join(
                f"{cookie.name}={cookie.value}" for cookie in http.cookies.jar
            )
            client = HostClient if alias is None else SourceRecordingHost
            async with client(
                f"{origin.origin.url}/{root}{API_BASE}",
                session,
                key_factory=new_shared_key,
                transport=PageRequests(transport, origin.origin.url, session),
                adapters=(StudioAdapter(),),
            ) as surface:
                yield Snapshot(surface, http, upstream.renders)


async def export_view(
    notebook: Path,
    view: str,
    output: Path,
    *,
    owner: PresentViewOwner | None = None,
    force: bool,
    command: Sequence[str],
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
    progress: Callable[[StaticExportProgress], None] | None = None,
    record_timeout: float = RECORD_TIMEOUT,
) -> ExportResult:
    """Build and export a static view of `notebook`."""
    return await workflow.export_view(
        notebook,
        view,
        output,
        owner=owner,
        force=force,
        open_snapshot=partial(
            _open_snapshot,
            command=command,
            arguments=arguments,
            environment=environment,
        ),
        progress=progress,
        record_timeout=record_timeout,
    )


def create_notebook_runner(
    command: Sequence[str],
    *,
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
    target: tuple[str, str] | None = None,
) -> LiveNotebookRunner:
    """The runner that gives a notebook results on a running host that serves
    it, or on one `command` starts with `arguments` added to `marimo edit`.
    `target`, a host id and a notebook id, selects the running notebook the
    results come from, whatever path its host lists it under.
    Raises `NoHostRecordError` when the started host publishes no record."""
    return HostNotebookRunner(
        lambda notebook: _connect(notebook, command, arguments, environment, target),
        _reader,
    )


async def _open_session(http: httpx.AsyncClient, link: str) -> None:
    """Redeem a launch link as its launch page does, so `http` holds the
    view session."""
    parts = urlsplit(link)
    key = parse_qs(parts.fragment)["key"][0]
    origin = f"{parts.scheme}://{parts.netloc}"
    response = await http.post(
        f"{parts.path}?{parts.query}",
        json={"key": key},
        headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
    )
    if response.status_code != 204:
        raise ExportError(f"Studio could not open the view: {response.status_code}")


def _missing_program(program: str) -> ConfigurationError:
    return _hinted(
        f"{program!r} is not on PATH.",
        "List marimo and the notebook's packages in its PEP 723 script block, "
        "and Studio starts marimo in that environment with uv. Or pass --marimo "
        'the command that runs marimo, such as --marimo "uv run --with marimo '
        '--with pandas marimo".',
    )


def _folder_too_large(error: CopyLimitError) -> FolderTooLargeError:
    return FolderTooLargeError(
        f"{error.path} needs at least {error.size / 1_000_000:,.0f} MB copied "
        f"for each reader. The limit is {error.limit / 1_000_000:,.0f} MB. "
        "Raise --max-copy-size, move read-only data out of the folder, or set "
        "TMPDIR to a folder on the notebook's filesystem if it can clone files.",
        path=error.path,
        size=error.size,
        limit=error.limit,
    )


def _file_id(
    notebook: Path, ids: tuple[protocol.NotebookId, ...]
) -> protocol.NotebookId:
    if len(ids) != 1:
        raise ConfigurationError(f"The marimo host does not serve {notebook}")
    return ids[0]


class HostStartupError(MarimoStudioError):
    """Report a managed launch or readiness failure."""

    code = "host-startup-error"

    def __init__(
        self,
        command: str,
        cause: str,
        *,
        host_code: str | None = None,
        host_status: int | None = None,
    ) -> None:
        super().__init__(f"The marimo host did not become ready. {cause}")
        self.command = command
        self.cause = cause
        self.host_code = host_code
        self.host_status = host_status
        self.public_hint = (
            NoHostRecordError.public_hint
            if host_code == "unsupported-protocol"
            else (
                "Run the --marimo command with `edit NOTEBOOK` to see why marimo "
                "did not start, then fix the command or the notebook's packages."
            )
        )

    def diagnostic_details(self) -> dict[str, object]:
        details: dict[str, object] = {"command": self.command, "cause": self.cause}
        if self.host_code is not None:
            details["host_code"] = self.host_code
        if self.host_status is not None:
            details["host_status"] = self.host_status
        return details


class HostStoppedError(MarimoStudioError):
    """The marimo host that `open` serves views of stopped."""

    code = "host-stopped"

    def __init__(self, notebook: Path, *, started: bool) -> None:
        super().__init__(f"The marimo host serving {notebook.name} stopped.")
        self.notebook = notebook
        self.started = started
        self.public_hint = (
            "Run marimo-studio open again to start a new host."
            if started
            else "Start the notebook's marimo host again, then run marimo-studio open."
        )

    def diagnostic_details(self) -> dict[str, object]:
        return {"notebook": str(self.notebook), "started": self.started}


async def _enter_host(
    stack: AsyncExitStack,
    command: Sequence[str],
    host: AbstractAsyncContextManager[T],
) -> T:
    try:
        return await stack.enter_async_context(host)
    except FileNotFoundError as error:
        if error.filename != command[0]:
            raise
        raise _missing_program(command[0]) from None
    except CopyLimitError as error:
        raise _folder_too_large(error) from None
    except HostError as error:
        if error.code == "no-host-record":
            raise NoHostRecordError(shlex.join(command), str(error)) from error
        raise HostStartupError(
            shlex.join(command),
            str(error),
            host_code=error.code,
            host_status=error.status,
        ) from error
    except RuntimeError as error:
        raise HostStartupError(shlex.join(command), str(error)) from error
    except AmbiguousTarget as error:
        choices = " or ".join(
            shlex.join(["--attach", target.host_id, target.notebook_id])
            for target in error.targets
        )
        raise _hinted(str(error), f"Select one with {choices}.") from error
    except TargetError as error:
        raise _hinted(str(error), _TARGET_HINT) from error
    except ValueError as error:
        raise ConfigurationError(str(error)) from error


async def _liveness(
    host: UpstreamHost, environment: Mapping[str, str]
) -> Callable[[], bool]:
    """Whether the process that published `host`'s discovery record runs.
    A host without a record answers True."""
    if not isinstance(host, MarimoHost):
        return lambda: True
    return await anyio.to_thread.run_sync(
        process_liveness, host.client.api_url, hosts_directory(environment)
    )


async def _until_exited(alive: Callable[[], bool]) -> None:
    while alive():
        await anyio.sleep(_HOST_POLL)


def _hinted(message: str, hint: str) -> ConfigurationError:
    error = ConfigurationError(message)
    error.public_hint = hint
    return error


_TARGET_HINT = (
    "Run `marimo-studio site targets` to list running notebooks, then pass "
    "--attach HOST_ID NOTEBOOK_ID, or leave out --attach to start marimo."
)


@asynccontextmanager
async def _connect(
    notebook: Path,
    command: Sequence[str],
    arguments: Sequence[str],
    environment: Mapping[str, str] | None,
    target: tuple[str, str] | None = None,
) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId | None]]:
    async with AsyncExitStack() as stack:
        yield await _enter_host(
            stack,
            command,
            open_upstream(
                notebook,
                command=command,
                arguments=arguments,
                environment=environment,
                target=target,
            ),
        )


async def _upstream(
    stack: AsyncExitStack,
    notebook: Path,
    command: Sequence[str],
    arguments: Sequence[str],
    environment: Mapping[str, str],
    target: tuple[str, str] | None = None,
) -> tuple[UpstreamHost, protocol.NotebookId | None, frozenset[str], list[Capability]]:
    upstream, notebook_id = await stack.enter_async_context(
        _connect(notebook, command, arguments, environment, target)
    )
    offered, capabilities = await _capabilities(stack, upstream, lens=True)
    return upstream, notebook_id, offered, capabilities


async def _capabilities(
    stack: AsyncExitStack,
    upstream: UpstreamHost,
    *,
    value_bytes: int | None = None,
    lens: bool = False,
) -> tuple[frozenset[str], list[Capability]]:
    """The operations `upstream` offers, and the capabilities `stack` owns
    in front of it. `lens` adds the notebook's Lens dock, which authoring
    pages under `open` show, beside the widgets that drive it, when the
    upstream host runs scratch code."""
    offered = frozenset(await upstream.operations())
    held = HeldMedia() if value_bytes is None else HeldMedia(budget=value_bytes)
    stack.callback(held.clear)
    client = _client(upstream)
    capabilities: list[Capability] = []
    reader = _reader(upstream, offered, max_bytes=value_bytes)
    if reader is not None:
        capabilities.append(
            Capability({**value_routes(reader, held), **handles(held, upstream)})
        )
    if client is None:
        return offered, capabilities
    if client.editor_access:
        capabilities.append(Capability({}, output_files(ClientFiles(client))))
    widgets = {
        route: handler
        for route, handler in widget_routes(ClientWidgets(client)).items()
        if client.editor_access or route.operation in offered
    }
    if widgets:
        capabilities.append(Capability(widgets))
        if lens and read_backend(client, offered, operations.LENS_READ) is not None:
            capabilities.append(Capability(lens_routes(ClientLens(client))))
    return offered, capabilities


def _client(upstream: UpstreamHost) -> HostClient | None:
    """The host client behind a connection to a marimo host."""
    return upstream.client if isinstance(upstream, MarimoHost) else None


def _reader(
    upstream: UpstreamHost, offered: frozenset[str], *, max_bytes: int | None = None
) -> ValueReader | None:
    client = _client(upstream)
    if client is None or read_backend(client, offered, operations.VALUE_READ) is None:
        return None
    return ClientValueReader(client, max_bytes=max_bytes)


async def _renders(
    stack: AsyncExitStack,
    upstream: UpstreamHost,
    offered: frozenset[str],
    notebook_id: protocol.NotebookId,
    views: Views,
    notebook: Path,
) -> Renders | None:
    """The render service `stack` owns for the views of `notebook`, or None
    when the upstream host offers no way to read values."""
    reader = _reader(upstream, offered)
    if reader is None:
        return None
    return await stack.enter_async_context(
        Renders(upstream, reader, notebook_id, views, notebook)
    )


def _gateway(
    upstream: UpstreamHost,
    offered: frozenset[str],
    capabilities: Sequence[Capability],
    token: str,
    port: int,
    site: ViewSite | None,
) -> Gateway:
    return Gateway(
        upstream,
        offered=offered,
        capabilities=capabilities,
        grant=Grant(
            serves(op for capability in capabilities for op in capability.operations),
            Values(any_selector=True),
        ),
        token=token,
        port=port,
        site=site,
    )


async def _open(
    opened: OpenRun, report: Callable[[str], None], source: str | None = None
) -> None:
    outcome = await opened.run()
    if isinstance(outcome, Failed):
        report(f"Studio could not run the notebook's cells: {outcome.message}")
    elif isinstance(outcome, Undecided):
        report(_undecided(outcome.problem, source))


def _undecided(problem: protocol.DecisionRequiredProblem, source: str | None) -> str:
    """The host's questions, their answers, and how to give one."""
    subject = "the notebook" if source is None else f"source {source!r}"
    lines = [f"The host needs a choice before it starts the runtime of {subject}."]
    if isinstance(problem.detail, str):
        lines.append(problem.detail)
    for decision in problem.decisions:
        lines.append(f"  {decision.id}: {decision.prompt}")
        lines.extend(f"    {option.id}  {option.label}" for option in decision.options)
    if source is not None:
        lines.append(f"Reopen the site with --decide {source} DECISION OPTION.")
    return "\n".join(lines)


def _omitted(
    alias: str, upstream: UpstreamHost, capabilities: Sequence[Capability]
) -> str | None:
    """What a source's pages lack on this host, or None when they lack
    nothing Studio can add."""
    served = {op for capability in capabilities for op in capability.operations}
    client = _client(upstream)
    files = client is not None and client.editor_access
    missing = [
        text
        for text, absent in (
            ("values", operations.VALUE_READ not in served),
            ("controls", operations.WIDGET_SEND not in served),
            ("output files", not files),
        )
        if absent
    ]
    if not missing:
        return None
    listed = " or ".join(filter(None, (", ".join(missing[:-1]), missing[-1])))
    return (
        f"Source {alias!r}: pages show no {listed}. The host serves no "
        "operation for them and gives Studio no marimo editor credential."
    )


async def _open_when_shown(
    shell: Studio, opened: OpenRun, report: Callable[[str], None]
) -> None:
    """`_open` once a launch link first establishes the shell's session."""
    await shell.sessions.established.wait()
    await _open(opened, report)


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


@dataclass(frozen=True, kw_only=True)
class _Attachment(Upstream):
    alive: Callable[[], bool]
    observe: bool = False

    def access(self, grant: Grant) -> Access:
        if self.observe:
            reads = READS & self.offered
            client = _client(self.host)
            # A Studio gateway may implement its advertised read with runtime.execute.
            if client is not None and client.name == GATEWAY_NAME:
                reads = reads - {operations.VALUE_READ}
            grant = grant.within(VIEW_STREAMS | reads)
        return super().access(grant)


@asynccontextmanager
async def compose_readers(
    notebook: Path,
    *,
    command: Sequence[str],
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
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
    it has none that is current. `command` with `arguments` starts each
    reader's `marimo edit` on a private copy of the notebook's folder, and
    its cells run once. At most `limit` readers hold a host, and a host idle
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
    environment = dict(os.environ if environment is None else environment)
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
    studio: Site | StudioWorkspace
    if notebook.name == "studio.toml" or notebook.is_dir():
        studio = await anyio.to_thread.run_sync(load_site, notebook)
    else:
        studio = await anyio.to_thread.run_sync(load_studio, notebook)
    if isinstance(studio, StudioWorkspace) and studio.default_host == "browser":
        raise ConfigurationError(
            f'{notebook.name} sets host = "browser", so its views run in each '
            "reader's browser. Export them with `marimo-studio view export` and "
            "serve the folder from a static file server."
        )
    search_path = os.pathsep.join(os.get_exec_path(environment))
    program = await anyio.to_thread.run_sync(
        partial(shutil.which, command[0], path=search_path)
    )
    if program is None:
        raise _missing_program(command[0])
    files = (
        [notebook]
        if isinstance(studio, StudioWorkspace)
        else [_file_source(alias, source) for alias, source in studio.sources.items()]
    )
    for path in files:
        try:
            await _measure(path, copy_limit)
        except CopyLimitError as error:
            raise _folder_too_large(error) from None
    async with AsyncExitStack() as stack:
        leases = await _production_views(stack, studio)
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
        # Reader hosts publish their records in a private state directory,
        # so local clients that discover hosts never reach a reader's copy.
        state, cancelled = await settle_ownership(
            asyncio.to_thread(tempfile.mkdtemp, prefix="marimo-studio-reader-state-")
        )
        stack.push_async_callback(
            _finish_reader_cleanup, partial(shutil.rmtree, state, ignore_errors=True)
        )
        propagate_cancellation(cancelled)
        private = {**environment, "XDG_STATE_HOME": os.fsdecode(state)}
        start = partial(
            _reader_upstream,
            command=command,
            arguments=arguments,
            environment=private,
            copy_limit=copy_limit,
            report=report or _to_stderr,
        )
        if isinstance(studio, StudioWorkspace):
            readers = await stack.enter_async_context(
                RuntimePool(
                    lambda _: start(notebook, views=views),
                    limit=limit,
                    idle=idle,
                    alive=lambda upstream: upstream.alive(),
                )
            )
        else:
            recordings = Path(os.fsdecode(state)) / "recordings"
            await _record_shared(
                studio,
                leases,
                recordings,
                command=command,
                arguments=arguments,
                environment=private,
                copy_limit=copy_limit,
            )
            factories = {
                alias: partial(start, _file_source(alias, source), views=None)
                for alias, source in studio.sources.items()
                if source.delivery == "private"
            }
            pools = await stack.enter_async_context(
                RuntimePool(
                    lambda _: _source_claims(factories, idle), limit=limit, idle=idle
                )
            )
            readers = SiteReaders(studio, pools, recordings)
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
    *,
    command: Sequence[str],
    arguments: Sequence[str],
    environment: Mapping[str, str],
    copy_limit: int,
    views: Views | None,
    report: Callable[[str], None],
) -> AsyncGenerator[_Attachment]:
    """Start the reader's host and run its notebook with the view capabilities."""
    async with AsyncExitStack() as stack:
        host, ids = await _enter_host(
            stack,
            command,
            start_upstream(
                notebook,
                command=command,
                arguments=arguments,
                environment=environment,
                copy=True,
                exclude=_COPY_EXCLUDE,
                copy_limit=copy_limit,
                share_cache=False,
            ),
        )
        alive = await _liveness(host, environment)
        notebook_id = _file_id(notebook, ids)
        offered, capabilities = await _capabilities(stack, host)
        tasks = await stack.enter_async_context(anyio.create_task_group())
        stack.callback(tasks.cancel_scope.cancel)
        tasks.start_soon(_open, OpenRun(host, notebook_id), report)
        renders = (
            await _renders(stack, host, offered, notebook_id, views, notebook)
            if views is not None
            else None
        )
        yield _Attachment(
            host,
            offered,
            tuple(capabilities),
            notebook=notebook_id,
            renders=renders,
            alive=alive,
        )


async def _finish_reader_cleanup(cleanup: Callable[[], None]) -> None:
    _, cancelled = await settle_ownership(asyncio.to_thread(cleanup))
    propagate_cancellation(cancelled)


def _listening_socket(host: str, port: int) -> socket.socket:
    """A listening socket on `host` and `port`, or a port the operating
    system picks when `port` is 0."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    return socket.create_server((host, port), family=family)


@dataclass(frozen=True)
class SiteAssembly:
    """Launch links for the pages of an authoring site."""

    url: str
    views: tuple[ViewLink, ...]
    studio: str


def _inputs(site: Site, bindings: Mapping[str, tuple[str, str]]) -> list[Input]:
    return [
        Input(
            alias,
            source.notebook,
            tuple(
                name for name, project in site.views.items() if alias in project.sources
            ),
            bindings.get(alias, source.binding),
        )
        for alias, source in site.sources.items()
    ]


async def site_sources(
    target: Path, bindings: Mapping[str, tuple[str, str]]
) -> workspace.SourceList:
    hosts: tuple[ConfiguredHost, ...] = ()
    if target.is_dir() or target.name == "studio.toml":
        site = await anyio.to_thread.run_sync(load_site, target)
        inputs = _inputs(site, bindings)
        if set(bindings) - site.sources.keys():
            raise ConfigurationError(
                "Each --bind name must be declared in studio.toml."
            )
        hosts = await configured_hosts(site.hosts, os.environ)
    else:
        inputs = [Input(None, target)]
        inputs.extend(
            Input(name, None, binding=pair) for name, pair in bindings.items()
        )
    return await inspect_sources(inputs, hosts=hosts)


def _source_api(
    authoring: Authoring,
    inspect: Callable[[], Awaitable[workspace.SourceList]],
    include: Callable[[str, Target, str], Awaitable[None]],
    environment: Mapping[str, str] | None,
    editors: Callable[[], Mapping[str, str]],
    hosts: Sequence[ConfiguredHost] = (),
) -> Sources:
    lock = anyio.Lock()

    async def add(
        request: workspace.AddSourceRequest, etag: str
    ) -> workspace.SourceTarget:
        async with lock:
            current = authoring.read_workspace()
            if current.etag != etag:
                raise StaleWorkspace("The workspace changed.", current)
            alias = validate_source_alias(request.alias, Path(current.notebook))
            try:
                chosen = select(
                    await targets(environment, hosts),
                    notebook=None,
                    host_id=request.host_id,
                    notebook_id=request.notebook_id,
                )
            except TargetError as error:
                raise Conflict(
                    "This notebook is unavailable. Refresh the source list."
                ) from error
            with anyio.CancelScope(shield=True):
                await include(alias, chosen, etag)
            return public(chosen)

    return Sources(inspect, add, editors)


async def unsaved_hosts(notebook: Path) -> tuple[str, ...]:
    """The ids of running marimo hosts that serve `notebook` and still hold
    unsaved changes once marimo has had a few seconds to save them."""
    return await _unsaved_hosts(notebook)


async def site_targets(site: Path | None = None) -> Probe:
    """List attachable notebooks without exposing host credentials: those
    of discovered hosts and of the hosts `site` configures, and each
    configured host that refused, with its cause. The probe's connections
    are closed."""
    hosts: tuple[ConfiguredHost, ...] = ()
    if site is not None:
        declared = await anyio.to_thread.run_sync(load_site_hosts, site)
        hosts = await configured_hosts(declared, os.environ)
    found = await probe(hosts=hosts)
    await found.aclose()
    return found


async def configured_hosts(
    declared: Mapping[str, SiteHost], environment: Mapping[str, str]
) -> tuple[ConfiguredHost, ...]:
    """A site's hosts with their tokens, each URL accepted by the host
    client. Raises `ConfigurationError` naming the host and the fix."""
    hosts: list[ConfiguredHost] = []
    for name, host in declared.items():
        if host.token_env is not None:
            token = environment.get(host.token_env, "").strip()
            if not token:
                raise ConfigurationError(
                    f"Set {host.token_env} to the bearer token of host {name!r}."
                )
        else:
            assert host.token_file is not None
            try:
                token = (
                    await anyio.Path(host.token_file).read_text(encoding="utf-8")
                ).strip()
            except (OSError, UnicodeDecodeError) as error:
                raise ConfigurationError(
                    f"Could not read the token of host {name!r} from "
                    f"{host.token_file}: {error}"
                ) from None
            if not token:
                raise ConfigurationError(
                    f"Write the bearer token of host {name!r} to {host.token_file}."
                )
        configured = ConfiguredHost(name, host.url, token)
        try:
            await configured.connect().aclose()
        except ValueError as error:
            raise _hinted(
                f"Studio refused to contact host {name!r} at {host.url}: {error}",
                f"Change url under [hosts.{name}] in studio.toml.",
            ) from None
        hosts.append(configured)
    return tuple(hosts)


async def _resolve_sources(
    sources: Mapping[str, Source],
    bindings: Mapping[str, tuple[str, str]],
    environment: Mapping[str, str],
    hosts: Sequence[ConfiguredHost] = (),
) -> dict[str, Target | None]:
    """Pin each target before issuing page links. Confirm it again on use."""
    for alias in bindings:
        if alias not in sources:
            raise ConfigurationError(f"Unknown source {alias!r} in --bind")
    found = await probe(environment, hosts)
    await found.aclose()
    available = found.targets
    resolved: dict[str, Target | None] = {}
    for alias, source in sources.items():
        pair = bindings.get(alias, source.binding)
        if pair is None and source.notebook is None:
            raise ConfigurationError(
                f"Select a running notebook with --bind {alias} HOST_ID NOTEBOOK_ID"
            )
        if pair is not None and pair[0] in found.refused:
            raise ConfigurationError(
                f"Source {alias!r}: {refusal(pair[0], found.refused[pair[0]])}"
            )
        try:
            resolved[alias] = (
                select(available, notebook=source.notebook)
                if pair is None
                else select(
                    available, notebook=None, host_id=pair[0], notebook_id=pair[1]
                )
            )
        except AmbiguousTarget as error:
            choices = " or ".join(
                shlex.join(["--bind", alias, item.host_id, item.notebook_id])
                for item in error.targets
            )
            raise ConfigurationError(
                f"Several hosts serve source {alias!r}. Choose {choices}."
            ) from error
        except TargetError as error:
            if isinstance(error, MissingTarget) and pair is None and not source.observe:
                resolved[alias] = None
                continue
            raise ConfigurationError(
                f"Source {alias!r}: {error} Run `marimo-studio site targets` "
                f"and select a notebook with --bind {alias} HOST_ID NOTEBOOK_ID."
            ) from error
    return resolved


_MEASURE_ATTEMPTS = 3
_MEASURE_PAUSE_SECONDS = 0.05


async def _measure(path: Path, limit: int) -> None:
    """Measure the copy a reader gets of the folder of `path`. A measurement
    that overlaps a write to the folder, such as an edit in an open Studio,
    runs again after a pause that lets the writer finish."""
    measure = partial(measure_copy, path, exclude=_COPY_EXCLUDE, limit=limit)
    for _attempt in range(_MEASURE_ATTEMPTS - 1):
        try:
            await anyio.to_thread.run_sync(measure)
            return
        except CopyLimitError:
            raise
        except OSError:
            await anyio.sleep(_MEASURE_PAUSE_SECONDS)
    try:
        await anyio.to_thread.run_sync(measure)
    except CopyLimitError:
        raise
    except OSError as error:
        raise ConfigurationError(
            f"Studio could not measure the folder of {path.name}: {error}"
        ) from error


async def _production_views(
    stack: AsyncExitStack, site: StudioWorkspace | Site
) -> dict[str, ArtifactLease]:
    leases: dict[str, ArtifactLease] = {}
    for name, project in site.views.items():
        lease = await run_provider_operation(
            partial(
                build_view_project_sync,
                project,
                profile="production",
            ),
            discard=lambda built: built.close(),
        )
        stack.push_async_callback(_finish_reader_cleanup, lease.close)
        leases[name] = lease
    return leases


def _file_source(alias: str, source: Source) -> Path:
    if source.notebook is None:
        raise ConfigurationError(
            f"Source {alias!r} needs a notebook file for this operation."
        )
    return source.notebook


@asynccontextmanager
async def _author_source(
    alias: str,
    source: Source,
    binding: Target | None,
    *,
    active: dict[str, tuple[UpstreamHost, protocol.NotebookId]],
    command: Sequence[str],
    arguments: Sequence[str],
    environment: Mapping[str, str],
    hosts: Sequence[ConfiguredHost] = (),
    decisions: Mapping[str, str] | None = None,
) -> AsyncGenerator[_Attachment]:
    async with AsyncExitStack() as stack:
        configured = binding is not None and any(
            host.id == binding.host_id for host in hosts
        )
        if binding is not None:
            try:
                host, notebook_id = await stack.enter_async_context(
                    attach(
                        notebook=None,
                        host_id=binding.host_id,
                        notebook_id=binding.notebook_id,
                        environment=environment,
                        hosts=hosts,
                    )
                )
            except TargetError as error:
                raise Conflict(
                    f"Source {alias!r} is unavailable. {error} "
                    "Reopen the site to select it."
                ) from error
            running = bool(decisions) and not source.observe
        else:
            notebook = _file_source(alias, source)
            host, ids = await _enter_host(
                stack,
                command,
                start_upstream(
                    notebook,
                    command=command,
                    arguments=arguments,
                    environment=environment,
                    copy=False,
                ),
            )
            notebook_id = _file_id(notebook, ids)
            running = True
        if running:
            # The step may adopt another notebook, which the attachment
            # serves from the start.
            opened = OpenRun(host, notebook_id, decisions=decisions)
            tasks = await stack.enter_async_context(anyio.create_task_group())
            stack.callback(tasks.cancel_scope.cancel)
            tasks.start_soon(_open, opened, _to_stderr, alias)
            await opened.located.wait()
            notebook_id = opened.notebook_id
        offered, capabilities = await _capabilities(stack, host)
        if binding is not None and (omitted := _omitted(alias, host, capabilities)):
            _to_stderr(omitted)
        # A configured host has no process here, so its connection is its life.
        alive = (lambda: True) if configured else await _liveness(host, environment)
        connection = (host, notebook_id)
        active[alias] = connection

        @stack.callback
        def forget() -> None:
            if active.get(alias) is connection:
                del active[alias]

        yield _Attachment(
            host,
            offered,
            tuple(capabilities),
            notebook=notebook_id,
            alive=alive,
            observe=source.observe,
        )


@asynccontextmanager
async def _source_claims(
    factories: Mapping[str, Callable[[], AbstractAsyncContextManager[_Attachment]]],
    idle: float,
) -> AsyncGenerator[Claim]:
    """Each notebook opens on first use and survives navigation between pages."""
    async with RuntimePool(
        lambda name: factories[name](),
        limit=max(len(factories), 1),
        idle=idle,
        alive=lambda up: up.alive(),
    ) as pool:

        @asynccontextmanager
        async def claim(name: str | None) -> AsyncGenerator[Upstream]:
            if name is None or name not in factories:
                raise ConfigurationError(f"Unknown notebook source {name!r}")
            async with pool.claim(name) as upstream:
                yield upstream

        yield claim


@asynccontextmanager
async def compose_site(
    target: Path,
    *,
    command: Sequence[str],
    arguments: Sequence[str] = (),
    serve: Serve,
    bindings: Mapping[str, tuple[str, str]] | None = None,
    decisions: Mapping[str, Mapping[str, str]] | None = None,
    start_sources: bool = False,
    environment: Mapping[str, str] | None = None,
) -> AsyncGenerator[SiteAssembly]:
    """Serve each page on a separate authoring origin, sharing notebook
    attachments. Studio starts the runtime of a source on a host it did not
    launch only for a source in `decisions`, whose answers by decision and
    option ID go with the start."""

    site = await anyio.to_thread.run_sync(load_site, target)
    environment = dict(os.environ if environment is None else environment)
    for alias in decisions or {}:
        if alias not in site.sources:
            raise ConfigurationError(f"Unknown source {alias!r} in --decide")
    hosts = await configured_hosts(site.hosts, environment)
    selected = await _resolve_sources(site.sources, bindings or {}, environment, hosts)
    await anyio.to_thread.run_sync(validate_browser_sources)
    async with AsyncExitStack() as stack:
        development = await stack.enter_async_context(
            Development(site.config_path, watching=Watcher)
        )
        pages = ViewOrigin(
            development,
            Assets(browser_assets_path()),
            ping=PING_INTERVAL,
        )
        studio_socket = stack.enter_context(
            await anyio.to_thread.run_sync(loopback_socket)
        )
        studio_port = studio_socket.getsockname()[1]
        authoring = Authoring(development)
        active: dict[str, tuple[UpstreamHost, protocol.NotebookId]] = {}
        selecting = anyio.Lock()

        def current_site() -> Site:
            current = development.site
            assert current is not None
            return current

        # Discovery can take long enough for the author to change a binding.
        site.validate_reload(current_site())

        @asynccontextmanager
        async def connect(alias: str) -> AsyncGenerator[_Attachment]:
            source = current_site().sources[alias]
            # A source added on disk has no launch-time selection. Pin it on
            # first use under the same lock as the author's explicit choice.
            if alias not in selected:
                async with selecting:
                    if alias not in selected:
                        try:
                            selected.update(
                                await _resolve_sources(
                                    {alias: source}, {}, environment, hosts
                                )
                            )
                        except ConfigurationError as error:
                            raise Conflict(str(error)) from error
            target = selected[alias]
            async with _author_source(
                alias,
                source,
                target,
                active=active,
                command=command,
                arguments=arguments,
                environment=environment,
                hosts=hosts,
                decisions=(decisions or {}).get(alias),
            ) as attachment:
                if target is not None and attachment.notebook is not None:
                    # An attachment the pool reclaims while no page uses it
                    # returns to the notebook its host answered the start with.
                    selected[alias] = replace(target, notebook_id=attachment.notebook)
                yield attachment

        pool = await stack.enter_async_context(
            RuntimePool(
                connect, limit=len(site.sources), idle=600, alive=lambda up: up.alive()
            )
        )

        @asynccontextmanager
        async def claim(name: str | None) -> AsyncGenerator[Upstream]:
            sources = current_site().sources
            if name is None or name not in sources:
                raise ConfigurationError(f"Unknown notebook source {name!r}")
            pool.reserve(len(sources))
            async with pool.claim(name) as upstream:
                yield upstream

        async def inspect() -> workspace.SourceList:
            bound = {
                alias: (item.host_id, item.notebook_id)
                for alias, item in selected.items()
                if item is not None
            }
            return await inspect_sources(
                [
                    replace(source, active=active.get(source.alias))
                    for source in _inputs(current_site(), bound)
                    if source.alias is not None
                ],
                environment,
                hosts,
            )

        async def include(alias: str, target: Target, etag: str) -> None:
            binding = (
                (target.host_id, target.notebook_id)
                if target.host_id in site.hosts
                else None
            )
            async with selecting:
                try:
                    await anyio.to_thread.run_sync(
                        add_source,
                        current_site(),
                        alias,
                        target.path,
                        etag,
                        binding,
                    )
                except WorkspaceGenerationConflictError as error:
                    await development.reload()
                    raise StaleWorkspace(
                        str(error), authoring.read_workspace()
                    ) from error
                selected[alias] = target
            await development.reload()

        if start_sources:
            for alias in site.sources:
                await stack.enter_async_context(claim(alias))
        origins: dict[str, LoopbackView] = {}

        async def elsewhere(page: str, name: str) -> str | None:
            origin = origins.get(page)
            return origin.launch_link(name) if origin is not None else None

        for page in site.pages:
            sock = stack.enter_context(await anyio.to_thread.run_sync(loopback_socket))
            origin = LoopbackView(
                page,
                sock.getsockname()[1],
                ancestors=lambda name: (Origin(studio_port).at(name),),
                pages=pages,
                claim=claim,
                closed=lambda _: None,
                elsewhere=elsewhere,
            )
            origins[page] = origin
            await stack.enter_async_context(serve(origin, sock))
            stack.push_async_callback(origin.aclose)
        shell = Studio(
            authoring,
            port=studio_port,
            assets=pages.assets,
            launch=elsewhere,
            ping=PING_INTERVAL,
            sources=_source_api(
                authoring,
                inspect,
                include,
                environment,
                lambda: editor_links(active.values()),
                hosts,
            ),
        )
        await _served(stack, serve, shell, studio_socket)
        yield SiteAssembly(
            origins[site.default_view].launch_link(),
            tuple(
                ViewLink(page, origin.origin.url, origin.launch_link())
                for page, origin in origins.items()
            ),
            shell.launch_link(),
        )


def _site_recordings(
    stack: AsyncExitStack,
    site: Site,
    leases: Mapping[str, ArtifactLease],
    *,
    command: Sequence[str],
    arguments: Sequence[str],
    environment: Mapping[str, str],
    copy_limit: int | None = None,
) -> Callable[[str, str], AbstractAsyncContextManager[Snapshot]]:
    """Run each source once, then record each page under its own grant."""
    views = PublishedViews(site, leases)
    plans: dict[str, RecordingPlan] = {}
    runs: dict[str, Upstream] = {}

    @asynccontextmanager
    async def snapshot(page: str, alias: str) -> AsyncGenerator[Snapshot]:
        if alias not in runs:
            plans[alias] = (
                await anyio.to_thread.run_sync(
                    partial(load_plan, site.root, source=alias)
                )
                or RecordingPlan()
            )
            runs[alias] = await _recording_upstream(
                stack,
                _file_source(alias, site.sources[alias]),
                command=command,
                arguments=arguments,
                environment=environment,
                copy_limit=copy_limit,
                member_bytes=plans[alias].limits.member_bytes,
            )
        plan = plans[alias]
        controls = frozenset(
            name
            for state in (() if plan.states is None else plan.states.states.values())
            for name in state
        )
        pages = ViewOrigin(
            views,
            Assets(browser_assets_path()),
            ping=PING_INTERVAL,
            operations=READS | {operations.WIDGET_SEND} if controls else READS,
            controls=controls,
        )
        async with _recording_page(pages, page, runs[alias], alias) as recorded:
            yield replace(recorded, plan=plan)

    return snapshot


async def export_site(
    target: Path,
    output: Path,
    *,
    force: bool,
    command: Sequence[str],
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
) -> publication.SiteExportResult:
    """Publish the site's pages with independent recordings for their inputs."""

    site = await anyio.to_thread.run_sync(load_site, target)
    await anyio.to_thread.run_sync(validate_browser_sources)
    async with AsyncExitStack() as stack:
        leases = await _production_views(stack, site)

        return await publication.export_site(
            site,
            leases,
            output,
            force=force,
            open_snapshot=_site_recordings(
                stack,
                site,
                leases,
                command=command,
                arguments=arguments,
                environment=dict(os.environ if environment is None else environment),
            ),
        )


async def _record_shared(
    site: Site,
    leases: Mapping[str, ArtifactLease],
    recordings: Path,
    *,
    command: Sequence[str],
    arguments: Sequence[str],
    environment: Mapping[str, str],
    copy_limit: int,
) -> None:
    async with AsyncExitStack() as recording:
        snapshot_for = _site_recordings(
            recording,
            site,
            leases,
            command=command,
            arguments=arguments,
            environment=environment,
            copy_limit=copy_limit,
        )
        for page, lease in leases.items():
            for alias in lease.artifact.sources:
                if site.sources[alias].delivery != "recorded":
                    continue
                destination = recordings / page / alias
                destination.parent.mkdir(parents=True, exist_ok=True)
                async with snapshot_for(page, alias) as snapshot:
                    await publication.record_source(
                        lease.artifact, page, alias, snapshot, destination
                    )
