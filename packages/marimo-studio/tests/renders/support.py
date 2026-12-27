"""A notebook on `FakeHost` whose values `FakeValueReader` reads, and a
provider whose renders wait for the test to finish them."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import PurePosixPath

import anyio
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._host.keys import new_shared_key
from marimo_studio._protocol import protocol, workspace
from marimo_studio._renders.capture import Inputs, Reads, capture, combine, signature
from marimo_studio._renders.loop import RenderLoop
from marimo_studio._renders.results import Group, Results
from marimo_studio._views.records import DiagnosticsError
from marimo_studio.view_providers import ProjectDiagnostic, SourceLocation
from marimo_studio.view_providers._artifact_sites import JSON_ACCEPT, ArtifactSite
from marimo_studio.view_providers._records import ProjectionKind

from ..capabilities.values_support import FakeValueReader
from ..upstream.support import FakeHost

DEADLINE = 10.0
"""Seconds a test waits for the loop it drives."""

SOURCE = "main.typ"


def site(
    kind: ProjectionKind, target: str, accept: tuple[str, ...] = ()
) -> ArtifactSite:
    return ArtifactSite(
        id=f"read-{kind}-{target}",
        kind=kind,
        source=SourceLocation(PurePosixPath(SOURCE), 1, 1),
        targets=(target,),
        accept=JSON_ACCEPT if kind == "value" else accept,
        render=PurePosixPath(SOURCE),
    )


SITES = (site("value", "report.total"),)
READS = Reads.of(SITES)


def render_loop(
    results: Results,
    reader: ValueReader,
    notebook_id: protocol.NotebookId,
    provider: Provider,
    records: Records,
) -> RenderLoop:
    """The loop of a render that reads `SITES` from one notebook."""

    async def read() -> Inputs:
        return combine(
            SITES, {None: await capture(results, reader, notebook_id, READS)}
        )

    return RenderLoop(
        SOURCE,
        Group(results.changes, {None: results}),
        partial(signature, results, READS),
        read,
        provider,
        records,
    )


class Notebook:
    """Notebook `report.py` with a `producer` cell that binds `report`, on
    `host`, whose values `reader` holds."""

    def __init__(self, host: FakeHost, reader: FakeValueReader) -> None:
        self.host = host
        self.reader = reader
        self.id = host.add_notebook("report.py", ("producer", "sketch"))

    async def start(self) -> None:
        await self.host.start_runtime(
            self.id, protocol.StartRuntimeRequest(), new_shared_key()
        )

    async def produce(self, total: object) -> protocol.Variable:
        """Run `producer` so that `report` holds `{"total": total}`, and
        return the variable it binds."""
        kit = self.reader.run(
            [(f"report = {{'total': {total!r}}}", ("report",))], notebook_id=self.id
        )
        variable = kit.variables["report"]
        self.host.script_cell(self.id, "producer", variables=(variable,))
        await self.run("producer")
        return variable

    async def show(self, media: protocol.Media) -> None:
        """Run `sketch`, whose output is `media`."""
        self.host.script_cell(self.id, "sketch", media=media)
        await self.run("sketch")

    async def run(self, cell: str) -> None:
        await self.host.run(
            self.id,
            protocol.RunRequest(
                cells=(protocol.RequestedCell(id=protocol.CellId(f"cell-{cell}")),)
            ),
            new_shared_key(),
        )


def bundle(total: object) -> workspace.RenderBundle:
    """The bundle a render of `total` produces."""
    digest = hashlib.sha256(json.dumps(total).encode()).hexdigest()
    return workspace.RenderBundle(
        id=workspace.BundleId(digest),
        main="main.pdf",
        preview=None,
        files=(
            workspace.RenderFile(
                path="main.pdf",
                media_type="application/pdf",
                size=1,
                url=f"_studio/renders/{digest}/main.pdf",
            ),
        ),
        regions=(),
        warnings=(),
        absent=(),
        reads=(),
    )


@dataclass
class Call:
    """One render the loop started, which waits until the test finishes it."""

    inputs: Inputs
    finished: anyio.Event = field(default_factory=anyio.Event)
    stopped: anyio.Event = field(default_factory=anyio.Event)

    @property
    def cancelled(self) -> bool:
        return self.stopped.is_set()

    @property
    def total(self) -> object:
        return self.inputs.values.get("report.total")


class Provider:
    """A render function whose calls wait for `Call.finished`. A total of
    `"broken"` fails the render."""

    def __init__(self) -> None:
        self._send: MemoryObjectSendStream[Call]
        self._receive: MemoryObjectReceiveStream[Call]
        self._send, self._receive = anyio.create_memory_object_stream[Call](16)
        self.calls: list[Call] = []

    async def __call__(self, inputs: Inputs) -> workspace.RenderBundle:
        call = Call(inputs)
        self.calls.append(call)
        await self._send.send(call)
        try:
            await call.finished.wait()
        except anyio.get_cancelled_exc_class():
            call.stopped.set()
            raise
        if call.total == "broken":
            raise DiagnosticsError(
                (ProjectDiagnostic("typst-compile-error", "error", "unknown variable"),)
            )
        return bundle(call.total)

    async def started(self) -> Call:
        """The next render the loop started."""
        with anyio.fail_after(DEADLINE):
            return await self._receive.receive()


class Records:
    """Every record a loop published, in order."""

    def __init__(self) -> None:
        self.published: list[workspace.Render] = []
        self._seen = 0
        self._changed = anyio.Event()

    def __call__(self, record: workspace.Render) -> None:
        self.published.append(record)
        changed, self._changed = self._changed, anyio.Event()
        changed.set()

    async def until(
        self, predicate: Callable[[workspace.Render], bool]
    ) -> workspace.Render:
        """The first record that satisfies `predicate` among the latest record
        the last call returned and those published after it."""
        with anyio.fail_after(DEADLINE):
            while True:
                changed = self._changed
                start = max(0, self._seen - 1)
                for index in range(start, len(self.published)):
                    if predicate(self.published[index]):
                        self._seen = index + 1
                        return self.published[index]
                self._seen = len(self.published)
                await changed.wait()
