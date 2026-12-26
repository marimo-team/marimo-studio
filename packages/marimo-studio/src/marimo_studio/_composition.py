"""Assemble Studio's adapters behind the ports their consumers declare."""

from __future__ import annotations

import asyncio
import math
import os
import shutil
import socket
import sys
import tempfile
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Mapping,
)
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
)
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Literal, TypeAlias
from urllib.parse import quote

import anyio
from marimo_export import RecordingPlan
from marimo_export.host import hosts_directory

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._attach import (
    Attachment,
    HostUnauthorizedError,
    attach_host,
    attach_running,
    check_launch,
)
from marimo_studio._attach import attach as attach_to
from marimo_studio._delivery import workflow
from marimo_studio._delivery.export import ExportResult, destination
from marimo_studio._delivery.pages.assets import (
    browser_assets_path,
    validate_browser_sources,
)
from marimo_studio._delivery.pages.browser import (
    BrowserWheel,
    check_browser_requirements,
)
from marimo_studio._delivery.pages.html import Navigation
from marimo_studio._delivery.progress import StaticExportProgress
from marimo_studio._delivery.published import (
    PublishedViews,
    recorded_grant,
    source_root,
)
from marimo_studio._delivery.recording import (
    RECORD_TIMEOUT,
    Source,
    record_source,
)
from marimo_studio._delivery.workflow import (
    OpenSource,
    Plans,
    static_host,
)
from marimo_studio._gateway.app import Gateway, InBrowser, ViewSite
from marimo_studio._gateway.auth import new_token
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.listeners import Serve, ViewListeners, loopback_socket
from marimo_studio._gateway.mounted import Mounted
from marimo_studio._gateway.origin import Public
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._gateway.protocol.relay import PING_INTERVAL
from marimo_studio._gateway.record import HostRecordFile, records_directory
from marimo_studio._gateway.serving import Notebooks, ServingGateway
from marimo_studio._gateway.startup import Failed, OpenRun
from marimo_studio._gateway.studio import Studio
from marimo_studio._gateway.workspace import Sources
from marimo_studio._host import operations
from marimo_studio._host.capability import Receive, Scope, Send
from marimo_studio._host.errors import Conflict, HostError, Unauthorized
from marimo_studio._host.grant import Grant
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._host.operations import API_BASE
from marimo_studio._host.values import Values
from marimo_studio._notebook.host_runner import HostNotebookRunner, Opened
from marimo_studio._notebook.ports import LiveNotebookRunner
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._processes.ownership import (
    propagate_cancellation,
    settle_ownership,
)
from marimo_studio._protocol import workspace
from marimo_studio._renders.capture import RenderSource
from marimo_studio._renders.recorded import (
    RecordedReads,
    SharedRecordings,
    check_combinations,
    planned_states,
    render_states,
    rendered_media_types,
)
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.discovery import (
    Locator,
    select,
)
from marimo_studio._upstream.port import (
    Launch,
    PrivateCopy,
    SelectionError,
    UpstreamHost,
)
from marimo_studio._upstream.process_per_reader import RuntimePool
from marimo_studio._upstream.sources import Input, inspect_sources, open_source
from marimo_studio._upstream.unsaved import unsaved_hosts
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._views.plan import load_plan, plan_path
from marimo_studio._workspace.config import (
    discover_studio_definition,
    discover_views,
    load_studio,
    lone_notebook,
)
from marimo_studio._workspace.locations import STUDIO_NAME, studio_command
from marimo_studio._workspace.metadata import lacks_listed_package
from marimo_studio._workspace.models import StudioDefinition, StudioWorkspace
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio._workspace.view_owners import (
    PresentViewOwner,
    require_view_generations,
)
from marimo_studio._workspace_api.authoring import Authoring
from marimo_studio._workspace_api.development import Development
from marimo_studio._workspace_api.errors import StaleWorkspace
from marimo_studio._workspace_api.port import Views
from marimo_studio._workspace_api.records import snippet_records
from marimo_studio._workspace_api.watcher import Watcher
from marimo_studio.errors import (
    ConfigurationError,
    ExportError,
    NotebookUnsavedError,
    ProtocolError,
)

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


Lacking: TypeAlias = Literal["results", "runtime"]
"""What pages miss when they read a running notebook as it is: `results` when
it has none, and `runtime` when no cell ran in a live runtime, so pages show
saved cell outputs while values, renders, and controls cannot work."""


Report: TypeAlias = Callable[[str, str, str | None], None]
"""Hears a warning about a notebook that runs: its code, its message, and the
source it is about."""


@dataclass(frozen=True)
class Assembly:
    """Studio for one workspace, served on loopback origins.

    `studio_origin` serves the Studio shell, `launch` makes a link that opens
    it once, and `views` holds a link for each view on the view's own origin as
    Studio started. `gateway` serves the host API of the default notebook's
    host at `origin`, and `record` publishes it. Both are None in a workspace
    without a default notebook, since that API relays one host.

    `attached` names each notebook as `--attach` does, by source. `opened`
    holds Studio's run of each notebook it runs. `lacking` says what pages
    miss from each notebook Studio reads and does not run. `limits` says what
    pages lack of a notebook because Studio did not start its host. `editors` opens each
    notebook in the marimo editor of a host Studio started, which shares the
    views' session. `controls` reports whether pages read and send the default
    notebook's widget state, and `alive` whether the process of its host runs.
    """

    gateway: Gateway
    record: HostRecordFile | None
    attached: Mapping[str | None, NotebookRef]
    studio_origin: str
    launch: Callable[[], str]
    views: tuple[ViewLink, ...] = ()
    opened: Mapping[str | None, OpenRun] = field(default_factory=dict)
    lacking: Mapping[str | None, Lacking] = field(default_factory=dict)
    limits: Mapping[str | None, str] = field(default_factory=dict)
    editors: Mapping[str | None, str] = field(default_factory=dict)
    controls: bool = False
    alive: Callable[[], bool] = lambda: True

    @property
    def origin(self) -> str:
        return self.gateway.origin.url

    @property
    def url(self) -> str | None:
        return None if self.record is None else self.record.record.url


