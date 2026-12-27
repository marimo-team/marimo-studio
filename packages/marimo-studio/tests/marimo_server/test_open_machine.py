"""Check that every page of marimo's editor opens Studio, against random dock
exchanges from several pages, slow composition starts, and compositions that
stop by themselves."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import anyio
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import invariant, precondition, rule
from marimo_export.host import HostRecord

from marimo_studio._composition import Attached
from marimo_studio._marimo_server.runtime import EditorStudio, Opened

from ..machines import PortalMachine
from .support import RECORD

NOTEBOOKS = st.sampled_from(["a.py", "b.py"])


@dataclass(eq=False)
class Composition:
    """One composition of a notebook. `stop` ends its server, which stops
    it."""

    notebook: str
    open: bool = True
    stop: anyio.Event = field(default_factory=anyio.Event)

    async def serve(self) -> None:
        await self.stop.wait()
        raise OSError(f"{self.notebook}'s Studio origin stopped")


class EditorOpens(PortalMachine):
    """Pages of marimo's editor exchange their keys while compositions start
    slowly or stop. Each page's link opens a composition of its notebook that
    was live when Studio answered."""

    def __init__(self) -> None:
        super().__init__()
        self.compositions: list[Composition] = []
        self.answers: list[tuple[str, object]] = []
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

        def launch(_at: str) -> str:
            assert composition.open
            return composition.notebook

        try:
            await self.starts.wait()
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(composition.serve)
                yield Attached(launch)
                tasks.cancel_scope.cancel()
        finally:
            composition.open = False

    async def exchange(self, notebook: str) -> None:
        key = self.studio.issue(notebook)
        assert key is not None
        answer = await self.studio.exchange(key, "localhost", 3600.0)
        self.answers.append((notebook, answer))

    @rule(notebook=NOTEBOOKS)
    def page_opens(self, notebook: str) -> None:
        self.soon(self.exchange, notebook)

    @rule()
    def finish_starts(self) -> None:
        starts, self.starts = self.starts, self.portal.call(anyio.Event)
        self.portal.call(starts.set)
        self.settle()

    @precondition(lambda self: any(c.open for c in self.compositions))
    @rule(data=st.data())
    def composition_stops(self, data: st.DataObject) -> None:
        live = [composition for composition in self.compositions if composition.open]
        composition = data.draw(st.sampled_from(live))
        self.portal.call(composition.stop.set)
        self.settle()

    @invariant()
    def every_page_opens_its_notebook(self) -> None:
        for notebook, answer in self.answers:
            assert answer == Opened(notebook)

    def teardown(self) -> None:
        self.portal.call(self.starts.set)
        super().teardown()


EditorOpens.TestCase.settings = settings(
    max_examples=80, stateful_step_count=30, deadline=None
)
test_editor_opens = EditorOpens.TestCase
