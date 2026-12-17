"""Check what opening Studio's panel in marimo's editor runs, against random
dock exchanges and panels from several pages, editors that connect, authors
who run cells, slow composition starts, and compositions that stop by
themselves."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import anyio
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import invariant, precondition, rule
from marimo_export.host import HostRecord

from marimo_studio._composition import Attached
from marimo_studio._gateway.session import Sessions
from marimo_studio._gateway.startup import Failed, OpenRun
from marimo_studio._host.keys import RequestKey
from marimo_studio._marimo_server.runtime import EditorStudio, Opened
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import RuntimeStart

from ..machines import PortalMachine
from ..upstream.support import FakeHost
from .support import RECORD

NOTEBOOKS = st.sampled_from(["a.py", "b.py"])
CELLS = ("load", "chart", "table")


@dataclass(frozen=True)
class Requested:
    """A run the host accepted: who asked, the cells it named, the
    notebook's runtime, and the cells that had already run in it."""

    key: str
    cells: frozenset[str]
    runtime: str | None
    ran: frozenset[str]


class Host(FakeHost):
    """A `FakeHost` that records each runtime start and each run."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.starts: list[str] = []
        self.requested: list[Requested] = []

    async def start_runtime(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.StartRuntimeRequest,
        key: RequestKey,
    ) -> RuntimeStart:
        self.starts.append(key)
        return await super().start_runtime(notebook_id, request, key)

    async def run(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.RunRequest,
        key: RequestKey,
    ) -> protocol.Run:
        snapshot = await self.notebook(notebook_id)
        runtimes = snapshot.messages("runtime", protocol.RuntimeMessage)
        self.requested.append(
            Requested(
                key,
                frozenset(cell.id for cell in request.cells),
                runtimes[-1].runtime.id if runtimes else None,
                await ran(self, notebook_id),
            )
        )
        return await super().run(notebook_id, request, key)


async def ran(host: FakeHost, notebook_id: protocol.NotebookId) -> frozenset[str]:
    """The cells with an execution in the notebook's runtime."""
    snapshot = await host.notebook(notebook_id)
    runtimes = snapshot.messages("runtime", protocol.RuntimeMessage)
    if not runtimes:
        return frozenset()
    runtime = runtimes[-1].runtime.id
    return frozenset(
        message.execution.cell_id
        for message in snapshot.messages("execution", protocol.ExecutionMessage)
        if message.execution.runtime_id == runtime and message.execution.cell_id
    )


@dataclass(eq=False)
class Composition:
    """One composition of a notebook, which begins its open step once its
    shell's `sessions` are first established, as `compose_attached` does.
    `shown` turns true when a page's panel redeems a launch key it issued,
    and `stop` ends its server, which stops it."""

    notebook: str
    sessions: Sessions = field(default_factory=Sessions)
    open: bool = True
    shown: bool = False
    stop: anyio.Event = field(default_factory=anyio.Event)

    async def serve(self) -> None:
        await self.stop.wait()
        raise OSError(f"{self.notebook}'s Studio origin stopped")


