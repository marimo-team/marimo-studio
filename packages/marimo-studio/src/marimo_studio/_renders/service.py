"""`Renders`: render each served view's renders while its pages follow it.

A view page's stream acquires the renders of the revision its view serves.
The first acquisition of a revision starts a **session**: it copies the
revision's render template out of its publication once, follows the
notebook's stream, and runs one `RenderLoop` per render the revision
declares. The session ends when its last page leaves, when the view stops
serving that revision, or when the gateway closes. Each record a loop
publishes reaches the feed as a `Rendered` change for that view and
revision, so the view's stream sends it to those pages alone.

Renders run the provider's `render()` in a worker thread under the provider
process budget, from a private copy of the template. The files land in
`Bundles`, which serves them by content below `RENDERS_PATH`. A render whose
inputs an earlier render of the same revision already rendered answers from
the store, so a page that reloads shows its files again without the
provider.
"""

from __future__ import annotations

import logging
import secrets
import shutil
import tempfile
from collections.abc import AsyncGenerator, Collection, Hashable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import anyio
import anyio.abc
import msgspec

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import ArtifactIntegrityError, ArtifactLease
from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._processes.cancellation import (
    current_provider_cancellation,
    run_provider_operation,
)
from marimo_studio._processes.operation import ProviderCancellation
from marimo_studio._protocol import protocol, workspace
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._renders.capture import Inputs, Reads, capture, signature
from marimo_studio._renders.loop import RenderLoop
from marimo_studio._renders.results import Results
from marimo_studio._renders.store import Bundles, StoredFile
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio._views.records import DiagnosticsError
from marimo_studio._views.renders import (
    RenderBundle,
    canonical_values,
    render_key,
    renderer_missing,
    run_render,
)
from marimo_studio._workspace.tools import notebook_tools
from marimo_studio._workspace_api.feed import Removed, Rendered
from marimo_studio._workspace_api.port import Published, Views
from marimo_studio._workspace_api.records import diagnostic_record
from marimo_studio.errors import ConfigurationError, MarimoStudioError
from marimo_studio.view_providers import JsonValue, ProjectDiagnostic
from marimo_studio.view_providers._artifact_sites import read_sites

RENDERS_PATH = "/_studio/renders/"
"""The path below a view's root that serves rendered files, as
`<bundle id>/<file path>`."""

_LOGGER = logging.getLogger(__name__)


@dataclass(eq=False)
class Session:
    """The renders of view `view` at `revision` while its pages follow them."""

    view: str
    revision: str
    artifact: ViewArtifact
    lease: ArtifactLease | None
    results: Results
    loops: dict[PurePosixPath, RenderLoop] = field(default_factory=dict)
    holders: int = 0
    scope: anyio.CancelScope = field(default_factory=anyio.CancelScope)
    template: Path | None = None

    def records(self) -> list[Rendered]:
        """The current record of each render, as the view's stream snapshot
        carries them."""
        return [
            Rendered(self.view, self.revision, loop.record)
            for loop in self.loops.values()
        ]

    def carries(self, change: object) -> bool:
        """Whether `change` is a record of this session's renders."""
        return (
            isinstance(change, Rendered)
            and change.view == self.view
            and change.revision == self.revision
        )


