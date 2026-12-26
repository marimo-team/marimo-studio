"""`capture` reads a render's targets between two runs, and the loop reads
again when a run falls between its reads."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path

import anyio
import pytest
from marimo_export import ReadSpec, Rules, Transform
from marimo_export.recording import MediaValue

from marimo_studio._capabilities.values.port import ReadInfo
from marimo_studio._host.errors import Unauthorized
from marimo_studio._host.values import Declared, Values
from marimo_studio._protocol import protocol, workspace
from marimo_studio._renders.capture import Captured, Reads, Unsettled, capture, combine
from marimo_studio._renders.results import Results

from ..capabilities.values_support import FakeValueReader
from ..upstream.support import FakeHost
from .support import DEADLINE, READS, Notebook, Provider, Records, render_loop, site

pytestmark = pytest.mark.anyio

PNG = b"\x89PNG\r\n\x1a\nfigure"


class Interrupted:
    """A reader whose first read lets `during` run before it answers, as a
    run that starts while a render reads."""

    def __init__(
        self, reader: FakeValueReader, during: Callable[[], Awaitable[None]]
    ) -> None:
        self._reader = reader
        self._during: Callable[[], Awaitable[None]] | None = during

    async def read(
        self,
        notebook_id: protocol.NotebookId,
        spec: ReadSpec,
        *,
        rules: Sequence[Rules] = (),
        revision: protocol.Revision | None = None,
    ) -> tuple[ReadInfo, MediaValue]:
        answer = await self._reader.read(
            notebook_id, spec, rules=rules, revision=revision
        )
        during, self._during = self._during, None
        if during is not None:
            await during()
        return answer


@pytest.fixture
async def host(tmp_path: Path) -> AsyncIterator[FakeHost]:
    async with FakeHost(tmp_path) as host:
        yield host


@pytest.fixture
async def notebook(host: FakeHost) -> Notebook:
    return Notebook(host, FakeValueReader())


@pytest.fixture
async def results(host: FakeHost, notebook: Notebook) -> AsyncIterator[Results]:
    results = Results()
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(results.follow, host, notebook.id)
        yield results
        tasks.cancel_scope.cancel()


async def test_a_refused_token_ends_the_reading_of_a_notebook(
    host: FakeHost, notebook: Notebook, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading the token again takes another connection, so no retry helps."""

    def refuse(*_arguments: object, **_options: object) -> None:
        raise Unauthorized("The host refused Studio's token")

    monkeypatch.setattr(host, "events", refuse)
    with anyio.fail_after(DEADLINE), pytest.raises(Unauthorized):
        await Results().follow(host, notebook.id)


async def caught_up(results: Results, variable: protocol.Variable) -> None:
    with anyio.fail_after(DEADLINE):
        await results.changes.until(
            lambda: results.settled and results.variable("report") == variable
        )


def shown(results: Results, name: str) -> bool:
    """Whether the cell `name` shows an output on the stream."""
    cell = results.cell(name)
    execution = None if cell is None else results.latest(cell.id)
    return execution is not None and results.output(execution.id) is not None


async def test_a_run_between_two_reads_leaves_the_capture_unsettled(
    host: FakeHost, notebook: Notebook, results: Results
) -> None:
    await notebook.start()
    await caught_up(results, await notebook.produce(1))

    async def rerun() -> None:
        await caught_up(results, await notebook.produce(2))

    with pytest.raises(Unsettled):
        await capture(results, Interrupted(notebook.reader, rerun), notebook.id, READS)


async def test_the_loop_reads_again_after_a_run_between_its_reads(
    host: FakeHost, notebook: Notebook, results: Results
) -> None:
    await notebook.start()
    await caught_up(results, await notebook.produce(1))

    async def rerun() -> None:
        await caught_up(results, await notebook.produce(2))

    provider = Provider()
    records = Records()
    loop = render_loop(
        results, Interrupted(notebook.reader, rerun), notebook.id, provider, records
    )
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(loop.run)
        call = await provider.started()
        call.finished.set()
        await records.until(
            lambda record: isinstance(record.state, workspace.RenderReady)
        )
        tasks.cancel_scope.cancel()

    assert [item.total for item in provider.calls] == [2]