class EditorOpens(PortalMachine):
    """Pages of marimo's editor exchange their keys and open Studio's panel
    while editors connect, authors run cells, and compositions start slowly
    or stop. Studio never starts a runtime, runs at most once per runtime, and
    never runs a cell that already ran in the editor's runtime. Once a panel
    showed a live composition and the editor's runtime is ready, every cell
    has run in that runtime."""

    def __init__(self) -> None:
        super().__init__()
        self.host = Host(Path("project"))
        self.enter(self.host)
        self.ids = {
            name: self.host.add_notebook(name, CELLS) for name in ("a.py", "b.py")
        }
        for notebook_id in self.ids.values():
            for cell in CELLS:
                self.host.script_cell(notebook_id, cell)
        self.compositions: list[Composition] = []
        self.answers: list[object] = []
        self.links: list[tuple[str, str]] = []
        self.failed_runs: list[str] = []
        self.keys = 0
        self.starts = self.portal.call(anyio.Event)
        self.studio = self.enter(
            EditorStudio(
                find=self.find,
                resolve=self.resolve,
                compose=self.compose,
                report=lambda _message: None,
            )
        )

    async def find(self) -> HostRecord:
        return RECORD

    async def resolve(self, _record: HostRecord, file: str | None) -> Path | None:
        return None if file is None else Path(file)

    @asynccontextmanager
    async def compose(
        self, _record: HostRecord, notebook: Path
    ) -> AsyncGenerator[Attached]:
        composition = Composition(notebook.name)
        self.compositions.append(composition)
        opened = OpenRun(self.host, self.ids[notebook.name], in_editor=True)
        sessions = composition.sessions
        try:
            await self.starts.wait()
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(composition.serve)
                tasks.start_soon(self.open_when_shown, sessions, opened)
                yield Attached(
                    lambda at: f"http://{at}:4100/open#key={sessions.issue()}"
                )
                tasks.cancel_scope.cancel()
        finally:
            composition.open = False

    async def open_when_shown(self, sessions: Sessions, opened: OpenRun) -> None:
        await sessions.established.wait()
        outcome = await opened.run()
        if isinstance(outcome, Failed):
            self.failed_runs.append(outcome.message)

    def key(self, role: str) -> RequestKey:
        self.keys += 1
        return RequestKey(f"{role}-{self.keys}")

    def runtime(self, notebook: str) -> protocol.Runtime | None:
        snapshot = self.portal.call(self.host.notebook, self.ids[notebook])
        runtimes = snapshot.messages("runtime", protocol.RuntimeMessage)
        return runtimes[-1].runtime if runtimes else None

    async def exchange(self, notebook: str) -> None:
        key = self.studio.issue(notebook)
        assert key is not None
        answer = await self.studio.exchange(key, "localhost", 3600.0)
        self.answers.append(answer)
        if isinstance(answer, Opened):
            self.links.append((notebook, answer.shell))

    @rule(notebook=NOTEBOOKS)
    def page_opens(self, notebook: str) -> None:
        self.soon(self.exchange, notebook)

    @precondition(lambda self: self.links)
    @rule(data=st.data())
    def panel_opens(self, data: st.DataObject) -> None:
        notebook, link = data.draw(st.sampled_from(self.links))
        self.links.remove((notebook, link))
        key = parse_qs(urlsplit(link).fragment)["key"][0]
        for composition in self.compositions:
            if (
                composition.notebook == notebook
                and composition.open
                and self.portal.call(self.redeem, composition.sessions, key)
            ):
                composition.shown = True
        self.settle()

    async def redeem(self, sessions: Sessions, key: str) -> bool:
        return sessions.redeem(key, None)

    @rule()
    def finish_starts(self) -> None:
        starts, self.starts = self.starts, self.portal.call(anyio.Event)
        self.portal.call(starts.set)
        self.settle()

    @rule(notebook=NOTEBOOKS, slowly=st.booleans())
    def editor_connects(self, notebook: str, slowly: bool) -> None:
        if self.runtime(notebook) is not None:
            return
        if slowly:
            self.host.start_slowly(self.ids[notebook])
        self.call(
            self.host.start_runtime,
            self.ids[notebook],
            protocol.StartRuntimeRequest(),
            self.key("editor"),
        )

    @rule(notebook=NOTEBOOKS)
    def kernel_ready(self, notebook: str) -> None:
        runtime = self.runtime(notebook)
        if runtime is not None and isinstance(runtime.state, protocol.RuntimeStarting):
            self.portal.call(self.host.finish_start, self.ids[notebook])
            self.settle()

    @rule(notebook=NOTEBOOKS, cells=st.sets(st.sampled_from(CELLS), min_size=1))
    def author_runs(self, notebook: str, cells: set[str]) -> None:
        runtime = self.runtime(notebook)
        if runtime is None or not isinstance(runtime.state, protocol.RuntimeReady):
            return
        self.call(
            self.host.run,
            self.ids[notebook],
            protocol.RunRequest(
                cells=tuple(
                    protocol.RequestedCell(id=protocol.CellId(f"cell-{cell}"))
                    for cell in sorted(cells)
                )
            ),
            self.key("author"),
        )

    @precondition(lambda self: any(c.open for c in self.compositions))
    @rule(data=st.data())
    def composition_stops(self, data: st.DataObject) -> None:
        live = [composition for composition in self.compositions if composition.open]
        composition = data.draw(st.sampled_from(live))
        self.portal.call(composition.stop.set)
        self.settle()

    @invariant()
    def studio_never_starts_a_runtime(self) -> None:
        assert all(key.startswith("editor-") for key in self.host.starts)

    @invariant()
    def studio_runs_only_cells_that_have_not_run(self) -> None:
        for requested in self.studio_runs():
            assert requested.cells
            assert not requested.cells & requested.ran, requested

    @invariant()
    def studio_runs_once_per_runtime(self) -> None:
        runtimes = [requested.runtime for requested in self.studio_runs()]
        assert len(runtimes) == len(set(runtimes)), runtimes

    def studio_runs(self) -> list[Requested]:
        return [r for r in self.host.requested if not r.key.startswith("author-")]

    @invariant()
    def an_opened_notebook_has_run_in_its_ready_runtime(self) -> None:
        for notebook, notebook_id in self.ids.items():
            runtime = self.runtime(notebook)
            opened = any(
                c.notebook == notebook and c.open and c.shown for c in self.compositions
            )
            if (
                opened
                and runtime is not None
                and isinstance(runtime.state, protocol.RuntimeReady)
            ):
                cells = self.portal.call(ran, self.host, notebook_id)
                assert cells == {f"cell-{cell}" for cell in CELLS}, (notebook, cells)

    @invariant()
    def every_page_opens_studio(self) -> None:
        assert all(isinstance(answer, Opened) for answer in self.answers)

    @invariant()
    def no_open_step_fails(self) -> None:
        assert not self.failed_runs

    def teardown(self) -> None:
        self.portal.call(self.starts.set)
        super().teardown()


EditorOpens.TestCase.settings = settings(
    max_examples=80, stateful_step_count=30, deadline=None
)
test_editor_opens = EditorOpens.TestCase