@asynccontextmanager
async def compose_host(
    target: Path,
    launch: Launch,
    *,
    serve: Serve,
    attach: Mapping[str | None, NotebookRef] | None = None,
    report: Report | None = None,
) -> AsyncGenerator[Assembly]:
    """Compose Studio for the workspace `target` names, served through `serve`
    on loopback ports the operating system picks.

    Each notebook the views read is the one `attach` or the configuration names
    for its source, the one a running host serves from its file, or its file on
    a host `launch` starts. The host surface relays the default notebook's
    host, with every operation the gateway serves and every value, on an origin
    of its own. The gateway also serves each view from its current publication
    on an origin of the view's own, which opens when the view appears and closes
    when it goes, and the Studio shell and the workspace API on the Studio
    origin. Pages run the notebooks of a workspace whose runtime is `browser` in a
    worker, and Studio renders the others' results. A view without a publication
    is built first, and a view whose build inputs change is built again while
    Studio serves.

    On a host Studio started, a notebook's cells run once while Studio serves,
    unless pages run it in the browser. On a host it found, the views show the
    results the notebook has. `report` hears of a run that fails and of cells
    that do, and defaults to standard error. The context returns once every origin
    serves, and the caller writes `record`.

    Leaving the context closes the Studio origin, then each view's origin, then
    the host surface, each ending its requests before its listener stops. It
    then stops the development loop and releases the views, ends the runs,
    closes the notebooks and the hosts Studio started, and withdraws the
    record. Raises what `attach` raises, and `ProtocolError` when a source
    checkout's browser assets are older than its sources.
    """
    named = dict(attach or {})
    if (target / STUDIO_NAME).is_file():
        target = target / STUDIO_NAME
    await anyio.to_thread.run_sync(validate_browser_sources)
    definition = await anyio.to_thread.run_sync(discover_studio_definition, target)
    if definition is None:
        definition = lone_notebook(target)
    require_sources(named, definition.sources)
    async with AsyncExitStack() as stack:
        listener = token = None
        record = None
        if None in definition.sources:
            token = new_token()
            listener = stack.enter_context(
                await anyio.to_thread.run_sync(loopback_socket)
            )
            port = listener.getsockname()[1]
            record = HostRecordFile(
                records_directory(hosts_directory(launch.environment)),
                name="Marimo Studio",
                url=f"http://127.0.0.1:{port}{API_BASE}",
                token=token,
            )
            stack.callback(record.remove)
        notebooks = _Attached(named, launch, report=report or _to_stderr)
        served = await _serve_workspace(
            stack,
            definition,
            notebooks,
            serve=serve,
            token=token,
            host=listener,
            framed_by=None,
        )
        opened = notebooks.ordered(definition)
        default = opened.get(None)
        yield Assembly(
            served.gateway,
            record,
            {
                name: attachment.reference
                for name, attachment in opened.items()
                if attachment.reference is not None
            },
            served.shell.origin.url,
            served.shell.launch_link,
            served.views,
            notebooks.ran,
            await notebooks.lacking(),
            {
                name: limits
                for name in opened
                if (limits := notebooks.limits(definition, name)) is not None
            },
            {
                name: attachment.editor
                for name, attachment in opened.items()
                if attachment.editor is not None
            },
            controls=default is not None
            and {operations.WIDGET_READ, operations.WIDGET_SEND} <= default.extended,
            alive=(lambda: True) if default is None else default.alive,
        )


