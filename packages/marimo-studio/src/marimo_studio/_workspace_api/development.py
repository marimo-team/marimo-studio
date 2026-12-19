"""`Development`: keep a notebook's views built while the gateway serves them.

The development loop owns, for each view, the source change producer that
polls its build inputs, the lease of the publication its page serves, its
documents, and its latest build. A watcher signals the loop when a watched
path changes. The loop then polls every view, reloads the view catalog when
the configuration or the set of view directories changed, and builds each
view whose inputs no longer match the publication it serves.

Builds run one at a time per view. Each build publishes the snapshot of the
project it captured. A change that arrives while a view builds marks it
pending, and the build runs the provider again once the current run ends, so
a burst of edits makes one build record and the page advances with each
publication. A build that publishes swaps the view's lease in one assignment
and releases the one before. A build that fails keeps the last publication,
under the capability words the view's `view.toml` on disk names, so a page
never holds a capability that file withholds once a build settles. A build
that found the project changing at every capture runs again, and one held
back by a publication hold runs again when the hold ends. Every change to a
record is published on the feed.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Protocol, TypeAlias

import anyio

from marimo_studio._artifacts.paths import digest_secure_file
from marimo_studio._artifacts.repository import read_artifact_state
from marimo_studio._artifacts.retention import ArtifactLease, lease_published_artifact
from marimo_studio._processes.cancellation import (
    ProviderActivity,
    observe_provider_activity,
    run_provider_operation,
)
from marimo_studio._protocol import workspace
from marimo_studio._views.build import PROJECT_CHANGING, build_view_project_sync
from marimo_studio._views.project_inspection import resolve_studio
from marimo_studio._views.publication_hold import read_publication_hold
from marimo_studio._views.records import DiagnosticsError
from marimo_studio._views.sources import SOURCE_DOCUMENT_MAX_BYTES
from marimo_studio._workspace.config import discover_studio
from marimo_studio._workspace.models import (
    StudioWorkspace,
    WorkspaceInitializationError,
)
from marimo_studio._workspace.project_manifest import (
    VIEW_MANIFEST_DOCUMENT,
    CatalogProject,
    load_view_project,
)
from marimo_studio._workspace.site import Site, load_site
from marimo_studio._workspace_api.changes import ProjectWatchPlan, SourceChangeProducer
from marimo_studio._workspace_api.feed import Change, Feed, Record, Removed
from marimo_studio._workspace_api.port import Published, Served, Unpublished
from marimo_studio._workspace_api.records import (
    diagnostic_record,
    document_record,
    error_diagnostic,
    view_record,
    workspace_of,
)
from marimo_studio.errors import ConfigurationError, MarimoStudioError
from marimo_studio.view_providers import (
    ProjectDiagnostic,
    SourceDocument,
    SourceLocation,
)

PROFILE = "development"
SETTLE = 0.05
"""Seconds the loop waits after a signal, so one burst of writes polls once."""

_LOGGER = logging.getLogger(__name__)


class Watch(Protocol):
    """A watcher the loop enters once and gives each new plan to watch."""

    async def __aenter__(self) -> Watch: ...

    async def __aexit__(self, *_exc: object) -> None: ...

    async def replace(self, plan: ProjectWatchPlan) -> None: ...


Watching: TypeAlias = Callable[[Callable[[], None]], Watch]
"""Make the watcher that calls its argument after each change."""


Named: TypeAlias = Mapping[str | None, tuple[str, ...]]
"""The capability words a `view.toml` names for each notebook source, keyed
None for the implicit notebook."""


@dataclass
class _View:
    name: str
    project: CatalogProject
    producer: SourceChangeProducer
    lease: ArtifactLease | None
    documents: dict[PurePosixPath, workspace.Document]
    diagnostics: tuple[workspace.Diagnostic, ...]
    failure: Unpublished | None = None
    named: Named | None = None
    """After a build that failed, the capability words `view.toml` on disk
    names for each source, when they withhold one the publication grants."""
    build: workspace.Build | None = None
    # The published sites' targets that do not resolve in the saved notebook,
    # which the build record carries after the build's own diagnostics.
    unresolved: tuple[workspace.Diagnostic, ...] = ()
    pending: bool = False
    scope: anyio.CancelScope | None = None
    settled: anyio.Event = field(default_factory=anyio.Event)

    @property
    def building(self) -> bool:
        return self.scope is not None

    @property
    def revision(self) -> str | None:
        return None if self.lease is None else self.lease.artifact.artifact_revision


@dataclass(frozen=True)
class _Built:
    lease: ArtifactLease | None
    diagnostics: tuple[ProjectDiagnostic, ...]
    named: Named | None = None
    """For a build that failed, what its `view.toml` on disk names."""


class Development:
    """The views of `notebook`, built and served while the context is open.

    Entering discovers the notebook's views, leases each one's publication,
    builds each view that has none, and returns once those builds end. It
    then follows changes until the context closes. `watching` makes the
    watcher, or None to follow changes only through `refresh`. `editor` opens
    the notebook in marimo's editor, and every workspace record names it.

    Owner: the composition that serves the notebook. Leaving cancels builds,
    stops the watcher, and releases every lease. `refresh`, `retiring`, and
    `lease` raise `ConfigurationError` once leaving has begun.
    """

    def __init__(
        self,
        notebook: Path,
        *,
        watching: Watching | None = None,
        feed: Feed | None = None,
        settle: float = SETTLE,
        editor: str | None = None,
    ) -> None:
        self.notebook = notebook
        self.editor = editor
        self.feed = feed or Feed()
        self._watching = watching
        self._settle = settle
        self._studio: StudioWorkspace | Site | None = None
        self._workspace: workspace.Workspace | None = None
        self._views: dict[str, _View] = {}
        self._retiring: set[str] = set()
        # The kinds of change each view's producer reported that the loop has
        # not acted on yet. A poll advances the producer, so a refresh that
        # fails hands them to the next one.
        self._owed: dict[str, set[str]] = {}
        # The view roots with a task waiting for their publication hold to
        # end, so repeated held builds start one each.
        self._holds: set[Path] = set()
        self._refreshing = anyio.Lock()
        self._signal = anyio.Event()
        self._stack = AsyncExitStack()
        self._tasks: anyio.abc.TaskGroup | None = None
        self._watcher: Watch | None = None
        self._closing = False
        self._builds = 0

    async def __aenter__(self) -> Development:
        try:
            self._stack.push_async_callback(self._release)
            self._studio = await anyio.to_thread.run_sync(_discover, self.notebook)
            self._workspace = await anyio.to_thread.run_sync(
                workspace_of, self.notebook, self._studio, self.editor
            )
            tasks = await self._stack.enter_async_context(anyio.create_task_group())
            self._stack.callback(tasks.cancel_scope.cancel)
            self._tasks = tasks
            for name in self._studio.views if self._studio is not None else ():
                await self._add(name)
            if self._watching is not None:
                self._watcher = await self._stack.enter_async_context(
                    self._watching(self._changed)
                )
                await self._watcher.replace(self._plan())
            tasks.start_soon(self._follow)
            for view in tuple(self._views.values()):
                if view.lease is None:
                    await view.settled.wait()
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self._closing = True
        # The task group in the stack must exit in the scope that entered it.
        # Each release below shields its own awaits.
        await self._stack.aclose()

    # Reads. Each returns the records as the loop last published them.

    @property
    def site(self) -> Site | None:
        return self._studio if isinstance(self._studio, Site) else None

    def workspace_record(self) -> workspace.Workspace:
        assert self._workspace is not None
        return self._workspace

    def views(self) -> tuple[workspace.View, ...]:
        return tuple(self._view_record(view) for view in self._views.values())

    def view(self, name: str) -> workspace.View | None:
        view = self._views.get(name)
        return None if view is None else self._view_record(view)

    def builds(self) -> tuple[workspace.Build, ...]:
        return tuple(
            view.build for view in self._views.values() if view.build is not None
        )

    def documents(
        self, name: str
    ) -> tuple[tuple[workspace.Document, ...], tuple[workspace.Diagnostic, ...]] | None:
        view = self._views.get(name)
        if view is None:
            return None
        return tuple(view.documents.values()), view.diagnostics

    def root(self, name: str) -> Path | None:
        """The project folder of view `name`, or None for no such view."""
        view = self._views.get(name)
        return None if view is None else view.project.root

    def label(self, name: str, path: PurePosixPath) -> str | None:
        view = self._views.get(name)
        document = None if view is None else view.documents.get(path)
        return None if document is None else document.label

    def snapshot(self) -> list[Record]:
        """Every record the stream's snapshot carries, parents first."""
        records: list[Record] = [self.workspace_record()]
        for view in self._views.values():
            records.append(self._view_record(view))
            records.extend(view.documents.values())
            if view.build is not None:
                records.append(view.build)
        return records

    def served(self, name: str) -> Served | None:
        """What the page of view `name` serves, or None for no such view."""
        view = self._views.get(name)
        if view is None or name in self._retiring:
            return None
        if view.lease is not None:
            return Published(view.lease.artifact, view.named)
        return view.failure or Unpublished(
            "view-unbuilt",
            f"{name} has not been built yet.",
            "Wait for its build to finish, then reload the page.",
        )

    async def lease(self, name: str) -> ArtifactLease | None:
        """A lease of the publication view `name` serves, for one response.

        The caller closes it. None when the view has no publication.
        """
        for _attempt in range(2):
            view = self._views.get(name)
            current = None if view is None else view.lease
            if current is None or name in self._retiring:
                return None
            try:
                return await anyio.to_thread.run_sync(current.share)
            except (RuntimeError, ConfigurationError):
                # A build swapped the lease while this one was shared.
                if view is not None and view.lease is current:
                    return None
        return None

    # Changes.

    def _changed(self) -> None:
        self._signal.set()

    async def _follow(self) -> None:
        while True:
            await self._signal.wait()
            await anyio.sleep(self._settle)
            self._signal = anyio.Event()
            # Polling consumes the notification. Retry outstanding changes
            # after a transient failure, yielding to any fresh signal.
            for delay in (0, 0.2, 0.4, 0.8):
                if delay:
                    with anyio.move_on_after(delay):
                        await self._signal.wait()
                    if self._signal.is_set():
                        break
                try:
                    await self.refresh()
                    break
                except (MarimoStudioError, OSError) as error:
                    _LOGGER.warning(
                        "Studio could not follow a source change: %s", error
                    )
                if not self._owed:
                    break

    async def refresh(self) -> None:
        """Poll every view now, publish what changed, and build what is stale."""
        self._require_open()
        async with self._refreshing:
            # Polling may inspect a changed view, so it runs as a provider
            # operation that closing the loop cancels.
            polled = await run_provider_operation(
                partial(
                    _poll, {name: view.producer for name, view in self._views.items()}
                )
            )
            for name, kinds in polled.items():
                self._owed.setdefault(name, set()).update(kinds)
            if self._studio is None or any(
                "views" in kinds for kinds in self._owed.values()
            ):
                await self._reload()
                for kinds in self._owed.values():
                    kinds.discard("views")
            for name, kinds in tuple(self._owed.items()):
                view = self._views.get(name)
                if view is not None and "project" in kinds:
                    await self._update_documents(view)
                    await self._build_if_stale(view)
                    # A notebook change reports a project change too.
                    await self._resolve(view)
                del self._owed[name]
            if self._watcher is not None:
                await self._watcher.replace(self._plan())

    async def reload(self) -> None:
        """Reload the view catalog now, and publish what changed."""
        self._require_open()
        async with self._refreshing:
            await self._reload()
        if self._watcher is not None:
            await self._watcher.replace(self._plan())

    async def _reload(self) -> None:
        try:
            studio = await anyio.to_thread.run_sync(_discover, self.notebook)
            if isinstance(self._studio, Site) and isinstance(studio, Site):
                self._studio.validate_reload(studio)
        except ConfigurationError as error:
            _LOGGER.warning("Studio keeps the last valid view catalog: %s", error)
            return
        before = {name: self._view_record(view) for name, view in self._views.items()}
        record = await anyio.to_thread.run_sync(
            workspace_of, self.notebook, studio, self.editor
        )
        names = set() if studio is None else set(studio.views) - self._retiring
        # Every view the loop keeps belongs to the catalog it now holds.
        self._studio = studio
        dropped = [
            self._views.pop(name) for name in tuple(self._views) if name not in names
        ]
        changes: list[Change] = []
        if record != self._workspace:
            self._workspace = record
            changes.append(record)
        changes += [Removed("view", view.name) for view in dropped]
        self.feed.publish(changes)
        for view in dropped:
            await self._drop(view)
        for name in sorted(names):
            view = self._views.get(name)
            if view is None:
                try:
                    await self._add(name)
                except (MarimoStudioError, OSError) as error:
                    # The next reload tries again. The other views still serve.
                    _LOGGER.warning("Studio could not serve view %r: %s", name, error)
                continue
            assert studio is not None
            current = self._view_record(view)
            if current != before.get(name):
                self.feed.publish([current])
            if view.project != studio.views[name]:
                view.project = studio.views[name]
                await self._build_if_stale(view)

    async def _add(self, name: str) -> None:
        assert self._studio is not None
        studio = self._studio
        project = studio.views[name]
        producer = await run_provider_operation(
            partial(SourceChangeProducer, studio, name)
        )
        lease = await anyio.to_thread.run_sync(_published, project)
        view = _View(name, project, producer, lease, {}, ())
        view.settled.set()
        self._views[name] = view
        view.documents, view.diagnostics = await anyio.to_thread.run_sync(
            _documents, view.producer, name
        )
        self.feed.publish([self._view_record(view), *view.documents.values()])
        await self._build_if_stale(view)

    async def _update_documents(self, view: _View) -> None:
        documents, diagnostics = await anyio.to_thread.run_sync(
            _documents, view.producer, view.name
        )
        view.diagnostics = diagnostics
        changes: list[Change] = [
            Removed("document", document.id)
            for path, document in view.documents.items()
            if path not in documents
        ]
        changes += [
            document
            for path, document in documents.items()
            if view.documents.get(path) != document
        ]
        view.documents = documents
        self.feed.publish(changes)

    async def _build_if_stale(self, view: _View) -> None:
        current = await anyio.to_thread.run_sync(_input_revision, view.producer)
        if (
            view.lease is not None
            and current is not None
            and current == view.lease.artifact.project_revision
            and not view.building
            and view.failure is None
        ):
            return
        self.request_build(view.name)

    def request_build(self, name: str) -> None:
        """Build view `name`, after the build it runs now when it has one."""
        view = self._views.get(name)
        if view is None or self._closing or name in self._retiring:
            return
        view.pending = True
        if view.building:
            return
        assert self._tasks is not None
        view.scope = anyio.CancelScope()
        view.settled = anyio.Event()
        self._tasks.start_soon(self._build, view)

    async def _build(self, view: _View) -> None:
        assert view.scope is not None
        self._builds += 1
        build = workspace.Build(
            id=workspace.BuildId(f"{self.feed.position}-{self._builds}"),
            view=workspace.ViewName(view.name),
            started_at=_now(),
            state=workspace.BuildRunning(activity="building"),
        )
        changes: list[Change] = []
        if view.build is not None:
            changes.append(Removed("build", view.build.id))
        view.build = build
        self.feed.publish([*changes, build])
        loop = asyncio.get_running_loop()

        def observe(activity: ProviderActivity) -> None:
            # Provider threads report here, and the record changes on the loop,
            # which may already have closed when a build outlives the server.
            if activity in ("building", "downloading"):
                with suppress(RuntimeError):
                    loop.call_soon_threadsafe(
                        self._show_activity, view, build.id, activity
                    )

        try:
            with view.scope, observe_provider_activity(observe):
                built = _Built(None, ())
                while view.pending:
                    view.pending = False
                    self._show_activity(view, build.id, "building")
                    built = await run_provider_operation(
                        partial(_build_sync, view.project),
                        discard=lambda result: (
                            result.lease.close() if result.lease is not None else None
                        ),
                    )
                    if built.lease is not None:
                        await self._publish(view, built.lease)
                    elif any(
                        item.code == PROJECT_CHANGING for item in built.diagnostics
                    ):
                        # Writes kept landing while the build copied the
                        # project. The next build copies it again.
                        view.pending = True
                        await anyio.sleep(self._settle)
                    if not view.pending:
                        view.unresolved = await anyio.to_thread.run_sync(
                            _unresolved, self._studio, view
                        )
                # Nothing below awaits, so a change either ran the build again
                # above or finds the view idle and starts the next one.
                diagnostics = tuple(
                    diagnostic_record(item) for item in built.diagnostics
                )
                if built.lease is None:
                    named = _narrowing(view.lease, built.named)
                    if named != view.named:
                        view.named = named
                        if (
                            view.lease is not None
                            and self._views.get(view.name) is view
                        ):
                            self.feed.publish([self._view_record(view)])
                    errors = [
                        item for item in built.diagnostics if item.severity == "error"
                    ]
                    first = errors[0] if errors else None
                    view.failure = Unpublished(
                        first.code if first else "view-build-failed",
                        first.message if first else f"{view.name} failed to build.",
                        first.hint if first else "",
                    )
                    if any(item.code == "publication-held" for item in errors):
                        self._await_hold(view.project.root)
                outcome: workspace.BuildSucceeded | workspace.BuildFailed = (
                    workspace.BuildFailed()
                    if built.lease is None
                    else workspace.BuildSucceeded(
                        revision=workspace.ViewRevision(
                            built.lease.artifact.artifact_revision
                        )
                    )
                )
                view.build = workspace.Build(
                    id=build.id,
                    view=build.view,
                    started_at=build.started_at,
                    state=workspace.BuildCompleted(
                        completed_at=_now(),
                        outcome=outcome,
                        diagnostics=(*diagnostics, *view.unresolved),
                    ),
                )
                if self._views.get(view.name) is view:
                    self.feed.publish([view.build])
            if view.scope.cancelled_caught:
                # A cancelled build never completes, so its record leaves.
                view.build = None
                self.feed.publish([Removed("build", build.id)])
        finally:
            view.scope = None
            view.settled.set()

    def _show_activity(
        self,
        view: _View,
        build: workspace.BuildId,
        activity: workspace.BuildActivity,
    ) -> None:
        """Publish what build `build` of `view` spends its time on, while it
        is the view's running build."""
        current = view.build
        if (
            current is None
            or current.id != build
            or not isinstance(current.state, workspace.BuildRunning)
            or current.state.activity == activity
        ):
            return
        view.build = workspace.Build(
            id=current.id,
            view=current.view,
            started_at=current.started_at,
            state=workspace.BuildRunning(activity=activity),
        )
        if self._views.get(view.name) is view:
            self.feed.publish([view.build])

    async def _resolve(self, view: _View) -> None:
        """Bring the build record's unresolved targets up to date with the
        saved notebook, while no build of the view runs."""
        build = view.build
        if view.building or build is None:
            return
        state = build.state
        if not isinstance(state, workspace.BuildCompleted):
            return
        unresolved = await anyio.to_thread.run_sync(_unresolved, self._studio, view)
        if unresolved == view.unresolved or view.build is not build:
            return
        own = state.diagnostics[: len(state.diagnostics) - len(view.unresolved)]
        view.unresolved = unresolved
        view.build = workspace.Build(
            id=build.id,
            view=build.view,
            started_at=build.started_at,
            state=workspace.BuildCompleted(
                completed_at=state.completed_at,
                outcome=state.outcome,
                diagnostics=(*own, *unresolved),
            ),
        )
        if self._views.get(view.name) is view:
            self.feed.publish([view.build])

    def _await_hold(self, root: Path) -> None:
        if root in self._holds:
            return
        self._holds.add(root)
        assert self._tasks is not None
        self._tasks.start_soon(self._poll_after_hold, root)

    async def _poll_after_hold(self, root: Path) -> None:
        """Poll once the publication hold on the view at `root` ends. A hold
        that expires writes no file, so no watcher reports it."""
        try:
            while (
                remaining := await anyio.to_thread.run_sync(_hold_remaining, root)
            ) is not None:
                await anyio.sleep(remaining)
        finally:
            self._holds.discard(root)
        self._changed()

    async def _publish(self, view: _View, lease: ArtifactLease) -> None:
        previous = view.lease
        view.failure = None
        narrowed = view.named is not None
        view.named = None
        if previous is not None and (
            previous.artifact.artifact_revision == lease.artifact.artifact_revision
        ):
            if narrowed and self._views.get(view.name) is view:
                self.feed.publish([self._view_record(view)])
            await _close(lease)
            return
        view.lease = lease
        if self._views.get(view.name) is view:
            self.feed.publish([self._view_record(view)])
        if previous is not None:
            await _close(previous)

    # Retirement.

    @asynccontextmanager
    async def retiring(self, name: str) -> AsyncGenerator[None]:
        """Hold view `name` out of service while a rename or removal commits.

        The view's build is cancelled and its lease released before the body
        runs, so the commit finds no reader of its artifacts in this process.
        Leaving reloads the catalog, which drops the old name and serves a
        new one, or serves the old name again when the commit failed.
        """
        self._require_open()
        if name in self._retiring:
            raise ConfigurationError(f"View {name!r} is already being changed")
        self._retiring.add(name)
        try:
            # A catalog reload adds and drops views under this lock, and once
            # the name retires no reload adds it. Withdrawing under the lock
            # waits for a reload that is still leasing or releasing the view.
            async with self._refreshing:
                view = self._views.get(name)
                if view is not None:
                    if view.scope is not None:
                        view.scope.cancel()
                    await view.settled.wait()
                    lease, view.lease = view.lease, None
                    if lease is not None:
                        await _close(lease)
            yield
        finally:
            self._retiring.discard(name)
            with anyio.CancelScope(shield=True):
                if not self._closing:
                    await self._recover(name)

    async def _recover(self, name: str) -> None:
        async with self._refreshing:
            try:
                await self._reload()
            except (MarimoStudioError, OSError) as error:
                # The view serves its publication again, and a refresh retries
                # the reload.
                _LOGGER.warning("Studio could not reload the view catalog: %s", error)
                self._owed.setdefault(name, set()).add("views")
                self._changed()
            view = self._views.get(name)
            if view is not None and view.lease is None:
                lease = await anyio.to_thread.run_sync(_published, view.project)
                if view.lease is None:
                    view.lease = lease
                    self.feed.publish([self._view_record(view)])
                elif lease is not None:
                    # A build published while the lease was read, and serves.
                    await anyio.to_thread.run_sync(lease.close)
                await self._build_if_stale(view)
        if self._watcher is not None:
            await self._watcher.replace(self._plan())

    async def _drop(self, view: _View) -> None:
        if view.scope is not None:
            view.scope.cancel()
        await view.settled.wait()
        lease, view.lease = view.lease, None
        if lease is not None:
            await _close(lease)

    async def _release(self) -> None:
        with anyio.CancelScope(shield=True):
            for view in tuple(self._views.values()):
                lease, view.lease = view.lease, None
                if lease is not None:
                    with suppress(ConfigurationError, OSError):
                        await anyio.to_thread.run_sync(lease.close)

    def _require_open(self) -> None:
        if self._closing:
            raise ConfigurationError("Studio is shutting down")

    def _view_record(self, view: _View) -> workspace.View:
        assert self._studio is not None
        return view_record(self._studio, view.name, view.revision)

    def _plan(self) -> ProjectWatchPlan:
        if not self._views:
            # A notebook without views is configured by editing it, or a
            # pyproject.toml beside it.
            return ProjectWatchPlan(
                files=(self.notebook, self.notebook.parent / "pyproject.toml"),
                roots=(),
            )
        plans = [view.producer.watch_plan for view in self._views.values()]
        return ProjectWatchPlan(
            files=tuple(
                sorted({path for plan in plans for path in plan.files}, key=str)
            ),
            roots=tuple(
                sorted({path for plan in plans for path in plan.roots}, key=str)
            ),
            excluded=tuple(
                sorted({path for plan in plans for path in plan.excluded}, key=str)
            ),
        )