async def test_a_capture_reads_values_outputs_and_cells_in_their_types(
    host: FakeHost, notebook: Notebook, results: Results
) -> None:
    await notebook.start()
    kit = notebook.reader.run(
        [
            (
                "class Chart:\n"
                "    def _repr_svg_(self):\n"
                "        return '<svg xmlns=\"http://www.w3.org/2000/svg\"/>'\n"
                "chart = Chart()",
                ("Chart", "chart"),
            )
        ],
        notebook_id=notebook.id,
    )
    host.script_cell(notebook.id, "producer", variables=(kit.variables["chart"],))
    await notebook.run("producer")
    figure = f"data:image/png;base64,{base64.b64encode(PNG).decode()}"
    await notebook.show(protocol.Media(data=figure, mimetype="image/png"))
    sites = (
        site("output", "chart", ("application/pdf", "image/svg+xml")),
        site("cell", "sketch", ("image/png",)),
        site("value", "missing"),
    )
    with anyio.fail_after(DEADLINE):
        await results.changes.until(
            lambda: results.settled and results.variable("chart") is not None
        )
        await results.changes.until(
            lambda: results.settled and shown(results, "sketch")
        )

    captured = await capture(results, notebook.reader, notebook.id, Reads.of(sites))
    inputs = combine(sites, {None: captured})

    assert inputs.outputs["chart"].media_type == "image/svg+xml"
    assert inputs.cells["sketch"].media_type == "image/png"
    assert inputs.cells["sketch"].data == PNG
    assert inputs.absent == ("missing",)
    assert [(read.kind, read.target, read.cell_name) for read in inputs.reads] == [
        ("output", "chart", "producer"),
        ("cell", "sketch", "sketch"),
        ("value", "missing", None),
    ]


async def test_a_render_reads_a_declared_value_through_its_transform_and_rules(
    host: FakeHost, notebook: Notebook, results: Results
) -> None:
    await notebook.start()
    kit = notebook.reader.run(
        [
            (
                "from fractions import Fraction\n"
                'orders = [{"region": "north", "total": Fraction(1, 2)},'
                ' {"region": "north", "total": Fraction(3, 2)}]',
                ("Fraction", "orders"),
            )
        ],
        notebook_id=notebook.id,
    )
    host.script_cell(notebook.id, "producer", variables=(kit.variables["orders"],))
    await notebook.run("producer")
    declared = Values(
        {
            "order-totals": Declared(
                ReadSpec(
                    "orders",
                    transform=Transform(
                        "def totals(orders):\n"
                        "    return {o['region']: o['total'] for o in orders}\n",
                        "totals",
                    ),
                )
            )
        },
        (Rules('def register(rules):\n    rules.data("fractions:Fraction", float)\n'),),
    )
    sites = (site("value", "order-totals"),)
    with anyio.fail_after(DEADLINE):
        await results.changes.until(
            lambda: results.settled and results.variable("orders") is not None
        )

    reads = Reads.of(sites, declared)
    captured = await capture(results, notebook.reader, notebook.id, reads)
    inputs = combine(sites, {None: captured})

    assert inputs.values == {"order-totals": {"north": 1.5}}
    assert [(read.kind, read.target, read.cell_name) for read in inputs.reads] == [
        ("value", "order-totals", "producer")
    ]


def test_a_render_reads_the_same_name_from_two_notebooks() -> None:
    def notebook(total: int, cell: str) -> Captured:
        return Captured(
            {"total": total},
            {},
            {},
            {("value", "total"): (cell, cell), ("cell", "chart"): None},
        )

    inputs = combine(
        (
            site("value", "total"),
            site("value", "lab:total"),
            site("cell", "lab:chart", ("image/png",)),
        ),
        {None: notebook(1, "own"), "lab": notebook(2, "added")},
    )

    assert inputs.values == {"total": 1, "lab:total": 2}
    assert inputs.absent == ("lab:chart",)
    assert [(read.target, read.cell_name) for read in inputs.reads] == [
        ("total", "own"),
        ("lab:total", "added"),
        ("lab:chart", None),
    ]
