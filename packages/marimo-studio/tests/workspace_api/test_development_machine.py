"""Check the development loop against random refreshes, catalog edits,
retirements, builds, and page reads that interleave at every await.

The views are fakes. Every call the loop sends to a worker thread, every
build, and every commit inside `retiring` waits until the machine releases
it, so the machine chooses the order in which concurrent callers resume.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import patch

import anyio
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import invariant, precondition, rule

from marimo_studio._workspace_api import development as development_module
from marimo_studio._workspace_api.changes import SourceChange
from marimo_studio._workspace_api.development import Development, _Built
from marimo_studio._workspace_api.port import Published
from marimo_studio.errors import ConfigurationError

from ..machines import PortalMachine

POOL = ("a", "b", "c", "d")
NAMES = st.sampled_from(POOL)
NOTEBOOK = Path("/workspace/notebook.py")


@dataclass(frozen=True)
class Project:
    name: str
    provider: str = "marimo-studio/vanilla"


@dataclass(frozen=True)
class Artifact:
    artifact_revision: str
    project_revision: str


class Lease:
    """A pin on a publication. A page holds a `shared` one for a response."""

    def __init__(
        self, world: World, name: str, artifact: Artifact, *, shared: bool = False
    ) -> None:
        self.world = world
        self.name = name
        self.artifact = artifact
        self.shared = shared
        self.closed = False
        world.leases.append(self)

    def share(self) -> Lease:
        if self.closed:
            raise RuntimeError("The lease is closed")
        return Lease(self.world, self.name, self.artifact, shared=True)

    def close(self) -> None:
        if self.closed:
            self.world.errors.append(f"a lease of {self.name} closed twice")
        self.closed = True


class Studio:
    def __init__(self, sources: dict[str, int]) -> None:
        self.views = {name: Project(name) for name in sources}
        self.view_generations = {name: str(sources[name]) for name in sources}
        self.catalog_generation = ",".join(sorted(sources))
        self.default_view = min(sources, default=None)
        self.view_root = NOTEBOOK.parent / "views"


class World:
    """The view sources on disk and their publications.

    A source revision is drawn from one counter, so a view created again
    under an old name never matches a publication of the one before.
    """

    def __init__(self) -> None:
        self.counter = 0
        self.sources: dict[str, int] = {}
        self.published: dict[str, Artifact] = {}
        self.leases: list[Lease] = []
        self.errors: list[str] = []
        self.unreadable = False

    def revise(self, name: str) -> None:
        self.counter += 1
        self.sources[name] = self.counter

    def publish(self, name: str) -> Artifact:
        revision = str(self.sources[name])
        artifact = Artifact(f"{name}@{revision}", revision)
        self.published[name] = artifact
        return artifact

    def remove(self, name: str) -> None:
        self.sources.pop(name, None)
        self.published.pop(name, None)


class Producer:
    """Reports what changed since its last poll, as the real producer's
    stamps do: the set of views, then its own view's sources."""

    def __init__(self, world: World, name: str) -> None:
        self.world = world
        self.name = name
        self.views = frozenset(world.sources)
        self.revision = world.sources.get(name)

    def poll(self) -> SourceChange | None:
        views = frozenset(self.world.sources)
        if views != self.views:
            self.views = views
            return SourceChange("views", ())
        revision = self.world.sources.get(self.name)
        if revision != self.revision:
            self.revision = revision
            return SourceChange("project", ())
        return None

    def catalog(self) -> tuple[Project, None, str]:
        if self.name not in self.world.sources:
            raise ConfigurationError(f"View {self.name!r} is gone")
        return Project(self.name), None, str(self.world.sources[self.name])