@dataclass(frozen=True)
class Attached:
    """Studio for the workspace of one notebook of the marimo host it runs in.

    `launch` issues a link that opens the Studio shell: at a loopback name,
    establishing the Studio session once, or, when `mounted` serves the shell
    and the views on the origin of marimo's editor, relative to a URL directly
    below that server's `/_studio/` path."""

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
) -> AsyncGenerator[Attached]:
    """Compose Studio for the workspace notebook file `notebook` belongs to, in
    front of `upstream`, a connection to the running marimo host Studio runs
    in, whose editor page frames the Studio shell. `framed_by` is the editor's
    loopback port, and Studio serves the shell and each view on a loopback
    origin of its own, or an `EditorOrigin`, and Studio serves them there.

    Studio serves the views and the shell as `compose_host` serves them, with
    no host surface and no Notebook pane, since the shell runs beside marimo's
    editor. On loopback origins, the shell's pages and the views' pages name the
    editor's origin among their frame ancestors. On the editor's origin, they
    carry no framing rule of their own, so they show wherever the editor shows.

    Studio starts and runs nothing here. The author's editor starts the
    notebook's runtime and runs its cells, and the views show the results it
    has. Another notebook of the workspace is read once a running host serves
    it.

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
        # marimo lists the path it was given, which can pass through a link.
        notebook = await anyio.to_thread.run_sync(notebook.resolve)
        await anyio.to_thread.run_sync(validate_browser_sources)
        notebook_id = await upstream.resolve(notebook)
        if notebook_id is None:
            raise ConfigurationError(f"marimo does not serve {notebook}")
        definition = await anyio.to_thread.run_sync(
            discover_studio_definition, notebook
        )
        own = await stack.enter_async_context(
            attach_host(upstream, notebook_id, lens=True)
        )
        definition = definition or lone_notebook(notebook)
        served = await _serve_workspace(
            stack,
            definition,
            _Attached(
                {},
                Launch(()),
                here=(notebook, own),
                report=_to_stderr,
            ),
            serve=serve,
            token=None,
            host=None,
            framed_by=framed_by,
        )
        mounted = served.mounted
        yield (
            Attached(served.shell.launch_link)
            if mounted is None
            else Attached(lambda _at: mounted.launch(), mounted)
        )


class _Attached:
    """The notebooks of an open workspace, each held by its source.

    `attach` names a running notebook for a source. `launch` starts a host for
    a file none serves, and each call takes the hosts the workspace names now.
    `here`, in marimo's editor, is its notebook and the attachment to it, and
    Studio then starts and runs nothing. `opened` fills as notebooks open, and
    `ran` with the runs Studio starts as it opens them.
    """

    def __init__(
        self,
        attach: Mapping[str | None, NotebookRef],
        launch: Launch,
        *,
        report: Report,
        here: tuple[Path, Attachment] | None = None,
    ) -> None:
        self._attach = dict(attach)
        self._launch = launch
        self._report = report
        self._here = here
        self._places: dict[str | None, object] = {}
        self.opened: dict[str | None, Attachment] = {}
        self.ran: dict[str | None, OpenRun] = {}

    @asynccontextmanager
    async def open(
        self, studio: StudioDefinition, name: str | None
    ) -> AsyncGenerator[Attachment]:
        """Attach to the notebook of source `name`, and run its cells on a host
        Studio starts for it."""
        source = studio.sources[name]
        self._places[name] = self._place(studio, name)
        if self._here is not None and source.notebook == self._here[0]:
            self.opened[name] = self._here[1]
            yield self._here[1]
            return
        reference = self._attach.get(name) or source.reference
        if reference is None:
            raise _unnamed_notebook(name)
        opening = attach_to if self._here is None else attach_running
        async with AsyncExitStack() as stack:
            attachment = await stack.enter_async_context(
                opening(
                    reference,
                    replace(self._launch, hosts=studio.hosts),
                    file=source.notebook,
                    source=name,
                    lens=name is None,
                )
            )
            if attachment is None:
                raise ConfigurationError(
                    f"No running marimo serves {reference}. Open it in marimo."
                )
            assert attachment.notebook is not None
            if attachment.started and not studio.runs_in_browser(name):
                opened = OpenRun(attachment.host, attachment.notebook)
                tasks = await stack.enter_async_context(anyio.create_task_group())
                stack.callback(tasks.cancel_scope.cancel)
                tasks.start_soon(self._run, name, opened, attachment, source.notebook)
                self.ran[name] = opened
            self.opened[name] = attachment
            yield attachment

    async def _run(
        self,
        name: str | None,
        opened: OpenRun,
        attachment: Attachment,
        notebook: Path | None,
    ) -> None:
        """Run the notebook of source `name`, and say in one line that cells of
        it failed."""
        await _open(opened, self._report, name)
        if isinstance(opened.outcome, Failed):
            return
        try:
            assert attachment.notebook is not None
            failed = (await attachment.host.notebook(attachment.notebook)).failed
        except HostError:
            return
        if not failed:
            return
        message = f"Some cells failed to execute. {failed[0]}"
        if not self._launch.sandboxed and await anyio.to_thread.run_sync(
            lacks_listed_package, notebook, failed[0].error
        ):
            message += (
                ". The notebook's script header lists packages. Open it again with "
                "--sandbox to install them"
            )
        self._report("cell-execution-error", f"{message.rstrip('.')}.", name)

    def locator(self, studio: StudioDefinition) -> Locator:
        """The hosts of this machine and those `studio` names."""
        return Locator.of(replace(self._launch, hosts=studio.hosts))

    def name(self, source: str, reference: NotebookRef) -> None:
        """Read running notebook `reference` for a source added meanwhile."""
        self._attach[source] = reference

    def limits(self, studio: StudioDefinition, name: str | None) -> str | None:
        """What pages lack of the notebook of source `name` because Studio did
        not start its host, and what the author can do."""
        held = self.opened.get(name)
        if held is None or held.limits is None:
            return None
        server = None if held.reference is None else held.reference.host
        if server is not None:
            return (
                f"{held.limits}, because the notebook runs on server {server}. To "
                "use them, open Studio in marimo's editor there."
            )
        if held.studio is None:
            return f"{held.limits}."
        if held.studio:
            return (
                f"{held.limits}, because another Studio started this marimo. To use "
                "them, work in that Studio's window."
            )
        reason = f"{held.limits}, because this marimo was started outside Studio."
        source = studio.sources.get(name)
        if source is None or source.notebook is None:
            return reason
        return f"{reason} To use them, stop it and reopen Studio."

    def inputs(
        self, studio: StudioDefinition, views: Mapping[str, CatalogProject]
    ) -> list[Input]:
        """The notebooks of `studio` as the shell inspects them."""
        inputs: list[Input] = []
        for item in _inputs(studio, views, self._attach):
            held = self.opened.get(item.name)
            if held is not None and held.notebook is not None and held.connected:
                item = replace(
                    item,
                    reference=held.reference or item.reference,
                    active=(held.host, held.notebook),
                )
            ran = self.ran.get(item.name)
            inputs.append(
                replace(
                    item,
                    running=ran is not None and ran.outcome is None,
                    limits=self.limits(studio, item.name),
                    here=self._here is not None and held is self._here[1],
                )
            )
        return inputs

    def at_once(
        self, definition: StudioDefinition, read: Collection[str | None]
    ) -> list[str | None]:
        """The sources to open before pages ask, of those pages `read`: each
        one, or in marimo's editor the notebook it shows."""
        if self._here is None:
            return sorted(read, key=lambda name: name or "")
        file = self._here[0]
        return [
            name
            for name, source in definition.sources.items()
            if source.notebook == file
        ]

    def _place(self, studio: StudioDefinition, name: str | None) -> object:
        """The notebook of source `name`, and the address of its host when the
        configuration gives one."""
        source = studio.sources.get(name)
        if source is None:
            return None
        reference = self._attach.get(name) or source.reference
        host = reference.host if isinstance(reference, NotebookRef) else None
        address = None if host is None else studio.hosts.get(host)
        return source.reference, None if address is None else address.url

    def check(self, studio: StudioDefinition, name: str | None) -> None:
        """Refuse a source that names another notebook than the one it opened
        with, or another address of its host, which needs a new start."""
        if self._place(studio, name) != self._places[name]:
            raise ConfigurationError(
                f"The configuration of {_named(name)} changed. Reopen the workspace."
            )

    def ordered(self, definition: StudioDefinition) -> dict[str | None, Attachment]:
        """The open notebooks in the order the configuration names them."""
        return {
            name: self.opened[name]
            for name in definition.sources
            if name in self.opened
        }

    async def lacking(self) -> dict[str | None, Lacking]:
        """What pages miss from each notebook that is open and not run here."""
        found: dict[str | None, Lacking] = {}
        for name, attachment in self.opened.items():
            if name in self.ran or attachment.started:
                continue
            if (missing := await _lacking(attachment)) is not None:
                found[name] = missing
        return found


def _unnamed_notebook(source: str | None) -> ConfigurationError:
    named = "" if source is None else f"{source}="
    return ConfigurationError(
        f"{source or 'The workspace'} names no notebook file. Pass --attach "
        f"{named}NOTEBOOK_ID, with an ID that `marimo pair list` prints."
    )


def _from_file(
    studio: StudioDefinition, name: str | None, attach: Collection[str | None]
) -> str:
    """How to have Studio take source `name` from its file instead of a running
    notebook, which `attach` names on the command line or the configuration
    does."""
    file = studio.config_path.name
    table = [
        *([] if studio.config_source == "studio" else ["tool.marimo-studio"]),
        *([] if name is None else [f"sources.{name}"]),
    ]
    place = f"[{'.'.join(table)}] of {file}" if table else file
    named = "--attach" if name is None else f"its --attach {name}="
    if studio.sources[name].notebook is not None:
        return f"Leave out {named}"
    if name in attach:
        return f"Set notebook in {place} and leave out {named}"
    return f"Replace attach with notebook in {place}"


