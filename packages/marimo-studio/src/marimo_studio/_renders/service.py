"""`Renders`: render each served view's renders while its pages follow it.

A view page's stream acquires the renders of the revision its view serves,
in the recorded states the page shows. The first acquisition starts a
**session**: it copies the revision's render template out of its publication
once, follows the stream of each notebook its renders read, and runs one
`RenderLoop` per render. The session ends when its last page leaves, when the
view stops serving that revision, or when the gateway closes. Each record a
loop publishes reaches the feed as a `Rendered` change of that session, so the
view's stream sends it to those pages alone.

A render reads any mix of notebooks. Each loop follows the ones it reads
through a `Group` and combines what it captured from each. A notebook with a
recording contributes the results captured in the state the page shows, and
nothing runs for it.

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
from collections.abc import AsyncGenerator, Callable, Hashable, Iterable, Mapping
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
    suppress,
)
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import TypeAlias

import anyio
import anyio.abc

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import ArtifactIntegrityError, ArtifactLease
from marimo_studio._host.errors import (
    HostError,
    Refused,
    Rejected,
    Unauthorized,
    Unsupported,
)
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._protocol import workspace
from marimo_studio._renders.capture import (
    Captured,
    Inputs,
    Reads,
    RenderSource,
    capture,
    combine,
    render_reads,
    signature,
)
from marimo_studio._renders.loop import RenderLoop
from marimo_studio._renders.recorded import RecordedReads
from marimo_studio._renders.results import RETRY, Changes, Group, Results
from marimo_studio._renders.run import bundle_record, render_files
from marimo_studio._renders.store import Bundles, StoredFile
from marimo_studio._views.renders import RenderBundle, canonical_values, render_key
from marimo_studio._workspace_api.feed import Removed, Rendered
from marimo_studio._workspace_api.port import Published, Views
from marimo_studio._workspace_api.records import diagnostic_record
from marimo_studio.errors import ConfigurationError, MarimoStudioError
from marimo_studio.view_providers import ProjectDiagnostic
from marimo_studio.view_providers._artifact_sites import read_sites

_LOGGER = logging.getLogger(__name__)


OpenSource = Callable[[str | None], AbstractAsyncContextManager[RenderSource | None]]
"""Hold a notebook a view reads, by its source, or None for the notebook the
view sits beside. Yields None when its values cannot be read."""

States: TypeAlias = Mapping[str | None, str]
"""The recorded state a page shows of each source that has a recording."""


@dataclass(eq=False)
class _Notebook:
    """What the renders of one session know of a notebook they read. `source`
    is set while the notebook is held."""

    results: Results
    source: RenderSource | None = None

    async def capture(self, reads: Reads) -> Captured:
        assert self.source is not None
        return await capture(
            self.results, self.source.reader, self.source.notebook_id, reads
        )


@dataclass(eq=False)
class Session:
    """The renders of view `view` at `revision`, in the recorded `states` its
    pages show, while they follow them."""

    view: str
    revision: str
    states: frozenset[tuple[str | None, str]]
    artifact: ViewArtifact
    lease: ArtifactLease | None
    changes: Changes = field(default_factory=Changes)
    notebooks: dict[str | None, _Notebook] = field(default_factory=dict)
    loops: dict[PurePosixPath, RenderLoop] = field(default_factory=dict)
    holders: int = 0
    scope: anyio.CancelScope = field(default_factory=anyio.CancelScope)
    template: Path | None = None

    @property
    def key(self) -> tuple[object, ...]:
        return self.view, self.revision, self.states

    def records(self) -> list[Rendered]:
        """The current record of each render, as the view's stream snapshot
        carries them."""
        return [Rendered(self, loop.record) for loop in self.loops.values()]

    def carries(self, change: object) -> bool:
        """Whether `change` is a record of this session's renders."""
        return isinstance(change, Rendered) and change.session is self