async def _close(lease: ArtifactLease) -> None:
    """Close a lease that no view holds any more. A cancelled caller closes
    it too, since nothing else would."""
    with anyio.CancelScope(shield=True):
        await anyio.to_thread.run_sync(lease.close)


def _narrowing(lease: ArtifactLease | None, named: Named | None) -> Named | None:
    """`named`, when it withholds a capability word the publication of
    `lease` names for one of its sources, or None."""
    if lease is None or named is None:
        return None
    artifact = lease.artifact
    published: Named = (
        {alias: source.capabilities for alias, source in artifact.sources.items()}
        if artifact.sources
        else {None: artifact.capabilities}
    )
    withheld = any(
        not set(words) <= set(named.get(alias, ()))
        for alias, words in published.items()
    )
    return named if withheld else None


def _named(project: CatalogProject) -> Named:
    """The capability words the view's `view.toml` on disk names for each
    source. A manifest Studio cannot read names none."""
    try:
        loaded = load_view_project(project.root, locations=project.locations)
    except (ConfigurationError, OSError):
        return {}
    if loaded.sources:
        return {alias: source.capabilities for alias, source in loaded.sources.items()}
    return {None: loaded.capabilities}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _discover(notebook: Path) -> StudioWorkspace | Site | None:
    if notebook.name == "studio.toml":
        return load_site(notebook)
    try:
        return discover_studio(notebook)
    except WorkspaceInitializationError:
        return None