def require_sources(
    attach: Mapping[str | None, NotebookRef], sources: Collection[str | None]
) -> None:
    """Refuse a running notebook for a source the workspace does not have."""
    for name in attach:
        if name in sources:
            continue
        names = ", ".join(sorted(item for item in sources if item is not None))
        raise ConfigurationError(
            f"--attach needs the name of the notebook it stands for, such as "
            f"{names.partition(',')[0]}=NOTEBOOK_ID. The workspace names: "
            f"{names}."
            if name is None
            else f"--attach names {name!r}, and the workspace has no notebook of "
            "that name."
        )


@asynccontextmanager
async def _notebooks(
    open_source: Callable[[str | None], AbstractAsyncContextManager[Attachment]],
    views: Views,
    *,
    idle: float,
    eager: Collection[str | None] = (),
    hold: Collection[str | None] = (),
    absent: Collection[str | None] = (),
    recorded: Mapping[str, Mapping[str | None, RecordedReads]] | None = None,
    check: Callable[[str | None], None] = lambda _: None,
) -> AsyncGenerator[Notebooks]:
    """The notebooks a workspace's pages read, and the renders that read them.

    Each opens on first use, or at once when `eager` holds its source, and
    survives navigation between pages until it is `idle`. Entering waits for
    those in `hold`, which stay open, and raises what opening one raised.
    A source in `absent` runs in each page and has no host. `recorded` holds
    what renders read from recorded sources, by view. `check` refuses a
    source before each use.
    """
    async with (
        RuntimePool(
            lambda key: open_source(key or None),
            limit=sys.maxsize,
            idle=idle,
            alive=lambda attachment: attachment.connected,
        ) as pool,
        AsyncExitStack() as stack,
    ):
        for source in (*eager, *hold):
            await pool.start(source or "")
        for source in hold:
            await stack.enter_async_context(pool.claim(source or ""))

        @asynccontextmanager
        async def claim(source: str | None) -> AsyncGenerator[Attachment]:
            try:
                async with pool.claim(source or "") as attachment:
                    check(source)
                    yield attachment
            except HostUnauthorizedError as error:
                # A page reconnects through this one, and gives up on a conflict.
                raise Unauthorized(str(error)) from error
            except ConfigurationError as error:
                raise Conflict(str(error)) from error

        @asynccontextmanager
        async def rendering(source: str | None) -> AsyncGenerator[RenderSource | None]:
            if source in absent:
                yield None
                return
            async with claim(source) as attachment:
                yield attachment.rendering

        async with Renders(views, rendering, recorded=recorded) as renders:
            yield Notebooks(claim, renders)


@dataclass(frozen=True)
class _Served:
    """What Studio serves for one workspace: the gateway, the Studio shell,
    and the link of each view as Studio started."""

    gateway: Gateway
    shell: Studio
    views: tuple[ViewLink, ...]
    mounted: Mounted | None = None


async def _serve_workspace(
    stack: AsyncExitStack,
    definition: StudioDefinition,
    attached: _Attached,
    *,
    serve: Serve,
    token: str | None,
    host: socket.socket | None,
    framed_by: int | EditorOrigin | None,
) -> _Served:
    """Serve the workspace `definition` configures until `stack` closes.

    Studio serves its views, each on an origin of its own, and the Studio
    shell, and holds the notebooks `attached` opens at once. `host`, when
    given, serves the gateway's host surface. `framed_by`, when given, is the
    loopback port of marimo's editor page, which frames the shell, or an
    `EditorOrigin`, which the shell and the views then share.
    """
    shared = framed_by if isinstance(framed_by, EditorOrigin) else None
    editor_port = framed_by if isinstance(framed_by, int) else None
    studio_socket = None
    if shared is None:
        studio_socket = stack.enter_context(
            await anyio.to_thread.run_sync(loopback_socket)
        )
    studio_port = None if studio_socket is None else studio_socket.getsockname()[1]
    development = Development(definition.path, watching=Watcher)
    views = await anyio.to_thread.run_sync(discover_views, definition.locations)
    browser = await anyio.to_thread.run_sync(_in_browser, definition)
    in_browser: set[str | None] = set() if browser is None else {*browser.notebooks}
    read = {name for view in views.values() for name in view.sources} - in_browser
    if None in definition.sources:
        read.add(None)
    notebooks = await stack.enter_async_context(
        _notebooks(
            # A source added while Studio serves is in the loop's workspace.
            lambda name: attached.open(development.studio or definition, name),
            development,
            idle=math.inf,
            hold=attached.at_once(definition, read),
            absent=in_browser,
            check=lambda name: attached.check(development.studio or definition, name),
        )
    )
    default = attached.opened.get(None)
    if framed_by is None and default is not None:
        development.editor = default.editor
    await stack.enter_async_context(development)
    site = ViewSite(
        None if default is None else default.notebook,
        development,
        browser_assets_path(),
        framing=tuple(port for port in (studio_port, editor_port) if port is not None),
        renders=notebooks.renders,
        browser=browser,
        claim=notebooks.claim,
        navigation=lambda: _navigation(development.studio),
    )
    gateway = _gateway(default, token, host, site)
    if host is None:
        stack.push_async_callback(gateway.aclose)
    else:
        await _served(stack, serve, gateway, host)
    authoring = Authoring(development, require_saved)

    async def configured() -> StudioDefinition:
        """The workspace as its configuration is now. A file with a mistake in
        it leaves the workspace as it last loaded."""
        if development.studio is not None:
            return development.studio
        try:
            current = await anyio.to_thread.run_sync(
                discover_studio_definition, definition.path
            )
        except ConfigurationError:
            current = None
        return current or definition

    async def inspect() -> workspace.SourceList:
        studio = await configured()
        views = {} if development.studio is None else development.studio.views
        return await inspect_sources(
            attached.inputs(studio, views),
            attached.locator(studio),
            definition.root.resolve(),
            snippets=await anyio.to_thread.run_sync(snippet_records, views),
        )

    async def add(request: workspace.AddSourceRequest, etag: str) -> None:
        refused = None
        try:
            reference = NotebookRef.parse(request.attach)
            locator = attached.locator(await configured())
            listed = await locator.listing([reference])
            refused = reference.host and listed.refusal(reference.host)
            chosen = select(listed, reference)
        except (ValueError, SelectionError) as error:
            raise Conflict(
                refused or "This notebook stopped running. Refresh the list."
            ) from error
        assert chosen is not None
        with anyio.CancelScope(shield=True):
            await authoring.add_notebook(
                request.name,
                chosen.path if reference.host is None else reference,
                etag,
            )
            attached.name(request.name, reference)

    async def show(
        request: workspace.OpenSourceRequest, etag: str
    ) -> workspace.OpenedSource:
        current = authoring.read_workspace()
        if current.etag != etag:
            raise StaleWorkspace("The workspace changed.", current)
        studio = await configured()
        for source in attached.inputs(studio, {}):
            if source.name == request.name:
                return workspace.OpenedSource(
                    url=await open_source(source, attached.locator(studio))
                )
        raise Conflict(f"The workspace has no notebook named {request.name}.")

    def studio(launch: Callable[[str, str], Awaitable[str | None]]) -> Studio:
        return Studio(
            authoring,
            port=studio_port,
            assets=Assets(browser_assets_path()),
            launch=launch,
            ping=PING_INTERVAL,
            sources=Sources(inspect, add, show),
            framed_by=editor_port,
        )

    if studio_socket is None:
        assert shared is not None
        mounted = gateway.mounted(headers=shared.headers)
        shell = studio(mounted.view_link)
        mounted.shell = shell
        stack.push_async_callback(shell.aclose)
        return _Served(gateway, shell, (), mounted)
    listeners = await stack.enter_async_context(
        ViewListeners(gateway, authoring, serve)
    )
    links: list[ViewLink] = []
    for view in development.views():
        origin = await listeners.serving(view.name)
        if origin is not None:
            links.append(ViewLink(view.name, origin.origin.url, origin.launch_link()))
    shell = studio(listeners.launch)
    await _served(stack, serve, shell, studio_socket)
    return _Served(gateway, shell, tuple(links))