class Renders:
    """The renders of the views `views` serves for notebook `notebook_id` on
    `upstream`, read through `reader`. `notebook` is the notebook file,
    whose environment supplies provider tools.

    Owner: the composition, which enters it before the gateway serves and
    leaves it after the gateway closes. Leaving ends every session, stops
    renders in flight, and removes every rendered file. `acquire` after
    leaving begins yields no session.
    """

    def __init__(
        self,
        upstream: UpstreamHost,
        reader: ValueReader,
        notebook_id: protocol.NotebookId,
        views: Views,
        notebook: Path,
    ) -> None:
        self._upstream = upstream
        self._reader = reader
        self._notebook_id = notebook_id
        self._views = views
        self._notebook = notebook
        self._sessions: dict[tuple[str, str], Session] = {}
        # The last bundle each render of a view showed, by revision, so a
        # session that starts again shows it while it renders.
        self._shown: dict[tuple[str, str, PurePosixPath], workspace.RenderBundle] = {}
        self._stack = AsyncExitStack()
        self._tasks: anyio.abc.TaskGroup | None = None
        self._root: Path | None = None
        self._store: Bundles | None = None
        self._closing = False

    async def __aenter__(self) -> Renders:
        root = Path(
            await anyio.to_thread.run_sync(
                partial(tempfile.mkdtemp, prefix="marimo-studio-renders-")
            )
        )
        self._root = root
        self._store = Bundles(root / "bundles")
        (root / "bundles").mkdir()
        self._stack.callback(self._store.clear)
        self._tasks = await self._stack.enter_async_context(anyio.create_task_group())
        self._stack.callback(self._tasks.cancel_scope.cancel)
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self._closing = True
        # The task group in the stack must exit in the scope that entered it.
        await self._stack.aclose()
        with anyio.CancelScope(shield=True):
            if self._root is not None:
                await anyio.to_thread.run_sync(
                    partial(shutil.rmtree, self._root, ignore_errors=True)
                )

    async def settled(
        self, view: str, executions: Mapping[str, str]
    ) -> dict[PurePosixPath, workspace.Render]:
        """The record of each render of view `view` once every one has
        rendered the results its notebook shows with `executions`, the
        latest execution of each cell by cell id.

        A page of the view must hold its renders, and the revision it holds
        is the one that renders. Raises `ConfigurationError` when no page
        holds the view's renders.
        """
        served = self._views.served(view)
        session = (
            self._sessions.get((view, served.artifact.artifact_revision))
            if isinstance(served, Published)
            else None
        )
        if session is None:
            raise ConfigurationError(f"No page holds the renders of {view}")
        results = session.results

        def caught_up() -> bool:
            return results.settled and all(
                (latest := results.latest(cell)) is not None and latest.id == execution
                for cell, execution in executions.items()
            )

        # The renders read the notebook through a stream of their own, which
        # may trail the one `executions` came from.
        await results.until(caught_up)
        for loop in session.loops.values():
            await loop.idle()
        return {source: loop.record for source, loop in session.loops.items()}

    def open_file(
        self, view: str, bundle_id: str, path: PurePosixPath
    ) -> StoredFile | None:
        """Open a rendered file of view `view`. The caller closes it."""
        if self._closing or self._store is None:
            return None
        return self._store.open_file(view, bundle_id, path)

    @asynccontextmanager
    async def acquire(self, name: str) -> AsyncGenerator[Session | None]:
        """Hold the renders of the revision view `name` serves for the body.

        Yields None when the view serves no publication or its revision
        declares no renders.
        """
        session = await self._join(name)
        if session is None:
            yield None
            return
        try:
            yield session
        finally:
            session.holders -= 1
            if session.holders == 0:
                self._stop(session)

    async def _join(self, name: str) -> Session | None:
        while not self._closing and self._tasks is not None:
            served = self._views.served(name)
            if not isinstance(served, Published) or not _renders(served.artifact):
                return None
            key = (name, served.artifact.artifact_revision)
            session = self._sessions.get(key)
            if session is None:
                lease = await self._views.lease(name)
                if lease is None:
                    return None
                current = lease.artifact.artifact_revision == key[1]
                if current and not self._closing and key not in self._sessions:
                    session = self._start(name, lease)
                else:
                    with anyio.CancelScope(shield=True):
                        await anyio.to_thread.run_sync(lease.close)
                    # Another page started the session while this one took
                    # its lease, and that session may have stopped since.
                    if current:
                        continue
                    return None
            session.holders += 1
            return session
        return None

    def _start(self, view: str, lease: ArtifactLease) -> Session:
        assert self._tasks is not None
        artifact = lease.artifact
        revision = artifact.artifact_revision
        session = Session(
            view,
            revision,
            artifact,
            lease,
            Results(self._upstream, self._notebook_id),
        )
        assert artifact.template is not None
        for source in artifact.template.renders:
            reads = Reads.of(read_sites(artifact.sites, source), artifact.declared)
            session.loops[source] = RenderLoop(
                source.as_posix(),
                session.results,
                partial(signature, session.results, reads),
                partial(capture, session.results, self._reader, reads),
                partial(self._render, session, source),
                partial(self._publish, session, source),
                bundle=self._shown.get((view, revision, source)),
            )
        self._sessions[view, revision] = session
        self._tasks.start_soon(self._run, session)
        return session

    def _stop(self, session: Session) -> None:
        if self._sessions.get((session.view, session.revision)) is session:
            del self._sessions[session.view, session.revision]
        session.scope.cancel()

    async def _run(self, session: Session) -> None:
        assert self._root is not None
        try:
            with session.scope:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(self._follow_served, session)
                    if await self._checkout(session):
                        tasks.start_soon(session.results.follow)
                        for loop in session.loops.values():
                            tasks.start_soon(loop.run)
        except (MarimoStudioError, OSError) as error:
            _LOGGER.warning("Studio stopped rendering %s: %s", session.view, error)
        finally:
            self._stop(session)
            with anyio.CancelScope(shield=True):
                if session.lease is not None:
                    await anyio.to_thread.run_sync(session.lease.close)
                if session.template is not None:
                    await anyio.to_thread.run_sync(
                        partial(shutil.rmtree, session.template, ignore_errors=True)
                    )

    async def _checkout(self, session: Session) -> bool:
        """Copy the revision's template once, then release the publication,
        so a rename or removal of the view finds no reader of it. A template
        that fails verification fails every render."""
        assert self._root is not None and session.lease is not None
        lease, session.lease = session.lease, None
        template = self._root / f"template-{secrets.token_hex(8)}"
        try:
            await anyio.to_thread.run_sync(lease.copy_template, template)
            session.template = template
            return True
        except ArtifactIntegrityError as error:
            with suppress(OSError, ConfigurationError):
                await anyio.to_thread.run_sync(lease.record_corruption, error)
            failure = ProjectDiagnostic(
                error.code,
                "error",
                str(error),
                "Rebuild the view, then reload the page.",
            )
            for source, loop in session.loops.items():
                record = workspace.Render(
                    source=workspace.RenderSource(source.as_posix()),
                    state=workspace.RenderFailed(
                        diagnostics=(diagnostic_record(failure),)
                    ),
                    bundle=loop.record.bundle,
                )
                loop.record = record
                self._publish(session, source, record)
            return False
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(lease.close)

    async def _follow_served(self, session: Session) -> None:
        """End the session once its view no longer serves its revision."""
        feed = self._views.feed

        def current() -> bool:
            served = self._views.served(session.view)
            return (
                isinstance(served, Published)
                and served.artifact.artifact_revision == session.revision
            )

        def concerns(change: object) -> bool:
            if isinstance(change, Removed):
                return change.kind == "view" and change.id == session.view
            return isinstance(change, workspace.View) and change.name == session.view

        while current():
            async with feed.subscribe(feed.position, list, concerns) as subscription:
                with suppress(anyio.EndOfStream, anyio.ClosedResourceError):
                    while current():
                        await subscription.live.receive()
        session.scope.cancel()

    def _publish(
        self, session: Session, source: PurePosixPath, record: workspace.Render
    ) -> None:
        if record.bundle is not None:
            self._shown[session.view, session.revision, source] = record.bundle
        self._views.feed.publish([Rendered(session.view, session.revision, record)])

    async def _render(
        self, session: Session, source: PurePosixPath, inputs: Inputs
    ) -> workspace.RenderBundle:
        assert self._store is not None and session.template is not None
        store, template = self._store, session.template
        values, encoded = await anyio.to_thread.run_sync(
            canonical_values, inputs.values
        )
        key: Hashable = (
            session.view,
            session.revision,
            source,
            render_key(source, encoded, inputs.outputs, inputs.cells),
        )
        bundle = store.recall(key)
        if bundle is None:
            held = {
                loop.record.bundle.id
                for running in self._sessions.values()
                for loop in running.loops.values()
                if loop.record.bundle is not None
            }
            bundle = await run_provider_operation(
                partial(
                    self._render_sync,
                    session.view,
                    session.artifact,
                    template,
                    source,
                    values,
                    inputs,
                    key,
                    held,
                )
            )
        return bundle_record(bundle, inputs)

    def _render_sync(
        self,
        view: str,
        artifact: ViewArtifact,
        template: Path,
        source: PurePosixPath,
        values: Mapping[str, JsonValue],
        inputs: Inputs,
        key: Hashable,
        held: Collection[str],
    ) -> RenderBundle:
        assert self._store is not None
        cancellation = current_provider_cancellation() or ProviderCancellation()
        try:
            renderer = provider_registry().get(artifact.provider.key)
            if not renderer.can_render:
                raise DiagnosticsError((renderer_missing(),))
            with notebook_tools(self._notebook):
                bundle = run_render(
                    renderer,
                    partial(_copy_template, template),
                    source,
                    read_sites(artifact.sites, source),
                    values,
                    inputs.outputs,
                    inputs.cells,
                    cancellation,
                    self._store.pending(),
                )
        except MarimoStudioError as error:
            if cancellation.cancelled:
                raise
            raise DiagnosticsError(
                (
                    ProjectDiagnostic(
                        "render-failed",
                        "error",
                        str(error),
                        f"Fix {source}, then save it to render again.",
                    ),
                )
            ) from error
        return self._store.keep(view, key, bundle, held)


def _renders(artifact: ViewArtifact) -> bool:
    return artifact.template is not None and bool(artifact.template.renders)


def _copy_template(template: Path, destination: Path) -> None:
    shutil.copytree(template, destination, copy_function=shutil.copyfile)


def bundle_record(bundle: RenderBundle, inputs: Inputs) -> workspace.RenderBundle:
    """The wire record of a stored bundle and the inputs it rendered. File
    URLs resolve against the view's root."""
    base = RENDERS_PATH.removeprefix("/") + bundle.id
    return workspace.RenderBundle(
        id=workspace.BundleId(bundle.id),
        main=bundle.main.as_posix(),
        preview=None if bundle.preview is None else bundle.preview.as_posix(),
        files=tuple(
            workspace.RenderFile(
                path=item.path.as_posix(),
                media_type=item.media_type,
                size=item.size,
                url=f"{base}/{quote(item.path.as_posix())}",
            )
            for item in bundle.files
        ),
        regions=tuple(
            msgspec.convert(region.to_dict(), workspace.RenderRegion)
            for region in bundle.regions
        ),
        warnings=tuple(diagnostic_record(item) for item in bundle.warnings),
        absent=inputs.absent,
        reads=inputs.reads,
    )