def _published(project: CatalogProject) -> ArtifactLease | None:
    """A lease of the project's publication. None when it has none, or when
    its artifact fails verification, so a build replaces it."""
    try:
        return lease_published_artifact(project, PROFILE)
    except (ConfigurationError, OSError):
        return None


def _poll(producers: dict[str, SourceChangeProducer]) -> dict[str, set[str]]:
    """Each view's kinds of change since its last poll. A view whose poll
    fails keeps what it reported before the failure."""
    changes: dict[str, set[str]] = {}
    for name, producer in producers.items():
        kinds: set[str] = set()
        try:
            while (change := producer.poll()) is not None:
                kinds.add("views" if change.kind == "resync" else change.kind)
        except (MarimoStudioError, OSError) as error:
            _LOGGER.warning("Studio could not poll view %r: %s", name, error)
        if kinds:
            changes[name] = kinds
    return changes


def _hold_remaining(root: Path) -> float | None:
    """Seconds until the active publication hold on the view at `root`
    expires, or None when no hold is active."""
    try:
        hold = read_publication_hold(root)
    except (ConfigurationError, OSError):
        return None
    if hold is None or hold.status != "active":
        return None
    return max(hold.expires_at - time.time(), 0.0)


def _input_revision(producer: SourceChangeProducer) -> str | None:
    try:
        return producer.catalog()[2]
    except ConfigurationError:
        return None