class DevelopmentLoop(PortalMachine):
    """A retiring view's commit finds no lease the loop holds, each view runs
    one build at a time, and every lease closes once. Once the callers stop,
    one refresh serves each view at its current sources."""

    def __init__(self) -> None:
        super().__init__()
        self.world = World()
        self.open = True
        self.waiting: list[anyio.Event] = []
        self.building: Counter[str] = Counter()
        self.committing: set[str] = set()
        self.callers: list[Future[None]] = []
        self.world.revise("a")
        self.world.publish("a")
        self.world.revise("b")
        workspace_of = development_module.workspace_of
        for target, value in {
            "_discover": lambda _notebook: Studio(self.world.sources),
            "workspace_of": partial(self.workspace_of, workspace_of),
            "SourceChangeProducer": lambda _studio, name: Producer(self.world, name),
            "_published": self.published,
            "_documents": lambda _producer, _name: ({}, ()),
            "_build_sync": self.build_sync,
            "run_provider_operation": self.run_provider_operation,
        }.items():
            self._stack.enter_context(patch.object(development_module, target, value))
        self._stack.enter_context(
            patch.object(anyio.to_thread, "run_sync", self.run_sync)
        )
        self.development = self.enter(Development(NOTEBOOK))
        self.open = False

    # Fakes.

    async def gate(self, *, shield: bool) -> None:
        if self.open:
            await anyio.lowlevel.checkpoint()
            return
        event = anyio.Event()
        self.waiting.append(event)
        try:
            with anyio.CancelScope(shield=shield):
                await event.wait()
        finally:
            if event in self.waiting:
                self.waiting.remove(event)

    async def run_sync(self, function: Any, *args: Any, **_kwargs: Any) -> Any:
        # A worker thread runs to the end even when its caller is cancelled.
        await self.gate(shield=True)
        return function(*args)

    async def run_provider_operation(self, operation: Any, **_kwargs: Any) -> Any:
        (project,) = operation.args
        self.building[project.name] += 1
        if self.building[project.name] > 1:
            self.world.errors.append(f"{project.name} built twice at once")
        try:
            await self.gate(shield=False)
            return operation()
        finally:
            self.building[project.name] -= 1

    def build_sync(self, project: Project) -> _Built:
        if project.name not in self.world.sources:
            return _Built(None, ())
        artifact = self.world.publish(project.name)
        lease: Any = Lease(self.world, project.name, artifact)
        return _Built(lease, ())

    def published(self, project: Project) -> Lease | None:
        artifact = self.world.published.get(project.name)
        return None if artifact is None else Lease(self.world, project.name, artifact)

    def workspace_of(self, record: Any, *args: Any) -> Any:
        if self.world.unreadable:
            raise OSError("The notebook is unreadable")
        return record(*args)

    # Callers.

    def run(self, function: Any, *args: Any) -> None:
        self.callers.append(self.portal.start_task_soon(function, *args))
        self.settle()

    async def refreshing(self) -> None:
        with suppress(OSError):
            await self.development.refresh()

    async def reloading(self) -> None:
        with suppress(OSError):
            await self.development.reload()

    async def retire(self, name: str, outcome: str) -> None:
        try:
            async with self.development.retiring(name):
                self.committing.add(name)
                try:
                    await self.gate(shield=False)
                    self.require_no_lease(name)
                    if name not in self.world.sources or outcome == "fail":
                        raise OSError(f"The commit of {name} failed")
                    target = next(
                        (view for view in POOL if view not in self.world.sources),
                        None,
                    )
                    self.world.remove(name)
                    if outcome == "rename" and target is not None:
                        self.world.revise(target)
                finally:
                    self.committing.discard(name)
        except (ConfigurationError, OSError):
            pass

    async def read(self, name: str) -> None:
        lease = await self.development.lease(name)
        if lease is not None:
            assert not lease.closed, f"a page read a closed lease of {name}"
            lease.close()

    def require_no_lease(self, name: str) -> None:
        # A page's lease is a reader the real commit refuses with
        # ViewInUseError, so only the loop's own leases count here.
        held = [
            lease
            for lease in self.world.leases
            if lease.name == name and not lease.shared and not lease.closed
        ]
        assert not held, f"{name} commits while the loop holds {len(held)} lease(s)"

    # Rules.

    @rule()
    def refresh(self) -> None:
        self.run(self.refreshing)

    @rule()
    def reload(self) -> None:
        self.run(self.reloading)

    @rule(name=NAMES)
    def edit(self, name: str) -> None:
        if name in self.world.sources:
            self.world.revise(name)

    @rule(name=NAMES)
    def create(self, name: str) -> None:
        # A view created and built by another process.
        if name not in self.world.sources:
            self.world.revise(name)
            self.world.publish(name)

    @rule(name=NAMES)
    def remove(self, name: str) -> None:
        self.world.remove(name)

    @rule(name=NAMES, outcome=st.sampled_from(["delete", "rename", "fail"]))
    def retire_view(self, name: str, outcome: str) -> None:
        self.run(self.retire, name, outcome)

    @rule(name=NAMES)
    def read_page(self, name: str) -> None:
        self.run(self.read, name)

    @rule(readable=st.booleans())
    def notebook(self, readable: bool) -> None:
        self.world.unreadable = not readable

    @precondition(lambda self: self.waiting)
    @rule(choice=st.integers(0, len(POOL) * 2))
    def step(self, choice: int) -> None:
        self.portal.call(self.waiting[choice % len(self.waiting)].set)
        self.settle()

    # Invariants.

    @invariant()
    def a_committing_view_has_no_lease_the_loop_holds(self) -> None:
        for name in self.committing:
            self.require_no_lease(name)

    @invariant()
    def every_caller_returns_or_waits(self) -> None:
        for caller in self.callers:
            if caller.done():
                caller.result()

    @invariant()
    def no_lease_closes_twice_and_no_view_builds_twice_at_once(self) -> None:
        assert not self.world.errors, self.world.errors

    def teardown(self) -> None:
        self.open = True
        self.world.unreadable = False
        for event in tuple(self.waiting):
            self.portal.call(event.set)
        self.settle()
        for caller in self.callers:
            caller.result()
        self.portal.call(self.development.refresh)
        self.portal.call(self.development.reload)
        self.settle()
        served = {
            str(view.name): self.development.served(view.name)
            for view in self.development.views()
        }
        assert set(served) == set(self.world.sources)
        for name, revision in self.world.sources.items():
            current = served[name]
            assert isinstance(current, Published), f"{name} serves nothing"
            assert current.artifact.project_revision == str(revision), (
                f"{name} serves an old revision"
            )
        super().teardown()
        assert all(lease.closed for lease in self.world.leases)
        assert not self.world.errors, self.world.errors


DevelopmentLoop.TestCase.settings = settings(
    max_examples=200, stateful_step_count=40, deadline=None
)
test_development_loop = DevelopmentLoop.TestCase