def _navigation(studio: StudioWorkspace | None) -> Navigation | None:
    """The bar on the pages of a workspace with a title."""
    if studio is None or studio.title is None:
        return None
    return Navigation(
        studio.title, {name: view.title for name, view in studio.views.items()}
    )


async def _served(
    stack: AsyncExitStack, serve: Serve, app: Gateway | Studio, sock: socket.socket
) -> None:
    """Serve `app` on `sock` until `stack` closes, which ends the app's
    requests before its listener stops."""
    await stack.enter_async_context(serve(app, sock))
    stack.push_async_callback(app.aclose)


def _in_browser(definition: StudioDefinition) -> InBrowser | None:
    """The notebooks each page runs in workers of its own, and the marimo wheel
    they run with, when the workspace's runtime is `browser`."""
    notebooks = {
        name: source.notebook
        for name, source in definition.sources.items()
        if source.notebook is not None and definition.runs_in_browser(name)
    }
    if not notebooks:
        return None
    return InBrowser(notebooks, BrowserWheel.read(browser_assets_path()))


async def _run_to_record(attachment: Attachment, name: str) -> None:
    """Run the cells of notebook `name`, which Studio started to record."""
    assert attachment.notebook is not None
    outcome = await OpenRun(attachment.host, attachment.notebook).run()
    if isinstance(outcome, Failed):
        raise ExportError(f"Studio could not run {name}: {outcome.message}")


async def _lacking(attachment: Attachment) -> Lacking | None:
    assert attachment.notebook is not None
    snapshot = await attachment.host.notebook(attachment.notebook)
    if not snapshot.has_results:
        return "results"
    return None if snapshot.has_live_results else "runtime"


async def _check_running(
    attachment: Attachment, view: str, *, renders: bool, hint: str
) -> None:
    """Raise `ExportError` unless the running notebook is idle with the results
    `view` shows. A render reads values, which need a live runtime. The host is
    asked, since a view's own stream leaves scratch runs out."""
    assert attachment.notebook is not None
    snapshot = await attachment.host.notebook(attachment.notebook)
    if not snapshot.has_results:
        raise ExportError("The running notebook has no results to record", hint=hint)
    if snapshot.busy:
        raise ExportError("The running notebook has unfinished work", hint=hint)
    if renders and not snapshot.has_live_results:
        raise ExportError(
            f"The running notebook has no live runtime to render {view} from",
            hint=hint,
        )


def create_notebook_runner(
    launch: Launch,
    workspace: Path,
    *,
    attach: Mapping[str | None, NotebookRef] | None = None,
    as_it_runs: Callable[[str | None], None] = lambda _source: None,
) -> LiveNotebookRunner:
    """The runner that reads a notebook's results on a marimo host.

    A running host's notebook whose cells ran in its live runtime is read as
    it is, and Studio runs nothing there. `attach`, or the configuration at
    `workspace`, names that notebook by source, and one without such results is
    refused. A source without a file
    needs one. Otherwise, the cells run once on a host `launch` starts: on a
    private copy of the folder beside a running host, whose files are its own,
    and otherwise in place, where the notebook's relative paths and project
    are. No client discovers a host started here, so checks of one notebook
    never meet. `as_it_runs` hears of each source read from a running host,
    where `launch` starts nothing.
    """

    @asynccontextmanager
    async def connect(
        notebook: Path | None, source: str | None
    ) -> AsyncGenerator[Opened]:
        studio = await anyio.to_thread.run_sync(discover_studio_definition, workspace)
        configured = None if studio is None else studio.sources.get(source)
        reaching = replace(launch, hosts={} if studio is None else studio.hosts)
        reference = (attach or {}).get(source) or (
            None if configured is None else configured.attach
        )
        found = reference or notebook
        if found is None:
            raise _unnamed_notebook(source)
        async with AsyncExitStack() as stack:
            running = await stack.enter_async_context(
                attach_running(found, reaching, file=notebook, source=source)
            )
            if running is not None:
                assert running.notebook is not None
                if await _lacking(running) is None:
                    as_it_runs(source)
                    yield Opened(running.host, running.notebook, running.reader)
                    return
                if reference is not None:
                    raise ConfigurationError(
                        "No cell has run in the running notebook's live runtime. "
                        "Run its cells in marimo, or leave out --attach to run "
                        "them on a private copy."
                        if notebook is not None
                        else "No cell has run in the running notebook's live runtime. "
                        "Run its cells in marimo."
                    )
            assert notebook is not None
            hidden = await stack.enter_async_context(_undiscovered(launch))
            # marimo ignores XDG_STATE_HOME on Windows, where a copy's path
            # keeps other clients from finding the host by the notebook's file.
            private = running is not None or os.name != "posix"
            started = await stack.enter_async_context(
                attach_to(notebook, hidden, private=PrivateCopy() if private else None)
            )
            assert started.notebook is not None
            yield Opened(
                started.host,
                started.notebook,
                started.reader,
                run=partial(_run, OpenRun(started.host, started.notebook)),
                unsandboxed=not launch.sandboxed,
            )

    return HostNotebookRunner(connect)