def _documents(
    producer: SourceChangeProducer, name: str
) -> tuple[dict[PurePosixPath, workspace.Document], tuple[workspace.Diagnostic, ...]]:
    """The view's Source documents with their revisions, and what its
    provider reported. A view the provider cannot inspect lists `view.toml`
    alone, with the reason."""
    specs: list[SourceDocument] = [VIEW_MANIFEST_DOCUMENT]
    diagnostics: tuple[ProjectDiagnostic, ...] = ()
    root = None
    try:
        project, inspection, _input_id = producer.catalog()
        specs += inspection.documents
        diagnostics = inspection.diagnostics
        root = project.root
    except ConfigurationError as error:
        diagnostics = (error_diagnostic(error),)
    if root is None:
        root = producer.studio.view_root / name
    return (
        {
            spec.path: document_record(name, spec, _revision(root, spec.path))
            for spec in specs
        },
        tuple(diagnostic_record(item) for item in diagnostics),
    )


def _revision(root: Path, path: PurePosixPath) -> str | None:
    try:
        digest = digest_secure_file(
            root,
            root.joinpath(*path.parts),
            "Source document",
            max_bytes=SOURCE_DOCUMENT_MAX_BYTES,
        )
    except (ConfigurationError, OSError):
        return None
    return f"sha256:{digest}"