class Renders:
    """The renders of the views `views` serves, from the notebooks
    `open_source` holds while a page follows a render that reads them.

    `recorded` holds what the renders of each view with recordings read from
    them, by view and source. A render that reads nothing else was made with
    the recordings, so it does not run here.

    Owner: the composition, which enters it before the gateway serves and
    leaves it after the gateway closes. Leaving ends every session, stops
    renders in flight, and removes every rendered file. `acquire` after
    leaving begins yields no session.
    """

    def __init__(
        self,
        views: Views,
        open_source: OpenSource,
        *,
        recorded: Mapping[str, Mapping[str | None, RecordedReads]] | None = None,
    ) -> None:
        self._views = views
        self._open_source = open_source
        self._recorded = recorded or {}
        self._sessions: dict[tuple[object, ...], Session] = {}
        # The last bundle each render of a session showed, by its key, so a
        # session that starts again shows it while it renders.
        self._shown: dict[tuple[object, ...], workspace.RenderBundle] = {}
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

    def open_file(
        self, view: str, bundle_id: str, path: PurePosixPath
    ) -> StoredFile | None:
        """Open a rendered file of view `view`. The caller closes it."""
        if self._closing or self._store is None:
            return None
        return self._store.open_file(view, bundle_id, path)

    @asynccontextmanager
    async def acquire(
        self, name: str, states: States = MappingProxyType({})
    ) -> AsyncGenerator[Session | None]:
        """Hold the renders of the revision view `name` serves for the body,
        with its recorded sources in `states`. A source `states` leaves out
        shows its default state.

        Yields None when the view serves no publication or its revision
        declares no renders that run here. Raises `ConfigurationError` for a
        state no recording of the view holds.
        """
        recorded = self._recorded.get(name, {})
        selected = {source: reads.default for source, reads in recorded.items()}
        for source, state in states.items():
            if source not in recorded or state not in recorded[source].states:
                raise ConfigurationError(f"No recording holds the state {state!r}")
            selected[source] = state
        session = await self._join(name, frozenset(selected.items()))
        if session is None:
            yield None
            return
        try:
            yield session
        finally:
            session.holders -= 1
            if session.holders == 0:
                self._stop(session)

    async def _join(
        self, name: str, states: frozenset[tuple[str | None, str]]
    ) -> Session | None:
        while not self._closing and self._tasks is not None:
            served = self._views.served(name)
            if not isinstance(served, Published) or not self.live(
                name, served.artifact
            ):
                return None
            revision = served.artifact.artifact_revision
            session = self._sessions.get((name, revision, states))
            if session is None:
                lease = await self._views.lease(name)
                if lease is None:
                    return None
                current = lease.artifact.artifact_revision == revision
                if (
                    current
                    and not self._closing
                    and (name, revision, states) not in self._sessions
                ):
                    session = self._start(name, lease, states)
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

    def _start(
        self,
        view: str,
        lease: ArtifactLease,
        states: frozenset[tuple[str | None, str]],
    ) -> Session:
        assert self._tasks is not None
        artifact = lease.artifact
        session = Session(view, artifact.artifact_revision, states, artifact, lease)
        shown = dict(states)
        for render in self.live(view, artifact):
            fixed: dict[str | None, Callable[[], Captured]] = {}
            reads: dict[str | None, Reads] = {}
            for source in artifact.renders[render]:
                if source in shown:
                    recorded = self._recorded[view][source]
                    fixed[source] = partial(recorded.read, shown[source], render)
                    continue
                if source not in session.notebooks:
                    session.notebooks[source] = _Notebook(Results(session.changes))
                reads[source] = render_reads(artifact, render, source)
            results = {source: session.notebooks[source].results for source in reads}
            # A view over one notebook has no name to tell it apart by.
            several = len(artifact.sources) > 1
            group = {source if several else None: results[source] for source in reads}
            session.loops[render] = RenderLoop(
                render.as_posix(),
                Group(session.changes, group),
                partial(_signature, results, reads),
                partial(_capture, session, render, reads, fixed),
                partial(self._render, session, render),
                partial(self._publish, session, render),
                bundle=self._shown.get((*session.key, render)),
            )
        self._sessions[session.key] = session
        self._tasks.start_soon(self._run, session)
        return session

    def live(self, view: str, artifact: ViewArtifact) -> tuple[PurePosixPath, ...]:
        """The renders of `artifact` that run here: every one but those made
        with the recordings of the view."""
        recorded = self._recorded.get(view)
        return tuple(
            render
            for render, sources in artifact.renders.items()
            if recorded is None or any(source not in recorded for source in sources)
        )

    def _stop(self, session: Session) -> None:
        if self._sessions.get(session.key) is session:
            del self._sessions[session.key]
        session.scope.cancel()

    async def _run(self, session: Session) -> None:
        assert self._root is not None
        try:
            with session.scope:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(self._follow_served, session)
                    if await self._checkout(session):
                        for source, notebook in session.notebooks.items():
                            tasks.start_soon(self._follow_notebook, source, notebook)
                        for render in session.loops:
                            tasks.start_soon(self._run_loop, session, render)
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

    async def _follow_notebook(self, name: str | None, notebook: _Notebook) -> None:
        """Hold the notebook of source `name` and follow its results, for the
        renders that read it.

        A notebook that goes away is opened again with the delays its stream
        reconnects with, and meanwhile the renders keep their files, as the
        page's hosts keep their results. They fail with the reason when the
        page's hosts hear one: when Studio or the host refuses the notebook.
        """
        results = notebook.results
        attempt = 0
        while True:
            try:
                async with self._open_source(name) as source:
                    if source is None:
                        results.fail("Its host offers no way to read its values.")
                    else:
                        notebook.source = source
                        results.fail(None)
                        started = anyio.current_time()
                        await results.follow(source.host, source.notebook_id)
                        if anyio.current_time() - started > RETRY[-1]:
                            attempt = 0
            except (Refused, Rejected, Unauthorized, Unsupported) as error:
                results.fail(str(error))
            except (HostError, MarimoStudioError) as error:
                _LOGGER.info("Studio opens %s again: %s", name or "a notebook", error)
            await anyio.sleep(RETRY[min(attempt, len(RETRY) - 1)])
            attempt += 1

    async def _run_loop(self, session: Session, render: PurePosixPath) -> None:
        """Run one render's loop, again once a notebook it reads changed after a
        read that a host refused."""
        loop = session.loops[render]
        while True:
            try:
                await loop.run()
            except (HostError, MarimoStudioError) as error:
                self._fail(
                    session,
                    (render,),
                    ProjectDiagnostic(
                        "render-results-unavailable",
                        "error",
                        f"Studio could not read the results {render} renders. {error}",
                        "Run the notebook again.",
                    ),
                )
            await loop.moved(loop.results.epoch)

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
            self._fail(
                session,
                session.loops,
                ProjectDiagnostic(
                    error.code,
                    "error",
                    str(error),
                    "Rebuild the view, then reload the page.",
                ),
            )
            return False
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(lease.close)

    def _fail(
        self,
        session: Session,
        renders: Iterable[PurePosixPath],
        failure: ProjectDiagnostic,
    ) -> None:
        for source in renders:
            loop = session.loops[source]
            loop.record = workspace.Render(
                source=workspace.RenderSource(source.as_posix()),
                state=workspace.RenderFailed(diagnostics=(diagnostic_record(failure),)),
                bundle=loop.record.bundle,
            )
            self._publish(session, source, loop.record)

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
            self._shown[(*session.key, source)] = record.bundle
        self._views.feed.publish([Rendered(session, record)])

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

            def render() -> RenderBundle:
                files = render_files(
                    self._views,
                    session.artifact,
                    template,
                    source,
                    values,
                    inputs,
                    store.pending(),
                )
                return store.keep(session.view, key, files, held)

            bundle = await run_provider_operation(render)
        return bundle_record(bundle, inputs)


def _signature(
    results: Mapping[str | None, Results], reads: Mapping[str | None, Reads]
) -> Hashable:
    return tuple(signature(results[source], reads[source]) for source in reads)


async def _capture(
    session: Session,
    render: PurePosixPath,
    reads: Mapping[str | None, Reads],
    fixed: Mapping[str | None, Callable[[], Captured]],
) -> Inputs:
    """Read what `render` reads from each running notebook, and combine it with
    what recordings hold in `fixed`."""
    captured = {
        source: await anyio.to_thread.run_sync(read) for source, read in fixed.items()
    }
    for source, part in reads.items():
        captured[source] = await session.notebooks[source].capture(part)
    return combine(read_sites(session.artifact.sites, render), captured)