@asynccontextmanager
async def _undiscovered(launch: Launch) -> AsyncGenerator[Launch]:
    """`launch` for hosts whose records go to a private state directory, so
    that clients that discover hosts never reach them."""
    environment = os.environ if launch.environment is None else launch.environment
    async with _temporary("marimo-studio-state-") as state:
        yield replace(launch, environment={**environment, "XDG_STATE_HOME": str(state)})


@asynccontextmanager
async def _temporary(prefix: str) -> AsyncGenerator[Path]:
    """A private folder that leaving the context removes."""
    folder, cancelled = await settle_ownership(
        asyncio.to_thread(tempfile.mkdtemp, prefix=prefix)
    )
    try:
        propagate_cancellation(cancelled)
        yield Path(os.fsdecode(folder))
    finally:
        await _finish_cleanup(partial(shutil.rmtree, folder, ignore_errors=True))


async def _run(opened: OpenRun) -> None:
    outcome = await opened.run()
    if isinstance(outcome, Failed):
        raise ProtocolError(_not_run(outcome))


def _gateway(
    attachment: Attachment | None,
    token: str | None,
    host: socket.socket | None,
    site: ViewSite | None,
) -> Gateway:
    """The gateway of a workspace, with a host surface on `host` when it is
    given, in front of the default notebook's `attachment`."""
    if attachment is None or token is None or host is None:
        return Gateway(None, site=site)
    return Gateway(
        attachment.host,
        offered=attachment.offered,
        capabilities=attachment.capabilities,
        grant=Grant(serves(attachment.extended), Values(any_selector=True)),
        token=token,
        port=host.getsockname()[1],
        site=site,
    )


async def _open(opened: OpenRun, report: Report, source: str | None) -> None:
    outcome = await opened.run()
    if isinstance(outcome, Failed):
        report("notebook-not-run", _not_run(outcome), source)


def _not_run(failed: Failed) -> str:
    return f"Studio could not run the notebook's cells: {failed.message}"


def _to_stderr(_code: str, message: str, source: str | None) -> None:
    sys.stderr.write(f"{message}\n" if source is None else f"{source}: {message}\n")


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


def public_origin(url: str) -> str:
    """The origin readers open the views at. Raises `ValueError` unless `url`
    is an `http` or `https` origin."""
    return Public.of(url, None).url