def _unresolved(
    studio: StudioWorkspace | Site | None, view: _View
) -> tuple[workspace.Diagnostic, ...]:
    """The targets of the sites view `view` serves that do not resolve in the
    saved notebook, as warnings: the page cannot show them."""
    if not isinstance(studio, StudioWorkspace) or view.lease is None:
        return ()
    try:
        resolved = resolve_studio(
            studio,
            view_name=view.name,
            published_sites={view.name: view.lease.artifact.sites},
        )
    except (MarimoStudioError, OSError) as error:
        _LOGGER.info("Studio could not resolve view %r: %s", view.name, error)
        return ()
    root = view.project.root
    return tuple(
        diagnostic_record(
            ProjectDiagnostic(
                code=item.code,
                severity="warning",
                message=item.message,
                hint=item.hint,
                source=SourceLocation(
                    PurePosixPath(item.source.relative_to(root).as_posix()),
                    item.line,
                    item.column,
                ),
            )
        )
        for item in resolved.diagnostics
        if item.source.is_relative_to(root)
    )


def _build_sync(project: CatalogProject) -> _Built:
    try:
        lease = build_view_project_sync(project, profile=PROFILE)
    except (MarimoStudioError, DiagnosticsError, OSError) as error:
        return _Built(None, _failure(project, error), _named(project))
    try:
        diagnostics = read_artifact_state(project, PROFILE).build.diagnostics
    except (MarimoStudioError, OSError):
        diagnostics = ()
    return _Built(lease, diagnostics)


def _failure(
    project: CatalogProject, error: MarimoStudioError | DiagnosticsError | OSError
) -> tuple[ProjectDiagnostic, ...]:
    if isinstance(error, DiagnosticsError):
        return error.diagnostics
    try:
        state = read_artifact_state(project, PROFILE).build
    except (MarimoStudioError, OSError):
        state = None
    if state is not None and state.phase == "failed" and state.diagnostics:
        return state.diagnostics
    return (error_diagnostic(error),)