@asynccontextmanager
async def compose_readers(
    target: Path,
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
    attach: Mapping[str | None, NotebookRef] | None = None,
    report: Report | None = None,
) -> AsyncGenerator[ReaderAssembly]:
    """Serve the views of the workspace `target` names to readers, each on
    marimo hosts of their own, at `host` and `port`.

    Each view is served from its production publication, built first when
    it has none that is current. `launch` starts each reader's
    `marimo edit` on a private copy of a notebook's folder, and its cells
    run once. At most `limit` readers hold hosts, and hosts idle
    for `idle` seconds are reclaimed. Where the filesystem cannot clone the
    folder's files, a copy may hold at most `copy_limit` bytes. Readers
    open the views at `origin`, which defaults to the address Studio listens
    on, below the path prefix `base` a proxy keeps. `password`, when given,
    is what readers enter once. `report` receives the message when a
    reader's cells fail to run, and defaults to standard error.

    Every reader shares the results of a source with `recorded` delivery,
    which Studio records before it listens: a file on a private copy, and a
    running notebook that `attach` names in the state it has.

    Leaving the context stops the gateway, stops every reader's host and
    removes its copy, then closes the socket and releases the views.

    Raises `ConfigurationError` for a notebook whose views run in the
    browser, for a source that would copy a running notebook, for an origin
    that is not one, and when Studio listens on every interface without an
    origin, `ExportError` when a recording fails, `FolderTooLargeError` for a
    folder above `copy_limit` without clones, `ProtocolError` when a source
    checkout's browser assets are older than its sources, and the build's
    error when a view fails to build.
    """
    private = PrivateCopy(copy_limit, share_cache=False)
    wildcard = host in {"0.0.0.0", "::", ""}
    if origin is None and wildcard:
        raise ConfigurationError(
            "Studio listens on every interface. Pass --proxy with the "
            "address readers open, such as https://notebooks.example.com."
        )
    await anyio.to_thread.run_sync(validate_browser_sources)
    studio = await anyio.to_thread.run_sync(load_studio, target)
    if studio.runtime == "browser":
        raise ConfigurationError(
            f'{studio.config_path.name} sets runtime = "browser", so its views run in '
            "each reader's browser. Export them with "
            f"`{studio_command('export', target, '-o', 'dist')}` and serve the "
            "folder from a static file server."
        )
    references = _references(studio, studio.views, attach or {})
    launch = replace(launch, hosts=studio.hosts)
    copied: dict[str | None, Path] = {}
    for name, reference in references.items():
        if isinstance(reference, Path):
            copied[name] = reference
        elif studio.sources[name].delivery == "private":
            table = "" if name is None else f" in [sources.{name}]"
            raise ConfigurationError(
                f"Each reader gets a private copy of {_named(name)}, which needs its "
                f"file. {_from_file(studio, name, attach or {})}, or set "
                f'delivery = "recorded"{table} so readers share the results the '
                "running notebook has."
            )
    recorded = {
        name: reference
        for name, reference in references.items()
        if studio.sources[name].delivery == "recorded"
    }
    fresh = partial(_from_file, studio, attach=attach or {})
    plans = await _recording_plans(studio, studio.views, recorded, fresh)
    for path in copied.values():
        await check_launch(path, launch, private)
    async with AsyncExitStack() as stack:
        running = await _attach_running(stack, studio, references, launch)
        leases = await _production_views(stack, studio, studio.views)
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
        start = partial(
            _reader_attachment,
            launch=hidden,
            private=private,
            report=report or _to_stderr,
        )
        recordings = None
        if recorded:
            recordings = await _record_shared(
                studio,
                leases,
                plans,
                await stack.enter_async_context(
                    _temporary("marimo-studio-recordings-")
                ),
                await stack.enter_async_context(_temporary("marimo-studio-captures-")),
                partial(_recording_source, references, running, hidden, private),
                fresh,
                report or _to_stderr,
            )
        live = [set(view.sources) - recorded.keys() for view in studio.views.values()]
        readers = await stack.enter_async_context(
            RuntimePool(
                lambda _: _notebooks(
                    lambda name: start(copied[name], source=name),
                    views,
                    idle=idle,
                    # Every page reads these, so a reader's first page starts them.
                    eager=set.intersection(*live),
                    recorded=None if recordings is None else recordings.reads,
                ),
                limit=limit,
                idle=idle,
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
            recordings=recordings,
            navigation=lambda: _navigation(studio),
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
async def _reader_attachment(
    notebook: Path,
    *,
    launch: Launch,
    private: PrivateCopy,
    report: Report,
    source: str | None,
) -> AsyncGenerator[Attachment]:
    """Start the reader's host and run its notebook."""
    async with (
        attach_to(notebook, launch, private=private) as attachment,
        anyio.create_task_group() as tasks,
    ):
        assert attachment.notebook is not None
        opened = OpenRun(attachment.host, attachment.notebook)
        tasks.start_soon(_open, opened, report, source)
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


def require_saved(notebook: Path) -> None:
    """Raise `NotebookUnsavedError` when a running marimo host serves
    `notebook` and still holds unsaved changes once marimo has had a few
    seconds to save them. Call it from a thread without an event loop."""
    hosts = anyio.run(unsaved_hosts, notebook)
    if hosts:
        raise NotebookUnsavedError(notebook, hosts)


async def starts_notebook(
    target: Path,
    launch: Launch,
    attach: Mapping[str | None, NotebookRef],
    *,
    private: bool = False,
) -> bool:
    """Whether a command starts marimo for the default notebook of the
    workspace `target` names. A `private` run starts one beside a marimo that
    has the notebook open, and none for a notebook that runs in the page."""
    definition = await anyio.to_thread.run_sync(discover_studio_definition, target)
    if definition is None:
        definition = lone_notebook(target)
    source = definition.sources.get(None)
    reference = attach.get(None) or (None if source is None else source.reference)
    if not isinstance(reference, Path):
        return False
    if private:
        return not definition.runs_in_browser(None)
    try:
        async with Locator.of(launch).locate(reference) as found:
            return found is None
    except SelectionError:
        return False


async def notebook_results(
    target: Path, attach: Mapping[str | None, NotebookRef]
) -> workspace.SourceList:
    """What the notebooks of the workspace `target` names show now. It reads
    running hosts and runs nothing."""
    definition = await anyio.to_thread.run_sync(discover_studio_definition, target)
    if definition is None:
        definition = lone_notebook(target)
    require_sources(attach, definition.sources)
    views = await anyio.to_thread.run_sync(discover_views, definition.locations)
    return await inspect_sources(
        _inputs(definition, views, attach),
        Locator(hosts=definition.hosts),
        definition.root.resolve(),
        snippets=await anyio.to_thread.run_sync(snippet_records, views),
    )


def _inputs(
    studio: StudioDefinition,
    views: Mapping[str, CatalogProject],
    attach: Mapping[str | None, NotebookRef],
) -> list[Input]:
    return [
        Input(
            name,
            attach.get(name) or source.reference,
            source.notebook,
            tuple(view for view, project in views.items() if name in project.sources),
        )
        for name, source in studio.sources.items()
    ]


def _references(
    studio: StudioWorkspace,
    views: Collection[str],
    attach: Mapping[str | None, NotebookRef],
) -> dict[str | None, Path | NotebookRef]:
    """The notebook each source `views` read comes from: the running one
    `attach` names, or its file. A source that runs in the page has none."""
    require_sources(attach, studio.sources)
    for name in attach:
        if studio.runs_in_browser(name):
            raise ExportError(
                f'{studio.config_path.name} sets runtime = "browser", so pages run the '
                f"saved file of {_named(name)} and show no running one's results",
                hint="Export without --attach.",
            )
    references: dict[str | None, Path | NotebookRef] = {}
    for view in views:
        for name in studio.view(view).sources:
            if studio.runs_in_browser(name):
                continue
            reference = attach.get(name) or studio.sources[name].reference
            if reference is None:
                raise _unnamed_notebook(name)
            references[name] = reference
    return references


def _named(source: str | None) -> str:
    return "the notebook" if source is None else f"notebook {source!r}"


async def _production_views(
    stack: AsyncExitStack,
    studio: StudioWorkspace,
    views: Collection[str],
    progress: Callable[[StaticExportProgress], None] = lambda _event: None,
) -> dict[str, ArtifactLease]:
    """The production publication of each of `views`, built when it has none
    that is current."""
    leases: dict[str, ArtifactLease] = {}
    for name in views:
        step = partial(
            StaticExportProgress.from_step, view=name, host=static_host(studio, name)
        )
        progress(step("build_started"))
        lease = await run_provider_operation(
            partial(build_view_project_sync, studio.view(name), profile="production"),
            discard=lambda built: built.close(),
        )
        stack.push_async_callback(_finish_cleanup, lease.close)
        leases[name] = lease
        progress(step("build_finished", message=lease.artifact.artifact_revision))
    return leases


async def _recording_plans(
    studio: StudioWorkspace,
    views: Collection[str],
    references: Mapping[str | None, Path | NotebookRef],
    fresh: Fresh,
) -> Plans:
    """The recording plan each of `views` has for each of its sources
    `references` holds. Raises `ExportError` for one that sets the controls of a running
    notebook, which its author may be using."""
    plans: dict[str, dict[str | None, RecordingPlan]] = {}
    for view in map(studio.view, views):
        plans[view.name] = {}
        for name in view.sources:
            if name not in references:
                continue
            plan = await anyio.to_thread.run_sync(
                partial(load_plan, view.root, source=name)
            )
            plans[view.name][name] = plan or RecordingPlan()
            if isinstance(references[name], NotebookRef) and _controls(
                plans[view.name][name]
            ):
                raise ExportError(
                    f"{plan_path(name)} of {view.name} records states that set "
                    "controls, which would move the controls of the running notebook",
                    hint=f"Remove its states. {fresh(name)} to run the notebook "
                    "fresh on a private copy.",
                )
    return plans


def _controls(plan: RecordingPlan) -> frozenset[str]:
    states = () if plan.states is None else plan.states.states.values()
    return frozenset(name for state in states for name in state)


async def _attach_running(
    stack: AsyncExitStack,
    studio: StudioWorkspace,
    references: Mapping[str | None, Path | NotebookRef],
    launch: Launch,
) -> dict[str | None, Attachment]:
    """Attach `stack` to each running notebook `references` names, before
    anything slower starts."""
    return {
        name: await stack.enter_async_context(
            attach_to(
                reference, launch, file=studio.sources[name].notebook, source=name
            )
        )
        for name, reference in references.items()
        if isinstance(reference, NotebookRef)
    }


async def _recording_source(
    references: Mapping[str | None, Path | NotebookRef],
    running: Mapping[str | None, Attachment],
    copies: Launch,
    private: PrivateCopy,
    stack: AsyncExitStack,
    name: str | None,
) -> Attachment:
    """The notebook of source `name`, ready to record. A file runs on a private
    copy that `copies` starts and `stack` holds, and a running notebook is left
    as it is."""
    if name in running:
        return running[name]
    reference = references[name]
    assert isinstance(reference, Path)
    attachment = await stack.enter_async_context(
        attach_to(reference, copies, private=private)
    )
    await _run_to_record(attachment, reference.name)
    return attachment


Fresh: TypeAlias = Callable[[str | None], str]
"""How to have a source run from its file, by the source."""

Recorder: TypeAlias = Callable[[AsyncExitStack, str | None], Awaitable[Attachment]]
"""Attach a stack to a source's notebook, ready to record."""


def _recordings(
    stack: AsyncExitStack,
    studio: StudioWorkspace,
    leases: Mapping[str, ArtifactLease],
    open_source: Recorder,
    fresh: Fresh,
) -> OpenSource:
    """Open each notebook once, then record it for each view under the grant
    the view has for it."""
    opened: dict[str | None, Attachment] = {}

    @asynccontextmanager
    async def source(view: str, name: str | None) -> AsyncGenerator[Source]:
        artifact = leases[view].artifact
        if name not in opened:
            opened[name] = await open_source(stack, name)
        attachment = opened[name]
        hint = ""
        if not attachment.started:
            hint = f"{fresh(name)} to run it fresh on a private copy."
            await _check_running(
                attachment,
                view,
                renders=any(name in read for read in artifact.renders.values()),
                hint=hint,
            )
        assert attachment.notebook is not None and attachment.client is not None
        surface = attachment.surface(f"view:{view}", recorded_grant(artifact, name))
        yield Source(
            attachment.host,
            attachment.client,
            attachment.notebook,
            surface.access.grant,
            partial(surface.rule, attachment.host),
            surface.caller(attachment.host, attachment.notebook).shown,
            attachment.rendering,
            fresh=hint,
        )

    return source


async def export_views(
    target: Path,
    output: Path,
    launch: Launch,
    *,
    view: str | None = None,
    force: bool,
    attach: Mapping[str | None, NotebookRef] | None = None,
    progress: Callable[[StaticExportProgress], None] | None = None,
    record_timeout: float = RECORD_TIMEOUT,
    owner: PresentViewOwner | None = None,
) -> ExportResult:
    """Export view `view` of the workspace `target` names as static files in
    `output`, or every view, each in a folder of its name.

    Builds each view's production publication when it has none that is current.
    Studio runs the file of each notebook the views read on a private copy
    that `launch` starts, and records it in each state of the view's plan. A
    notebook `attach` names is recorded in the state it has, and Studio runs
    nothing there. A notebook whose runtime is `browser` runs in the page, and
    nothing runs at export. `owner` is what the caller saw of the view.

    Raises `ExportError` for a destination `destination` refuses, a run or a
    recording that fails, and a running notebook that a page runs itself or
    that a plan would change, and `ProtocolError` when a source checkout's
    browser assets are older than its sources.
    """
    report = progress or (lambda _event: None)
    await anyio.to_thread.run_sync(validate_browser_sources)
    studio = await anyio.to_thread.run_sync(load_studio, target)
    if view is not None and owner is not None:
        require_view_generations(
            studio,
            view,
            expected_catalog_generation=owner.catalog_generation,
            expected_generation=owner.view_generation,
        )
    views = tuple(studio.views) if view is None else (studio.view(view).name,)
    references = _references(studio, views, attach or {})
    launch = replace(launch, hosts=studio.hosts)
    folder = await anyio.to_thread.run_sync(
        partial(destination, output, studio, force=force)
    )
    fresh = partial(_from_file, studio, attach=attach or {})
    plans = await _recording_plans(studio, views, references, fresh)
    await anyio.to_thread.run_sync(_check_browser_notebooks, studio, views)
    async with AsyncExitStack() as stack:
        running = await _attach_running(stack, studio, references, launch)
        leases = await _production_views(stack, studio, views, report)
        return await workflow.export_views(
            workflow.Export(
                studio,
                view,
                leases,
                plans,
                {
                    name: reference
                    for name, reference in references.items()
                    if isinstance(reference, Path)
                },
            ),
            folder,
            open_source=_recordings(
                stack,
                studio,
                leases,
                partial(_recording_source, references, running, launch, PrivateCopy()),
                fresh,
            ),
            record_timeout=record_timeout,
            progress=report,
        )


def _check_browser_notebooks(studio: StudioWorkspace, views: Collection[str]) -> None:
    """Refuse a notebook that a page could not start in the reader's browser."""
    wheel: BrowserWheel | None = None
    for name in dict.fromkeys(
        name for view in views for name in studio.view(view).sources
    ):
        notebook = studio.sources[name].notebook
        if notebook is not None and studio.runs_in_browser(name):
            wheel = wheel or BrowserWheel.read(browser_assets_path())
            check_browser_requirements(notebook, wheel)


async def _record_shared(
    studio: StudioWorkspace,
    leases: Mapping[str, ArtifactLease],
    plans: Plans,
    directory: Path,
    captures: Path,
    open_source: Recorder,
    fresh: Fresh,
    report: Report,
) -> SharedRecordings:
    """Record the sources `plans` holds for each view that reads them, and
    render what reads those alone."""
    views = PublishedViews(studio, leases)
    reads: dict[str, dict[str | None, RecordedReads]] = {}
    media_types: dict[str, dict[str, str]] = {}
    for view, lease in leases.items():
        check_combinations(
            view, lease.artifact, planned_states(lease.artifact, plans[view].get)
        )
    async with AsyncExitStack() as recording:
        source_for = _recordings(recording, studio, leases, open_source, fresh)
        for view, lease in leases.items():
            root = directory / view
            for name, plan in plans[view].items():
                destination = root / source_root(name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                async with source_for(view, name) as source:
                    recorded = await record_source(
                        lease.artifact,
                        view,
                        name,
                        source,
                        destination,
                        captures=captures,
                        plan=plan,
                    )
                reads.setdefault(view, {})[name] = recorded.reads
                for item in (*recorded.failures, *recorded.warnings):
                    report(item.code, f"{view}, {_named(name)}: {item.message}", None)
            if view in reads:
                records = await render_states(
                    view, views, lease, reads[view], root, plans=plans[view].values()
                )
                media_types[view] = rendered_media_types(records)
    return SharedRecordings(directory, reads, media_types)
